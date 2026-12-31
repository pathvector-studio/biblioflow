#!/usr/bin/env bash
# Full restore drill on a throwaway instance (specs/prod-restore-runbook.md, v1.0 criterion 5-2 rehearsal).
# Installs a release next to nothing else, seeds two users, a shared workspace, PDFs, annotations, tags, notes and a
# PAT, takes a backup with the instance's own scripts/backup.sh, WIPES the instance (database volume, Valkey and
# data/library), restores the snapshot with the instance's own scripts/restore.sh --check and --yes, and checks that
# every table, every library file, the API view of both users, cookies, the PAT, password login and keyword search are
# exactly what they were. Timings and the API downtime of --yes are written to $DRILL_WORK/report.md.
#
#   scripts/restore-drill.sh run [ref]     # everything below in order (ref: tag or branch, default latest vX.Y.Z)
#   scripts/restore-drill.sh install [ref] | seed | backup | wipe | restore | verify | report
#   scripts/restore-drill.sh down          # remove the drill containers and volumes (the work directory stays)
#
# Environment: DRILL_INSTANCE (default biblioflow-drill; container, network and compose project name), DRILL_PORT
# (default 3097), DRILL_WORK (default .restore-drill in this checkout; mode 700, holds the throwaway password, cookies
# and PAT, never printed). The drill refuses to run against the default project (biblioflow), anything named *prod*,
# a port already in use, or a work directory under ~/srv. It never touches another instance: the gateway image gets
# its own tag through compose.drill.yml (the stock compose file shares biblioflow-gateway:local between instances).
set -euo pipefail

die() { printf ' ✗ %s\n' "$*" >&2; exit 1; }
ok()  { printf ' ✓ %s\n' "$*"; }

src="$(cd "$(dirname "$0")/.." && pwd -P)"
instance="${DRILL_INSTANCE:-biblioflow-drill}"
port="${DRILL_PORT:-3097}"
work="${DRILL_WORK:-$src/.restore-drill}"
dir="$work/bf"
base="http://127.0.0.1:$port/api/v1"
origin="http://localhost:$port"
email_a="drill-owner@example.com"
email_b="drill-member@example.com"
timings="$work/timings.txt"

now() { python3 -c 'import time; print(f"{time.time():.3f}")'; }
elapsed() { python3 -c 'import sys; print(f"{float(sys.argv[2]) - float(sys.argv[1]):.1f}")' "$1" "$2"; }
record() { printf '%s=%s\n' "$1" "$2" >> "$timings"; }
timed() {  # timed <label> <command...>: run, record the seconds
  local label="$1" t0 t1; shift
  t0="$(now)"; "$@"; t1="$(now)"
  record "$label" "$(elapsed "$t0" "$t1")"
}

# --- safety -------------------------------------------------------------------------------------------------------
case "$instance" in
  biblioflow|*prod*|"") die "DRILL_INSTANCE=$instance is not a throwaway name (use e.g. biblioflow-drill)." ;;
  biblioflow-*) ;;
  *) die "DRILL_INSTANCE must start with biblioflow- (compose container names)." ;;
esac
case "$port" in ''|*[!0-9]*) die "DRILL_PORT must be a number." ;; esac
case "$(cd "$(dirname "$work")" 2>/dev/null && pwd -P || echo "$work")/" in
  "$HOME/srv/"*|"$(cd "$HOME" && pwd -P)/srv/"*) die "DRILL_WORK must not be under ~/srv (production lives there)." ;;
esac

# Every docker compose call goes through here: it re-checks that the project really is the drill instance.
dc() {
  [ -f "$dir/.env" ] || die "not installed: run '$0 install' first."
  grep -qx "BF_INSTANCE=$instance" "$dir/.env" && grep -qx "COMPOSE_PROJECT_NAME=$instance" "$dir/.env" \
    || die "$dir/.env does not name the drill instance $instance; refusing."
  (cd "$dir" && docker compose "$@")
}
assert_project() {
  local name
  name="$(cd "$dir" && docker compose config --format json | python3 -c 'import json,sys; print(json.load(sys.stdin)["name"])')"
  [ "$name" = "$instance" ] || die "compose project is '$name', not '$instance'; refusing."
}
in_dir() { assert_project; (cd "$dir" && "$@"); }

