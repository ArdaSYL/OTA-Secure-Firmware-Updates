# firmware/ (Person A)

ESP32-S3 firmware in C, ESP-IDF 6.1.1 through PlatformIO (`espressif32@9.0.0`).

| Module | What | State |
|---|---|---|
| M5a (PDF M1) | Skeleton: boot banner, network, temperature every 5 s, runs in QEMU | done |
| M5b (PDF M2) | mTLS MQTT: telemetry, status, last will, receives manifests | done, QEMU + both boards |
| M6 (PDF M3) | OTA agent: manifest check, HTTPS download, install, self-test, rollback | done in QEMU (unit tests + end-to-end); board not yet |

The same code builds for two environments:

| env | Runs on | Network | Broker default | Temperature |
|---|---|---|---|---|
| `qemu` (default) | Espressif QEMU, machine `esp32s3` | emulated Ethernet `open_eth` | `10.0.2.2` | simulated, 22.0 C +/- 0.5 |
| `esp32s3` | ESP32-S3-DevKitC-1 N16R8 | Wi-Fi station | `192.168.137.1` (Windows hotspot) | internal sensor |

QEMU has no Wi-Fi, so the emulator uses the OpenCores Ethernet card that only
exists in QEMU. Everything else (16 MB flash, partition table, rollback) is the
same as the board.

## Layout

```
platformio.ini            the two environments
sdkconfig.defaults        shared ESP-IDF settings (rollback, partitions, mbedTLS ECDSA, log INFO)
sdkconfig.defaults.board  esp32s3 only: Wi-Fi, 8 MB octal PSRAM
sdkconfig.defaults.qemu   qemu only: open_eth
partitions.csv            nvs, otadata, phy_init, factory 2M, ota_0 2M, ota_1 2M (16 MB flash)
secrets.ini.example       copy to secrets.ini (gitignored): Wi-Fi SSID/password
certs/<id>/               ca.crt, device.crt, device.key, signing_pub.pem (gitignored, tools/provision.sh)
dependencies.lock         pinned registry components (esp-mqtt, cJSON); managed_components/ is gitignored
main/app_main.c           banner, net, OTA agent, MQTT, self-test, telemetry loop, crash_on_boot fault
main/Kconfig.projbuild    "Secure OTA" menu: device id, FW_VERSION, model, broker, Wi-Fi, fault mode
components/devinfo        device id, FW_VERSION, model, broker, running partition + OTA state
components/net            Wi-Fi STA or open_eth; 30 s timeout, one retry, then keeps trying
components/sensor         temperature_sensor driver, or simulated
components/certs          embeds certs/<device id>/ (EMBED_TXTFILES) as linker symbols
components/mqtt_link      esp-mqtt over mutual TLS: status, telemetry, last will, ota topic
components/ota_agent      M3: manifest_verify (rules 1-6), OTA task, self-test/rollback, NVS state
test/                     Unity tests for manifest_verify, run in QEMU (test/run_tests.sh)
tools/build_overrides.py  PlatformIO pre-script: env vars / secrets.ini -> generated header
tools/provision.sh        copy a device's certs from pki/out into certs/<id>/
tools/run_qemu.sh         build, merge a 16 MB flash image, boot QEMU (cold boot after every reset)
tools/build_release.sh    release image v<N>[-fault].bin into releases/ (gitignored), optional upload
```

## Settings

Defaults live in the "Secure OTA" menu (`pio run -e qemu -t menuconfig`).
Per-build values and secrets do **not** go there: `tools/build_overrides.py`
reads them from environment variables or `firmware/secrets.ini` and writes
`components/devinfo/generated/ota_overrides.h` (gitignored). Environment wins
over the file, the file wins over Kconfig.

