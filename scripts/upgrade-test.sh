#!/usr/bin/env bash
# Upgrade test (specs/v1-compat.md R5): install a previous release with install.sh, put data in it,
# upgrade it to a commit with that release's scripts/deploy.sh, and check that nothing was lost.
# CI runs it in the `upgrade` job of .github/workflows/ci.yml, one step per phase.
#
#   scripts/upgrade-test.sh prev-tag              # the release to upgrade from (see below), or nothing
#   scripts/upgrade-test.sh install <tag>         # install.sh with BIBLIOFLOW_REF=<tag>, semantic search off
#   scripts/upgrade-test.sh seed                  # user, session cookie, PAT, 2 PDFs, 1 BibTeX record, tags, notes; backup.sh
#   scripts/upgrade-test.sh upgrade <commit>      # git fetch the commit from this checkout, then the installed deploy.sh
#   scripts/upgrade-test.sh verify                # cookie and PAT still work, alembic at head, same data, restore.sh --check
#   scripts/upgrade-test.sh logs | down           # all service logs / remove the containers and volumes
#
# State lives in UPGRADE_WORK (default: $RUNNER_TEMP/upgrade-test, or .upgrade-test in this checkout):
# the installation (bf/), backups, the cookie jar and the PAT (mode 600, never printed).
# On a machine that already runs BiblioFlow, set UPGRADE_INSTANCE (e.g. biblioflow-upgtest) and UPGRADE_PORT
# so the test stack gets its own compose project, container names and port.
set -euo pipefail

die() { printf ' ✗ %s\n' "$*" >&2; exit 1; }
ok()  { printf ' ✓ %s\n' "$*"; }

src="$(cd "$(dirname "$0")/.." && pwd -P)"
work="${UPGRADE_WORK:-${RUNNER_TEMP:+$RUNNER_TEMP/upgrade-test}}"
work="${work:-$src/.upgrade-test}"
dir="$work/bf"
port="${UPGRADE_PORT:-3000}"
base="http://127.0.0.1:$port/api/v1"
origin="http://localhost:$port"
email="upgrade-test@example.com"

need_install() { [ -f "$dir/.env" ] || die "not installed: run '$0 install <tag>' first."; }
in_dir() { (cd "$dir" && "$@"); }

# curl with the PAT (read from a file, so it is never on a command line) or with the session cookie.
pat_curl() { curl -fsS -H @"$work/pat.header" "$@"; }
cookie_curl() { curl -fsS -b "$work/cookies.txt" -c "$work/cookies.txt" -H "Origin: $origin" "$@"; }
json() { python3 -c "import json,sys; d=json.load(sys.stdin); print($1)"; }

# The latest vX.Y.Z (no rc) that does not point at HEAD: the version a user upgrades from. On a tag push it is the
# tag before; on main and on pull requests (VERSION may still equal the latest tag) it is the latest release.
prev_tag() {
  local here
  here="$(git -C "$src" tag --points-at HEAD)"
  git -C "$src" tag --list 'v*' | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' | grep -vxF -f <(printf '%s\n' "$here") \
    | sort -V | tail -n 1 || true
}

