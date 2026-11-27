# otacommon/

Shared Python package used by the server, simulator and tests. It is the
Python version of `docs/contract.md`.

| File | Purpose |
|------|---------|
| `models.py` | `Manifest`, `Status`, `Telemetry` dataclasses with `to_json()` / `from_json()` and validation |
| `signing.py` | signing string, sign / verify manifests, SHA-256 of files, PEM key loading |
| `check.py` | `check_manifest()` - the device acceptance rules up to `downgrade` |
| `topics.py` | MQTT topic helpers and `DEVICE_ID_RE` |
| `tests/` | pytest suite (`python -m pytest otacommon`) |
