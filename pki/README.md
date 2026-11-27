# pki/ - certificates and keys

Bash scripts that build the project PKI with `openssl`. They run on Linux
(WSL 2 Ubuntu). Everything is written to `pki/out/` (mode 700, private keys
mode 600), which is **gitignored** because it contains private keys.

## Quick start

```bash
pki/bootstrap.sh               # CA, server, svc, dev01, dev02, rogue01, signing key
```

All scripts are idempotent: running them again keeps existing files. Pass
`--force` to replace them (for the CA this makes every issued cert useless).

| Script | What it does |
|--------|--------------|
| `make_ca.sh [--force]` | Root CA (ECDSA P-256, 10 years, CN "SecureOTA Student CA"), empty `crl.pem`, `ca-db/` |
| `make_server_cert.sh [--force]` | `server.crt/.key`, CN "ota-server", serverAuth, 2 years, SANs from the contract. Extra SANs: `EXTRA_SANS="DNS:mypc,IP:192.168.1.20" pki/make_server_cert.sh --force` |
| `make_client_cert.sh <name> [--force]` | Client cert, CN = name, clientAuth, 2 years. `svc` -> `svc.crt/.key`; a device id -> `devices/<id>.crt/.key`. Names must match `^[a-z0-9]{3,16}$` |
| `revoke.sh <name>` | Revokes that client cert and regenerates `crl.pem`. **Restart the broker afterwards:** `docker compose restart broker` |
| `make_signing_key.sh [--force]` | Firmware signing key `signing.key` + `signing_pub.pem` (ECDSA P-256). Not part of the CA |
| `bootstrap.sh [--force]` | All of the above |
| `common.sh`, `openssl-ca.cnf` | Shared helpers and OpenSSL CA config used by the scripts |

## Files in pki/out/

| File | What it is | Where it goes |
|------|------------|---------------|
| `ca.crt` | CA certificate (public) | broker, server, svc, **every device** |
| `ca.key` | CA private key | **never leaves the laptop** |
| `server.crt`, `server.key` | Broker / HTTPS server identity | broker and update server only |
| `svc.crt`, `svc.key` | Service client identity (CN `svc`) | update server, dashboard, tests |
| `devices/<id>.crt`, `devices/<id>.key` | Device client identity (CN = id) | **only that device** |
| `crl.pem` | Revocation list | broker (and update server) |
| `signing.key` | Firmware/manifest signing private key | **never leaves the laptop**, never committed |
| `signing_pub.pem` | Signing public key | compiled into **every device's** firmware |
| `ca-db/` | `openssl ca` database (index.txt, serial, crlnumber, CSRs, copies of issued certs) | laptop only |

**Files for a device `<id>`:** `ca.crt`, `devices/<id>.crt`, `devices/<id>.key`, `signing_pub.pem`.

**Files that never leave the laptop:** `ca.key`, `signing.key` (and `ca-db/`).

## Re-issuing a revoked cert

`revoke.sh` is permanent for that cert. To give the same name a new one
(e.g. `rogue01` after the revocation test):

```bash
pki/make_client_cert.sh rogue01 --force   # new key + new serial, CN unchanged
```

The old serial stays in `crl.pem`, so the old cert remains refused. A new
cert does not need a broker restart; a revocation does.

## Notes

- `docker-compose.yml` mounts the whole `pki/out/` read-only into the broker
  container (so a regenerated `crl.pem` is picked up after a restart). The
  container runs as your own UID/GID (see `tools/write_env.sh`), so the
  mode-600 keys stay private: never `chmod` them world-readable.
