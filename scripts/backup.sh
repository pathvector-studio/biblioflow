#!/usr/bin/env bash
# Back up BiblioFlow: the PostgreSQL database and the library (PDFs, EPUBs, web snapshots).
#
#   scripts/backup.sh                 # -> ${BACKUP_DIR:-./backups}/<UTC timestamp>/
#   BACKUP_DIR=/mnt/nas/biblioflow BACKUP_KEEP=30 scripts/backup.sh
#
# Each snapshot contains:
#   db.dump      pg_dump custom format (restore with scripts/restore.sh)
#   library/     copy of data/library; unchanged files are hard links to the previous
#                snapshot (rsync --link-dest), so daily snapshots cost little space
#   MANIFEST     row counts and file counts, used by `scripts/restore.sh --check`
# The newest BACKUP_KEEP (default 14) snapshots are kept; older ones are deleted.
#
# Not included: .env (keep the secrets somewhere safe yourself), Redis (only rate
# limits, revoked sessions and the job queue).
# Put BACKUP_DIR on another disk or machine; a backup on the same disk is not a backup.
# The stack must be running (the dump is taken from the biblioflow-db container).
set -euo pipefail

die() { printf ' ✗ %s\n' "$*" >&2; exit 1; }
ok()  { printf ' ✓ %s\n' "$*"; }

cd "$(dirname "$0")/.."
command -v rsync >/dev/null || die "rsync is required."
docker compose ps --status running --services 2>/dev/null | grep -qx biblioflow-db \
  || die "biblioflow-db is not running (docker compose up -d first)."

BACKUP_DIR="${BACKUP_DIR:-./backups}"
BACKUP_KEEP="${BACKUP_KEEP:-14}"
LIBRARY="./data/library"
case "$BACKUP_KEEP" in ''|*[!0-9]*|0) die "BACKUP_KEEP must be a positive integer." ;; esac
case "$BACKUP_KEEP" in *[1-9]*) ;; *) die "BACKUP_KEEP must be a positive integer." ;; esac  # 00, 000, ...

mkdir -p "$BACKUP_DIR"

# List valid snapshots (both legacy YYYYMMDDTHHMMSSZ and same-second suffixed YYYYMMDDTHHMMSSZ-NN)
# in chronological order.
list_snapshots() {
  local dir="$1" path name
  for path in "$dir"/2*Z "$dir"/2*Z-*; do
    [ -d "$path" ] || continue
    name="${path##*/}"
    case "$name" in
      [0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]T[0-9][0-9][0-9][0-9][0-9][0-9]Z|\
      [0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]T[0-9][0-9][0-9][0-9][0-9][0-9]Z-[0-9]*)
        case "${name#*-}" in
          "$name") printf '%s\n' "$path" ;;
          *[!0-9]*) ;;
          *) printf '%s\n' "$path" ;;
        esac
        ;;
    esac
  done | LC_ALL=C sort
}

stamp="$(date -u +%Y%m%dT%H%M%SZ)"
umask 077
tmp="$(mktemp -d "$BACKUP_DIR/.${stamp}.partial.XXXXXX")"
lock=""
cleanup() {
  [ -n "$lock" ] && rm -f "$lock" 2>/dev/null || true
  [ -n "$tmp" ] && rm -rf "$tmp" 2>/dev/null || true
}
trap cleanup EXIT

# 1. Database first: the library copy taken afterwards then holds every file the dump refers to
#    (files are written before their row is committed).
docker compose exec -T biblioflow-db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$tmp/db.dump"
[ -s "$tmp/db.dump" ] || die "pg_dump produced an empty file."
ok "database dumped ($(du -h "$tmp/db.dump" | cut -f1))"

# 2. Library, hard-linking unchanged files to the previous snapshot.
prev="$(list_snapshots "$BACKUP_DIR" | tail -n 1 || true)"
link=()
if [ -n "$prev" ] && [ -d "$prev/library" ]; then
  link=(--link-dest "$(cd "$prev/library" && pwd)")
