#!/usr/bin/env bash
# For an isolated Linux runner. Never connect to a deployment host.
set -euo pipefail
export TEST_ARCH TEST_SSH_USER TEST_TARGET TEST_DATA TEST_REGISTRY_PASSWORD
TEST_ARCH=$(uname -m)
case "$TEST_ARCH" in
  aarch64) TEST_ARCH=arm64 ;;
  x86_64) TEST_ARCH=amd64 ;;
  *) exit 1 ;;
esac
if [[ ${GITHUB_ACTIONS:-} == true ]]; then
  test "$TEST_ARCH" = arm64
fi
test -S /var/run/docker.sock
export DOCKER_HOST=unix:///var/run/docker.sock
unset DOCKER_CONTEXT SSH_AUTH_SOCK
# Kamal uses global names on the target. Leave any existing installation alone.
for object in 'container kamal-proxy' 'network kamal' 'volume kamal-proxy-config' 'container yoomly-registry' 'container yoomly-writer'; do
  read -r kind name <<< "$object"
  if docker "$kind" inspect "$name" >/dev/null 2>&1; then
    echo "Already in use: $name" >&2
    exit 1
  fi
done
test -z "$(docker ps -aq --filter label=service=yoomly-rehearsal)"
test -z "$(docker image ls -q --filter label=service=yoomly-rehearsal)"

TEST_TARGET=$(mktemp -d "$HOME/yoomly.XXXXXX")
TEST_SSH_USER=$(id -un)
TEST_DATA=$TEST_TARGET/data
TEST_REGISTRY_PASSWORD=$(openssl rand -hex 16)
first_image=127.0.0.1:5297/rehearsal/yoomly:first
export HOME=$TEST_TARGET
mkdir -m 0700 "$HOME/.ssh"
mkdir -m 0755 "$TEST_TARGET/rejected"
# Only the disposable test key may open this loopback SSH session.
ssh-keygen -q -t ed25519 -N '' -f "$TEST_TARGET/client"
ssh-keygen -q -t ed25519 -N '' -f "$TEST_TARGET/host"
echo "[127.0.0.1]:27529 $(cat "$TEST_TARGET/host.pub")" > "$HOME/.ssh/known_hosts"
cat > "$TEST_TARGET/sshd_config" <<EOF
Port 27529
ListenAddress 127.0.0.1
HostKey $TEST_TARGET/host
PidFile $TEST_TARGET/sshd.pid
AuthorizedKeysFile $TEST_TARGET/client.pub
AuthenticationMethods publickey
PasswordAuthentication no
KbdInteractiveAuthentication no
AllowUsers $TEST_SSH_USER
DisableForwarding yes
ForceCommand cd "$TEST_TARGET" && export HOME="$TEST_TARGET" && /bin/sh -c "\$SSH_ORIGINAL_COMMAND"
EOF

cleanup() {
  local outcome=$?
  set +e
  if [[ $outcome != 0 ]]; then tail -n 15 "$TEST_TARGET/log"; fi
  if [[ -f $TEST_TARGET/sshd.pid ]]; then kill "$(cat "$TEST_TARGET/sshd.pid")"; fi
  docker ps -aq --filter label=service=yoomly-rehearsal | xargs -r docker rm -f
  docker rm -fv yoomly-writer kamal-proxy yoomly-registry >/dev/null 2>&1
  docker network rm kamal >/dev/null 2>&1
  docker volume rm kamal-proxy-config >/dev/null 2>&1
  # Return the private test directories to the runner for cleanup.
  for directory in "$TEST_DATA" "$TEST_TARGET/rejected"; do
    if [[ -d $directory && ! -w $directory ]]; then
      docker run --rm --network none -v "$directory:/data" "$first_image" \
        chown "$(id -u):$(id -g)" /data
    fi
  done
  docker image ls --filter label=service=yoomly-rehearsal --format '{{.Repository}}:{{.Tag}}' |
    grep '^127.0.0.1:5297/rehearsal/yoomly:' | xargs -r docker image rm >/dev/null
  rm -rf "$TEST_TARGET"
}
trap cleanup EXIT
/usr/sbin/sshd -f "$TEST_TARGET/sshd_config" -E "$TEST_TARGET/log" || { cat "$TEST_TARGET/log"; exit 1; }
docker run -d --name yoomly-registry -p 127.0.0.1:5297:5000 registry:3
# Docker can accept and reset a connection before the registry starts serving.
curl -fsS --retry 10 --retry-all-errors --retry-delay 1 --max-time 3 http://127.0.0.1:5297/v2/
version=$(python3 -c 'import tomllib; print(tomllib.load(open("pyproject.toml", "rb"))["project"]["version"])')
deploy() {
  YOOMLY_REVISION="$1" kamal deploy -d rehearsal --version "$1"
}

