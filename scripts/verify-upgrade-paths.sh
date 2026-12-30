#!/usr/bin/env bash
# Reproducible upgrade-path verification for BiblioFlow releases:
#   Path 1: v0.4.0 -> v0.5.1 (cross-minor, Alembic migrations 0009 -> 0016, backup-restore rollback)
#   Path 2: v0.5.0 -> v0.5.1 (patch, no DB migration 0016 -> 0016, in-place deploy.sh rollback)
#
# Each path runs in a completely isolated throwaway Docker Compose stack (unique BF_INSTANCE,
# COMPOSE_PROJECT_NAME, port, volumes, and temp dir) with EMBEDDING_PROVIDER=none so no model
# is downloaded and existing dev/prod stacks are never touched.
#
# Usage:
#   scripts/verify-upgrade-paths.sh                 # run both paths (default)
#   scripts/verify-upgrade-paths.sh --path 0.4.0    # run v0.4.0 -> v0.5.1 only
#   scripts/verify-upgrade-paths.sh --path 0.5.0    # run v0.5.0 -> v0.5.1 only
#
# Optional environment overrides:
#   UPG_TARGET=v0.5.1
#   UPG_INSTANCE_PREFIX=biblioflow-upgcheck
#   UPG_PORT_040=18540
#   UPG_PORT_050=18550
#   UPG_KEEP_ON_FAIL=1     # keep containers/work dir on failure for debugging
#   UPG_SKIP_ROLLBACK=1    # skip rollback verification steps
set -euo pipefail

die()  { printf ' ✗ %s\n' "$*" >&2; exit 1; }
ok()   { printf ' ✓ %s\n' "$*"; }
step() { printf '\n==> %s\n' "$*"; }

repo_root="$(cd "$(dirname "$0")/.." && pwd -P)"
# Resolve the common git dir so cloning works from both a normal checkout and a git worktree.
repo_git="$(git -C "$repo_root" rev-parse --path-format=absolute --git-common-dir)"

target_tag="${UPG_TARGET:-v0.5.1}"
instance_prefix="${UPG_INSTANCE_PREFIX:-biblioflow-upgcheck}"
port_040="${UPG_PORT_040:-18540}"
port_050="${UPG_PORT_050:-18550}"
keep_on_fail="${UPG_KEEP_ON_FAIL:-0}"
skip_rollback="${UPG_SKIP_ROLLBACK:-0}"
selected_path="all"

while [ $# -gt 0 ]; do
  case "$1" in
    --path)
      selected_path="${2:?--path requires 0.4.0, 0.5.0, or all}"
      shift 2
      ;;
    -h|--help)
      sed -n '2,22p' "$0"
      exit 0
      ;;
    *)
      die "unknown argument: $1"
      ;;
  esac
done

case "$selected_path" in
  all|0.4.0|0.5.0) ;;
  *) die "unsupported --path value: $selected_path (expected 0.4.0, 0.5.0, or all)" ;;
esac

for req in git docker curl openssl python3 rsync; do
  command -v "$req" >/dev/null 2>&1 || die "$req is required"
done
docker info >/dev/null 2>&1 || die "cannot reach Docker daemon"

for tag in v0.4.0 v0.5.0 "$target_tag"; do
  git -C "$repo_root" rev-parse --verify --quiet "refs/tags/$tag^{commit}" >/dev/null \
    || die "required git tag not found: $tag"
done

work="$(mktemp -d "${TMPDIR:-/tmp}/biblioflow-upgcheck.XXXXXX")"
chmod 700 "$work"
started_dirs=()
started_instances=()

cleanup() {
  local rc=$?
  if [ "$rc" -ne 0 ] && [ "$keep_on_fail" = "1" ]; then
    printf ' ! keeping containers and work dir for debugging (UPG_KEEP_ON_FAIL=1): %s\n' "$work" >&2
    return "$rc"
  fi
  for d in "${started_dirs[@]}"; do
    if [ -f "$d/.env" ]; then
      (cd "$d" && docker compose down -v --remove-orphans >/dev/null 2>&1) || true
    fi
  done
  for inst in "${started_instances[@]}"; do
    # v0.4.0's docker-compose.yml does not know about the v0.5.x plugins network after a rollback.
    docker network rm "${inst}-plugins" >/dev/null 2>&1 || true
    # Remove only throwaway per-instance images (never shared biblioflow-gateway:local).
    local imgs
    imgs="$(docker images --filter "reference=${inst}-biblioflow-*" -q)"
    if [ -n "$imgs" ]; then
      # shellcheck disable=SC2086
      docker rmi -f $imgs >/dev/null 2>&1 || true
    fi
  done
  rm -rf "$work"
  return "$rc"
}
trap cleanup EXIT

