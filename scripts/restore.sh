#!/usr/bin/env bash
# Restore or verify a snapshot made by scripts/backup.sh.
#
#   scripts/restore.sh --check backups/20261104T030000Z
#       Restores db.dump into a throwaway database, compares the row counts with the
#       snapshot's MANIFEST, checks that every PDF the database refers to is in the
#       snapshot's library/, and checks EPUB and web snapshot attachment files under
#       library/epubs/ and library/snapshots/. Also reports whether the snapshot's
#       alembic_version matches this checkout's migration head (a mismatch is a warning:
#       the snapshot is intact but --yes from this checkout will refuse it). Live data is
#       not touched. Run this regularly: a backup that was never restored is not known to work.
#
#   scripts/restore.sh --yes backups/20261104T030000Z
#       Runs --check on the snapshot first and stops, touching nothing, if it fails.
#       Then checks that the snapshot's alembic_version matches this checkout's migration
#       head and stops with rollback/upgrade guidance if they differ. Finally replaces
#       the live database and data/library with the snapshot: takes a fresh backup of the
#       current state first (scripts/backup.sh), stops the API and the worker while
#       restoring, and starts them again afterwards.
set -euo pipefail

die() { printf ' ✗ %s\n' "$*" >&2; exit 1; }
ok()  { printf ' ✓ %s\n' "$*"; }
warn() { printf ' ! %s\n' "$*" >&2; }

[ $# -eq 2 ] || die "usage: $0 --check|--yes <snapshot-dir>"
mode="$1"
snap="${2%/}"
case "$mode" in --check|--yes) ;; *) die "usage: $0 --check|--yes <snapshot-dir>" ;; esac

cd "$(dirname "$0")/.."
[ -f "$snap/db.dump" ] && [ -d "$snap/library" ] && [ -f "$snap/MANIFEST" ] || die "$snap is not a backup snapshot."
command -v rsync >/dev/null || die "rsync is required."
docker compose ps --status running --services 2>/dev/null | grep -qx biblioflow-db \
  || die "biblioflow-db is not running (docker compose up -d biblioflow-db first)."

