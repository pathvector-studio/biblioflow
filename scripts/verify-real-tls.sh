#!/usr/bin/env bash
# Automated real-TLS verification against a throwaway BiblioFlow stack.
# Spins up an isolated compose stack (unique BF_INSTANCE, ports, volumes, and temp dirs)
# behind a local Caddy TLS terminator with a self-signed cert (deploy/compose.tls-check.yml),
# verifies:
#   1. HTTP-to-HTTPS redirect (308) on the TLS terminator's HTTP port
#   2. Strict-Transport-Security (HSTS) and security headers over real TLS
#   3. Direct HTTP gateway (:8080) omits HSTS and Secure, and ignores spoofed X-Forwarded-Proto
#   4. HTTPS login sets bf_session with Secure, HttpOnly, SameSite=lax, and HSTS
#   5. HTTPS session persists across authenticated API reads and CSRF-checked writes
#   6. Secure cookie is not transmitted over plain HTTP (verified via cookie jar + 401)
#   7. HTTPS logout clears bf_session with Secure flag and invalidates the session
#
# Usage:
#   scripts/verify-real-tls.sh
# Optional env overrides (defaults avoid colliding with prod/dev instances):
#   TLS_INSTANCE=biblioflow-tls-check
#   TLS_GATEWAY_PORT=18380
#   TLS_HTTP_REDIRECT_PORT=18080
#   TLS_HTTPS_PORT=18443
#   TLS_KEEP_ON_FAIL=1   # keep containers on failure for debugging
set -euo pipefail

die() { printf ' ✗ %s\n' "$*" >&2; exit 1; }
ok()  { printf ' ✓ %s\n' "$*"; }

repo_root="$(cd "$(dirname "$0")/.." && pwd -P)"
instance="${TLS_INSTANCE:-biblioflow-tls-check}"
gateway_port="${TLS_GATEWAY_PORT:-18380}"
http_redirect_port="${TLS_HTTP_REDIRECT_PORT:-18080}"
tls_host="${TLS_HOST:-tls-check.biblioflow.test}"
https_port="${TLS_HTTPS_PORT:-18443}"
keep_on_fail="${TLS_KEEP_ON_FAIL:-0}"

work="$(mktemp -d "${TMPDIR:-/tmp}/biblioflow-tls-check.XXXXXX")"
cert_dir="$work/certs"
data_dir="$work/data"
env_file="$work/tls.env"
mkdir -p "$cert_dir" "$data_dir/library" "$data_dir/watch" "$data_dir/exports" "$data_dir/import"
chmod 700 "$work"

compose_cmd() {
  BF_INSTANCE="$instance" \
  COMPOSE_PROJECT_NAME="$instance" \
  FRONTEND_PORT="$gateway_port" \
  TLS_HTTPS_PORT="$https_port" \
  TLS_HTTP_REDIRECT_PORT="$http_redirect_port" \
  TLS_CERT_DIR="$cert_dir" \
  TLS_DATA_DIR="$data_dir" \
  TLS_ENV_FILE="$env_file" \
  docker compose \
    -f "$repo_root/docker-compose.yml" \
    -f "$repo_root/deploy/compose.tls-check.yml" \
    --env-file "$env_file" \
    "$@"
}

