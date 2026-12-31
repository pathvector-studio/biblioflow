#!/usr/bin/env bash
# Reproducibly record the JANOG walkthrough demo video and scene screenshots
# against a throwaway, isolated BiblioFlow instance seeded with fake papers only.
#
#   scripts/record-janog-demo.sh
#
# Output (gitignored by default):
#   .demo-output/janog-demo.webm        (plus .mp4 if host ffmpeg supports libx264)
#   .demo-output/screenshots/00-problem.png .. 06-closing.png
#
# Optional env overrides (defaults never collide with prod or dev instances):
#   DEMO_INSTANCE=bf-janog-demo
#   DEMO_PORT=18390
#   DEMO_OUT_DIR=.demo-output
#   DEMO_PACE=1.0            # pause multiplier (e.g. 0.5 for quick smoke, 1.5 for slower reading)
#   DEMO_KEEP_ON_FAIL=1      # keep containers on failure for debugging
set -euo pipefail

die() { printf ' ✗ %s\n' "$*" >&2; exit 1; }
ok()  { printf ' ✓ %s\n' "$*"; }

repo_root="$(cd "$(dirname "$0")/.." && pwd -P)"
instance="${DEMO_INSTANCE:-bf-janog-demo}"
port="${DEMO_PORT:-18390}"
out_dir="${DEMO_OUT_DIR:-$repo_root/.demo-output}"
pace="${DEMO_PACE:-1.0}"
keep_on_fail="${DEMO_KEEP_ON_FAIL:-0}"

# Same digest-pinned Playwright image used by extension/store/assets/render.sh.
PW_IMAGE="mcr.microsoft.com/playwright:v1.57.0-noble@sha256:3bed4b1a12f2338642f3d8cba28e291deef3c66bd4a964bbeb3e57bbff511dbd"
PW_PKG_VERSION="1.57.0"

work="$(mktemp -d "${TMPDIR:-/tmp}/biblioflow-janog-demo.XXXXXX")"
bf_dir="$work/bf"
data_dir="$bf_dir/data"
env_file="$bf_dir/.env"
backup_dir="$work/backups"
mkdir -p "$bf_dir/scripts" "$data_dir/library" "$data_dir/watch" "$data_dir/exports" "$data_dir/import" "$backup_dir" "$out_dir/screenshots"
chmod 755 "$work" "$bf_dir" "$out_dir" "$out_dir/screenshots"

# Link repo compose/build files into the throwaway directory so scripts/backup.sh and
# scripts/restore.sh run unmodified against the throwaway data/library and DB.
ln -s "$repo_root/docker-compose.yml" "$bf_dir/docker-compose.yml"
ln -s "$repo_root/deploy" "$bf_dir/deploy"
ln -s "$repo_root/db" "$bf_dir/db"
ln -s "$repo_root/gateway" "$bf_dir/gateway"
ln -s "$repo_root/backend" "$bf_dir/backend"
ln -s "$repo_root/frontend" "$bf_dir/frontend"
cp "$repo_root/scripts/backup.sh" "$repo_root/scripts/restore.sh" "$bf_dir/scripts/"
chmod +x "$bf_dir/scripts/backup.sh" "$bf_dir/scripts/restore.sh"

compose_cmd() {
  BF_INSTANCE="$instance" \
  COMPOSE_PROJECT_NAME="$instance" \
  FRONTEND_PORT="$port" \
  DEMO_DATA_DIR="$data_dir" \
  DEMO_ENV_FILE="$env_file" \
  docker compose \
    -f "$bf_dir/docker-compose.yml" \
    -f "$bf_dir/deploy/compose.demo.yml" \
    --env-file "$env_file" \
    "$@"
}

cleanup() {
  local rc=$?
  if [ "$rc" -ne 0 ] && [ "$keep_on_fail" = "1" ]; then
    printf ' ! keeping containers for debugging (DEMO_KEEP_ON_FAIL=1); work=%s\n' "$work" >&2
    return "$rc"
  fi
  compose_cmd down -v --remove-orphans --rmi local >/dev/null 2>&1 || true
  rm -rf "$work"
  return "$rc"
}
trap cleanup EXIT

# 1. Generate throwaway secrets (never printed).
pg_pass="$(openssl rand -hex 16)"
redis_pass="$(openssl rand -hex 16)"
jwt_secret="$(openssl rand -hex 32)"
user_pass="$(openssl rand -hex 16)"
user_email="demo@example.com"

