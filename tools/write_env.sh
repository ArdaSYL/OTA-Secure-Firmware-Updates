#!/usr/bin/env bash
# Write .env with our UID/GID for docker-compose.yml and create the broker's
# data folder, so the broker container runs as us (it can then read the
# mode-600 keys in pki/out without making them world-readable).
# Usage: tools/write_env.sh      (run once, from anywhere)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

printf 'UID=%s\nGID=%s\n' "$(id -u)" "$(id -g)" > "$ROOT/.env"
mkdir -p "$ROOT/broker/data"
chmod 700 "$ROOT/broker/data"
# Mosquitto warns (and future versions refuse) if the ACL is world-readable.
chmod 600 "$ROOT/broker/acl"

echo "wrote $ROOT/.env: UID=$(id -u) GID=$(id -g)"
echo "broker data folder: $ROOT/broker/data"
