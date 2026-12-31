#!/usr/bin/env bash
# First-success smoke (v1.0 criterion 5-3, "an outside user succeeds the first time"): the path a new user takes on a
# fresh machine, with this commit. CI runs it in the `first-success` job of .github/workflows/ci.yml.
#
#   1. install.sh (this commit, semantic search off) builds and starts the stack, and prints the README's next step
#   2. that step: `app.cli create-user --admin` in the install directory, then a password login in the browser
#      (session cookie and Origin header, as the web UI sends them)
#   3. the empty library (no filters, no papers: the "add your first paper" guide) and the pages it links to
#   4. the first paper: a PDF uploaded the way the Add page does (session cookie, personal workspace)
#   5. it is found: by the library search box (title in /papers/light, PDF text in /search, scoped to the workspace),
#      it opens (/papers/{id}) and the PDF is served byte for byte
#
# scripts/upgrade-test.sh and scripts/restore-drill.sh cover installed releases and backups with a PAT; this one
# covers a fresh install of the commit under test, signed in with the browser session only.
#
#   scripts/first-success-smoke.sh install    # install.sh from this checkout's HEAD
#   scripts/first-success-smoke.sh run        # steps 2 to 5
#   scripts/first-success-smoke.sh logs | down
#
# State lives in FIRST_SUCCESS_WORK (default: $RUNNER_TEMP/first-success, or .first-success in this checkout).
# On a machine that already runs BiblioFlow, set FIRST_SUCCESS_INSTANCE (e.g. biblioflow-firstrun) and
# FIRST_SUCCESS_PORT so the test stack gets its own compose project, container names and port.
set -euo pipefail

die() { printf ' ✗ %s\n' "$*" >&2; exit 1; }
ok()  { printf ' ✓ %s\n' "$*"; }

src="$(cd "$(dirname "$0")/.." && pwd -P)"
work="${FIRST_SUCCESS_WORK:-${RUNNER_TEMP:+$RUNNER_TEMP/first-success}}"
work="${work:-$src/.first-success}"
dir="$work/bf"
port="${FIRST_SUCCESS_PORT:-3000}"
site="http://127.0.0.1:$port"
base="$site/api/v1"
origin="http://localhost:$port"
email="first-user@example.com"
# install.sh takes a branch or a tag; this branch points at the commit under test and is removed by `down`.
branch="bf-first-success-smoke"
# The title comes from the file name (2 words: no title search goes out); the body word is in the PDF text only.
title_word="glimmerwort"
body_word="quillfeather"

need_install() { [ -f "$dir/.env" ] || die "not installed: run '$0 install' first."; }
in_dir() { (cd "$dir" && "$@"); }
cookie_curl() { curl -fsS -b "$work/cookies.txt" -c "$work/cookies.txt" -H "Origin: $origin" "$@"; }
json() { python3 -c "import json,sys; d=json.load(sys.stdin); print($1)"; }
sha256() { python3 -c "import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],'rb').read()).hexdigest())" "$1"; }

# A one-page PDF with one line of text.
make_pdf() {
  python3 - "$1" "$2" <<'PY'
import sys
out, word = sys.argv[1], sys.argv[2]
stream = f"BT /F1 14 Tf 72 720 Td (A first paper about {word} for Biblitide) Tj ET".encode()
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

# A page of the web UI through the gateway: 200 and HTML.
page_ok() {
  local path="$1" code type
  code="$(curl -s -o "$work/page.html" -w '%{http_code}' "$site$path")"
  [ "$code" = 200 ] || die "GET $path -> $code"
  type="$(curl -s -o /dev/null -w '%{content_type}' "$site$path")"
  case "$type" in text/html*) ;; *) die "GET $path is not HTML ($type)" ;; esac
}

