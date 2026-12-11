# firmware/ (Person A)

ESP32-S3 firmware in C, ESP-IDF 6.1.1 through PlatformIO (`espressif32@9.0.0`).

| Module | What | State |
|---|---|---|
| M5a (PDF M1) | Skeleton: boot banner, network, temperature every 5 s, runs in QEMU | done |
| M5b (PDF M2) | mTLS MQTT: telemetry, status, last will | TODO (`mqtt_start()` hook) |
| M6 (PDF M3) | OTA agent: manifest check, HTTPS download, install, self-test, rollback | TODO (`ota_agent_init()`, `selftest_run()` hooks) |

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
main/app_main.c           banner, net, temperature loop, TODO hooks for M2/M3
main/Kconfig.projbuild    "Secure OTA" menu: device id, FW_VERSION, model, broker, Wi-Fi
components/devinfo        device id, FW_VERSION, model, broker, running partition + OTA state
components/net            Wi-Fi STA or open_eth; 30 s timeout, one retry, then keeps trying
components/sensor         temperature_sensor driver, or simulated
tools/build_overrides.py  PlatformIO pre-script: env vars / secrets.ini -> generated header
tools/run_qemu.sh         build, merge a 16 MB flash image, boot QEMU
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

**Quit with Ctrl-A, then X.** The guest gets `10.0.2.15`; `10.0.2.2` is this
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

## Notes

- Rollback is enabled (`CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE`). An image installed by OTA
  boots as "pending verify"; until M3's `selftest_run()` marks it valid, the bootloader
  goes back to the previous slot on the next reset. The factory image is never rolled back.
- Device certs and keys go in `firmware/certs/` (gitignored, M2).
- `docs/test-vectors/` holds a test signing key and manifests for testing the M3 checks in C.
