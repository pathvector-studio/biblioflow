# syntax=docker/dockerfile:1
# The gateway (biblioflow-gateway): the stock Caddy image plus the base system's security updates, so a fix in
# Alpine (zlib, OpenSSL, ...) does not wait for the next caddy tag (image scan in CI). Nothing else changes:
# the Caddyfile is mounted at /etc/caddy/Caddyfile and the user, read-only root and capabilities come from
# docker-compose.yml.
FROM caddy:2.11.9-alpine

# /usr/bin/caddy is not an apk package, so this keeps its file capability (cap_net_bind_service=p) that the
# compose cap_add relies on; check with getcap when changing this file.
RUN apk upgrade --no-cache
