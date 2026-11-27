# broker/ - Mosquitto (MQTT over mutual TLS)

| File | Purpose |
|------|---------|
| `mosquitto.conf` | One listener on 8883: TLS >= 1.2, client cert required, CRL, cert CN used as username, no anonymous access, persistence, logs to stdout |
| `acl` | `svc` may read/write `devices/#`. A device may only write `devices/<own id>/telemetry` and `.../status`, and read `devices/<own id>/ota`. Everything else is denied |
| `data/` | Persistence file (`mosquitto.db`). Created by `tools/write_env.sh`, gitignored |

Run it from the repo root with `docker compose up -d` (see "Setup (WSL)" in
the root README). The container runs as your UID/GID from `.env` and sees:

| Host | Container | Mode |
|------|-----------|------|
| `broker/` | `/mosquitto/config` | read-only |
| `pki/out/` | `/mosquitto/certs` | read-only |
| `broker/data/` | `/mosquitto/data` | read-write |

Tests: `python -m pytest tests/test_broker.py` (and `-m slow` for revocation).