cmd="${1:-}"
case "$cmd" in
  install)
    [ ! -e "$dir" ] || die "$dir exists; run '$0 down' and remove $work first."
    mkdir -p "$work"
    chmod 700 "$work"
    git -C "$src" branch -f "$branch" HEAD
    export BIBLIOFLOW_DIR="$dir" BIBLIOFLOW_REPO="$src" BIBLIOFLOW_REF="$branch" BIBLIOFLOW_PORT="$port" BIBLIOFLOW_SEMANTIC_SEARCH=no
    if [ -n "${FIRST_SUCCESS_INSTANCE:-}" ]; then
      # Prepare only, give the stack its own names, then let install.sh start it (it keeps an existing .env).
      BIBLIOFLOW_NO_START=1 bash "$src/install.sh" </dev/null
      printf 'BF_INSTANCE=%s\nCOMPOSE_PROJECT_NAME=%s\n' "$FIRST_SUCCESS_INSTANCE" "$FIRST_SUCCESS_INSTANCE" >> "$dir/.env"
    fi
    bash "$src/install.sh" </dev/null | tee "$work/install.log"
    test "$(git -C "$dir" rev-parse HEAD)" = "$(git -C "$src" rev-parse HEAD)" || die "$dir is not at this commit"
    grep -qx 'EMBEDDING_PROVIDER=none' "$dir/.env" || die "semantic search should be off"
    # The installer ends with where to open it and the one command a new user runs next (README "Quick start").
    grep -qF "http://localhost:$port" "$work/install.log" || die "install.sh did not print the URL"
    grep -qF 'python -m app.cli create-user --email you@example.com --admin' "$work/install.log" \
      || die "install.sh did not print the create-user step"
    curl -fsS "$base/readyz" >/dev/null
    ok "this commit installed and running at $dir; install.sh printed the URL and the create-user step"
    ;;

  run)
    need_install
    umask 077
    # 2. The first user, with the command install.sh printed (-T and the password from the environment: no TTY here).
    BF_PASSWORD="$(openssl rand -hex 24)"
    export BF_PASSWORD
    in_dir docker compose exec -T -e BF_PASSWORD biblioflow-api python -m app.cli create-user --email "$email" --admin
    page_ok /login
    python3 -c 'import json,os,sys; print(json.dumps({"email": sys.argv[1], "password": os.environ["BF_PASSWORD"]}))' "$email" > "$work/login.json"
    rm -f "$work/cookies.txt"
    cookie_curl -H 'Content-Type: application/json' --data @"$work/login.json" "$base/auth/login" >/dev/null
    rm -f "$work/login.json"
    cookie_curl "$base/auth/me" | json 'd["auth_method"] + " " + d["user"]["email"]' | grep -qx "session $email" \
      || die "not signed in with a session"
    ok "first user created with the printed command and signed in with the browser session"

    # 3. The library opens on the personal workspace with nothing in it: the case where the first-paper guide shows.
    ws="$(cookie_curl "$base/workspaces" | json 'next(w["id"] for w in d if w["kind"] == "personal")')"
    cookie_curl -D "$work/light.headers" -o "$work/light.json" "$base/papers/light?workspace_id=$ws&limit=50"
    test "$(json 'len(d)' < "$work/light.json")" = 0 || die "the new library is not empty"
    grep -qix 'x-total-count: 0' <(tr -d '\r' < "$work/light.headers") || die "the new library does not report 0 papers"
    page_ok /library
    page_ok /add
    page_ok /settings
    ok "empty library (0 papers, no filters); /library, /add and /settings (the guide's links) are served"

    # 4. The first paper, uploaded like the Add page does (multipart file + workspace_id, session cookie).
    make_pdf "$work/${title_word}_primer.pdf" "$body_word"
    cookie_curl -F "file=@$work/${title_word}_primer.pdf;type=application/pdf" -F "workspace_id=$ws" \
      "$base/papers/upload" > "$work/upload.json"
    id="$(json 'd["id"]' < "$work/upload.json")"
    test "$(json 'd["workspace_id"]' < "$work/upload.json")" = "$ws" || die "the paper is not in the personal workspace"
    ok "first paper uploaded ($(json 'd["relative_file_path"]' < "$work/upload.json"))"

    # The worker extracts the text in the background (keyword search uses it).
    state=""
    for _ in $(seq 1 90); do
      state="$(cookie_curl "$base/papers/$id" | json 'd["index_status"]')"
      [ "$state" = ready ] && break
      [ "$state" = failed ] && die "indexing failed for the first paper"
      sleep 2
    done
    [ "$state" = ready ] || die "the first paper was not indexed in time ($state)"
    ok "the first paper is indexed"

    # 5. The library search box: the title through /papers/light, the PDF text through /search (keyword, the
    # workspace in the header), the same requests the library page sends.
    cookie_curl "$base/papers/light?workspace_id=$ws&q=$title_word&limit=50" > "$work/found-title.json"
    test "$(json '",".join(p["id"] for p in d)' < "$work/found-title.json")" = "$id" \
      || die "the library search box does not find the first paper by its title"
    test "$(json 'd[0]["has_pdf"]' < "$work/found-title.json")" = True || die "the list says the first paper has no PDF"
    cookie_curl "$base/search?q=$body_word&mode=keyword&workspace_id=$ws&limit=20" > "$work/found-text.json"
    test "$(json '",".join(sorted({h["paper_id"] for h in d}))' < "$work/found-text.json")" = "$id" \
      || die "the library search box does not find the first paper by the text inside the PDF"
    test "$(json 'd[0]["page_number"]' < "$work/found-text.json")" = 1 || die "the text hit is not on page 1"
    ok "the library search box finds it by title and by the text inside the PDF (page 1)"

    # It opens, and the viewer gets the same file back.
    cookie_curl "$base/papers/$id" > "$work/detail.json"
    test "$(json 'd["has_pdf"]' < "$work/detail.json")" = True || die "the paper page says there is no PDF"
    cookie_curl -o "$work/download.pdf" "$base/papers/$id/file"
    test "$(sha256 "$work/download.pdf")" = "$(sha256 "$work/${title_word}_primer.pdf")" || die "the viewer gets another file"
    test "$(json 'd["file_sha256"]' < "$work/detail.json")" = "$(sha256 "$work/${title_word}_primer.pdf")" \
      || die "file_sha256 is not the uploaded file's"
    page_ok "/papers/$id"
    ok "the paper page opens and serves the uploaded PDF byte for byte"
    ;;

  logs)
    if [ -f "$dir/.env" ]; then
      in_dir docker compose ps -a || true
      in_dir docker compose logs --no-color || true
    fi
    ;;

  down)
    if [ -f "$dir/.env" ]; then in_dir docker compose down -v --remove-orphans || true; fi
    git -C "$src" branch -D "$branch" >/dev/null 2>&1 || true
    ;;

  *)
    die "usage: $0 install | run | logs | down"
    ;;
esac
