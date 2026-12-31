#!/usr/bin/env bash
# Read-only fingerprint of a BiblioFlow instance, to prove a restore brought back exactly what was backed up
# (specs/v1-restore-drill.md, scripts/restore-drill.sh).
#
#   scripts/fingerprint.sh [<biblioflow-dir>] > before.txt     # default: this checkout
#
# Prints one line per public table, "db|<table>|<rows>|<md5 of all rows in a stable order>", then one line per file
# under data/library (except .incoming/), "lib|<sha256>|<path relative to data/library>". Only SELECTs are run and
# files are only read. Nothing secret is printed, but the output holds table names, row counts and library file names
# (which contain paper identifiers and title slugs): keep it next to the backups, not in the repository.
# The output only stays the same while nothing writes: take it with the API and worker stopped, or right after
# scripts/backup.sh and right after the restore, before anyone uses the instance.
set -euo pipefail

die() { printf ' ✗ %s\n' "$*" >&2; exit 1; }

target="${1:-$(dirname "$0")/..}"
cd "$target" || die "no such directory: $target"
[ -f docker-compose.yml ] && [ -d data/library ] || die "$target is not a BiblioFlow checkout with data/library."
docker compose ps --status running --services 2>/dev/null | grep -qx biblioflow-db \
  || die "biblioflow-db is not running in $target."

psql_q() {
  docker compose exec -T biblioflow-db sh -c "psql -U \"\$POSTGRES_USER\" -d \"\$POSTGRES_DB\" -v ON_ERROR_STOP=1 -At -F'|' -c \"$1\"" \
    | tr -d '\r'
}

sql=""
for t in $(psql_q "select tablename from pg_tables where schemaname = 'public' order by tablename"); do
  case "$t" in *[!a-z0-9_]*) die "unexpected table name: $t" ;; esac
  sql="${sql:+$sql union all }select 'db', '$t', count(*), md5(coalesce(string_agg(md5(x::text), '' order by md5(x::text)), '')) from public.$t x"
done
[ -n "$sql" ] || die "no tables found"
psql_q "$sql"

python3 -I - data/library <<'PY'
import hashlib, os, sys
root = sys.argv[1]
for top, dirs, files in os.walk(root):
    dirs[:] = sorted(d for d in dirs if not (top == root and d == ".incoming"))
    for f in sorted(files):
        p = os.path.join(top, f)
        h = hashlib.sha256()
        with open(p, "rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                h.update(block)
        print(f"lib|{h.hexdigest()}|{os.path.relpath(p, root)}")
PY