pat_curl() { curl -fsS -H @"$work/pat.header" "$@"; }
cookie_curl() { local jar="$1"; shift; curl -fsS -b "$jar" -c "$jar" -H "Origin: $origin" "$@"; }
json() { python3 -c "import json,sys; d=json.load(sys.stdin); print($1)"; }
sha256() { python3 -c "import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],'rb').read()).hexdigest())" "$1"; }
psql_live() { dc exec -T biblioflow-db sh -c "psql -U \"\$POSTGRES_USER\" -d \"\$POSTGRES_DB\" -At -F'|' -c \"$1\"" | tr -d '\r'; }

wait_ready() {
  local i
  for i in $(seq 1 120); do
    curl -fsS -o /dev/null "$base/readyz" 2>/dev/null && return 0
    sleep 1
  done
  die "API not ready at $base/readyz after 120 s"
}

make_pdf() {  # make_pdf <out> <word>: a one-page PDF with a word only it contains
  python3 - "$1" "$2" <<'PY'
import sys
out, word = sys.argv[1], sys.argv[2]
stream = f"BT /F1 14 Tf 72 720 Td (Restore drill document about {word} for BiblioFlow) Tj ET".encode()
objs = [
    b"<< /Type /Catalog /Pages 2 0 R >>",
    b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
    b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
    b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
]
pdf = bytearray(b"%PDF-1.4\n")
offsets = []
for i, body in enumerate(objs, 1):
    offsets.append(len(pdf))
    pdf += b"%d 0 obj\n" % i + body + b"\nendobj\n"
xref = len(pdf)
pdf += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
pdf += b"".join(b"%010d 00000 n \n" % o for o in offsets)
pdf += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
open(out, "wb").write(pdf)
PY
}

WORDS="zeppelinite quokkaride marmotrix"

# Every public table (row count, checksum of all rows) and every library file (sha256), with the same read-only
# scripts/fingerprint.sh the production runbook uses. Stable while nothing writes, so it is taken right after
# backup.sh and right after the restore, before any API call (a PAT use updates last_used_at).
fingerprint() {  # fingerprint <db|lib>
  assert_project
  "$src/scripts/fingerprint.sh" "$dir" | grep "^$1|"
}

# What both users see through the API: papers with fields, tags, notes, annotations and the sha256 of the served PDF,
# the workspaces, and keyword search results. Owner via PAT, member via session cookie.
capture() {
  local out="$1" id
  pat_curl "$base/papers/light?limit=200" > "$work/light.json"
  : > "$work/details.jsonl"
  for id in $(json '"\n".join(sorted(p["id"] for p in d))' < "$work/light.json"); do
    pat_curl "$base/papers/$id" > "$work/detail.json"
    pat_curl "$base/papers/$id/annotations" > "$work/ann.json"
    served=""
    if [ "$(json 'd["has_pdf"]' < "$work/detail.json")" = True ]; then
      pat_curl -o "$work/download.pdf" "$base/papers/$id/file"
      served="$(sha256 "$work/download.pdf")"
    fi
    python3 - "$served" "$work/detail.json" "$work/ann.json" >> "$work/details.jsonl" <<'PY'
import json, sys
d = json.load(open(sys.argv[2])); anns = json.load(open(sys.argv[3]))
keep = ("id", "workspace_id", "identifier", "citekey", "title", "authors", "year", "venue", "status", "has_pdf",
        "relative_file_path", "notes_md", "file_sha256", "page_count", "index_status")
r = {k: d.get(k) for k in keep}
r["tags"] = sorted(d["tags"]); r["served_sha256"] = sys.argv[1]
r["annotations"] = sorted(json.dumps({k: a.get(k) for k in ("id", "kind", "page_number", "position", "comment", "color")},
                                     sort_keys=True) for a in anns)
print(json.dumps(r, sort_keys=True))
PY
  done
  cookie_curl "$work/cookies-a.txt" "$base/workspaces" > "$work/ws-a.json"
  cookie_curl "$work/cookies-b.txt" "$base/workspaces" > "$work/ws-b.json"
  cookie_curl "$work/cookies-b.txt" "$base/papers/light?limit=200" > "$work/light-b.json"
  for w in $WORDS; do
    pat_curl "$base/search?q=$w&mode=keyword" > "$work/search-a-$w.json"
    cookie_curl "$work/cookies-b.txt" "$base/search?q=$w&mode=keyword" > "$work/search-b-$w.json"
  done
  python3 - "$work" "$out" "$WORDS" <<'PY'
import json, sys, pathlib
work, out, words = pathlib.Path(sys.argv[1]), sys.argv[2], sys.argv[3].split()
load = lambda n: json.loads((work / n).read_text())
ws = lambda n: sorted((w["id"], w["name"]) for w in load(n))
doc = {
    "papers": [json.loads(l) for l in (work / "details.jsonl").read_text().splitlines() if l],
    "workspaces_owner": ws("ws-a.json"),
    "workspaces_member": ws("ws-b.json"),
    "member_papers": sorted(p["id"] for p in load("light-b.json")),
    "search_owner": {w: sorted({h["paper_id"] for h in load(f"search-a-{w}.json")}) for w in words},
    "search_member": {w: sorted({h["paper_id"] for h in load(f"search-b-{w}.json")}) for w in words},
}
pathlib.Path(out).write_text(json.dumps(doc, indent=1, sort_keys=True))
PY
}