cleanup() {
  local rc=$?
  if [ "$rc" -ne 0 ] && [ "$keep_on_fail" = "1" ]; then
    printf ' ! keeping containers for debugging (TLS_KEEP_ON_FAIL=1); work=%s\n' "$work" >&2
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
user_email="tls-check@example.com"

umask 077
cat > "$env_file" <<EOF
POSTGRES_USER=biblioflow
POSTGRES_PASSWORD=$pg_pass
POSTGRES_DB=biblioflow
REDIS_PASSWORD=$redis_pass
JWT_SECRET=$jwt_secret
JWT_EXPIRE_MINUTES=60
CORS_ALLOWED_ORIGINS=https://$tls_host:$https_port,http://$tls_host:$gateway_port
ALLOW_REGISTRATION=false
ENABLE_DOCS=false
EMBEDDING_PROVIDER=none
LLM_PROVIDER=none
UPDATE_CHECK=false
BIND_ADDRESS=127.0.0.1
FRONTEND_PORT=$gateway_port
EOF

# 2. Generate a self-signed certificate for $tls_host + localhost + 127.0.0.1 (works on OpenSSL 3 and LibreSSL 3).
# Using a non-localhost hostname avoids the RFC 6265bis "localhost is potentially trustworthy" exception
# so curl enforces that Secure cookies are never sent over plain HTTP.
cat > "$cert_dir/openssl.cnf" <<EOF
[req]
distinguished_name = dn
x509_extensions = v3_req
prompt = no

[dn]
CN = $tls_host

[v3_req]
basicConstraints = critical, CA:TRUE, pathlen:0
keyUsage = critical, digitalSignature, keyEncipherment, keyCertSign
extendedKeyUsage = serverAuth
subjectAltName = DNS:$tls_host, DNS:localhost, IP:127.0.0.1
EOF

openssl req -x509 -newkey rsa:2048 -nodes \
  -keyout "$cert_dir/key.pem" \
  -out "$cert_dir/cert.pem" \
  -days 1 \
  -config "$cert_dir/openssl.cnf" \
  -extensions v3_req >/dev/null 2>&1
chmod 644 "$cert_dir/cert.pem" "$cert_dir/key.pem"

# 3. Write the TLS terminator Caddyfile.
cat > "$cert_dir/Caddyfile" <<EOF
{
	admin off
	auto_https off
	persist_config off
}

:8080 {
	handle /tls-healthz {
		respond "ok" 200
	}
	handle {
		redir https://$tls_host:$https_port{uri} 308
	}
}

:8443 {
	tls /certs/cert.pem /certs/key.pem
	reverse_proxy http://biblioflow-gateway:8082
}
EOF
chmod 644 "$cert_dir/Caddyfile"
ok "generated throwaway self-signed cert and TLS terminator config"

# 4. Bring up only the services needed for the gateway + TLS terminator path (no model download).
compose_cmd up -d --build --wait biblioflow-tls-terminator
ok "isolated stack healthy (instance=$instance, https=127.0.0.1:$https_port, http-redirect=127.0.0.1:$http_redirect_port, gateway-http=127.0.0.1:$gateway_port)"

# 5. Create a throwaway user via CLI (password passed via BF_PASSWORD envvar).
compose_cmd exec -T -e BF_PASSWORD="$user_pass" biblioflow-api python -m app.cli create-user \
  --email "$user_email" --display-name "TLS Check" >/dev/null
ok "created throwaway test user"

tls_curl() {
  curl -sS --cacert "$cert_dir/cert.pem" \
    --resolve "$tls_host:$https_port:127.0.0.1" \
    --resolve "$tls_host:$http_redirect_port:127.0.0.1" \
    --resolve "$tls_host:$gateway_port:127.0.0.1" \
    "$@"
}

# Helper: extract case-insensitive header value(s) from a header dump file.
header_lines() {
  local file="$1" name="$2"
  python3 - "$file" "$name" <<'PY'
import sys
path, target = sys.argv[1], sys.argv[2].lower()
for line in open(path, encoding="utf-8", errors="replace"):
    if ":" in line:
        k, v = line.split(":", 1)
        if k.strip().lower() == target:
            print(v.strip())
PY
}

https_base="https://$tls_host:$https_port"
http_redir_base="http://$tls_host:$http_redirect_port"
http_direct_base="http://$tls_host:$gateway_port"

# --- Check 1: HTTP-to-HTTPS redirect ---
code="$(tls_curl -D "$work/h1.txt" -o /dev/null -w '%{http_code}' "$http_redir_base/api/v1/healthz")"
[ "$code" = "308" ] || die "expected 308 from HTTP redirect listener, got $code"
loc="$(header_lines "$work/h1.txt" "location" | head -n 1)"
[ "$loc" = "$https_base/api/v1/healthz" ] || die "unexpected redirect Location: $loc"

code="$(tls_curl -L -D "$work/h1_follow.txt" -o /dev/null -w '%{http_code}' "$http_redir_base/api/v1/healthz")"
[ "$code" = "200" ] || die "following HTTP->HTTPS redirect expected 200, got $code"
ok "HTTP->HTTPS redirect returns 308 to $https_base and follows to 200"

# --- Check 2: HSTS & security headers over real TLS ---
code="$(tls_curl -D "$work/h2.txt" -o "$work/b2.json" -w '%{http_code}' "$https_base/api/v1/healthz")"
[ "$code" = "200" ] || die "HTTPS /api/v1/healthz expected 200, got $code"
hsts="$(header_lines "$work/h2.txt" "strict-transport-security" | head -n 1)"
[ "$hsts" = "max-age=31536000; includeSubDomains" ] || die "unexpected HSTS header over HTTPS: '$hsts'"
xcto="$(header_lines "$work/h2.txt" "x-content-type-options" | head -n 1)"
[ "$xcto" = "nosniff" ] || die "missing X-Content-Type-Options: nosniff (got '$xcto')"
xfo="$(header_lines "$work/h2.txt" "x-frame-options" | head -n 1)"
[ "$xfo" = "DENY" ] || die "missing X-Frame-Options: DENY (got '$xfo')"

code="$(tls_curl -o /dev/null -w '%{http_code}' "$https_base/login")"
[ "$code" = "200" ] || die "HTTPS /login expected 200, got $code"
ok "HTTPS serves HSTS ($hsts), security headers, and frontend /login (200)"

# --- Check 3: Direct HTTP gateway (:8080) omits HSTS & Secure and strips spoofed X-Forwarded-Proto ---
code="$(tls_curl -D "$work/h3.txt" -o /dev/null -w '%{http_code}' \
  -H "X-Forwarded-Proto: https" \
  "$http_direct_base/api/v1/healthz")"
[ "$code" = "200" ] || die "direct HTTP /api/v1/healthz expected 200, got $code"
http_hsts="$(header_lines "$work/h3.txt" "strict-transport-security")"
[ -z "$http_hsts" ] || die "direct HTTP must not emit HSTS even with spoofed X-Forwarded-Proto, got '$http_hsts'"

login_payload="$(python3 -c 'import json,sys; print(json.dumps({"email": sys.argv[1], "password": sys.argv[2]}))' "$user_email" "$user_pass")"
code="$(tls_curl -D "$work/h3_login.txt" -o /dev/null -w '%{http_code}' \
  -X POST -H "Content-Type: application/json" \
  -H "Origin: $http_direct_base" \
  -H "X-Forwarded-Proto: https" \
  --data-binary "$login_payload" \
  "$http_direct_base/api/v1/auth/login")"
[ "$code" = "200" ] || die "direct HTTP login expected 200, got $code"
http_sc="$(header_lines "$work/h3_login.txt" "set-cookie" | grep -i '^bf_session=' | head -n 1)"
[ -n "$http_sc" ] || die "direct HTTP login missing bf_session Set-Cookie"
python3 - "$http_sc" <<'PY'
import sys
attrs = [a.strip().lower() for a in sys.argv[1].split(";")[1:]]
assert "httponly" in attrs, f"missing HttpOnly: {attrs}"
assert "samesite=lax" in attrs, f"missing SameSite=lax: {attrs}"
assert "secure" not in attrs, f"unexpected Secure on plain HTTP: {attrs}"
PY
ok "direct HTTP gateway (:8080) omits HSTS and Secure cookie flag, ignoring spoofed X-Forwarded-Proto"

# --- Check 4: HTTPS login sets Secure + HttpOnly + SameSite=lax + HSTS ---
jar="$work/https-cookies.txt"
code="$(tls_curl -D "$work/h4.txt" -c "$jar" -o /dev/null -w '%{http_code}' \
  -X POST -H "Content-Type: application/json" \
  -H "Origin: $https_base" \
  --data-binary "$login_payload" \
  "$https_base/api/v1/auth/login")"
[ "$code" = "200" ] || die "HTTPS login expected 200, got $code"
h4_hsts="$(header_lines "$work/h4.txt" "strict-transport-security" | head -n 1)"
[ "$h4_hsts" = "max-age=31536000; includeSubDomains" ] || die "HTTPS login missing HSTS: '$h4_hsts'"
https_sc="$(header_lines "$work/h4.txt" "set-cookie" | grep -i '^bf_session=' | head -n 1)"
[ -n "$https_sc" ] || die "HTTPS login missing bf_session Set-Cookie"
python3 - "$https_sc" <<'PY'
import sys
attrs = [a.strip().lower() for a in sys.argv[1].split(";")[1:]]
assert "httponly" in attrs, f"missing HttpOnly: {attrs}"
assert "samesite=lax" in attrs, f"missing SameSite=lax: {attrs}"
assert "secure" in attrs, f"missing Secure over HTTPS: {attrs}"
PY
ok "HTTPS login sets bf_session with Secure, HttpOnly, SameSite=lax and HSTS"

# --- Check 5: Session persistence over HTTPS (read + CSRF-protected write) ---
code="$(tls_curl -b "$jar" -c "$jar" -o "$work/me.json" -w '%{http_code}' "$https_base/api/v1/auth/me")"
[ "$code" = "200" ] || die "HTTPS /auth/me with session cookie expected 200, got $code"
python3 - "$work/me.json" "$user_email" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
assert d.get("auth_method") == "session", f"expected session auth_method, got {d}"
assert d.get("user", {}).get("email") == sys.argv[2], f"unexpected user: {d}"
PY

code="$(tls_curl -b "$jar" -o "$work/light1.json" -w '%{http_code}' "$https_base/api/v1/papers/light")"
[ "$code" = "200" ] || die "HTTPS /papers/light expected 200, got $code"

code="$(tls_curl -b "$jar" -o "$work/created.json" -w '%{http_code}' \
  -X POST -H "Content-Type: application/json" \
  -H "Origin: $https_base" \
  --data-binary '{"title":"Real TLS Verification Paper","authors":[{"family":"Author","given":"Test"}],"year":2026}' \
  "$https_base/api/v1/papers/metadata-only")"
[ "$code" = "201" ] || die "HTTPS CSRF-protected POST /papers/metadata-only expected 201, got $code"

code="$(tls_curl -b "$jar" -o "$work/light2.json" -w '%{http_code}' "$https_base/api/v1/papers/light")"
[ "$code" = "200" ] || die "HTTPS /papers/light after create expected 200, got $code"
python3 - "$work/light2.json" <<'PY'
import json, sys
items = json.load(open(sys.argv[1]))
assert len(items) == 1 and items[0]["title"] == "Real TLS Verification Paper", f"unexpected items: {items}"
PY
ok "HTTPS session persists across /auth/me, /papers/light, and CSRF-checked POST"

# --- Check 6: Secure cookie is NOT sent over plain HTTP ---
python3 - "$jar" <<'PY'
import sys
found = False
for line in open(sys.argv[1], encoding="utf-8"):
    if line.startswith("#") and not line.startswith("#HttpOnly_"):
        continue
    parts = line.rstrip("\n").split("\t")
    if len(parts) >= 7 and parts[5] == "bf_session":
        assert parts[3] == "TRUE", f"expected Secure=TRUE in cookie jar, got {parts[3]}"
        found = True
assert found, "bf_session not found in cookie jar"
PY
code="$(tls_curl -b "$jar" -o /dev/null -w '%{http_code}' "$http_direct_base/api/v1/auth/me")"
[ "$code" = "401" ] || die "plain HTTP /auth/me must not receive Secure cookie (expected 401, got $code)"
ok "Secure cookie is marked TRUE in jar and not transmitted over plain HTTP (401)"

# --- Check 7: HTTPS logout clears cookie with Secure flag and invalidates session ---
code="$(tls_curl -D "$work/h7.txt" -b "$jar" -c "$jar" -o /dev/null -w '%{http_code}' \
  -X POST -H "Origin: $https_base" \
  "$https_base/api/v1/auth/logout")"
[ "$code" = "204" ] || die "HTTPS logout expected 204, got $code"
logout_sc="$(header_lines "$work/h7.txt" "set-cookie" | grep -i '^bf_session=' | head -n 1)"
[ -n "$logout_sc" ] || die "HTTPS logout missing bf_session deletion Set-Cookie"
python3 - "$logout_sc" <<'PY'
import sys
attrs = [a.strip().lower() for a in sys.argv[1].split(";")[1:]]
assert "max-age=0" in attrs, f"missing Max-Age=0: {attrs}"
assert "secure" in attrs, f"missing Secure on logout cookie deletion: {attrs}"
assert "httponly" in attrs, f"missing HttpOnly on logout: {attrs}"
assert "samesite=lax" in attrs, f"missing SameSite=lax on logout: {attrs}"
PY
code="$(tls_curl -b "$jar" -o /dev/null -w '%{http_code}' "$https_base/api/v1/auth/me")"
[ "$code" = "401" ] || die "HTTPS /auth/me after logout expected 401, got $code"
ok "HTTPS logout clears bf_session with Secure flag and invalidates session (401)"

printf '\nAll real-TLS checks passed.\n'
