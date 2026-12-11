#!/usr/bin/env bash
# Build the qemu environment and boot it in Espressif QEMU (machine esp32s3).
#
#   firmware/tools/run_qemu.sh            build + boot
#   firmware/tools/run_qemu.sh --no-build boot the last build
#   firmware/tools/run_qemu.sh --keep-flash  boot the existing flash image as it
#       is (OTA slots, otadata, NVS kept), e.g. after an OTA update in QEMU.
#       Without it the image is rebuilt from scratch: factory app only.
#   OTA_FW_VERSION=2 firmware/tools/run_qemu.sh   build with another FW_VERSION
#
# Networking: QEMU user mode with the emulated open_eth card. The guest gets
# 10.0.2.15 by DHCP and reaches this machine (broker, server) as 10.0.2.2.
#
# Reboots: QEMU runs with -no-reboot and this script starts it again on the
# same flash image after every guest reset (esp_restart, rollback, panic).
# A new QEMU process is a cold boot, like a real reset. Restarting inside one
# QEMU process is NOT: QEMU keeps its cache of translated code, so an OTA
# slot rewritten since it last ran could still execute the old code.
#
# Quit: Ctrl-A then X stops QEMU; then Ctrl-C within 2 s stops this script.
set -euo pipefail

FW_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPO_DIR="$(cd "$FW_DIR/.." && pwd)"
ENV_NAME=qemu
BUILD_DIR="$FW_DIR/.pio/build/$ENV_NAME"
IMAGE="$BUILD_DIR/flash_image.bin"
FLASH_SIZE=16MB   # QEMU accepts 2, 4, 8 or 16 MB; must match CONFIG_ESPTOOLPY_FLASHSIZE

QEMU="${QEMU:-$(command -v qemu-system-xtensa || true)}"
if [[ -z "$QEMU" ]]; then
    echo "qemu-system-xtensa not found. Install Espressif QEMU: see firmware/README.md" >&2
    exit 1
fi

if [[ -f "$REPO_DIR/.venv/bin/activate" ]]; then
    # shellcheck disable=SC1091
    . "$REPO_DIR/.venv/bin/activate"
fi

NO_BUILD=0 KEEP_FLASH=0
for arg in "$@"; do
    case "$arg" in
        --no-build) NO_BUILD=1 ;;
        --keep-flash) KEEP_FLASH=1; NO_BUILD=1 ;;
        *) echo "usage: run_qemu.sh [--no-build | --keep-flash]" >&2; exit 1 ;;
    esac
done

if (( KEEP_FLASH )); then
    [[ -f "$IMAGE" ]] || { echo "no $IMAGE yet: run without --keep-flash first" >&2; exit 1; }
    echo "booting the existing flash image (OTA slots and NVS kept)"
else
if (( ! NO_BUILD )); then
    (cd "$FW_DIR" && pio run -e "$ENV_NAME")
fi

for f in bootloader.bin partitions.bin ota_data_initial.bin firmware.bin; do
    [[ -f "$BUILD_DIR/$f" ]] || { echo "missing $BUILD_DIR/$f - build first" >&2; exit 1; }
done

# Offsets of otadata and the factory app, read from the built partition table.
read -r OTADATA_OFF FACTORY_OFF < <(python3 - "$BUILD_DIR/partitions.bin" <<'EOF'
import struct, sys
data = open(sys.argv[1], "rb").read()
found = {}
for i in range(0, len(data), 32):
    magic, ptype, subtype, offset, size = struct.unpack_from("<HBBII", data, i)
    if magic != 0x50AA:          # end of table (0xFFFF) or MD5 entry (0xEBEB)
        break
    if ptype == 1 and subtype == 0x00:
        found["otadata"] = offset
    if ptype == 0 and subtype == 0x00:
        found["factory"] = offset
print(hex(found["otadata"]), hex(found["factory"]))
EOF
)

echo "merging flash image ($FLASH_SIZE): bootloader@0x0 partitions@0x8000 otadata@$OTADATA_OFF factory@$FACTORY_OFF"
python3 -m esptool --chip esp32s3 merge-bin --fill-flash-size "$FLASH_SIZE" -o "$IMAGE" \
    0x0 "$BUILD_DIR/bootloader.bin" \
    0x8000 "$BUILD_DIR/partitions.bin" \
    "$OTADATA_OFF" "$BUILD_DIR/ota_data_initial.bin" \
    "$FACTORY_OFF" "$BUILD_DIR/firmware.bin" >/dev/null
fi

echo
echo "Starting QEMU (esp32s3). Guest 10.0.2.15, host = 10.0.2.2."
echo ">>> Quit with Ctrl-A then X, then Ctrl-C <<<"
echo
trap 'echo; echo "stopped."; exit 0' INT
while true; do
    # shellcheck disable=SC2086
    "$QEMU" -nographic -machine esp32s3 -no-reboot \
        -drive file="$IMAGE",if=mtd,format=raw \
        -nic user,model=open_eth \
        ${QEMU_EXTRA_ARGS:-} || true
    echo
    echo "=== QEMU exited (guest reset, or Ctrl-A X). Cold boot on the same flash in 2 s; Ctrl-C to stop. ==="
    sleep 2
done