umask 077
cat > "$env_file" <<EOF
POSTGRES_USER=biblioflow
POSTGRES_PASSWORD=$pg_pass
POSTGRES_DB=biblioflow
REDIS_PASSWORD=$redis_pass
JWT_SECRET=$jwt_secret
JWT_EXPIRE_MINUTES=60
CORS_ALLOWED_ORIGINS=http://biblioflow-gateway:8080,http://localhost:$port,http://127.0.0.1:$port
ALLOW_REGISTRATION=false
ENABLE_DOCS=false
EMBEDDING_PROVIDER=none
LLM_PROVIDER=none
UPDATE_CHECK=false
OA_PDF_FETCH_ENABLED=false
BOOK_LOOKUP_ENABLED=false
BIND_ADDRESS=127.0.0.1
FRONTEND_PORT=$port
EOF
umask 022

# 2. Start isolated throwaway stack (no model download).
compose_cmd up -d --build --wait biblioflow-gateway biblioflow-worker
ok "throwaway stack healthy (instance=$instance, gateway=http://127.0.0.1:$port)"

# 3. Create throwaway admin user and login.
compose_cmd exec -T -e BF_PASSWORD="$user_pass" biblioflow-api python -m app.cli create-user \
  --email "$user_email" --display-name "JANOG Demo" --admin >/dev/null
ok "created throwaway user ($user_email)"

base="http://127.0.0.1:$port/api/v1"
origin="http://127.0.0.1:$port"
cookies="$work/cookies.txt"

curl -fsS -c "$cookies" -H "Content-Type: application/json" -H "Origin: $origin" \
  -d "{\"email\":\"$user_email\",\"password\":\"$user_pass\"}" \
  "$base/auth/login" >/dev/null

ws_id="$(curl -fsS -b "$cookies" "$base/workspaces" | python3 -c 'import json,sys; print(json.load(sys.stdin)[0]["id"])')"
pat="$(curl -fsS -b "$cookies" -H "Content-Type: application/json" -H "Origin: $origin" \
  -d '{"name":"janog-demo-clipper","scopes":["read:papers","write:papers"]}' \
  "$base/tokens" | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])')"
ok "obtained session and scoped PAT (workspace=$ws_id)"

# 4. Generate crisp synthetic multi-line PDFs (fake papers only, zero external assets).
make_fake_pdf() {
  python3 - "$1" "$2" "$3" "$4" "$5" <<'PY'
import sys
out, title, authors, ident, body = sys.argv[1:6]
def esc(s):
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

lines = [
    ("F2", 16, title[:68]),
    ("F2", 16, title[68:].strip()) if len(title) > 68 else None,
    ("F1", 11, f"Authors: {authors}"),
    ("F1", 10, f"Synthetic demo label: {ident}  (Fake Paper for BiblioFlow JANOG Demo)"),
    ("F1", 10, "--------------------------------------------------------------------------------"),
    ("F2", 12, "1. Abstract"),
]
# Wrap body at ~82 chars
words = body.split()
cur = ""
for w in words:
    if len(cur) + len(w) + 1 > 82:
        lines.append(("F1", 10, cur))
        cur = w
    else:
        cur = (cur + " " + w).strip()
if cur:
    lines.append(("F1", 10, cur))
lines += [
    ("F1", 10, ""),
    ("F2", 12, "2. Experimental Setup (Synthetic)"),
    ("F1", 10, "All topologies, AS numbers (64512-65534), and measurements in this document are"),
    ("F1", 10, "completely fictional and generated automatically for the BiblioFlow JANOG demo."),
]
lines = [l for l in lines if l is not None]

ops = ["BT"]
y = 740
for font, size, text in lines:
    ops.append(f"/{font} {size} Tf 1 0 0 1 56 {y} Tm ({esc(text)}) Tj")
    y -= size + 7
ops.append("ET")
stream = "\n".join(ops).encode("latin-1", "replace")

objs = [
    b"<< /Type /Catalog /Pages 2 0 R >>",
    b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R /F2 6 0 R >> >> >>",
    b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
    b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>",
]
pdf = bytearray(b"%PDF-1.4\n")
offsets = []
for i, obj in enumerate(objs, 1):
    offsets.append(len(pdf))
    pdf += b"%d 0 obj\n" % i + obj + b"\nendobj\n"
xref = len(pdf)
pdf += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
pdf += b"".join(b"%010d 00000 n \n" % o for o in offsets)
pdf += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
open(out, "wb").write(pdf)
PY
}