json_expr() { python3 -c "import json,sys; d=json.load(sys.stdin); print($1)"; }
sha256_file() { python3 -c "import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],'rb').read()).hexdigest())" "$1"; }

make_pdf() {
  python3 - "$1" "$2" <<'PY'
import sys
out, word = sys.argv[1], sys.argv[2]
text = f"Upgrade path verification document about {word} for BiblioFlow"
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

# Capture normalized application state into a JSON file.
# Args: <state_dir> <base_url> <origin> <out_json> <include_v05_features: 0|1>
capture_state() {
  local sdir="$1" base="$2" origin="$3" out="$4" has_v05="$5"
  local pat_curl=(curl -fsS -H @"$sdir/pat.header")
  local cookie_curl=(curl -fsS -b "$sdir/cookies.txt" -c "$sdir/cookies.txt" -H "Origin: $origin")

  "${cookie_curl[@]}" "$base/workspaces" > "$sdir/workspaces.json"
  "${pat_curl[@]}" "$base/papers/light?limit=200" > "$sdir/light.json"

  local ids id
  ids="$(json_expr '"\n".join(sorted(p["id"] for p in d))' < "$sdir/light.json")"
  : > "$sdir/details.jsonl"
  for id in $ids; do
    "${pat_curl[@]}" "$base/papers/$id" > "$sdir/detail.json"
    local served=""
    if [ "$(json_expr 'd["has_pdf"]' < "$sdir/detail.json")" = "True" ]; then
      "${pat_curl[@]}" -o "$sdir/download.pdf" "$base/papers/$id/file"
      served="$(sha256_file "$sdir/download.pdf")"
    fi
    python3 -c '
import json, sys
d = json.load(sys.stdin)
keep = ("id","workspace_id","identifier","citekey","title","authors","year","venue","status","has_pdf","relative_file_path","notes_md","file_sha256","page_count")
r = {k: d.get(k) for k in keep}
r["tags"] = sorted(d["tags"])
r["served_sha256"] = sys.argv[1]
print(json.dumps(r, sort_keys=True))
' "$served" < "$sdir/detail.json" >> "$sdir/details.jsonl"
  done

  local ws_ids ws
  ws_ids="$(json_expr '"\n".join(sorted(w["id"] for w in d))' < "$sdir/workspaces.json")"
  : > "$sdir/tags.jsonl"
  : > "$sdir/trash.jsonl"
  : > "$sdir/webhooks.jsonl"
  for ws in $ws_ids; do
    "${pat_curl[@]}" "$base/tags?workspace_id=$ws" \
      | python3 -c 'import json,sys; ws=sys.argv[1]; print(json.dumps({"workspace_id": ws, "tags": sorted((t["name"], t["paper_count"]) for t in json.load(sys.stdin))}, sort_keys=True))' "$ws" >> "$sdir/tags.jsonl"
    if [ "$has_v05" = "1" ]; then
      "${pat_curl[@]}" "$base/papers/trash?workspace_id=$ws&limit=200" \
        | python3 -c 'import json,sys; ws=sys.argv[1]; rows=json.load(sys.stdin); print(json.dumps({"workspace_id": ws, "items": sorted(({"id": r["id"], "identifier": r["identifier"], "title": r["title"], "has_pdf": r["has_pdf"]} for r in rows), key=lambda x: x["id"])}, sort_keys=True))' "$ws" >> "$sdir/trash.jsonl"
      "${cookie_curl[@]}" "$base/workspaces/$ws/webhooks" \
        | python3 -c 'import json,sys; ws=sys.argv[1]; rows=json.load(sys.stdin); print(json.dumps({"workspace_id": ws, "hooks": sorted(({"id": r["id"], "url_display": r["url_display"], "description": r["description"], "events": sorted(r["events"]), "enabled": r["enabled"]} for r in rows), key=lambda x: x["id"])}, sort_keys=True))' "$ws" >> "$sdir/webhooks.jsonl"
    fi
  done

  for word in zeppelinite quokkaride; do
    "${pat_curl[@]}" "$base/search?q=$word&mode=keyword" > "$sdir/search-$word.json"
  done

  python3 - "$sdir" "$out" "$has_v05" <<'PY'
import json, pathlib, sys
sdir, out, has_v05 = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), sys.argv[3] == "1"
ws_raw = json.loads((sdir / "workspaces.json").read_text())
doc = {
    "workspaces": sorted(
        ({"id": w["id"], "name": w["name"], "slug": w["slug"], "kind": w["kind"], "role": w["role"]} for w in ws_raw),
        key=lambda x: x["id"],
    ),
    "papers": [json.loads(l) for l in (sdir / "details.jsonl").read_text().splitlines() if l],
    "tags": [json.loads(l) for l in (sdir / "tags.jsonl").read_text().splitlines() if l],
    "search": {
        w: sorted({h["paper_id"] for h in json.loads((sdir / f"search-{w}.json").read_text())})
        for w in ("zeppelinite", "quokkaride")
    },
}
if has_v05:
    doc["trash"] = [json.loads(l) for l in (sdir / "trash.jsonl").read_text().splitlines() if l]
    doc["webhooks"] = [json.loads(l) for l in (sdir / "webhooks.jsonl").read_text().splitlines() if l]
out.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n")
PY
}

