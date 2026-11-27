# Interface Contract (v1)

This document is the agreement between the ESP32 firmware (Person A) and the
laptop services (Person B). If code and this document disagree, the code is
wrong. Change this file only when both people agree.

The Python reference implementation is the `otacommon` package; test vectors
live in `docs/test-vectors/`.

---

## 1. Hosts

| Who connects | Address of the laptop / server |
|--------------|--------------------------------|
| Real ESP32 on the laptop hotspot | `192.168.137.1` |
| QEMU guest | `10.0.2.2` |
| Local tests on the laptop | `127.0.0.1` / `localhost` |

The server TLS certificate **must** list all four in `subjectAltName`:
`IP:192.168.137.1`, `IP:10.0.2.2`, `IP:127.0.0.1`, `DNS:localhost`.

## 2. Ports

| Port | Protocol | Purpose | Notes |
|------|----------|---------|-------|
| 8883 | MQTT over TLS | Broker | Client certificates required (mutual TLS) |
| 8443 | HTTPS | Firmware download | TLS, client certificates |
| 8000 | HTTP | Dashboard + admin API | Bound to `127.0.0.1` only |

## 3. Identities

| Identity | Certificate CN | Used by |
|----------|----------------|---------|
| Device | the device id, e.g. `dev01`, `dev02` | ESP32 / simulator |
| Rogue device | `rogue01` | attack tests |
| Service | `svc` | update server, dashboard, tests |

- Device ids must match `^[a-z0-9]{3,16}$`.
- Device model string: `esp32s3-sensor`.

## 4. PKI file names

All in `pki/out/` (gitignored, never committed):

| File | Contents |
|------|----------|
| `ca.crt`, `ca.key` | Root CA certificate and key |
| `server.crt`, `server.key` | Broker / HTTPS server certificate (SANs above) |
| `svc.crt`, `svc.key` | Service client certificate (CN = `svc`) |
| `devices/<id>.crt`, `devices/<id>.key` | Device client certificate (CN = id) |
| `crl.pem` | Certificate revocation list |
| `signing.key` | Manifest signing key, ECDSA P-256 private key |
| `signing_pub.pem` | Manifest signing public key (compiled into firmware) |

## 5. MQTT topics

| Topic | Publisher | QoS | Retained | Payload |
|-------|-----------|-----|----------|---------|
| `devices/<id>/telemetry` | device | 0 | no | Telemetry JSON |
| `devices/<id>/status` | device | 1 | **yes** | Status JSON (also the last-will) |
| `devices/<id>/ota` | `svc` | 1 | **no** | Manifest JSON |

## 6. Telemetry JSON

```json
{"id": "dev01", "seq": 42, "uptime_ms": 123456, "temp_c": 23.5, "fw_version": 2}
```

| Field | Type |
|-------|------|
| `id` | string |
| `seq` | int |
| `uptime_ms` | int |
| `temp_c` | float |
| `fw_version` | int |

## 7. Status JSON

```json
{"id": "dev01", "fw_version": 3, "state": "updated", "reason": null,
 "update_id": "8f1c...", "uptime_ms": 5120,
 "metrics": {"verify_ms": 12, "download_ms": 840, "total_ms": 3900, "bytes": 4096}}
```

| Field | Type |
|-------|------|
| `id` | string |
| `fw_version` | int |
| `state` | string, one of the states below |
| `reason` | string or null (set when state is `rejected` or `failed`, and `selftest_failed` with `rolled_back`) |
| `update_id` | string or null |
| `uptime_ms` | int |
| `metrics` | object or null (optional) |

**States:** `online`, `offline`, `downloading`, `verifying`, `installing`,
`rebooting`, `updated`, `rejected`, `rolled_back`, `failed`.

**Reasons:** `malformed`, `bad_signature`, `bad_model`, `wrong_target`,
`downgrade`, `size_mismatch`, `hash_mismatch`, `download_failed`,
`selftest_failed`.