# Two small PDFs with one text line each (a word only they contain, so a keyword search can find them).
make_pdf() {
  python3 - "$1" "$2" <<'PY'
import sys
out, word = sys.argv[1], sys.argv[2]
text = f"Upgrade test document about {word} for BiblioFlow"
stream = f"BT /F1 14 Tf 72 720 Td ({text}) Tj ET".encode()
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

sha256() { python3 -c "import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],'rb').read()).hexdigest())" "$1"; }

# Everything the upgrade must keep, as one normalized JSON document: per paper the bibliographic fields, tags, notes,
# status and the sha256 of the PDF the API serves; the workspace's tags; and the papers each keyword search finds.
capture() {
  local out="$1" ids id ws
  pat_curl "$base/papers/light?limit=200" > "$work/light.json"
  ids="$(json '"\n".join(sorted(p["id"] for p in d))' < "$work/light.json")"
  : > "$work/details.jsonl"
  for id in $ids; do
    pat_curl "$base/papers/$id" > "$work/detail.json"
    if [ "$(json 'd["has_pdf"]' < "$work/detail.json")" = True ]; then
      pat_curl -o "$work/download.pdf" "$base/papers/$id/file"
      served="$(sha256 "$work/download.pdf")"
    else
      served=""
    fi
    python3 -c 'import json,sys; d=json.load(sys.stdin); keep=("id","workspace_id","identifier","citekey","title","authors","year","venue","status","has_pdf","relative_file_path","notes_md","file_sha256","page_count"); r={k:d.get(k) for k in keep}; r["tags"]=sorted(d["tags"]); r["served_sha256"]=sys.argv[1]; print(json.dumps(r, sort_keys=True))' "$served" < "$work/detail.json" >> "$work/details.jsonl"
  done
  ws="$(json 'd["workspace_id"]' < "$work/detail.json")"
  pat_curl "$base/tags?workspace_id=$ws" > "$work/tags.json"
  for word in zeppelinite quokkaride; do
    pat_curl "$base/search?q=$word&mode=keyword" > "$work/search-$word.json"
  done
  python3 - "$work" "$out" <<'PY'
import json, sys, pathlib
work, out = pathlib.Path(sys.argv[1]), sys.argv[2]
doc = {
    "papers": [json.loads(l) for l in (work / "details.jsonl").read_text().splitlines() if l],
    "tags": sorted((t["name"], t["paper_count"]) for t in json.loads((work / "tags.json").read_text())),
    "search": {w: sorted({h["paper_id"] for h in json.loads((work / f"search-{w}.json").read_text())})
               for w in ("zeppelinite", "quokkaride")},
}
pathlib.Path(out).write_text(json.dumps(doc, indent=1, sort_keys=True))
PY
}

cmd="${1:-}"
case "$cmd" in
  prev-tag)
    prev_tag
    ;;

  install)
    tag="${2:?usage: $0 install <tag>}"
    [ ! -e "$dir" ] || die "$dir exists; run '$0 down' and remove $work first."
    mkdir -p "$work"
    chmod 700 "$work"
    export BIBLIOFLOW_DIR="$dir" BIBLIOFLOW_REPO="$src" BIBLIOFLOW_REF="$tag" BIBLIOFLOW_PORT="$port" BIBLIOFLOW_SEMANTIC_SEARCH=no
    if [ -n "${UPGRADE_INSTANCE:-}" ]; then
      # Prepare only, give the stack its own names, then let install.sh start it (it keeps an existing .env).
      BIBLIOFLOW_NO_START=1 bash "$src/install.sh" </dev/null
      printf 'BF_INSTANCE=%s\nCOMPOSE_PROJECT_NAME=%s\n' "$UPGRADE_INSTANCE" "$UPGRADE_INSTANCE" >> "$dir/.env"
    fi
    bash "$src/install.sh" </dev/null
    grep -qx 'EMBEDDING_PROVIDER=none' "$dir/.env" || die "semantic search should be off"
    test "$(git -C "$dir" describe --tags --exact-match HEAD)" = "$tag" || die "$dir is not at $tag"
    in_dir curl -fsS "$base/readyz" >/dev/null
    ok "$tag installed and running at $dir"
    ;;

  seed)
    need_install
    umask 077
    # A throwaway password, passed to the CLI through the environment and to the API through a file.
    BF_PASSWORD="$(openssl rand -hex 24)"
    export BF_PASSWORD
    in_dir docker compose exec -T -e BF_PASSWORD biblioflow-api python -m app.cli create-user --email "$email" --admin
    python3 -c 'import json,os,sys; print(json.dumps({"email": sys.argv[1], "password": os.environ["BF_PASSWORD"]}))' "$email" > "$work/login.json"
    rm -f "$work/cookies.txt"
    cookie_curl -H 'Content-Type: application/json' --data @"$work/login.json" "$base/auth/login" >/dev/null
    rm -f "$work/login.json"
    cookie_curl "$base/auth/me" | json 'd["auth_method"] + " " + d["user"]["email"]' | grep -qx "session $email"
    ok "logged in; the session cookie is kept for after the upgrade"
    cookie_curl -H 'Content-Type: application/json' \
      --data '{"name":"upgrade-test","scopes":["read:papers","write:papers"],"expires_in_days":1}' "$base/tokens" \
      | python3 -c 'import json,sys; print("Authorization: Bearer " + json.load(sys.stdin)["token"])' > "$work/pat.header"
    ok "personal access token created (not printed)"

    make_pdf "$work/alpha.pdf" zeppelinite
    make_pdf "$work/beta.pdf" quokkaride
    : > "$work/papers.txt"
    for name in alpha beta; do
      id="$(pat_curl -F "file=@$work/$name.pdf;type=application/pdf" "$base/papers/upload" | json 'd["id"]')"
      printf '%s %s %s\n' "$id" "$name" "$(sha256 "$work/$name.pdf")" >> "$work/papers.txt"
    done
    cat > "$work/seed.bib" <<'BIB'