login() {  # login <email> <password-file> <jar>
  python3 -c 'import json,sys; print(json.dumps({"email": sys.argv[1], "password": open(sys.argv[2]).read().strip()}))' \
    "$1" "$2" > "$work/login.json"
  rm -f "$3"
  cookie_curl "$3" -H 'Content-Type: application/json' --data @"$work/login.json" "$base/auth/login" >/dev/null
  rm -f "$work/login.json"
}
me() { curl -s -o /dev/null -w '%{http_code}' -b "$1" "$base/auth/me"; }

# --- phases -------------------------------------------------------------------------------------------------------
do_install() {
  local ref="${1:-}"
  [ ! -e "$dir" ] || die "$dir exists; run '$0 down' and remove $work first."
  python3 -c 'import socket,sys; s=socket.socket(); s.bind(("127.0.0.1", int(sys.argv[1]))); s.close()' "$port" 2>/dev/null \
    || die "port $port is in use; set DRILL_PORT."
  if docker ps -a --format '{{.Names}}' | grep -q "^$instance-"; then die "containers named $instance-* already exist."; fi
  if [ -z "$ref" ]; then
    ref="$(git -C "$src" tag --list 'v*' | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' | sort -V | tail -n 1)"
    ref="${ref:-main}"
  fi
  mkdir -p "$work"; chmod 700 "$work"
  : > "$timings"
  BIBLIOFLOW_DIR="$dir" BIBLIOFLOW_REPO="$src" BIBLIOFLOW_REF="$ref" BIBLIOFLOW_PORT="$port" \
    BIBLIOFLOW_SEMANTIC_SEARCH=no BIBLIOFLOW_NO_START=1 bash "$src/install.sh" </dev/null
  printf 'BF_INSTANCE=%s\nCOMPOSE_PROJECT_NAME=%s\nCOMPOSE_FILE=docker-compose.yml:compose.drill.yml\n' \
    "$instance" "$instance" >> "$dir/.env"
  printf 'services:\n  biblioflow-gateway:\n    image: %s-gateway:local\n' "$instance" > "$dir/compose.drill.yml"
  assert_project
  printf '%s\n' "$ref" > "$work/ref.txt"
  timed install_start_s in_dir docker compose up -d --build --wait
  wait_ready
  ok "$ref installed as $instance on 127.0.0.1:$port ($dir)"
}

