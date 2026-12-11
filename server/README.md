# server/ - update server + device registry

One process (`python -m server`) runs three things:

| Part | File | Listens on | Purpose |
|------|------|------------|---------|
| MQTT registry | `mqtt_registry.py` | connects to `MQTT_HOST:8883` as `svc` | subscribes `devices/+/status` and `devices/+/telemetry`, stores them in SQLite, publishes manifests |
| Firmware download | `fw_app.py` | `0.0.0.0:8443`, HTTPS | `GET /fw/<file>` from `DATA_DIR/fw/` |
| Admin API | `admin_app.py` | `127.0.0.1:8000`, HTTP | releases, pushes, devices, events |
| Dashboard (M7) | `dashboard.py`, `web/` | same app, `GET /`, `/devices/{id}`, `/releases`, `/events` | HTML pages that poll the admin API every 2 s; never talks to MQTT |

Other files: `config.py` (env vars), `db.py` (SQLite), `cli.py` (command line client), `tests/`.

Dashboard notes: templates in `web/templates/` (Jinja2, auto-escaped), plain JS + CSS in
`web/static/`, Chart.js 4.6.3 vendored in `web/static/vendor/` (MIT, works offline). Device
data is treated as hostile: JS writes only `textContent`, there are no inline scripts or
handlers, and pages send a `Content-Security-Policy` that allows only our own scripts.

## Run

```bash
docker compose up -d                     # broker first
python -m server                         # Ctrl+C to stop
PUBLIC_HOST=127.0.0.1 python -m server   # URLs for the Python simulator
PUBLIC_HOST=10.0.2.2  python -m server   # URLs for a QEMU guest
```

| Env var | Default | Meaning |
|---------|---------|---------|
| `PKI_DIR` | `pki/out` | certs and `signing.key` (relative paths are relative to the repo root) |
| `DATA_DIR` | `server/data` | `ota.db` (SQLite) and `fw/v<N>.bin` (gitignored) |
| `MQTT_HOST`, `MQTT_PORT` | `127.0.0.1`, `8883` | broker |
| `PUBLIC_HOST` | `192.168.137.1` | host written into manifest URLs. Must be in `server.crt` subjectAltName, checked at start-up |
| `HTTPS_PORT`, `ADMIN_PORT` | `8443`, `8000` | ports |
| `DEVICE_MODEL` | `esp32s3-sensor` | `device_model` in manifests |
| `FW_CLIENT_CERT` | `required` | `required`: port 8443 asks for a device cert signed by our CA (contract section 2). `none`: plain server-side TLS |

## CLI

```bash
python -m server.cli release build/firmware.bin --version 3 --note "first OTA"
python -m server.cli push --version 3 --target dev01        # or --target '*'
python -m server.cli releases
python -m server.cli devices
python -m server.cli events --device dev01 --limit 20
```

## Admin API (http://127.0.0.1:8000, interactive docs at /docs)

| Method + path | Body / query | Result |
|---------------|--------------|--------|
| `POST /api/releases` | multipart: `file`, `version` (int), `note` | 201 release row. Stored as `fw/v<version>.bin`. **409** if `version` <= latest, 422 if empty |
| `GET /api/releases` | | all releases, oldest first |
| `POST /api/push` | JSON `{"version": 3, "target": "dev01"}` | builds, signs and publishes the manifest to `devices/<target>/ota` (QoS 1, not retained); 404 unknown version, 422 bad target, 503 broker down |
| `GET /api/devices` | | every device seen: `id, fw_version, state, reason, update_id, last_seen, online, last_temp_c` |
| `GET /api/devices/{id}` | | one device (404 if unknown) |
| `GET /api/devices/{id}/telemetry` | `?limit=100` | newest first |
| `GET /api/events` | `?device_id=&update_id=&state=&limit=1000` | status log, newest first; `metrics` already parsed |
| `GET /api/events.csv` | same filters | the log as CSV for the report: `ts, time_utc, device_id, update_id, state, reason, verify_ms, download_ms, total_ms, bytes` |
| `GET /api/pushes` | `?device_id=&limit=200` | published manifests, newest first (`update_id, ts, device_id, version`); with `device_id` also pushes to `"*"` |
| `GET /api/health` | | `{"server": "ok", "mqtt_connected": true/false, "devices", "online", "releases", "pushes", "events"}` |

Push response: `{"update_id", "target", "topics", "signed", "replay", "manifest"}`.
`target: "*"` sends one manifest (with `"target": "*"`) to every device in the registry.

### Attack-only push fields (M8)

`POST /api/push` also accepts two fields that **normal operation never uses**.
They exist so the attack scripts can produce bad manifests through the real signing path:

- `url_override` - replaces the download URL. The manifest is still **signed**.
- `manifest_override` - a dict merged into the manifest (after the URL):
  - **without** a `"sig"` key: the result is **signed** (e.g. `{"device_model": "other"}`,
    `{"version": 1}`, `{"v": 2}`) - tests the device's model/target/downgrade/format checks.
  - **with** a `"sig"` key: published **exactly as given, not signed** - tests bad
    or replayed signatures. Re-sending an old manifest unchanged is a replay
    (`"replay": true`, the original `pushes` row is kept).

## Storage (`DATA_DIR/ota.db`)

All timestamps are Unix seconds (float).

| Table | One row per |
|-------|-------------|
| `releases` | uploaded firmware version |
| `devices` | device, mirroring its latest status (the last-will keeps the old `fw_version`) |
| `telemetry` | telemetry message |
| `events` | **status message** - the experiment log. Retained status replayed by the broker on reconnect is not logged twice |
| `pushes` | published manifest (`update_id`, time, target, version, exact JSON) |

Update timing for experiments: `pushes.ts` -> `events` rows with the same `update_id`
(`downloading` ... `updated`/`rejected`/`rolled_back`), plus the device-measured `metrics`.

## Tests

```bash
python -m pytest server/tests -v     # integration tests skip if PKI or broker are missing
```

## Notes

- Real boards on the hotspot reach the laptop at 192.168.137.1, i.e. Windows. Docker
  Desktop forwards 8883 automatically, but port **8443 runs inside WSL**; for real
  hardware enable WSL mirrored networking (`networkingMode=mirrored` in
  `%UserProfile%\.wslconfig`) or add a Windows port proxy for 8443.
- The HTTPS server does not check the CRL (uvicorn has no option for it); a revoked
  device is already locked out of MQTT, so it never receives a manifest.