@article{upgradetest2024,
  title   = {A Bibliographic Record Without a PDF},
  author  = {Tester, Una and Checker, Dos},
  journal = {Journal of Upgrade Tests},
  year    = {2024},
  keywords = {bibonly}
}
BIB
    pat_curl -F "file=@$work/seed.bib;type=application/x-bibtex" "$base/imports" | json 'd["new"]' | grep -qx 1
    ok "2 PDFs uploaded, 1 BibTeX record imported"

    read -r alpha _ < <(grep ' alpha ' "$work/papers.txt")
    read -r beta _ < <(grep ' beta ' "$work/papers.txt")
    pat_curl -X PATCH -H 'Content-Type: application/json' \
      --data '{"tags":["upgrade","alpha"],"notes_md":"Note written before the upgrade."}' "$base/papers/$alpha" >/dev/null
    pat_curl -X PATCH -H 'Content-Type: application/json' --data '{"tags":["upgrade"],"status":"reading"}' "$base/papers/$beta" >/dev/null
    pat_curl -H 'Content-Type: application/json' --data '{"text":"Appended note."}' "$base/papers/$beta/notes/append" >/dev/null
    ok "tags and notes set"

    # The worker extracts the text (keyword search) in the background; the backup must include it.
    for id in "$alpha" "$beta"; do
      for _ in $(seq 1 90); do
        state="$(pat_curl "$base/papers/$id" | json 'd["index_status"]')"
        [ "$state" = ready ] && break
        [ "$state" = failed ] && die "indexing failed for $id"
        sleep 2
      done
      [ "$state" = ready ] || die "paper $id was not indexed in time ($state)"
    done
    ok "both PDFs indexed"

    capture "$work/before.json"
    python3 - "$work/before.json" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
assert len(d["papers"]) == 3, d["papers"]
assert sum(p["has_pdf"] for p in d["papers"]) == 2
assert all(p["served_sha256"] == p["file_sha256"] for p in d["papers"] if p["has_pdf"])
assert all(len(ids) == 1 for ids in d["search"].values()), d["search"]
assert ("upgrade", 2) in [tuple(t) for t in d["tags"]], d["tags"]
PY
    BACKUP_DIR="$work/backups/pre-upgrade" in_dir scripts/backup.sh
    snap="$(find "$work/backups/pre-upgrade" -mindepth 1 -maxdepth 1 -type d -name '2*Z*' | LC_ALL=C sort | tail -n 1)"
    [ -n "$snap" ] || die "pre-upgrade backup snapshot not found in $work/backups/pre-upgrade"
    printf '%s\n' "$snap" > "$work/pre-upgrade-backup.txt"
    ok "state recorded; pre-upgrade backup: $(cat "$work/pre-upgrade-backup.txt")"
    ;;

  upgrade)
    target="${2:?usage: $0 upgrade <commit>}"
    need_install
    # install.sh only takes tags and branches, so the commit under test comes from this checkout.
    git -C "$dir" fetch -q "$src" "$target"
    commit="$(git -C "$dir" rev-parse FETCH_HEAD)"
    BACKUP_DIR="$work/backups/deploy" in_dir scripts/deploy.sh "$commit"
    test "$(git -C "$dir" rev-parse HEAD)" = "$commit" || die "deploy.sh did not check out $commit"
    ok "upgraded to $commit with the installed release's deploy.sh"
    ;;

  verify)
    need_install
    code="$(curl -s -o /dev/null -w '%{http_code}' -b "$work/cookies.txt" "$base/auth/me")"
    [ "$code" = 200 ] || die "the session cookie from before the upgrade no longer works ($code)"
    cookie_curl "$base/auth/me" | json 'd["auth_method"] + " " + d["user"]["email"]' | grep -qx "session $email"
    ok "session cookie from before the upgrade still works"
    code="$(curl -s -o /dev/null -w '%{http_code}' -H @"$work/pat.header" "$base/papers/light")"
    [ "$code" = 200 ] || die "the PAT from before the upgrade no longer works ($code)"
    ok "personal access token from before the upgrade still works"

    current="$(in_dir docker compose exec -T biblioflow-api alembic current 2>/dev/null | tr -d '\r')"
    heads="$(in_dir docker compose exec -T biblioflow-api alembic heads 2>/dev/null | tr -d '\r')"
    printf '   alembic current: %s\n   alembic heads:   %s\n' "$current" "$heads"
    grep -q '(head)' <<<"$current" || die "the database is not at the migration head"
    ok "database at the migration head"

    capture "$work/after.json"
    if ! diff -u "$work/before.json" "$work/after.json"; then die "data changed across the upgrade (diff above)"; fi
    while read -r id name want; do
      got="$(python3 -c 'import json,sys; print(next(p["served_sha256"] for p in json.load(open(sys.argv[1]))["papers"] if p["id"] == sys.argv[2]))' "$work/after.json" "$id")"
      [ "$got" = "$want" ] || die "$name.pdf: /papers/$id/file serves another file"
    done < "$work/papers.txt"
    ok "papers, tags, notes, files and keyword search are the same as before the upgrade"

    in_dir scripts/restore.sh --check "$(cat "$work/pre-upgrade-backup.txt")"
    ok "the pre-upgrade backup passes restore.sh --check"
    ;;

  logs)
    if [ -f "$dir/.env" ]; then
      in_dir docker compose ps -a || true
      in_dir docker compose logs --no-color || true
    fi
    ;;

  down)
    if [ -f "$dir/.env" ]; then in_dir docker compose down -v --remove-orphans || true; fi
    ;;

  *)
    die "usage: $0 prev-tag | install <tag> | seed | upgrade <commit> | verify | logs | down"
    ;;
esac