db() { docker compose exec -T biblioflow-db sh -c "$1"; }
checkout_alembic_heads() {
  [ -d backend/alembic/versions ] || return 1
  local files=() f
  for f in backend/alembic/versions/*.py; do
    [ -f "$f" ] || continue
    case "${f##*/}" in __*.py) continue ;; esac
    files+=("$f")
  done
  [ "${#files[@]}" -gt 0 ] || return 1
  awk '
    /^[[:space:]]*revision([[:space:]]*:[^=]+)?[[:space:]]*=/ {
      s = $0
      sub(/^[^=]*=[[:space:]]*["'\'']/, "", s)
      sub(/["'\''].*$/, "", s)
      if (s != "") revs[s] = 1
    }
    /^[[:space:]]*down_revision([[:space:]]*:[^=]+)?[[:space:]]*=/ {
      s = $0
      if (s ~ /=[[:space:]]*None([[:space:]]|$|#)/) next
      sub(/^[^=]*=[[:space:]]*/, "", s)
      while (match(s, /["'\''][^"'\'']+["'\'']/)) {
        downs[substr(s, RSTART + 1, RLENGTH - 2)] = 1
        s = substr(s, RSTART + RLENGTH)
      }
    }
    END {
      for (r in revs) if (!(r in downs)) print r
    }
  ' "${files[@]}" | LC_ALL=C sort | paste -sd, -
}
snapshot_alembic_rev() {
  local raw
  raw="$(db "pg_restore -a -t alembic_version -f -" < "$1/db.dump" | tr -d '\r')" || return 1
  printf '%s\n' "$raw" \
    | awk '/^COPY .*alembic_version/ {f=1; next} /^\\\.$/ {f=0} f && NF {print}' \
    | LC_ALL=C sort | paste -sd, -
}
COUNTS_SQL="select 'users', count(*) from users union all
            select 'workspaces', count(*) from workspaces union all
            select 'papers', count(*) from papers union all
            select 'annotations', count(*) from annotations"

if [ "$mode" = "--check" ]; then
  check_db="biblioflow_restore_check"
  db "dropdb -U \"\$POSTGRES_USER\" --if-exists $check_db && createdb -U \"\$POSTGRES_USER\" $check_db"
  trap 'db "dropdb -U \"\$POSTGRES_USER\" --if-exists '"$check_db"'" >/dev/null 2>&1 || true' EXIT
  db "pg_restore -U \"\$POSTGRES_USER\" -d $check_db --no-owner --exit-on-error" < "$snap/db.dump"
  ok "db.dump restored into $check_db"

  got="$(db "psql -U \"\$POSTGRES_USER\" -d $check_db -At -F= -c \"$COUNTS_SQL\"" | tr -d '\r')"
  want="$(grep -E '^(users|workspaces|papers|annotations)=' "$snap/MANIFEST")"
  [ "$got" = "$want" ] || die "row counts differ from MANIFEST:
  restored: $(echo $got)
  manifest: $(echo $want)"
  ok "row counts match MANIFEST ($(echo $got))"

  missing=0
  while IFS= read -r rel; do
    [ -z "$rel" ] && continue
    if [ ! -f "$snap/library/$rel" ]; then
      printf '   missing: %s\n' "$rel" >&2
      missing=$((missing + 1))
    fi
  done < <(db "psql -U \"\$POSTGRES_USER\" -d $check_db -At -c \"select distinct relative_file_path from papers where has_pdf and relative_file_path is not null\"" | tr -d '\r')
  [ "$missing" -eq 0 ] || die "$missing PDF(s) referenced by the database are missing from $snap/library"
  ok "every PDF referenced by the database is in the snapshot"

  check_attachments() {
    local kind="$1" dir_name="$2" ext="$3" manifest_key="$4"
    local base="$snap/library/$dir_name"
    local att_missing=0 count=0 path stem pair rel

    if [ -L "$base" ] || { [ -e "$base" ] && [ ! -d "$base" ]; }; then
      die "$snap/library/$dir_name is not a regular directory"
    fi

    if [ -d "$base" ]; then
      while IFS= read -r -d '' path; do
        rel="${path#"$snap/library/"}"
        stem="${path%."$ext"}"
        pair="${stem}.meta.json"
        if [ -L "$path" ] || [ ! -f "$path" ]; then
          printf '   invalid %s file: %s\n' "$kind" "$rel" >&2
          att_missing=$((att_missing + 1))
          continue
        fi
        count=$((count + 1))
        if [ -L "$pair" ] || [ ! -f "$pair" ]; then
          printf '   missing: %s\n' "${pair#"$snap/library/"}" >&2
          att_missing=$((att_missing + 1))
        fi
      done < <(find "$base" -mindepth 2 -maxdepth 2 \( -type f -o -type l \) -name "*.$ext" -print0)

      while IFS= read -r -d '' path; do
        rel="${path#"$snap/library/"}"
        stem="${path%.meta.json}"
        pair="${stem}.${ext}"
        if [ -L "$path" ] || [ ! -f "$path" ]; then
          printf '   invalid %s metadata: %s\n' "$kind" "$rel" >&2
          att_missing=$((att_missing + 1))
          continue
        fi
        if [ -L "$pair" ] || [ ! -f "$pair" ]; then
          printf '   missing: %s\n' "${pair#"$snap/library/"}" >&2
          att_missing=$((att_missing + 1))
        fi
      done < <(find "$base" -mindepth 2 -maxdepth 2 \( -type f -o -type l \) -name '*.meta.json' -print0)
    fi

    [ "$att_missing" -eq 0 ] || die "$att_missing $kind file(s) are missing or invalid in $snap/library/$dir_name"

    local want_count
    want_count="$(sed -n "s/^${manifest_key}=//p" "$snap/MANIFEST" | tr -d '\r' | head -n 1)"
    if [ -n "$want_count" ]; then
      case "$want_count" in
        ''|*[!0-9]*) die "invalid ${manifest_key} value in $snap/MANIFEST: $want_count" ;;
      esac
      [ "$count" -eq "$want_count" ] || die "$kind file count differs from MANIFEST: found $count, manifest has $want_count"
    fi
    ok "every $kind attachment in the snapshot is intact ($count)"
  }

  check_attachments "EPUB" "epubs" "epub" "epub_files"
  check_attachments "snapshot" "snapshots" "html" "snapshot_files"

  # Schema version: report it here too, so --check does not say "restorable" about a snapshot that --yes
  # from this checkout would refuse. Not fatal: snapshots from older releases are still intact and are
  # checked this way by upgrade-test.sh and restore-drill.sh.
  check_expected_rev="$(checkout_alembic_heads || true)"
  if [ -n "$check_expected_rev" ]; then
    check_snap_rev="$(snapshot_alembic_rev "$snap" || true)"
    if [ -z "$check_snap_rev" ]; then
      warn "could not read alembic_version from $snap/db.dump; scripts/restore.sh --yes from this checkout will refuse it"
      ok "snapshot $snap is intact, but its schema revision is unknown"
      exit 0
    fi
    if [ "$check_snap_rev" != "$check_expected_rev" ]; then
      warn "snapshot schema revision ($check_snap_rev) does not match this checkout's migration head ($check_expected_rev)
   scripts/restore.sh --yes from this checkout will refuse it. Restore it with the release that created it,
   then upgrade with scripts/deploy.sh (see specs/prod-restore-runbook.md)."
      ok "snapshot $snap is intact, but restorable only with the release at schema revision $check_snap_rev"
      exit 0
    fi
    ok "snapshot schema revision matches checkout ($check_snap_rev)"
  fi
  ok "snapshot $snap is restorable"
  exit 0
fi

# --yes: replace live data, but only with a snapshot that passes --check. A truncated dump, a library copy
# missing PDFs or a MANIFEST that does not match would otherwise wipe live files (rsync --delete) or leave
# rows pointing at files that are gone. Nothing below runs, not even the pre-restore backup, if this fails.
scripts/restore.sh --check "$snap" \
  || die "snapshot failed the restore check; live data was not touched (fix or pick another snapshot)."

expected_rev="$(checkout_alembic_heads || true)"
if [ -n "$expected_rev" ]; then
  snap_rev="$(snapshot_alembic_rev "$snap" || true)"
  if [ -z "$snap_rev" ]; then
    die "could not read alembic_version from $snap/db.dump; live data was not touched."
  fi
  if [ "$snap_rev" != "$expected_rev" ]; then
    die "snapshot schema revision ($snap_rev) does not match this checkout's migration head ($expected_rev); live data was not touched.
  Restore this snapshot with the release that created it, then upgrade with scripts/deploy.sh (see RELEASING.md \"Rolling back\" and specs/prod-restore-runbook.md):
    1. git checkout --detach <release-tag> && docker compose build && docker compose up -d --no-start
    2. scripts/restore.sh --yes $snap
    3. scripts/deploy.sh <target-ref>   (or docker compose up -d --wait to stay on that release)"
  fi
  ok "snapshot schema revision matches checkout ($snap_rev)"
fi

BACKUP_PROTECT_SNAPSHOT="$snap" scripts/backup.sh
ok "current state saved before restoring (see above)"

docker compose stop biblioflow-api biblioflow-worker >/dev/null
trap 'docker compose start biblioflow-api biblioflow-worker >/dev/null' EXIT
ok "API and worker stopped"

db "pg_restore -U \"\$POSTGRES_USER\" -d \"\$POSTGRES_DB\" --clean --if-exists --no-owner --single-transaction --exit-on-error" < "$snap/db.dump"
ok "database restored"

rsync -a --delete --exclude '.incoming/' "$snap/library/" ./data/library/
ok "library restored"

docker compose start biblioflow-api biblioflow-worker >/dev/null
trap - EXIT
ok "API and worker started; restored $snap"