wait_indexed() {
  local sdir="$1" base="$2" paper_id="$3" state=""
  for _ in $(seq 1 90); do
    state="$(curl -fsS -H @"$sdir/pat.header" "$base/papers/$paper_id" | json_expr 'd["index_status"]')"
    [ "$state" = "ready" ] && return 0
    [ "$state" = "failed" ] && die "indexing failed for paper $paper_id"
    sleep 2
  done
  die "paper $paper_id was not indexed in time (last state: $state)"
}

alembic_current() {
  local dir="$1"
  (cd "$dir" && docker compose exec -T biblioflow-api alembic current 2>/dev/null | tr -d '\r' | tail -n 1)
}

run_path() {
  local from_tag="$1" port="$2" suffix="$3" expect_from_rev="$4" expect_migrated="$5"
  local sdir="$work/path-$suffix"
  local dir="$sdir/bf"
  local instance="${instance_prefix}-${suffix}"
  local base="http://127.0.0.1:$port/api/v1"
  local origin="http://localhost:$port"
  local email="upgrade-${suffix}@example.com"
  local has_v05_before=0
  [ "$from_tag" != "v0.4.0" ] && has_v05_before=1

  mkdir -p "$sdir"
  chmod 700 "$sdir"
  started_dirs+=("$dir")
  started_instances+=("$instance")

  step "[$from_tag -> $target_tag] 1. Install $from_tag in isolated stack ($instance, port $port)"
  BIBLIOFLOW_DIR="$dir" BIBLIOFLOW_REPO="$repo_git" BIBLIOFLOW_REF="$from_tag" \
    BIBLIOFLOW_PORT="$port" BIBLIOFLOW_SEMANTIC_SEARCH=no BIBLIOFLOW_NO_START=1 \
    bash "$repo_root/install.sh" </dev/null
  cat >> "$dir/.env" <<EOF
BF_INSTANCE=$instance
COMPOSE_PROJECT_NAME=$instance
WEBHOOK_ALLOWED_PRIVATE_HOSTS=192.168.1.10
EOF
  chmod 600 "$dir/.env"

  BIBLIOFLOW_DIR="$dir" BIBLIOFLOW_REPO="$repo_git" BIBLIOFLOW_REF="$from_tag" \
    BIBLIOFLOW_PORT="$port" BIBLIOFLOW_SEMANTIC_SEARCH=no \
    bash "$repo_root/install.sh" </dev/null

  grep -qx 'EMBEDDING_PROVIDER=none' "$dir/.env" || die "EMBEDDING_PROVIDER should be none"
  test "$(git -C "$dir" describe --tags --exact-match HEAD)" = "$from_tag" || die "$dir not at $from_tag"
  curl -fsS "$base/readyz" >/dev/null || die "readyz failed on $from_tag"
  local rev_before
  rev_before="$(alembic_current "$dir")"
  printf '   alembic current (%s): %s\n' "$from_tag" "$rev_before"
  grep -q "^${expect_from_rev}" <<<"$rev_before" || die "expected revision $expect_from_rev, got $rev_before"
  ok "$from_tag installed and healthy at $rev_before"

  step "[$from_tag -> $target_tag] 2. Seed data (workspaces, papers, tags, notes$([ "$has_v05_before" = 1 ] && printf ', trash, webhooks'))"
  (
    # Scope umask 077 to secret file creation so later git checkouts keep readable permissions for Docker builds.
    umask 077
    BF_PASSWORD="$(openssl rand -hex 24)"
    export BF_PASSWORD
    (cd "$dir" && docker compose exec -T -e BF_PASSWORD biblioflow-api python -m app.cli create-user --email "$email" --admin)
    python3 -c 'import json,os,sys; print(json.dumps({"email": sys.argv[1], "password": os.environ["BF_PASSWORD"]}))' "$email" > "$sdir/login.json"
    rm -f "$sdir/cookies.txt"
    curl -fsS -b "$sdir/cookies.txt" -c "$sdir/cookies.txt" -H "Origin: $origin" \
      -H 'Content-Type: application/json' --data @"$sdir/login.json" "$base/auth/login" >/dev/null
    rm -f "$sdir/login.json"
    curl -fsS -b "$sdir/cookies.txt" "$base/auth/me" | json_expr 'd["auth_method"] + " " + d["user"]["email"]' | grep -qx "session $email"
    curl -fsS -b "$sdir/cookies.txt" -c "$sdir/cookies.txt" -H "Origin: $origin" \
      -H 'Content-Type: application/json' \
      --data '{"name":"upgrade-path-pat","scopes":["read:papers","write:papers"],"expires_in_days":1}' \
      "$base/tokens" \
      | python3 -c 'import json,sys; print("Authorization: Bearer " + json.load(sys.stdin)["token"])' > "$sdir/pat.header"
  )
  ok "user, session cookie, and PAT created"

  local personal_ws shared_ws
  personal_ws="$(curl -fsS -b "$sdir/cookies.txt" "$base/workspaces" | json_expr 'next(w["id"] for w in d if w["kind"] == "personal")')"
  shared_ws="$(curl -fsS -b "$sdir/cookies.txt" -c "$sdir/cookies.txt" -H "Origin: $origin" \
    -H 'Content-Type: application/json' \
    --data '{"name":"Upgrade Verification Lab"}' \
    "$base/workspaces" | json_expr 'd["id"]')"
  ok "workspaces ready: personal=$personal_ws shared=$shared_ws"

  make_pdf "$sdir/alpha.pdf" zeppelinite
  make_pdf "$sdir/beta.pdf" quokkaride

  local alpha_id beta_id bib_id
  alpha_id="$(curl -fsS -H @"$sdir/pat.header" \
    -F "file=@$sdir/alpha.pdf;type=application/pdf" \
    -F "workspace_id=$personal_ws" \
    "$base/papers/upload" | json_expr 'd["id"]')"
  beta_id="$(curl -fsS -H @"$sdir/pat.header" \
    -F "file=@$sdir/beta.pdf;type=application/pdf" \
    -F "workspace_id=$shared_ws" \
    "$base/papers/upload" | json_expr 'd["id"]')"

  cat > "$sdir/seed.bib" <<'BIB'
@article{upgradepath2024,
  title   = {A Bibliographic Record Without a PDF},
  author  = {Tester, Una and Checker, Dos},
  journal = {Journal of Upgrade Paths},
  year    = {2024},
  keywords = {bibonly}
}
BIB
  curl -fsS -H @"$sdir/pat.header" \
    -F "file=@$sdir/seed.bib;type=application/x-bibtex" \
    "$base/imports" | json_expr 'd["new"]' | grep -qx 1
  bib_id="$(curl -fsS -H @"$sdir/pat.header" "$base/papers/light?q=Bibliographic+Record" | json_expr 'd[0]["id"]')"

  curl -fsS -H @"$sdir/pat.header" -X PATCH -H 'Content-Type: application/json' \
    --data '{"tags":["upgrade","alpha"],"notes_md":"Note written before the upgrade."}' \
    "$base/papers/$alpha_id" >/dev/null
  curl -fsS -H @"$sdir/pat.header" -X PATCH -H 'Content-Type: application/json' \
    --data '{"tags":["upgrade","shared"],"status":"reading"}' \
    "$base/papers/$beta_id" >/dev/null
  curl -fsS -H @"$sdir/pat.header" -H 'Content-Type: application/json' \
    --data '{"text":"Appended note in shared workspace."}' \
    "$base/papers/$beta_id/notes/append" >/dev/null

  wait_indexed "$sdir" "$base" "$alpha_id"
  wait_indexed "$sdir" "$base" "$beta_id"
  ok "2 PDFs (personal + shared) uploaded and indexed, 1 BibTeX imported, tags and notes set"

  local trashed_id=""
  if [ "$has_v05_before" = "1" ]; then
    trashed_id="$(curl -fsS -H @"$sdir/pat.header" -H 'Content-Type: application/json' \
      --data '{"title":"Paper To Keep In Trash Across Upgrade","authors":[{"given":"Ada","family":"Lovelace"}],"year":2025}' \
      "$base/papers/metadata-only?workspace_id=$personal_ws" | json_expr 'd["id"]')"
    curl -fsS -H @"$sdir/pat.header" -X DELETE "$base/papers/$trashed_id" >/dev/null
    curl -fsS -H @"$sdir/pat.header" "$base/papers/trash?workspace_id=$personal_ws" \
      | json_expr 'len([r for r in d if r["id"] == "'"$trashed_id"'"])' | grep -qx 1
    ok "trashed paper seeded and verified in trash ($trashed_id)"

    local hook1_secret hook2_secret
    hook1_secret="$(curl -fsS -b "$sdir/cookies.txt" -c "$sdir/cookies.txt" -H "Origin: $origin" \
      -H 'Content-Type: application/json' \
      --data '{"url":"https://192.168.1.10:8443/hook-personal","description":"personal hook","events":["import_job.finished"]}' \
      "$base/workspaces/$personal_ws/webhooks" | json_expr 'd["secret"]')"
    [[ "$hook1_secret" == bfwh_* ]] || die "unexpected webhook secret prefix"
    hook2_secret="$(curl -fsS -b "$sdir/cookies.txt" -c "$sdir/cookies.txt" -H "Origin: $origin" \
      -H 'Content-Type: application/json' \
      --data '{"url":"https://192.168.1.10:8443/hook-shared","description":"shared hook","events":["paper.trashed","paper.restored"]}' \
      "$base/workspaces/$shared_ws/webhooks" | json_expr 'd["secret"]')"
    [[ "$hook2_secret" == bfwh_* ]] || die "unexpected webhook secret prefix"
    unset hook1_secret hook2_secret
    ok "2 outgoing webhooks seeded across personal and shared workspaces"
  fi

  capture_state "$sdir" "$base" "$origin" "$sdir/before.json" "$has_v05_before"
  python3 - "$sdir/before.json" "$has_v05_before" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
