#!/usr/bin/env bash
# Check that the gateway's logs never carry credentials, so `docker compose logs biblioflow-gateway`
# can be pasted into a bug report.
#
# Runs deploy/Caddyfile in a throwaway container (no upstreams, so /api requests end in a 502 and also
# exercise the error log), sends requests with sentinel credentials on all three listeners and fails
# if any sentinel shows up in the logs. Needs only Docker; touches no running stack.
#
# Usage: scripts/check-gateway-log-redaction.sh
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd -P)"
image=$(awk '/^FROM caddy:/ {print $2; exit}' "$root/gateway/Dockerfile")
[ -n "$image" ] || { echo "check-gateway-log-redaction: no caddy image in gateway/Dockerfile" >&2; exit 2; }
name="bf-gateway-log-check-$$"
trap 'docker rm -f "$name" >/dev/null 2>&1 || true' EXIT

docker run -d --name "$name" -v "$root/deploy/Caddyfile:/etc/caddy/Caddyfile:ro" "$image" >/dev/null
docker exec "$name" sh -c '
  for _ in $(seq 1 20); do wget -q -O /dev/null http://127.0.0.1:8080/gateway-healthz && break; sleep 0.5; done
  for port in 8080 8081 8082; do
    for path in /api/v1/papers/light /library; do
      wget -q -O /dev/null \
        --header "Authorization: Bearer bf_pat_SENTINEL1" \
        --header "Cookie: bf_session=SENTINEL2" \
        --header "Cf-Access-Client-Secret: SENTINEL3" \
        --header "Cf-Access-Jwt-Assertion: SENTINEL4" \
        --header "Cf-Access-Client-Id: visible-client-id" \
        "http://127.0.0.1:$port$path" 2>/dev/null || true
    done
  done'
sleep 1
logs=$(docker logs "$name" 2>&1)

grep -q '"/api/v1/papers/light"' <<<"$logs" || { echo "check-gateway-log-redaction: no access log line was written" >&2; exit 1; }
grep -q '"http.log.error' <<<"$logs" || { echo "check-gateway-log-redaction: no error log line was written" >&2; exit 1; }
grep -q 'visible-client-id' <<<"$logs" || { echo "check-gateway-log-redaction: headers are not logged at all (filter too broad?)" >&2; exit 1; }
if leaked=$(grep -o 'SENTINEL[0-9]' <<<"$logs" | sort -u | tr '\n' ' ') && [ -n "$leaked" ]; then
  echo "check-gateway-log-redaction: credentials reached the gateway logs: $leaked" >&2
  exit 1
fi
echo "check-gateway-log-redaction: ok (access and error logs carry no credentials)"