do_seed() {
  umask 077
  local pw ws_shared inv alpha beta gamma
  openssl rand -hex 24 > "$work/pw-a"; openssl rand -hex 24 > "$work/pw-b"
  for who in a b; do
    local email="$email_a" admin="--admin"
    [ "$who" = b ] && { email="$email_b"; admin=""; }
    pw="$(cat "$work/pw-$who")"
    BF_PASSWORD="$pw" dc exec -T -e BF_PASSWORD biblioflow-api python -m app.cli create-user --email "$email" $admin >/dev/null
    login "$email" "$work/pw-$who" "$work/cookies-$who.txt"
  done
  pw=""
  ok "2 users created and logged in (cookies kept for after the restore)"
  cookie_curl "$work/cookies-a.txt" -H 'Content-Type: application/json' \
    --data '{"name":"restore-drill","scopes":["read:papers","write:papers"],"expires_in_days":2}' "$base/tokens" \
    | python3 -c 'import json,sys; print("Authorization: Bearer " + json.load(sys.stdin)["token"])' > "$work/pat.header"
  ok "PAT created (not printed)"

  ws_shared="$(cookie_curl "$work/cookies-a.txt" -H 'Content-Type: application/json' --data '{"name":"Drill Lab"}' \
    "$base/workspaces" | json 'd["id"]')"
  cookie_curl "$work/cookies-a.txt" -H 'Content-Type: application/json' \
    --data "{\"email\":\"$email_b\",\"role\":\"editor\"}" "$base/workspaces/$ws_shared/members" >/dev/null
  inv="$(cookie_curl "$work/cookies-b.txt" "$base/invitations" | json 'd[0]["id"]')"
  cookie_curl "$work/cookies-b.txt" -X POST "$base/invitations/$inv/accept" >/dev/null
  ok "shared workspace created, member invited and accepted"

  set -- $WORDS
  make_pdf "$work/alpha.pdf" "$1"; make_pdf "$work/beta.pdf" "$2"; make_pdf "$work/gamma.pdf" "$3"
  alpha="$(pat_curl -F "file=@$work/alpha.pdf;type=application/pdf" "$base/papers/upload" | json 'd["id"]')"
  beta="$(pat_curl -F "file=@$work/beta.pdf;type=application/pdf" "$base/papers/upload" | json 'd["id"]')"
  gamma="$(cookie_curl "$work/cookies-b.txt" -F "workspace_id=$ws_shared" -F "file=@$work/gamma.pdf;type=application/pdf" \
    "$base/papers/upload" | json 'd["id"]')"
  printf '@article{restoredrill2024,\n  title = {A Bibliographic Record Without a PDF},\n  author = {Tester, Una},\n  journal = {Journal of Restore Drills},\n  year = {2024}\n}\n' > "$work/seed.bib"
  pat_curl -F "file=@$work/seed.bib;type=application/x-bibtex" "$base/imports" | json 'd["new"]' | grep -qx 1
  ok "3 PDFs uploaded (2 personal, 1 shared by the member), 1 BibTeX record imported"

  pat_curl -X PATCH -H 'Content-Type: application/json' \
    --data '{"tags":["drill","alpha"],"notes_md":"Note written before the drill.","status":"reading"}' "$base/papers/$alpha" >/dev/null
  pat_curl -X PATCH -H 'Content-Type: application/json' --data '{"tags":["drill"]}' "$base/papers/$beta" >/dev/null
  local ann='{"kind":"highlight","page_number":1,"color":"#ffeb3b","comment":"drill highlight","position":{"boundingRect":{"x1":72,"y1":60,"x2":400,"y2":80,"width":612,"height":792,"pageNumber":1},"rects":[]}}'
  pat_curl -H 'Content-Type: application/json' --data "$ann" "$base/papers/$alpha/annotations" >/dev/null
  pat_curl -H 'Content-Type: application/json' --data "$ann" "$base/papers/$beta/annotations" >/dev/null
  cookie_curl "$work/cookies-b.txt" -H 'Content-Type: application/json' --data "$ann" "$base/papers/$gamma/annotations" >/dev/null
  ok "tags, notes, status and 3 annotations set"

  for id in "$alpha" "$beta" "$gamma"; do
    for _ in $(seq 1 90); do
      state="$(pat_curl "$base/papers/$id" | json 'd["index_status"]')"
      [ "$state" = ready ] && break
      [ "$state" = failed ] && die "indexing failed for $id"
      sleep 2
    done
    [ "$state" = ready ] || die "paper $id was not indexed in time ($state)"
  done
  ok "all PDFs indexed"

  capture "$work/before.json"
  python3 - "$work/before.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
assert len(d["papers"]) == 4, len(d["papers"])
assert sum(p["has_pdf"] for p in d["papers"]) == 3
assert all(p["served_sha256"] == p["file_sha256"] for p in d["papers"] if p["has_pdf"])
assert sum(len(p["annotations"]) for p in d["papers"]) == 3
assert all(len(v) == 1 for v in d["search_owner"].values()), d["search_owner"]
assert len(d["member_papers"]) == 1 and len(d["workspaces_member"]) == 2
assert all(len(v) == (1 if w == "marmotrix" else 0) for w, v in d["search_member"].items()), d["search_member"]
PY
  ok "seed recorded (API view of both users)"
}