fi
rsync -a --exclude '.incoming/' ${link[@]+"${link[@]}"} "$LIBRARY/" "$tmp/library/"
pdf_files="$(find "$tmp/library" -type f -name '*.pdf' | wc -l | tr -d ' ')"
epub_files=0
if [ -d "$tmp/library/epubs" ]; then
  epub_files="$(find "$tmp/library/epubs" -mindepth 2 -maxdepth 2 -type f -name '*.epub' | wc -l | tr -d ' ')"
fi
snapshot_files=0
if [ -d "$tmp/library/snapshots" ]; then
  snapshot_files="$(find "$tmp/library/snapshots" -mindepth 2 -maxdepth 2 -type f -name '*.html' | wc -l | tr -d ' ')"
fi
ok "library copied ($pdf_files PDFs, $epub_files EPUBs, $snapshot_files snapshots)"

# 3. Manifest for restore checks.
counts="$(docker compose exec -T biblioflow-db sh -c \
  'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At -F= -c "
     select '"'"'users'"'"', count(*) from users union all
     select '"'"'workspaces'"'"', count(*) from workspaces union all
     select '"'"'papers'"'"', count(*) from papers union all
     select '"'"'annotations'"'"', count(*) from annotations"')"
{
  echo "created=$stamp"
  echo "$counts" | tr -d '\r'
  echo "pdf_files=$pdf_files"
  echo "epub_files=$epub_files"
  echo "snapshot_files=$snapshot_files"
} > "$tmp/MANIFEST"

# Atomically claim a unique snapshot name (YYYYMMDDTHHMMSSZ, or YYYYMMDDTHHMMSSZ-NN on same-second collision).
# Use bash noclobber (`set -C`, kernel open(O_CREAT|O_EXCL)) instead of external `mkdir` because
# some coreutils implementations (e.g. uutils on Ubuntu 26.04) are not strictly atomic under
# concurrent `mkdir`, allowing two processes to enter the critical section simultaneously.
lock_file="$BACKUP_DIR/.snapshot.lock"
tries=0
while ! ( set -C; printf '%s\n' "$$" > "$lock_file" ) 2>/dev/null; do
  tries=$((tries + 1))
  [ "$tries" -lt 100 ] || die "could not acquire snapshot lock $lock_file"
  sleep 0.05
done
lock="$lock_file"
# Number past the highest name of this second, not into a gap: retention may already have removed the
# unsuffixed one, and reusing it would sort the new snapshot before -NN and prune it right away.
seq=0
for path in "$BACKUP_DIR/$stamp" "$BACKUP_DIR/$stamp"-*; do
  [ -e "$path" ] || continue
  n="${path#"$BACKUP_DIR/$stamp"}"
  n="${n#-}"
  case "$n" in '') n=0 ;; *[!0-9]*) continue ;; esac
  [ $((10#$n + 1)) -gt "$seq" ] && seq=$((10#$n + 1))
done
dest="$BACKUP_DIR/$stamp"
[ "$seq" -eq 0 ] || printf -v dest '%s/%s-%02d' "$BACKUP_DIR" "$stamp" "$seq"
seq=$((seq + 1))
while [ -e "$dest" ]; do
  printf -v dest '%s/%s-%02d' "$BACKUP_DIR" "$stamp" "$seq"
  seq=$((seq + 1))
done
mv "$tmp" "$dest"
tmp=""
rm "$lock"
lock=""
trap - EXIT
ok "snapshot $dest"

# 4. Retention.
protect_dir=""
if [ -n "${BACKUP_PROTECT_SNAPSHOT:-}" ] && [ -d "$BACKUP_PROTECT_SNAPSHOT" ]; then
  protect_dir="$(cd -- "$BACKUP_PROTECT_SNAPSHOT" && pwd -P)"
fi
while IFS= read -r old; do
  [ -n "$old" ] || continue
  if [ -n "$protect_dir" ]; then
    old_dir="$(cd -- "$old" 2>/dev/null && pwd -P || true)"
    if [ -n "$old_dir" ] && [ "$old_dir" = "$protect_dir" ]; then
      ok "kept restore target snapshot $old"
      continue
    fi
  fi
  rm -rf "$old"
  ok "removed old snapshot $old"
done < <(list_snapshots "$BACKUP_DIR" | awk -v keep="$BACKUP_KEEP" '{a[NR]=$0} END {for (i = 1; i <= NR - keep; i++) print a[i]}')