# PDF to be saved live during Scene 1 by the browser extension popup:
make_fake_pdf "$work/clipper-paper.pdf" \
  "Scalable BGP EVPN Route Reflection in Multi-Tenant Clos Fabrics" \
  "Sato, Kenji; Takahashi, Miki" \
  "demo-bgp-evpn" \
  "Large multi-tenant Clos fabrics rely on BGP EVPN control planes to distribute MAC and IP reachability across leaf switches. This synthetic study evaluates hierarchical route reflection topologies, BGP convergence latency under link flaps, and control-plane memory usage."

# Labels are deliberately not arXiv IDs or DOIs, and no `identifier` is sent: an explicit identifier is
# resolved online and trusted, so a made-up arXiv ID would import the real paper that owns it. Without one
# the upload gets an internal BF- identifier.
seed_paper() {
  local ident="$1" title="$2" authors_json="$3" year="$4" venue="$5" status="$6" tags_json="$7" body="$8"
  local pdf_file="$work/${ident}.pdf"
  make_fake_pdf "$pdf_file" "$title" "$authors_json" "$ident" "$body"
  local pid
  pid="$(curl -fsS -H "Authorization: Bearer $pat" \
    -F "file=@$pdf_file;type=application/pdf" \
    -F "workspace_id=$ws_id" \
    "$base/papers/upload" | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')"
  local payload
  payload="$(python3 - "$title" "$authors_json" "$year" "$venue" "$status" "$tags_json" "$body" <<'PY'
import json, sys
title, authors_json, year, venue, status, tags_json, body = sys.argv[1:8]
authors = []
for raw in json.loads(authors_json):
    if "," in raw:
        fam, giv = [p.strip() for p in raw.split(",", 1)]
        authors.append({"family": fam, "given": giv})
    else:
        authors.append({"family": raw.strip(), "given": ""})
print(json.dumps({
    "title": title,
    "authors": authors,
    "year": int(year),
    "venue": venue,
    "status": status,
    "tags": json.loads(tags_json),
    "abstract": body,
}))
PY
)"
  curl -fsS -X PATCH -H "Authorization: Bearer $pat" -H "Content-Type: application/json" \
    -d "$payload" "$base/papers/$pid" >/dev/null
  printf '%s' "$pid"
}

p_rpki="$(seed_paper "demo-rpki" \
  "RPKI Route Origin Validation Deployment Patterns Across Regional IXPs" \
  '["Tanaka, Hiroki", "Suzuki, Aoi"]' 2024 \
  "Journal of Synthetic Internet Operations" "read" '["BGP", "RPKI", "IXP"]' \
  "We analyze synthetic RPKI ROA coverage and Route Origin Validation filtering behavior across regional Internet Exchange Points and BGP route servers.")"

p_srv6="$(seed_paper "demo-srv6" \
  "SRv6 uSID Compression Overhead in Metro Aggregation Networks" \
  '["Watanabe, Ren", "Ito, Sakura"]' 2024 \
  "Proc. FakeNet Engineering" "reading" '["SRv6", "Routing"]' \
  "This synthetic study benchmarks SRv6 micro-SID header compression overhead, MTU impact, and hardware forwarding latency in metro aggregation topologies.")"

p_quic="$(seed_paper "demo-quic" \
  "Passive QUIC Loss Telemetry at 400G Backbone Links" \
  '["Yamamoto, Taro", "Nakamura, Yui"]' 2024 \
  "Synthetic Measurement Workshop" "unread" '["QUIC", "Telemetry"]' \
  "We evaluate passive spin-bit and loss-bit QUIC telemetry sampling on synthetic 400G backbone links without decrypting user payloads.")"

p_opt="$(seed_paper "demo-optical" \
  "Cross-Layer Optical and IP Failure Correlation in Wide-Area Backbones" \
  '["Kobayashi, Daiki", "Kato, Emi"]' 2024 \
  "Synthetic Transactions on Network Reliability" "read" '["Optical", "BGP", "Reliability"]' \
  "A synthetic framework correlating DWDM optical power alarms with BGP session resets to localize fiber cuts in wide-area backbones.")"