has_v05 = sys.argv[2] == "1"
assert len(d["workspaces"]) == 2, d["workspaces"]
assert len(d["papers"]) == 3, d["papers"]
assert sum(p["has_pdf"] for p in d["papers"]) == 2
assert all(p["served_sha256"] == p["file_sha256"] for p in d["papers"] if p["has_pdf"])
assert all(len(ids) == 1 for ids in d["search"].values()), d["search"]
if has_v05:
    assert sum(len(x["items"]) for x in d["trash"]) == 1, d["trash"]
    assert sum(len(x["hooks"]) for x in d["webhooks"]) == 2, d["webhooks"]
PY

  (cd "$dir" && BACKUP_DIR="$sdir/backups/pre-upgrade" scripts/backup.sh)
  local pre_upgrade_snap
  pre_upgrade_snap="$(find "$sdir/backups/pre-upgrade" -mindepth 1 -maxdepth 1 -type d -name '2*Z*' | LC_ALL=C sort | tail -n 1)"
  [ -n "$pre_upgrade_snap" ] || die "pre-upgrade backup not found"
  ok "pre-upgrade state captured and backed up ($pre_upgrade_snap)"

  step "[$from_tag -> $target_tag] 3. Upgrade using installed scripts/deploy.sh"
  git -C "$dir" fetch -q --tags "$repo_git" "$target_tag"
  local target_commit
  target_commit="$(git -C "$dir" rev-parse "refs/tags/$target_tag^{commit}")"
  local deploy_log="$sdir/deploy.log"
  (cd "$dir" && BACKUP_DIR="$sdir/backups/deploy" scripts/deploy.sh "$target_tag") | tee "$deploy_log"
  test "$(git -C "$dir" rev-parse HEAD)" = "$target_commit" || die "deploy.sh did not check out $target_tag"
  local pre_deploy_snap
  pre_deploy_snap="$(sed -n 's/^ ✓ snapshot //p' "$deploy_log" | tail -n 1)"
  [ -n "$pre_deploy_snap" ] || die "deploy.sh did not report a pre-deploy snapshot"
  ok "upgraded $from_tag -> $target_tag (pre-deploy snapshot: $pre_deploy_snap)"

  step "[$from_tag -> $target_tag] 4. Verify post-upgrade auth, migrations, data, trash/webhooks, and backup --check"
  local code
  code="$(curl -s -o /dev/null -w '%{http_code}' -b "$sdir/cookies.txt" "$base/auth/me")"
  [ "$code" = "200" ] || die "pre-upgrade session cookie failed after upgrade ($code)"
  curl -fsS -b "$sdir/cookies.txt" "$base/auth/me" | json_expr 'd["auth_method"] + " " + d["user"]["email"]' | grep -qx "session $email"
  code="$(curl -s -o /dev/null -w '%{http_code}' -H @"$sdir/pat.header" "$base/papers/light")"
  [ "$code" = "200" ] || die "pre-upgrade PAT failed after upgrade ($code)"
  ok "pre-upgrade session cookie and PAT still work"

  local rev_after
  rev_after="$(alembic_current "$dir")"
  printf '   alembic current (%s): %s\n' "$target_tag" "$rev_after"
  grep -q '^0016 (head)' <<<"$rev_after" || die "expected 0016 (head), got $rev_after"
  ok "database at migration head ($rev_after)"

  capture_state "$sdir" "$base" "$origin" "$sdir/after.json" "$has_v05_before"
  diff -u "$sdir/before.json" "$sdir/after.json" || die "data changed across upgrade $from_tag -> $target_tag"
  ok "all pre-upgrade data matches identically (workspaces, papers, PDFs sha256, tags, notes, search$([ "$has_v05_before" = 1 ] && printf ', trash, webhooks'))"

  if [ "$has_v05_before" = "0" ]; then
    # Exercise new v0.5.x features (trash + webhooks) on the upgraded v0.4.0 database.
    curl -fsS -H @"$sdir/pat.header" -X DELETE "$base/papers/$bib_id" >/dev/null
    curl -fsS -H @"$sdir/pat.header" "$base/papers/trash?workspace_id=$personal_ws" \
      | json_expr 'len([r for r in d if r["id"] == "'"$bib_id"'"])' | grep -qx 1
    curl -fsS -H @"$sdir/pat.header" -X POST "$base/papers/$bib_id/restore" >/dev/null
    curl -fsS -H @"$sdir/pat.header" "$base/papers/trash?workspace_id=$personal_ws" \
      | json_expr 'len(d)' | grep -qx 0
    ok "post-upgrade trash & restore works on migrated v0.4.0 DB"

    local post_hook_secret
    post_hook_secret="$(curl -fsS -b "$sdir/cookies.txt" -c "$sdir/cookies.txt" -H "Origin: $origin" \
      -H 'Content-Type: application/json' \
      --data '{"url":"https://192.168.1.10:8443/hook-post","description":"post-upgrade hook","events":["import_job.finished"]}' \
      "$base/workspaces/$shared_ws/webhooks" | json_expr 'd["secret"]')"
    [[ "$post_hook_secret" == bfwh_* ]] || die "unexpected post-upgrade webhook secret"
    unset post_hook_secret
    curl -fsS -b "$sdir/cookies.txt" "$base/workspaces/$shared_ws/webhooks" \
      | json_expr 'len(d)' | grep -qx 1
    ok "post-upgrade webhook creation and listing works on migrated v0.4.0 DB"
  else
    # Verify pre-existing trashed paper can be restored and re-trashed cleanly after patch upgrade.
    curl -fsS -H @"$sdir/pat.header" -X POST "$base/papers/$trashed_id/restore" >/dev/null
    curl -fsS -H @"$sdir/pat.header" "$base/papers/trash?workspace_id=$personal_ws" | json_expr 'len(d)' | grep -qx 0
    curl -fsS -H @"$sdir/pat.header" -X DELETE "$base/papers/$trashed_id" >/dev/null
    curl -fsS -H @"$sdir/pat.header" "$base/papers/trash?workspace_id=$personal_ws" | json_expr 'len(d)' | grep -qx 1
    ok "pre-existing trashed paper restored and re-trashed cleanly after patch upgrade"
  fi

  (cd "$dir" && scripts/restore.sh --check "$pre_upgrade_snap")
  ok "pre-upgrade backup passes scripts/restore.sh --check"

  if [ "$skip_rollback" != "1" ]; then
    step "[$from_tag -> $target_tag] 5. Verify documented rollback procedure (-> $from_tag)"
    if [ "$expect_migrated" = "1" ]; then
      # Migration ran (0009 -> 0016): downgrade schema to 0009 while v0.5.1 is still loaded so new
      # FK-holding tables (saved_searches, paper_relations, webhooks, webhook_deliveries) are dropped
      # before pg_restore --clean restores the v0.4.0 dump, then restore the pre-deploy backup.
      (
        cd "$dir"
        docker compose exec -T biblioflow-api alembic downgrade "${expect_from_rev%% *}"
        git checkout --quiet --detach "$from_tag"
        docker compose build --quiet
        docker compose up -d --no-start
        BACKUP_DIR="$sdir/backups/pre-rollback" scripts/restore.sh --yes "$pre_deploy_snap"
        docker compose up -d --wait --wait-timeout 300
      )
      curl -fsS "$base/readyz" >/dev/null || die "readyz failed after migration rollback"
      local rev_rb
      rev_rb="$(alembic_current "$dir")"
      printf '   alembic current after rollback (%s): %s\n' "$from_tag" "$rev_rb"
      grep -q "^${expect_from_rev}" <<<"$rev_rb" || die "expected $expect_from_rev after rollback, got $rev_rb"
      capture_state "$sdir" "$base" "$origin" "$sdir/after-rollback.json" "$has_v05_before"
      diff -u "$sdir/before.json" "$sdir/after-rollback.json" || die "data differed after migration rollback"
      ok "migration rollback ($target_tag -> $from_tag via pre-deploy backup) succeeded with identical state"
    else
      # No migration ran (0016 -> 0016): RELEASING.md in-place deploy.sh rollback.
      (cd "$dir" && BACKUP_DIR="$sdir/backups/rollback" scripts/deploy.sh "$from_tag")
      curl -fsS "$base/readyz" >/dev/null || die "readyz failed after in-place rollback"
      local rev_rb
      rev_rb="$(alembic_current "$dir")"
      printf '   alembic current after rollback (%s): %s\n' "$from_tag" "$rev_rb"
      grep -q "^${expect_from_rev}" <<<"$rev_rb" || die "expected $expect_from_rev after rollback, got $rev_rb"
      capture_state "$sdir" "$base" "$origin" "$sdir/after-rollback.json" "$has_v05_before"
      diff -u "$sdir/before.json" "$sdir/after-rollback.json" || die "data differed after in-place rollback"
      ok "in-place rollback ($target_tag -> $from_tag via deploy.sh) succeeded with identical state"
    fi
  fi

  # Tear down this path's stack before starting the next path to keep resource usage low.
  (cd "$dir" && docker compose down -v --remove-orphans >/dev/null 2>&1) || true
  docker network rm "${instance}-plugins" >/dev/null 2>&1 || true
  ok "[$from_tag -> $target_tag] stack torn down cleanly"
}

if [ "$selected_path" = "all" ] || [ "$selected_path" = "0.4.0" ]; then
  run_path v0.4.0 "$port_040" 040 "0009 (head)" 1
fi

if [ "$selected_path" = "all" ] || [ "$selected_path" = "0.5.0" ]; then
  run_path v0.5.0 "$port_050" 050 "0016 (head)" 0
fi

printf '\n=== Upgrade path verification PASSED (%s -> %s) ===\n' "$selected_path" "$target_tag"