| Key | Default | Notes |
|---|---|---|
| `OTA_DEVICE_ID` | `dev01` | = certificate CN, `^[a-z0-9]{3,16}$` |
| `OTA_FW_VERSION` | `1` | integer; release builds: `OTA_FW_VERSION=3 pio run -e qemu` |
| `OTA_BROKER_HOST` | `10.0.2.2` / `192.168.137.1` | depends on the env |
| `OTA_BROKER_PORT` | `8883` | |
| `OTA_WIFI_SSID`, `OTA_WIFI_PASS` | empty | board only; put them in `secrets.ini`, never commit |
| `OTA_FAULT_MODE` | `none` | `selftest_fail` or `crash_on_boot`: rollback test images (M3) |

The build prints which keys were overridden (names only, never values).
After editing an `sdkconfig.defaults*` file, delete `sdkconfig.qemu` /
`sdkconfig.esp32s3` so PlatformIO regenerates it.

## Setup on WSL (Ubuntu)

PlatformIO and esptool go into the repo's virtualenv:

```bash
cd ~/OTA-Secure-Firmware-Updates
python3 -m venv .venv            # if it does not exist yet
. .venv/bin/activate
pip install platformio esptool
```

The first build downloads ESP-IDF and the toolchains into `~/.platformio` (a few GB, takes a while).

### Espressif QEMU

PlatformIO does not ship QEMU. Install Espressif's fork (upstream QEMU has no ESP32-S3):

```bash
# libraries it needs
sudo apt-get install -y libgcrypt20 libglib2.0-0 libpixman-1-0 libsdl2-2.0-0 libslirp0

# release binary, checksum-verified (check https://github.com/espressif/qemu/releases for newer)
TAG=esp-develop-9.2.2-20261109
F=qemu-xtensa-softmmu-esp_develop_9.2.2_20261109-x86_64-linux-gnu.tar.xz
cd /tmp
curl -LO https://github.com/espressif/qemu/releases/download/$TAG/$F
curl -LO https://github.com/espressif/qemu/releases/download/$TAG/qemu-esp_develop_9.2.2_20261109-checksum.sha256
grep -E "[ *]$F\$" qemu-esp_develop_9.2.2_20261109-checksum.sha256 | sha256sum -c -
mkdir -p ~/.local/opt/qemu-esp && tar -xJf $F -C ~/.local/opt/qemu-esp
mkdir -p ~/.local/bin && ln -sf ~/.local/opt/qemu-esp/qemu/bin/qemu-system-xtensa ~/.local/bin/
qemu-system-xtensa -machine help | grep esp32s3
```

Alternative, if you have a full ESP-IDF checkout: `python $IDF_PATH/tools/idf_tools.py install qemu-xtensa`.

## Run in QEMU

```bash
firmware/tools/run_qemu.sh
```

It builds `qemu`, merges bootloader + partition table + otadata + app into one
16 MB image (`esptool merge-bin --fill-flash-size 16MB`) and starts:

```
qemu-system-xtensa -nographic -machine esp32s3 \
  -drive file=.pio/build/qemu/flash_image.bin,if=mtd,format=raw \
  -nic user,model=open_eth
```

**Quit with Ctrl-A, then X, then Ctrl-C** (the script boots QEMU again after every
guest reset, see M3 below). The guest gets `10.0.2.15`; `10.0.2.2` is this
machine, so the broker in Docker (port 8883) and the server (8443) are reachable
there. Extra QEMU options: `QEMU_EXTRA_ARGS="..." firmware/tools/run_qemu.sh`.

Expected output (abridged):

```
I (...) app:  Secure OTA firmware
I (...) app:  device    dev01 (model esp32s3-sensor)
I (...) app:  FW_VERSION 1
I (...) app:  partition factory, state n/a (factory)
I (...) net: got IP 10.0.2.15 (gateway 10.0.2.2)
I (...) app: temp=22.13 C (sim)  net=up ip=10.0.2.15
```

A few `E (...) esp_eth: ... add mac address to filter not supported` lines right
after "starting emulated ethernet" are expected and harmless: the emulated card
cannot filter multicast addresses, and the IP arrives right after.

## MQTT over mutual TLS (M2)