# Seed a collection, a saved search, and one initial related-paper link.
col_id="$(curl -fsS -H "Authorization: Bearer $pat" -H "Content-Type: application/json" \
  -d "{\"workspace_id\":\"$ws_id\",\"name\":\"BGP & Routing\"}" \
  "$base/collections" | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')"
curl -fsS -X PATCH -H "Authorization: Bearer $pat" -H "Content-Type: application/json" \
  -d "{\"collection_ids\":[\"$col_id\"]}" "$base/papers/$p_rpki" >/dev/null
curl -fsS -X PATCH -H "Authorization: Bearer $pat" -H "Content-Type: application/json" \
  -d "{\"collection_ids\":[\"$col_id\"]}" "$base/papers/$p_opt" >/dev/null

curl -fsS -H "Authorization: Bearer $pat" -H "Content-Type: application/json" \
  -d '{"name":"BGP 関連論文","q":"BGP"}' \
  "$base/workspaces/$ws_id/saved-searches" >/dev/null

curl -fsS -X PUT -H "Authorization: Bearer $pat" \
  "$base/papers/$p_rpki/related/$p_opt" >/dev/null
ok "seeded 4 fake networking papers, collection, saved search, and related link"

# 5. Run real backup.sh and restore.sh --check against the throwaway instance and capture output for Scene 4.
{
  printf '$ BACKUP_DIR=./backups scripts/backup.sh\n'
  COMPOSE_FILE="$bf_dir/docker-compose.yml:$bf_dir/deploy/compose.demo.yml" \
    BF_INSTANCE="$instance" COMPOSE_PROJECT_NAME="$instance" \
    FRONTEND_PORT="$port" DEMO_DATA_DIR="$data_dir" DEMO_ENV_FILE="$env_file" \
    BACKUP_DIR="$backup_dir" \
    "$bf_dir/scripts/backup.sh"
  snap="$(find "$backup_dir" -mindepth 1 -maxdepth 1 -type d -name '2*Z*' | LC_ALL=C sort | tail -n 1)"
  snap_name="${snap##*/}"
  printf '\n$ scripts/restore.sh --check backups/%s\n' "$snap_name"
  COMPOSE_FILE="$bf_dir/docker-compose.yml:$bf_dir/deploy/compose.demo.yml" \
    BF_INSTANCE="$instance" COMPOSE_PROJECT_NAME="$instance" \
    FRONTEND_PORT="$port" DEMO_DATA_DIR="$data_dir" DEMO_ENV_FILE="$env_file" \
    "$bf_dir/scripts/restore.sh" --check "$snap"
} | sed "s|$backup_dir|./backups|g" > "$work/backup-check.txt"
ok "verified real backup.sh + restore.sh --check on throwaway stack"

# 6. Run Playwright inside the digest-pinned container attached to the throwaway edge network.
chmod 644 "$work/backup-check.txt" "$work/clipper-paper.pdf"
docker run --rm \
  --network "${instance}-edge" \
  -v "$repo_root/scripts/demo:/demo:ro" \
  -v "$work:/work:ro" \
  -v "$out_dir:/out" \
  -e DEMO_BASE_URL="http://biblioflow-gateway:8080" \
  -e DEMO_EMAIL="$user_email" \
  -e DEMO_PASSWORD="$user_pass" \
  -e DEMO_PAT="$pat" \
  -e DEMO_WORKSPACE_ID="$ws_id" \
  -e DEMO_OUT_DIR="/out" \
  -e DEMO_BACKUP_LOG="/work/backup-check.txt" \
  -e DEMO_CLIPPER_PDF="/work/clipper-paper.pdf" \
  -e DEMO_PACE="$pace" \
  "$PW_IMAGE" bash -c "
    set -euo pipefail
    mkdir -p /tmp/pw
    cd /tmp/pw
    npm install --no-save --silent playwright-core@$PW_PKG_VERSION
    cp /demo/record.mjs /tmp/pw/record.mjs
    node /tmp/pw/record.mjs
  "

rm -rf "$out_dir/_video_tmp"
ok "Playwright recording complete"

# 7. Convert WebM -> MP4 if host ffmpeg with libx264 is available; otherwise keep WebM and print conversion command.
webm="$out_dir/janog-demo.webm"
mp4="$out_dir/janog-demo.mp4"
if command -v ffmpeg >/dev/null 2>&1 && ffmpeg -hide_banner -encoders 2>/dev/null | grep -q libx264; then
  ffmpeg -y -loglevel error -i "$webm" -c:v libx264 -pix_fmt yuv420p -movflags +faststart "$mp4"
  ok "converted MP4: $mp4 ($(du -h "$mp4" | cut -f1))"
else
  printf ' ! host ffmpeg/libx264 not found; delivering WebM: %s (%s)\n' "$webm" "$(du -h "$webm" | cut -f1)"
  printf '   To convert to MP4:\n'
  printf '   ffmpeg -i %s -c:v libx264 -pix_fmt yuv420p -movflags +faststart %s\n' "$webm" "$mp4"
fi

printf '\nArtifacts:\n'
ls -lh "$out_dir"/janog-demo.* "$out_dir"/screenshots/*.png