do_backup() {
  timed backup_s in_dir env BACKUP_DIR="$work/backups" scripts/backup.sh
  snap="$(find "$work/backups" -mindepth 1 -maxdepth 1 -type d -name '2*Z*' | LC_ALL=C sort | tail -n 1)"
  [ -n "$snap" ] || die "snapshot not found in $work/backups"
  printf '%s\n' "$snap" > "$work/snapshot.txt"
  fingerprint db > "$work/db-before.txt"
  fingerprint lib > "$work/lib-before.txt"
  ok "snapshot $(basename "$snap"); $(wc -l < "$work/db-before.txt" | tr -d ' ') tables and $(wc -l < "$work/lib-before.txt" | tr -d ' ') library files fingerprinted"
}

do_wipe() {
  local t0 t1
  t0="$(now)"
  in_dir docker compose down -v
  find "$dir/data/library" -mindepth 1 -delete
  in_dir docker compose up -d --wait
  wait_ready
  t1="$(now)"; record wipe_and_fresh_start_s "$(elapsed "$t0" "$t1")"
  [ "$(psql_live 'select count(*) from papers')" = 0 ] || die "papers survived the wipe"
  [ "$(psql_live 'select count(*) from users')" = 0 ] || die "users survived the wipe"
  [ -z "$(find "$dir/data/library" -type f)" ] || die "library files survived the wipe"
  [ "$(me "$work/cookies-a.txt")" = 401 ] || die "the old cookie should not work on an empty database"
  ok "instance wiped (database volume, Valkey, library) and started empty"
}

do_restore() {
  local snap poller t0 t1
  snap="$(cat "$work/snapshot.txt")"
  timed restore_check_s in_dir env BACKUP_DIR="$work/backups" scripts/restore.sh --check "$snap"
  # Poll readyz every 0.25 s during --yes to measure the real API downtime.
  python3 - "$base/readyz" "$work/poll.txt" <<'PY' &
import sys, time, urllib.request
url, out = sys.argv[1], sys.argv[2]
with open(out, "w") as f:
    while True:
        try:
            code = urllib.request.urlopen(url, timeout=1).status
        except Exception:
            code = 0
        f.write(f"{time.time():.3f} {code}\n"); f.flush()
        time.sleep(0.25)
PY
  poller=$!
  t0="$(now)"
  in_dir env BACKUP_DIR="$work/backups" scripts/restore.sh --yes "$snap"
  t1="$(now)"; record restore_yes_s "$(elapsed "$t0" "$t1")"
  wait_ready
  record readyz_after_restore_s "$(elapsed "$t1" "$(now)")"
  sleep 1; kill "$poller" 2>/dev/null || true; wait "$poller" 2>/dev/null || true
  python3 - "$work/poll.txt" >> "$timings" <<'PY'
import sys
rows = [l.split() for l in open(sys.argv[1]) if l.strip()]
down = [float(t) for t, c in rows if c != "200"]
up_after = [float(t) for t, c in rows if c == "200" and down and float(t) > down[-1]]
if down:
    end = up_after[0] if up_after else float(rows[-1][0])
    print(f"api_downtime_s={end - down[0]:.1f}")
else:
    print("api_downtime_s=0 (no failed poll)")
PY
  dc ps --format '{{.Service}} {{.Status}}' > "$work/ps-after.txt"
  ok "restored $(basename "$snap")"
}