```bash
firmware/tools/provision.sh dev01      # once per device id (and after re-issuing its cert)
firmware/tools/run_qemu.sh             # broker (docker compose up -d) and server (python -m server) running
```

`provision.sh` copies `pki/out/ca.crt`, `pki/out/devices/<id>.crt/.key` and
`pki/out/signing_pub.pem` into `firmware/certs/<id>/` (gitignored). The build embeds
the folder of the configured device id (`OTA_DEVICE_ID`, default `dev01`) and fails
with "Missing ... Run: firmware/tools/provision.sh <id>" if it is not there. When
the id changes, `tools/build_overrides.py` forces CMake to re-run, so a build for
`dev02` never keeps `dev01`'s certificate.

> **The private key ends up in flash unencrypted.** Anyone holding the board can
> read it back with `esptool read-flash`. Real products turn on flash encryption
> (plus secure boot); this project does not, so treat a lost board as a
> compromised key and revoke it (`pki/revoke.sh <id>`, then restart the broker).

What `components/mqtt_link` does (contract sections 5-7):

| | |
|---|---|
| URI | `mqtts://<OTA_BROKER_HOST>:<OTA_BROKER_PORT>`, client id = device id, keepalive 15 s |
| TLS | broker checked against `ca.crt`, **hostname check on** (the server cert's SAN has 192.168.137.1, 10.0.2.2, 127.0.0.1); we present `device.crt` / `device.key` |
| Last will | `devices/<id>/status` `{"id":"<id>","state":"offline"}`, QoS 1, retained |
| On connect | status `online` (QoS 1, retained), then subscribe `devices/<id>/ota` (QoS 1) |
| Telemetry | every 5 s from the main loop, `{"id","seq","uptime_ms","temp_c","fw_version"}`, QoS 0 |
| Manifests | reassembled from fragments, max 2 KB (bigger ones dropped), handed to `mqtt_link_on_ota()` (the OTA agent) |
| Reconnect | 1, 2, 4, 8, 16, 30, 30 ... s |

Publishing never blocks: `mqtt_link_publish_status()` / `_telemetry()` only queue the
message for the MQTT task. TLS problems are logged in plain words, for example
`TLS: handshake failed, the broker sent a fatal alert (mbedtls -0x7780): it rejected
our certificate (revoked, expired or not from its CA)`.

Checked in QEMU (10.0.2.2 reaches the broker in Docker without any extra setup):
dev01 online with telemetry in `GET /api/devices`; killing QEMU gives the retained
"offline" last will; a pushed manifest is logged whole; broker down for 40 s gives
retries at 1/2/4/8/16/30 s and a reconnect; a 1.5 KB message is reassembled and a
3 KB one dropped; `rogue01` after `pki/revoke.sh rogue01` is refused (the broker logs
`certificate verify failed`).

Manifest URLs: the server writes its `PUBLIC_HOST` setting into them (default
`192.168.137.1`); run it with `PUBLIC_HOST=10.0.2.2` for QEMU (see M3).

## Secure OTA agent (M3)

`components/ota_agent` follows `docs/contract.md` sections 8-11 and the state
machine in `simulator/README.md` step for step.

| File | What |
|---|---|
| `manifest_verify.c/.h` | rules 1-6, pure logic (cJSON + mbedTLS/PSA): `ota_manifest_parse`, `ota_signing_string`, `ota_verify_signature`, `ota_check_manifest`, one reason table `ota_reason_str` |
| `ota_agent.c` | the agent task: manifest queue, download, verify, install, reboot |
| `selftest.c` | `selftest_run()`: self-test of a new image, or `rolled_back` after a rollback |
| `ota_state.c` | the update in progress, in NVS namespace `ota` |

Flow (each step logs its duration and result):

1. The MQTT callback only copies the manifest into a queue for the `ota_agent`
   task. While an update (or the self-test of a new image) runs, other manifests
   are ignored and logged.
2. Rules 1-6 in contract order, **no status before this**: malformed,
   bad_signature, bad_model, wrong_target, downgrade -> `rejected` + reason +
   `update_id` (also for a malformed manifest, if its `update_id` can be read).
   Rule-1 details as in `otacommon`: all nine keys, `v`/`version`/`size` JSON
   integers (not `3.0`, `3e0`, `"3"`, `true`), no `\n` in fields, `https://`, 64
   lowercase hex; `sig` strict base64 of a DER ECDSA P-256 signature over SHA-256
   of the signing string, checked with the embedded `signing_pub.pem`.
3. `downloading`: `esp_http_client` with the embedded `ca.crt` (hostname check on)
   and our device cert (port 8443 wants a client cert). Chunks go to `esp_ota_write`
   on `esp_ota_get_next_update_partition()` and into SHA-256. More bytes than
   `size` -> stop at once, `rejected / size_mismatch`. HTTP/TLS error -> `failed /
   download_failed`, `esp_ota_abort`.
4. `verifying`: size, then hash -> `rejected / size_mismatch | hash_mismatch`.
5. `installing`: `esp_ota_end` + `esp_ota_set_boot_partition`; NVS gets update_id,
   new and previous version, time so far and the metrics.
6. `rebooting` with metrics, still with the **old** `fw_version` (as the
   simulator), waits until the broker has it, clean disconnect, `esp_restart()`.
7. Next boot, image "pending verify": within 60 s network up + MQTT connected +
   one sensor value, and the image must stay up 10 s (so an early crash also
   rolls back). Pass -> `esp_ota_mark_app_valid_cancel_rollback()`, `updated` with
   the NVS `update_id` and metrics, NVS cleared. Fail -> `esp_ota_mark_app_invalid_rollback_and_reboot()`.
   A crash or reset before the image is valid -> the bootloader rolls back.
8. Old image back, NVS still has the update and we are its previous version ->
   `rolled_back / selftest_failed` with the `update_id`, NVS cleared.

Final statuses (and `rebooting`) carry `{"verify_ms","download_ms","total_ms","bytes"}`;
`total_ms` runs from the manifest to the final status, across the reboot(s).

### Fault injection and release builds

`OTA_FAULT_MODE` (Kconfig choice, or env var / `secrets.ini` key):
`none` (default), `selftest_fail` (the self-test always fails), `crash_on_boot`
(`abort()` 3 s after every boot). The banner shows it, and a fault build prints a
loud `!!! FAULT INJECTION BUILD !!!` line three times.

```bash
firmware/tools/build_release.sh 2 --upload                        # -> firmware/releases/v2.bin, uploaded as release 2
firmware/tools/build_release.sh 3 --fault selftest_fail --upload  # -> releases/v3-selftest_fail.bin
firmware/tools/build_release.sh 4 --env esp32s3                   # board image -> releases/v4-esp32s3.bin
```

`firmware/releases/` is gitignored. `--upload` runs `python -m server.cli release`
(admin API must be up). Build with the device id you will update
(`OTA_DEVICE_ID=dev03 firmware/tools/build_release.sh ...`), because the image
embeds that device's certificate.

### Unit tests (Unity, in QEMU)

```bash
firmware/test/run_tests.sh     # build, run in QEMU, exit 0 only if all pass
```

A small separate ESP-IDF project (`firmware/test/`) that compiles
`manifest_verify.c` straight from the component and embeds `docs/test-vectors/`
unchanged. Checks every case in `expected.json` (dev01, running version 2), the
signing string byte for byte against `signing_string_valid.txt`, SHA-256 of
`firmware.bin` vs `firmware_tampered.bin`, plus the rule-1 details above.
Result on 2026-12-11: `7 Tests 0 Failures 0 Ignored`.

### End-to-end in QEMU

```bash
PUBLIC_HOST=10.0.2.2 python -m server       # manifest URLs a QEMU guest can reach (in the server cert's SAN)
firmware/tools/run_qemu.sh                  # v1 in the factory slot
firmware/tools/build_release.sh 2 --upload  # then push v2 from the dashboard or: python -m server.cli push --version 2 --target dev01
```

If a real board is online as dev01, give QEMU its own id (`pki/make_client_cert.sh dev03`,
`firmware/tools/provision.sh dev03`, `OTA_DEVICE_ID=dev03` for every build), or the
two clients knock each other off the broker.

`run_qemu.sh` starts QEMU with `-no-reboot` and boots it again on the same flash
after every guest reset; quit with Ctrl-A X, then Ctrl-C. `--keep-flash` boots the
existing image without rebuilding it.

Tested 2026-12-11 (QEMU as dev03, server `PUBLIC_HOST=10.0.2.2`):

| Push | Result |
|---|---|
| v2 (642 KB) on v1 | downloading, verifying, installing, rebooting; v2 boots pending verify, self-test ok -> `updated` (verify 326 ms, download 3453 ms, total 13956 ms) |
| signed manifest with version 1 (`manifest_override`) | `rejected / downgrade` |
| `sig` of another manifest (`manifest_override`) | `rejected / bad_signature` |
| `v: 2` / other model / wrong sha256 / `size: 1000` / missing URL | `malformed` / `bad_model` / `hash_mismatch` / `size_mismatch` (stopped after the first 4 KB) / `failed download_failed` (HTTP 404) |
| v3 `--fault selftest_fail` | v3 boots, self-test fails, rollback; v2 -> `rolled_back / selftest_failed`, stays on v2 |
| v4 `--fault crash_on_boot` | `abort()` at 3 s, bootloader rolls back; v2 -> `rolled_back / selftest_failed` |
| v5 (into the slot that ran v3/v4) | `updated`, running v5 |

### QEMU vs the real board

- **Reboots.** Inside one QEMU process a guest reset is not a cold boot: QEMU keeps
  its cache of translated code, so an OTA slot rewritten since it last ran executed
  stale code (seen: v4 booted saying `FW_VERSION 3`). Hence `-no-reboot` + a new
  QEMU process per boot in `run_qemu.sh`. A real chip has no such cache problem.
- **Clock.** `esp_timer` is not reset by `esp_restart()` inside QEMU; the agent
  measures self-test time and `total_ms` from a per-boot baseline, so it does not
  matter, but `uptime_ms` in QEMU logs could look large before the fix above.
- **Speed.** The ECDSA check takes about 300 ms in QEMU; downloads go through QEMU's
  user-mode network (642 KB in about 3.5 s). Both differ on the board.
- **Sensor.** Simulated in QEMU (22.0 C +/- 0.5); the board reads the real one.
- **URL host.** The server writes `PUBLIC_HOST` into manifest URLs: `10.0.2.2` for
  QEMU, `192.168.137.1` (default) for the boards on the hotspot.
- Not yet run on the boards: M3 is checked in QEMU only (both board envs build).

## Real board

1. `cp firmware/secrets.ini.example firmware/secrets.ini` and fill in the hotspot SSID/password.
2. Turn on the Windows mobile hotspot (it gives the laptop `192.168.137.1`).
3. Build: `cd firmware && pio run -e esp32s3`.

### Flash from WSL (usbipd)

WSL cannot see USB devices until you attach them. In **Windows PowerShell (admin)**, once:

```powershell
winget install usbipd
usbipd list                      # find the board (CH343, e.g. BUSID 2-3)
usbipd bind --busid 2-3
```

Then each time you plug it in (normal PowerShell):

```powershell
usbipd attach --wsl --busid 2-3
```

In WSL the board appears as `/dev/ttyACM0` (CH343) or `/dev/ttyUSB0`. Give your user access once
(`sudo usermod -aG dialout $USER`, then restart WSL with `wsl --shutdown`), then:

```bash
cd firmware
pio run -e esp32s3 -t upload --upload-port /dev/ttyACM0
pio device monitor -p /dev/ttyACM0 -b 115200     # quit: Ctrl-C
```

### Or flash from Windows PlatformIO

If usbipd is a pain, build and flash with PlatformIO on Windows instead
(`pio run -e esp32s3 -t upload --upload-port COM7`). Keep `PLATFORMIO_CORE_DIR`
on an ASCII-only path (for example `C:\pio`): ESP-IDF breaks when the Windows
user folder contains characters like `İ`.

## Board day (real ESP32-S3 on the Windows hotspot)

Tested 2026-12-11 with both boards (dev01, dev02): Wi-Fi to the hotspot,
mutual TLS through the port proxy, real temperatures in the dashboard, a pushed
manifest received by both. On the board the firmware connects to `192.168.137.1`, the
laptop's address on its own mobile hotspot. The broker (8883) and the server
(8443) run inside WSL, which has its own internal address (WSL's default NAT
networking), so Windows must pass those two ports on to WSL and let them through
its firewall.

1. Windows: Settings > Network > Mobile hotspot > Edit: **Network band 2.4 GHz** (the
   ESP32-S3 has no 5 GHz radio; with "any band" the hotspot followed the laptop's 5 GHz
   Wi-Fi and the boards logged `wi-fi disconnected (reason 201)` = no access point found).
   Turn it on and note the network name and password.
2. `firmware/secrets.ini`: `OTA_WIFI_SSID` / `OTA_WIFI_PASS` = the hotspot's.
3. In WSL: `docker compose up -d` and `python -m server`.
4. Forward the ports, in **admin PowerShell**. Pick one:

   **a) Mirrored networking** (WSL shares Windows' addresses; nothing to redo later).
   Create `%UserProfile%\.wslconfig` with

   ```ini
   [wsl2]
   networkingMode=mirrored
   ```

   then `wsl --shutdown`, open Ubuntu again, start the broker and server again, and
   allow inbound connections into WSL:

   ```powershell
   Set-NetFirewallHyperVVMSetting -Name '{40E0AC32-46A5-438A-A0B2-2B479E8F2E90}' -DefaultInboundAction Allow
   ```

   **b) Port proxy** (keeps NAT networking; redo it whenever WSL's address changes,
   e.g. after a reboot):

   ```powershell
   $wsl = (wsl -d Ubuntu hostname -I).Split(" ")[0]
   netsh interface portproxy add v4tov4 listenaddress=192.168.137.1 listenport=8883 connectaddress=$wsl connectport=8883
   netsh interface portproxy add v4tov4 listenaddress=192.168.137.1 listenport=8443 connectaddress=$wsl connectport=8443
   netsh interface portproxy show v4tov4
   ```

