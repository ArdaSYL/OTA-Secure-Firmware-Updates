# Secure OTA Firmware Updates for ESP32-S3 with Mutual TLS

University IoT project. ESP32-S3 sensor devices receive firmware updates
over the air. Every connection uses **mutual TLS** (both sides present a
certificate signed by our own CA), and every update is described by a
**signed manifest** (ECDSA P-256) that the device checks before it
downloads, verifies and installs the new image. A failed self-test after
an update rolls the device back to the old firmware.

The single source of truth for how the pieces talk to each other is
**[docs/contract.md](docs/contract.md)**. Read it before writing code.

## Team

| Person | Area |
|--------|------|
| A | ESP32 firmware (C, ESP-IDF via PlatformIO) |
| B | Laptop services (Python: PKI scripts, broker config, update server, dashboard, simulator) |

## Modules

| Module | What | Owner | Folder | Status |
|--------|------|-------|--------|--------|
| M0 | Shared foundation: contract, `otacommon` package, test vectors | A + B | `docs/`, `otacommon/`, `tools/` | done |
| M1 | PKI: CA, server/svc/device certs, CRL, manifest signing key | B | `pki/` | done |
| M2 | MQTT broker (Mosquitto, TLS + client certs, ACLs) | B | `broker/`, `docker-compose.yml` | done |
| M3 | Python fake device (simulator) | B | `simulator/` | done |
| M4 | Update server + device registry: HTTPS firmware download, admin API, manifest publishing | B | `server/` | done |
| M5 | ESP32 firmware: skeleton + mTLS MQTT (telemetry, status, last will, manifests in) | A | `firmware/` | done (QEMU + both boards) |
| M6 | ESP32 firmware: OTA (verify manifest, download, install, self-test, rollback) | A | `firmware/` | done in QEMU (unit + end-to-end), boards not yet |
| M7 | Dashboard + admin API | B | `server/` | done |
| M8 | Attack tests and measurement experiments | A + B | `tests/attacks/`, `tests/experiments/` | scripts done (simulator + QEMU), boards not yet |

## Setup (WSL)

The project runs inside **WSL 2 Ubuntu** (24.04), in `~/secure-ota`. Run every
command below in the Ubuntu shell from the repo root. Keep the repo on the
Linux filesystem (not under `/mnt/c`), otherwise file permissions do not work.

**1. Packages**

```bash
sudo apt update
sudo apt install -y git openssl python3-venv mosquitto-clients
```

**2. Docker** - use *one* of these:

- **Docker Desktop for Windows** with WSL integration: Docker Desktop ->
  Settings -> Resources -> WSL integration -> enable **Ubuntu** -> Apply & restart.
- **Docker inside Ubuntu**: `sudo apt install -y docker.io docker-compose-v2`,
  then `sudo usermod -aG docker $USER` and `wsl --shutdown` (from Windows) to
  apply the new group.

Check it with `docker compose version`.

**3. Python**

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

**4. PKI and broker** (first time)

```bash
pki/bootstrap.sh          # CA, certs, signing key in pki/out/ (re-running keeps them)
tools/write_env.sh        # writes .env (your UID/GID) and creates broker/data/
docker compose up -d      # start the broker on port 8883
docker compose logs broker
```

The broker container runs as **your** user (`user: ${UID}:${GID}` from `.env`),
so it can read the mode-600 keys in `pki/out/` and write its persistence file
to `broker/data/`. Never make the keys world-readable to "fix" permissions.

**Start / stop**

```bash
docker compose up -d      # start (it also restarts by itself after a reboot)
docker compose down       # stop
```

**After revoking a cert** the broker must be restarted, because it reads
`pki/out/crl.pem` only when it starts:

```bash
pki/revoke.sh rogue01
docker compose restart broker
```

To give a revoked name a fresh cert later: `pki/make_client_cert.sh rogue01 --force`
(new key and serial; the old serial stays revoked in the CRL). A new cert needs
no broker restart; only revocations do.

## How to run each module

**M0 - shared foundation**

```bash
# run the unit tests (slow tests such as broker revocation need: -m slow)
python -m pytest

# regenerate the test vectors in docs/test-vectors/ (signatures change every run)
python tools/gen_test_vectors.py
```

**M1 - PKI** (details in [pki/README.md](pki/README.md))

```bash
pki/bootstrap.sh                      # creates everything in pki/out/ (kept on re-run)
pki/make_client_cert.sh dev03         # one more device
```

**M2 - broker** (details in [broker/README.md](broker/README.md))

```bash
docker compose up -d                  # start Mosquitto on port 8883
docker compose logs -f broker         # connect / disconnect log
python -m pytest tests/test_broker.py           # mTLS + ACL tests (skipped if the broker is down)
python -m pytest tests/test_broker.py -m slow   # revocation test: revokes rogue01, restarts broker
docker compose down                   # stop it
```

**M3 - simulator** (details and the device state machine in [simulator/README.md](simulator/README.md))

```bash
docker compose up -d                                  # broker
PUBLIC_HOST=127.0.0.1 python -m server                # server, URLs the simulator can reach
python -m simulator --id dev01 --version 1            # one fake device (Ctrl+C = offline)
python -m simulator --id dev02 --version 1 --fail-selftest    # every update rolls back
python -m simulator.run_many --count 5 --make-certs   # dev01..dev05 for load tests
python -m pytest simulator/tests                      # unit tests; e2e test needs broker + server
```

