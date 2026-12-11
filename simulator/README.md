# simulator/ - Python fake device (M3)

A fake ESP32-S3 that follows `docs/contract.md` exactly, so the server, dashboard
and attack scripts can be built and tested without hardware. **It is also the
reference for the firmware:** whatever the simulator does, the ESP32 must do too.
It uses `otacommon` for parsing, `check_manifest`, hashing and topic names.

## Run

```bash
docker compose up -d                                   # broker
PUBLIC_HOST=127.0.0.1 python -m server                 # server; manifest URLs on 127.0.0.1
python -m simulator --id dev01 --version 1             # Ctrl+C: publishes "offline" and stops
```

| Option | Default | Meaning |
|--------|---------|---------|
| `--id` | (required) | device id = certificate CN |
| `--version` | `1` | firmware version of a **new** device only; afterwards the fake flash decides |
| `--broker`, `--port` | `127.0.0.1`, `8883` | broker |
| `--pki` | `pki/out` | uses `ca.crt`, `devices/<id>.crt/.key`, `signing_pub.pem` |
| `--cert`, `--key` | | other client cert/key (rogue tests, e.g. a revoked `rogue01`) |
| `--interval` | `5` | seconds between telemetry messages |
| `--fail-selftest` | off | every newly installed firmware fails its self-test -> rollback |
| `--slow-download KBPS` | off | throttle downloads to KBPS KiB/s |
| `--state-dir` | `simulator/state` | fake flash folder |

Many devices: `python -m simulator.run_many --count 10 [--make-certs] [-- --interval 2]`
starts dev01..dev10 as subprocesses (`--make-certs` creates missing device certs).

Try an update:

```bash
python -m server.cli release v2.bin --version 2
python -m server.cli push --version 2 --target dev01     # -> updated, now v2
python -m server.cli push --version 1 --target dev01     # -> rejected / downgrade
python -m server.cli events --device dev01
```

## Files

| File | What |
|------|------|
| `device.py` | **the device algorithm**, no networking: status/telemetry, OTA steps, self-test |
| `flash.py` | fake A/B flash in `state/<id>/state.json` + `state/<id>/ota_N.bin` |
| `download.py` | HTTPS download with mutual TLS (CA check + device cert), optional throttle |
| `mqtt_link.py` | paho-mqtt 2.x over mutual TLS, last-will, reconnects |
| `runner.py` | one device's life: boot, self-test, telemetry loop, updates, reboots |
| `__main__.py`, `run_many.py` | command line |
| `tests/` | unit tests (fake MQTT + fake download), real HTTPS tests, one end-to-end test |

## State machine (mirror this in C)

```
                 manifest on devices/<id>/ota
                 (ignored and logged while another update runs)
                             |
                             v
   +------------- check, in contract order (NO status before this) -------------+
   | parse / fields / types, v == 1 ......... malformed                        |
   | signature (signing_pub.pem) ............ bad_signature                    |
   | device_model ........................... bad_model                        |
   | target is own id or "*" ................ wrong_target                     |
   | version > running version .............. downgrade                        |
   +----------------------------------------------------------------------------+
        | ok                                   | fail -> rejected (reason above)
        v
   downloading ---- HTTP/TLS error ------> failed       (download_failed)
        |  hash while streaming;
        |  more bytes than "size" -> stop at once -> rejected (size_mismatch)
        v
   verifying ------ size != size ---------> rejected     (size_mismatch)
        |    ------ sha256 != sha256 -----> rejected     (hash_mismatch)
        v
   installing       write inactive slot, boot it next, save update in NVS
        |
        v
   rebooting        (still the OLD version in fw_version) -> clean disconnect, restart
        |
        v
   BOOT with pending_verify -> connect -> "online" (new version)
        |   self-test within 60 s: network + MQTT connected + one sensor value
        |
        +-- pass --> mark slot valid ---------------> updated     (new version)
        |
        +-- fail --> back to old slot, restart
                     BOOT old firmware -> "online" -> rolled_back (selftest_failed, old version)
```

Every status after the check carries the manifest's `update_id`; a malformed
manifest still echoes its `update_id` if one can be read. Statuses are QoS 1 and
retained. The final status (`updated`, `rejected`, `failed`, `rolled_back`, and
also `rebooting`) carries `metrics`:

| Metric | Measured from / to |
|--------|--------------------|
| `verify_ms` | manifest check + final size/hash check |
| `download_ms` | first request to last byte |
| `bytes` | bytes received |
| `total_ms` | manifest received -> final status; across the reboot via the saved start time |

On every (re)connect the device publishes `online` with its running version, then
subscribes to its OTA topic. The last-will is `{"id": "<id>", "state": "offline"}`
(retained). A clean stop (Ctrl+C) sends that same message itself, because a clean
disconnect does not trigger the last-will.

## Fake flash: `state/<id>/state.json`

```json
{"slots": {"ota_0": {"version": 1}, "ota_1": {"version": 2}},
 "running": "ota_1", "pending_verify": false, "pending_update_id": null,
 "previous_slot": null, "pending_started_at": null, "pending_metrics": null, "rolled_back": null}
```

The first five keys are the slots and otadata. The rest are what the firmware
keeps in NVS across the reboot: the slot to roll back to, the start time and the
metrics for `total_ms`, and the update to report as `rolled_back`. Delete the
folder to start a device fresh.

## Tests

```bash
python -m pytest simulator/tests -v
```

`test_device.py` covers the valid update, each rejection reason (the
`docs/test-vectors/` cases for dev01 at v2, plus freshly signed manifests),
download overflow and errors, self-test failure -> `rolled_back`, ignoring a second
manifest, and state across restarts. `test_download.py` runs real mutual-TLS
downloads against the server's firmware app. `test_e2e.py` needs the broker and
`PUBLIC_HOST=127.0.0.1 python -m server`: it uploads the next release version to
the real server, pushes it to dev01 and waits for `updated` (stop any other dev01
simulator first).