5. Firewall (both options; the hotspot network counts as Public):

   ```powershell
   New-NetFirewallRule -DisplayName "OTA broker + server" -Direction Inbound -Protocol TCP -LocalPort 8883,8443 -Action Allow -Profile Any
   ```

6. Check from Windows (both must say `TcpTestSucceeded : True`):

   ```powershell
   Test-NetConnection 192.168.137.1 -Port 8883
   Test-NetConnection 192.168.137.1 -Port 8443
   ```

7. Flash and watch: `tools/provision.sh dev01`, then
   `pio run -e esp32s3 -t upload --upload-port /dev/ttyACM0` and
   `pio device monitor -p /dev/ttyACM0`. Expect `got IP 192.168.137.x`,
   `connected (mutual TLS)` and real (not "(sim)") temperatures. For the second
   board: `tools/provision.sh dev02` and `OTA_DEVICE_ID=dev02 pio run -e esp32s3 -t upload ...`.

Undo afterwards (optional): `netsh interface portproxy reset`,
`Remove-NetFirewallRule -DisplayName "OTA broker + server"`, or delete `.wslconfig`.

## Notes

- Rollback is enabled (`CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE`). An image installed by OTA
  boots as "pending verify"; until `selftest_run()` marks it valid, the bootloader
  goes back to the previous slot on the next reset. The factory image is never rolled back.
- `docs/test-vectors/` holds a test signing key and manifests; `firmware/test/` runs them against the C code.