**Metrics (optional):** `{"verify_ms": int, "download_ms": int, "total_ms": int, "bytes": int}`.

**Last-will payload** (retained, on `devices/<id>/status`):

```json
{"id": "<id>", "state": "offline"}
```

## 8. Manifest JSON

```json
{"v": 1, "update_id": "<uuid4>", "device_model": "esp32s3-sensor",
 "target": "dev01", "version": 3, "url": "https://192.168.137.1:8443/fw/3.bin",
 "size": 4096, "sha256": "<64 lowercase hex>", "sig": "<base64>"}
```

| Field | Type | Meaning |
|-------|------|---------|
| `v` | int | Manifest format version, must be `1` |
| `update_id` | string | uuid4 |
| `device_model` | string | must equal the device's model |
| `target` | string | a device id, or `"*"` for all devices |
| `version` | int | new firmware version |
| `url` | string | `https://...` download URL |
| `size` | int | image size in bytes |
| `sha256` | string | 64 lowercase hex chars, SHA-256 of the image |
| `sig` | string | signature, see below |

### 8.1 Signing string

UTF-8 text, the following fields joined by a single `\n`, **no trailing newline**, in this order:

```
ota-manifest-v1
<update_id>
<device_model>
<target>
<version in decimal>
<url>
<size in decimal>
<sha256>
```

### 8.2 Signature

`sig` = base64 (standard alphabet, with `=` padding) of the **DER-encoded**
ECDSA P-256 signature over **SHA-256** of the signing string.

JSON key order does not matter, because the JSON itself is never signed -
only the signing string is.

## 9. Device acceptance rules

The device checks a manifest **in this order** and stops at the first failure,
reporting `state: "rejected"` (or `failed` for download errors) with the reason:

| # | Check | Reason on failure |
|---|-------|-------------------|
| 1 | JSON parses, all fields present, correct types | `malformed` |
| 2 | `v == 1` | `malformed` |
| 3 | Signature valid | `bad_signature` |
| 4 | `device_model` equals own model | `bad_model` |
| 5 | `target` is `"*"` or own id | `wrong_target` |
| 6 | `version` > running `fw_version` | `downgrade` |
| 7 | Downloaded size == `size` | `size_mismatch` |
| 8 | SHA-256 of download == `sha256` | `hash_mismatch` |
| 9 | No HTTP / TLS error during download | `download_failed` |

Devices **must abort** a download as soon as it exceeds `size` bytes.

**What "fields / types" (rule 1) means exactly:**

- All nine manifest keys are present. Unknown extra keys are ignored.
- `v`, `version`, `size` are JSON integers (not `true`/`false`, not `3.0`, not `"3"`);
  `version >= 0`, `size > 0`.
- `update_id`, `device_model`, `target`, `url`, `sha256` are non-empty strings
  with no `\n` in them (a newline could fake extra lines of the signing string).
- `url` starts with `https://`; `sha256` is exactly 64 lowercase hex characters.
- `sig` is a string. If it is not valid base64 or not a valid DER signature,
  the result is `bad_signature` (rule 3), not `malformed`.

## 9.1 Test vectors

`docs/test-vectors/` holds a TEST-ONLY key pair (`test_signing.key`,
`test_signing_pub.pem` - **never use it for real firmware**), a 4096-byte fake
firmware (`firmware.bin`, byte `i` = `i % 251`), manifest variants, and
`expected.json` with the result each file must produce on device `dev01`
running version 2. Both the C and Python implementations must pass them.
Regenerate with `python tools/gen_test_vectors.py` (signatures change each
run because ECDSA is randomized; everything else stays the same).

## 10. Versions

The firmware version is a single increasing integer compiled into the firmware
(`FW_VERSION`).

## 11. Self-test and rollback

After an update, within **60 s** the new firmware must have:

1. network,
2. an MQTT connection, and
3. one valid sensor read.

Otherwise it rolls back, and the old firmware reports `state: "rolled_back"`
with `reason: "selftest_failed"`.
