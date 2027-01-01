#!/usr/bin/env bash
# Deploy a checkout (typically a dedicated production clone) at a given git ref.
#
#   scripts/deploy.sh               # deploy origin/main
#   scripts/deploy.sh v1.2.0        # deploy a tag / branch / commit (also how you roll back)
#
# Steps: refuse local changes -> fetch -> back up (scripts/backup.sh, if the stack is running)
#        -> check out the ref (detached) -> build -> `docker compose up -d --wait` -> health check
#        through the gateway. Database migrations run when the API container starts.
# The profiles to start (e.g. cloudflare) come from COMPOSE_PROFILES in .env.
# On failure, deploy the previous commit printed at the start if the database revision did not change.
# If a migration already ran, rolling back with deploy.sh alone fails ("Can't locate revision"): switch
# back to the previous commit with --no-start, restore the pre-deploy backup (scripts/restore.sh --yes),
# then start the stack.
set -euo pipefail

die() { printf ' ✗ %s\n' "$*" >&2; exit 1; }
ok()  { printf ' ✓ %s\n' "$*"; }

db_running() {
  docker compose ps --status running --services 2>/dev/null | grep -qx biblioflow-db
}

db_alembic_rev() {
  db_running || return 1
  local rev
  rev="$(docker compose exec -T biblioflow-db sh -c \
    'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -At -c "SELECT version_num FROM alembic_version ORDER BY version_num"' 2>/dev/null \
    | tr -d '\r' | paste -sd, -)" || return 1
  [ -n "$rev" ] || return 1
  printf '%s' "$rev"
}

fail_deploy() {
  local reason="$1"
  local rev_after=""
  local rev_after_ok=0
  if rev_after="$(db_alembic_rev)"; then
    rev_after_ok=1
  fi
  local snap_arg="${backup_snap:-<pre-deploy-backup>}"
  if [ "$rev_before_ok" -eq 1 ] && [ "$rev_after_ok" -eq 1 ]; then
    if [ "$rev_before" = "$rev_after" ]; then
      die "$reason. Database revision unchanged ($rev_after). Roll back: scripts/deploy.sh $before"
    fi
    die "$reason. Database migrated ($rev_before -> $rev_after); scripts/deploy.sh $before alone will fail (Can't locate revision). Roll back by restoring the pre-deploy backup: git checkout --detach $before && docker compose build && docker compose up -d --no-start && scripts/restore.sh --yes $snap_arg && docker compose up -d --wait"
  fi
  local rev_note
  if [ "$db_was_running" -eq 0 ]; then
    rev_note="database was not running before deploy (revision could not be compared)"
  else
    rev_note="could not read database revision before/after deploy"
  fi
  die "$reason ($rev_note). If a migration ran, scripts/deploy.sh $before alone will fail (Can't locate revision); restore the pre-deploy backup instead: git checkout --detach $before && docker compose build && docker compose up -d --no-start && scripts/restore.sh --yes $snap_arg && docker compose up -d --wait. Otherwise roll back with: scripts/deploy.sh $before"
}

cd "$(dirname "$0")/.."
[ -f .env ] || die ".env not found."
[ -z "$(git status --porcelain --untracked-files=no)" ] || die "the checkout has local changes; deploy from a clean clone."
ref="${1:-origin/main}"

git fetch --quiet --tags origin
target="$(git rev-parse --verify --quiet "${ref}^{commit}")" || die "unknown ref: $ref"
before="$(git rev-parse HEAD)"
ok "deploying $ref ($(git log -1 --format='%h %s' "$target")); previous: $(git log -1 --format=%h "$before")"

db_was_running=0
rev_before=""
rev_before_ok=0
backup_snap=""

if db_running; then
  db_was_running=1
  if rev_before="$(db_alembic_rev)"; then
    rev_before_ok=1
    ok "database revision before deploy: $rev_before"
  else
    ok "database running, but alembic revision could not be read before deploy"
  fi
  # Take the snapshot path from backup.sh's own " ✓ snapshot <path>" line: a same-second snapshot is
  # named <stamp>-NN, and another backup (e.g. cron) may land in BACKUP_DIR at the same time.
  backup_log="$(mktemp)"
  scripts/backup.sh | tee "$backup_log"
  backup_snap="$(sed -n 's/^ ✓ snapshot //p' "$backup_log" | tail -n 1)"
  rm -f "$backup_log"
else
  ok "stack not running: no backup taken"
fi

# umask 022 for the checkout only: under the caller's umask (e.g. 077) the files git rewrites would become
# 600 and unreadable for the containers' users (bind-mounted deploy/Caddyfile, db/init).
(umask 022 && git checkout --quiet --detach "$target")
docker compose build --quiet
docker compose up -d --wait --wait-timeout 300 || fail_deploy "services did not become healthy (docker compose ps / logs)"

port="$(sed -n 's/^FRONTEND_PORT=//p' .env | tail -1)"
curl -fsS "http://127.0.0.1:${port:-3000}/api/v1/readyz" >/dev/null || fail_deploy "readyz failed through the gateway"
ok "deployed $(git log -1 --format='%h' HEAD); $(docker compose ps --services --status running | wc -l | tr -d ' ') services running"