Fake flash lives in `simulator/state/<id>/state.json` (gitignored); delete the folder to
start a device fresh at `--version`.

**Update server + device registry** (details, endpoints and env vars in [server/README.md](server/README.md))

```bash
docker compose up -d                                  # broker first
python -m server                                      # registry + https://0.0.0.0:8443 + http://127.0.0.1:8000
PUBLIC_HOST=127.0.0.1 python -m server                # manifest URLs for the simulator (10.0.2.2 for QEMU)

python -m server.cli release firmware.bin --version 3 --note "first OTA"
python -m server.cli push --version 3 --target dev01
python -m server.cli devices
python -m server.cli events --device dev01
python -m pytest server/tests                         # unit tests + integration (needs the broker)
```

**M7 - dashboard:** open **http://127.0.0.1:8000/** while `python -m server` runs (walkthrough below).

| Page | Shows |
|------|-------|
| `/` Devices | every device: online dot, firmware, state badge, reason, last temperature, last seen. Click a row for its page |
| `/devices/<id>` | live state, temperature chart (last 200 readings), update timeline per `update_id` with each step's time and metrics, **Push update** form |
| `/releases` | releases + upload form (a non-increasing version shows the server's 409 message) |
| `/events` | raw status log with device/state filters and **Download CSV** (`/api/events.csv`) for the report |

Badges: green = online/updated, blue = in progress, red = rejected/failed, orange = rolled_back,
grey = offline. The top-right light is green when the server is connected to the broker
(`GET /api/health`). Pages poll the API every 2 s; Chart.js is vendored, so it works on the
hotspot without internet. `python -m pytest server/tests/test_dashboard.py` tests it.

## Demo walkthrough

Three terminals in the repo root (Ubuntu, `source .venv/bin/activate` in each):

```bash
docker compose up -d                                   # 1: broker (already running after a reboot)
PUBLIC_HOST=127.0.0.1 python -m server                 # 1: server + dashboard
python -m simulator --id dev01 --version 1             # 2: first device
python -m simulator --id dev02 --version 1             # 3: second device
```

Open **http://127.0.0.1:8000/** (a browser on Windows works too) and show:

1. **Devices:** dev01 and dev02 online at v1, temperatures updating, green light top right.
2. **Releases:** upload two firmware files as v1 and v2 (any file works with the simulator,
   e.g. `head -c 300000 /dev/urandom > v1.bin`). Upload v2 again: the page shows
   *"version must be greater than the latest release (2)"* - the server refuses non-increasing versions.
3. **Device dev01 -> Push update v2:** the timeline fills in live:
   downloading -> verifying -> installing -> rebooting -> **updated**, with times and metrics
   (verify / download / total ms, bytes). The header now says v2. dev02 is untouched.
4. **Push v1 to dev01 (downgrade):** a red card, **rejected - downgrade**, still v2.
5. **Rollback:** stop dev01 (Ctrl+C), start it again with `--fail-selftest`, upload v3 and push
   it: installing -> rebooting -> an orange **rolled_back - selftest_failed**, still v2.
6. **Events:** filter by device/state, then **Download CSV** - the log the experiments use.
7. **Broker down (optional):** `docker compose stop broker` -> the light turns red and devices
   go offline; `docker compose start broker` -> everything reconnects by itself within ~30 s
   (paho's reconnect back-off).

To start the demo from scratch: stop everything, then `rm -rf server/data simulator/state`.

**M5 / M6 - firmware:** see [firmware/README.md](firmware/README.md). In QEMU (no board needed):

```bash
firmware/tools/provision.sh dev01   # copy dev01's certs from pki/out (once)
firmware/tools/run_qemu.sh          # build, boot; quit with Ctrl-A then X, then Ctrl-C
firmware/test/run_tests.sh          # M6: manifest checks against docs/test-vectors, in QEMU
firmware/tools/build_release.sh 2 --upload   # M6: release image; server with PUBLIC_HOST=10.0.2.2 for QEMU
```

On the board: `cd firmware && pio run -e esp32s3 -t upload` (Wi-Fi settings in `firmware/secrets.ini`).

**M8 - attacks / experiments:** see [docs/experiments.md](docs/experiments.md). With the broker and
`PUBLIC_HOST=127.0.0.1 python -m server` running (best with its own `DATA_DIR`, see there):

```bash
python tests/attacks/run_all.py              # A1-A10 against a simulator it starts itself
python tests/experiments/detection_rate.py   # and success_rate, rollback_time, update_time_vs_size, tls_overhead
python tests/experiments/plot.py             # results/*.csv -> results/plots/
```

## Repository layout

```
docs/          contract.md, test-vectors/
otacommon/     shared Python package (models, signing, checks, topics) + tests
tools/         helper scripts (gen_test_vectors.py, write_env.sh)
pki/           openssl scripts; pki/out/ holds keys and is gitignored
broker/        Mosquitto config + ACL (docker-compose.yml at the root)
server/        update server + device registry (python -m server); dashboard in server/web/
simulator/     Python fake device (python -m simulator)
firmware/      ESP32-S3 firmware, PlatformIO + ESP-IDF; runs in QEMU (firmware/tools/run_qemu.sh)
tests/         attacks/ (A1-A10), experiments/ (measurements + plots), common.py
```