do_verify() {
  local current
  # 1. Database and files, before any API call.
  fingerprint db > "$work/db-after.txt"
  fingerprint lib > "$work/lib-after.txt"
  diff -u "$work/db-before.txt" "$work/db-after.txt" || die "database differs from before the backup (diff above)"
  ok "all $(wc -l < "$work/db-after.txt" | tr -d ' ') tables: same row counts and row checksums"
  diff -u "$work/lib-before.txt" "$work/lib-after.txt" || die "library files differ (diff above)"
  ok "all $(wc -l < "$work/lib-after.txt" | tr -d ' ') library files: same paths and sha256"
  # 2. Migration head.
  current="$(dc exec -T biblioflow-api alembic current 2>/dev/null | tr -d '\r')"
  grep -q '(head)' <<<"$current" || die "database not at the migration head: $current"
  printf 'alembic=%s\n' "$(echo $current)" >> "$timings"
  ok "alembic $(echo $current)"
  # 3. Sessions and PAT from before the backup.
  [ "$(me "$work/cookies-a.txt")" = 200 ] || die "owner cookie from before the backup does not work"
  [ "$(me "$work/cookies-b.txt")" = 200 ] || die "member cookie from before the backup does not work"
  [ "$(curl -s -o /dev/null -w '%{http_code}' -H @"$work/pat.header" "$base/papers/light")" = 200 ] || die "PAT does not work"
  ok "both session cookies and the PAT from before the backup work"
  # 4. Same API view, files served, search, workspace isolation.
  capture "$work/after.json"
  diff -u "$work/before.json" "$work/after.json" || die "API view differs (diff above)"
  ok "papers, PDFs served, tags, notes, annotations, workspaces and keyword search identical for both users"
  # 5. Password login, logout, login again.
  login "$email_a" "$work/pw-a" "$work/cookies-a2.txt"
  [ "$(me "$work/cookies-a2.txt")" = 200 ] || die "password login after restore failed"
  cookie_curl "$work/cookies-a2.txt" -X POST "$base/auth/logout" >/dev/null
  [ "$(me "$work/cookies-a2.txt")" = 401 ] || die "logged-out cookie still works"
  login "$email_b" "$work/pw-b" "$work/cookies-b2.txt"
  [ "$(me "$work/cookies-b2.txt")" = 200 ] || die "member password login after restore failed"
  ok "password login, logout (cookie then 401) and member login work"
  # 6. The pre-restore backup (of the wiped state) exists and is checkable, i.e. rollback would be possible.
  ls -1 "$work/backups" | grep -E '^2.*Z' > "$work/snapshots.txt"
  [ "$(wc -l < "$work/snapshots.txt" | tr -d ' ')" -ge 2 ] || die "restore.sh --yes did not take a pre-restore backup"
  ok "pre-restore backup present ($(tail -n 1 "$work/snapshots.txt"))"
}

do_report() {
  local snap; snap="$(cat "$work/snapshot.txt")"
  {
    echo "# Restore drill report"
    echo
    echo "- date (UTC): $(date -u +%Y-%m-%dT%H:%M:%SZ)"
    echo "- host: $(uname -sm), $(docker version --format 'Docker {{.Server.Version}}' 2>/dev/null)"
    echo "- installed ref: $(cat "$work/ref.txt") ($(git -C "$dir" rev-parse --short HEAD))"
    echo "- drill script: $(git -C "$src" rev-parse --short HEAD)$([ -z "$(git -C "$src" status --porcelain -- scripts/restore-drill.sh scripts/fingerprint.sh)" ] || echo ' + uncommitted changes')"
    echo "- snapshot: $(basename "$snap")"
    echo
    echo "## MANIFEST"
    echo '```'; cat "$snap/MANIFEST"; echo '```'
    echo
    echo "## Tables (rows)"
    echo '```'; cut -d'|' -f2,3 "$work/db-after.txt" | tr '|' '=' | paste -sd' ' -; echo '```'
    echo
    echo "## Timings (seconds)"
    echo '```'; cat "$timings"; echo '```'
    echo
    echo "## Services after restore"
    echo '```'; cat "$work/ps-after.txt"; echo '```'
  } > "$work/report.md"
  cat "$work/report.md"
}

cmd="${1:-}"
case "$cmd" in
  run)
    do_install "${2:-}"; do_seed; do_backup; do_wipe; do_restore; do_verify; do_report
    ok "restore drill passed; report: $work/report.md (run '$0 down' to remove the instance)"
    ;;
  install) do_install "${2:-}" ;;
  seed) do_seed ;;
  backup) do_backup ;;
  wipe) do_wipe ;;
  restore) do_restore ;;
  verify) do_verify ;;
  report) do_report ;;
  down)
    if [ -f "$dir/.env" ]; then in_dir docker compose down -v --remove-orphans || true; fi
    docker image rm "$instance-gateway:local" >/dev/null 2>&1 || true
    ok "drill instance removed (work directory $work kept; delete it yourself)"
    ;;
  *) die "usage: $0 run [ref] | install [ref] | seed | backup | wipe | restore | verify | report | down" ;;
esac
