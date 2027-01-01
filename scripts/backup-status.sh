#!/usr/bin/env bash
# When was the last backup taken, and is it too old? Read-only; does not need the stack running.
#
#   scripts/backup-status.sh                                   # newest snapshot in ${BACKUP_DIR:-./backups}
#   BACKUP_DIR=/mnt/nas/biblioflow BACKUP_MAX_AGE_HOURS=48 scripts/backup-status.sh
#
# The time comes from the `created=` line of the newest snapshot's MANIFEST (written by
# scripts/backup.sh, also when scripts/deploy.sh or scripts/restore.sh --yes take a backup);
# nothing else is recorded. Prints the snapshot, its age and the MANIFEST counts.
#
# Exit status: 0 the newest snapshot is at most BACKUP_MAX_AGE_HOURS old (default 26: a daily
# backup plus some slack), 1 it is older or there is no snapshot, 2 bad arguments or settings.
# Use it from cron or a monitoring check, e.g. `scripts/backup-status.sh || notify ...`.
# It only checks that a snapshot exists and when it was made; `scripts/restore.sh --check`
# checks that it can be restored.
set -euo pipefail

die()  { printf ' ✗ %s\n' "$1" >&2; exit "${2:-1}"; }
ok()   { printf ' ✓ %s\n' "$*"; }
warn() { printf ' ! %s\n' "$*" >&2; }

[ $# -eq 0 ] || die "usage: $0 (settings via BACKUP_DIR, BACKUP_MAX_AGE_HOURS)" 2

cd "$(dirname "$0")/.."
BACKUP_DIR="${BACKUP_DIR:-./backups}"
BACKUP_MAX_AGE_HOURS="${BACKUP_MAX_AGE_HOURS:-26}"
case "$BACKUP_MAX_AGE_HOURS" in ''|*[!0-9]*) die "BACKUP_MAX_AGE_HOURS must be a positive integer." 2 ;; esac
case "$BACKUP_MAX_AGE_HOURS" in *[1-9]*) ;; *) die "BACKUP_MAX_AGE_HOURS must be a positive integer." 2 ;; esac
[ "${#BACKUP_MAX_AGE_HOURS}" -le 6 ] || die "BACKUP_MAX_AGE_HOURS is too large." 2
BACKUP_MAX_AGE_HOURS=$((10#$BACKUP_MAX_AGE_HOURS))
[ -d "$BACKUP_DIR" ] || die "no backup directory $BACKUP_DIR (run scripts/backup.sh, or set BACKUP_DIR)."

# Same snapshot names as scripts/backup.sh: YYYYMMDDTHHMMSSZ or YYYYMMDDTHHMMSSZ-NN.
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

# YYYYMMDDTHHMMSSZ -> seconds since the epoch (UTC), without GNU/BSD `date` differences.
stamp_epoch() {
  local s="$1" y m d H M S era yoe doy doe days
  y=$((10#${s:0:4})); m=$((10#${s:4:2})); d=$((10#${s:6:2}))
  H=$((10#${s:9:2})); M=$((10#${s:11:2})); S=$((10#${s:13:2}))
  [ "$m" -ge 1 ] && [ "$m" -le 12 ] && [ "$d" -ge 1 ] && [ "$d" -le 31 ] \
    && [ "$H" -le 23 ] && [ "$M" -le 59 ] && [ "$S" -le 60 ] || return 1
  [ "$m" -le 2 ] && y=$((y - 1))
  era=$((y / 400)); yoe=$((y - era * 400))
  doy=$(( (153 * (m > 2 ? m - 3 : m + 9) + 2) / 5 + d - 1 ))
  doe=$((yoe * 365 + yoe / 4 - yoe / 100 + doy))
  days=$((era * 146097 + doe - 719468))
  printf '%s\n' $((days * 86400 + H * 3600 + M * 60 + S))
}

snap=""
created=""
while IFS= read -r path; do
  [ -n "$path" ] || continue
  line="$(sed -n 's/^created=//p' "$path/MANIFEST" 2>/dev/null | tr -d '\r' | head -n 1 || true)"
  case "$line" in
    [0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]T[0-9][0-9][0-9][0-9][0-9][0-9]Z)
      if [ -f "$path/db.dump" ] && stamp_epoch "$line" >/dev/null; then
        snap="$path"; created="$line"; break
      fi
      ;;
  esac
  warn "skipping ${path##*/}: no db.dump or no valid created= in its MANIFEST"
done < <(list_snapshots "$BACKUP_DIR" | sed -n '1!G;h;$p')

[ -n "$snap" ] || die "no backup snapshot in $BACKUP_DIR (run scripts/backup.sh)."

now="$(date -u +%s)"
case "$now" in ''|*[!0-9]*) die "could not read the current time." 2 ;; esac
age=$((now - $(stamp_epoch "$created")))
if [ "$age" -lt -300 ]; then
  warn "snapshot time $created is in the future; check the clock of this machine"
  age=0
fi
[ "$age" -ge 0 ] || age=0
hours=$((age / 3600))
minutes=$(((age % 3600) / 60))
counts="$(grep -E '^(users|workspaces|papers|annotations|pdf_files|epub_files|snapshot_files)=[0-9]+$' "$snap/MANIFEST" | tr -d '\r' | paste -sd' ' - || true)"

if [ "$age" -gt $((BACKUP_MAX_AGE_HOURS * 3600)) ]; then
  die "latest backup is ${hours}h ${minutes}m old (created $created), older than BACKUP_MAX_AGE_HOURS=$BACKUP_MAX_AGE_HOURS: $snap${counts:+
   $counts}"
fi
ok "latest backup is ${hours}h ${minutes}m old (created $created): $snap"
[ -z "$counts" ] || printf '   %s\n' "$counts"
