#!/usr/bin/env bash
# Build the qemu environment and boot it in Espressif QEMU (machine esp32s3).
#
#   firmware/tools/run_qemu.sh            build + boot
#   firmware/tools/run_qemu.sh --no-build boot the last build
#   OTA_FW_VERSION=2 firmware/tools/run_qemu.sh   build with another FW_VERSION
#
# Networking: QEMU user mode with the emulated open_eth card. The guest gets
# 10.0.2.15 by DHCP and reaches this machine (broker, server) as 10.0.2.2.
#
# Quit QEMU: Ctrl-A, then X.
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

if [[ "${1:-}" != "--no-build" ]]; then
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

echo
echo "Starting QEMU (esp32s3). Guest 10.0.2.15, host = 10.0.2.2."
echo ">>> Quit with Ctrl-A then X <<<"
echo
exec "$QEMU" -nographic -machine esp32s3 \
    -drive file="$IMAGE",if=mtd,format=raw \
    -nic user,model=open_eth \
    ${QEMU_EXTRA_ARGS:-}
