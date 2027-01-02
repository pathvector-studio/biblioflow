#!/usr/bin/env bash
# install.sh stops with a message that says what to start or fix when Docker is installed but the daemon is
# not running, or the user may not use its socket. A stub `docker` on PATH plays each case; nothing is cloned
# or started (the check runs before the source step).
#   scripts/check-install-docker-errors.sh
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

# stub <name> <docker info stderr>: a docker whose `compose version` works and whose `info` fails.
stub() {
  mkdir -p "$work/$1"
  cat > "$work/$1/docker" <<EOF
#!/usr/bin/env bash
case "\$1" in
  compose) echo "Docker Compose version v2.30.0"; exit 0 ;;
  info) printf '%s\n' "$2" >&2; exit 1 ;;
  *) echo "unexpected: docker \$*" >&2; exit 2 ;;
esac
EOF
  chmod +x "$work/$1/docker"
}

stub down 'Cannot connect to the Docker daemon at unix:///var/run/docker.sock. Is the docker daemon running?'
stub perm 'permission denied while trying to connect to the Docker daemon socket at unix:///var/run/docker.sock: Get "http://%2Fvar%2Frun%2Fdocker.sock/v1.47/info": dial unix /var/run/docker.sock: connect: permission denied'

fail=0
# expect <stub> <fixed string>...: install.sh exits non-zero, prints each string, and creates nothing.
expect() {
  local name="$1" out status=0 s
  shift
  out="$(PATH="$work/$name:$PATH" BIBLIOFLOW_DIR="$work/install-$name" BIBLIOFLOW_REPO="$work/no-repo" \
    bash "$root/install.sh" </dev/null 2>&1)" || status=$?
  if [ "$status" = 0 ]; then
    echo "FAIL [$name]: install.sh succeeded"; fail=1
  fi
  for s in "$@"; do
    if ! grep -qF -- "$s" <<<"$out"; then
      echo "FAIL [$name]: missing: $s"; fail=1
    fi
  done
  if [ -e "$work/install-$name" ]; then
    echo "FAIL [$name]: created $work/install-$name"; fail=1
  fi
  if [ "$fail" = 1 ]; then printf '%s\n' "--- output [$name] ---" "$out"; fi
}

expect down 'Cannot reach the Docker daemon' 'start Docker Desktop' 'sudo systemctl start docker' 'Check with: docker info' \
  'docker said: Cannot connect to the Docker daemon'
expect perm 'permission denied on the Docker socket' 'sudo usermod -aG docker' 'newgrp docker' 'check with: docker info'

if [ "$fail" = 0 ]; then echo "ok: install.sh explains a stopped daemon and a denied socket"; fi
exit "$fail"