verify() {
  local container
  test "$(YOOMLY_REVISION="$1" kamal app version -q -d rehearsal)" = "$1"
  container=$(docker ps -q --filter label=service=yoomly-rehearsal)
  test "$(docker inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$container")" = "$1"
  test "$(docker image inspect -f '{{.Architecture}}' "127.0.0.1:5297/rehearsal/yoomly:$1")" = "$TEST_ARCH"
  curl -fsS --retry 8 --retry-all-errors --retry-delay 1 -H 'Host: yoomly.test' http://127.0.0.1:18097/health
  docker exec --user 10001:10001 -i "$container" python - "$version" "$2" "${3:-check}" < .github/scripts/check-rollout.py
}

# Start with no host directory or database, just like the first production deploy.
test ! -e "$TEST_DATA"
deploy first
verify first 0 exercise
if docker run --rm --network none "$first_image" > "$TEST_TARGET/unmounted.log" 2>&1; then
  echo "Started without a persistent mount" >&2
  exit 1
fi
grep -F 'Mount the persistent count directory' "$TEST_TARGET/unmounted.log"
docker restart "$(docker ps -q --filter label=service=yoomly-rehearsal)"
verify first 6
YOOMLY_REVISION=first kamal redeploy -d rehearsal --version first
verify first 6
# Keep the previous revision writing to the same volume across the upgrade.
docker run -d --name yoomly-writer --network kamal --label service=yoomly-writer \
  -v "$TEST_DATA:/data" "$first_image"
deploy second
verify second 6 overlap
docker stop --timeout 5 yoomly-writer
test "$(docker inspect -f '{{.State.ExitCode}}' yoomly-writer)" = 0
docker rm yoomly-writer

reject_replacement() {
  local log="$TEST_TARGET/$1.log"
  if TEST_DATA="$TEST_TARGET/rejected" deploy "$1" > "$log" 2>&1; then
    echo "Expected $1 to fail readiness" >&2
    exit 1
  fi
  grep -F "$2" "$log" || { cat "$log"; exit 1; }
  verify second 14
}

# A leftover WAL without its database is not a fresh installation.
touch "$TEST_TARGET/rejected/counts.sqlite3-wal"
reject_replacement missing 'Missing counts.sqlite3 in a nonempty data directory'
rm "$TEST_TARGET/rejected/counts.sqlite3-wal"
# The directory stays writable. SQLite may open an existing file read-only.
docker run --rm --network none -i -v "$TEST_TARGET/rejected:/data" "$first_image" python - <<'PY'
import os
from pathlib import Path
from yoomly.hosted import DailyCounts

path = Path("/data/counts.sqlite3")
DailyCounts(path).close()
path.chmod(0o444)
os.chown(path.parent, 10001, 10001)
PY
reject_replacement readonly 'attempt to write a readonly database'
YOOMLY_REVISION=first kamal rollback first -d rehearsal
verify first 14 exercise
verify first 20
echo "Verified $TEST_ARCH deployment, restart, overlap, failed replacement and rollback."
