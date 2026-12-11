#!/usr/bin/env bash
# Build the manifest_verify unit tests and run them in Espressif QEMU.
# Exit code 0 only if Unity reports 0 failures.
#
#   firmware/test/run_tests.sh            build + run
#   firmware/test/run_tests.sh --no-build run the last build
set -euo pipefail

TEST_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$TEST_DIR/../.." && pwd)"
BUILD_DIR="$TEST_DIR/.pio/build/qemu"
IMAGE="$BUILD_DIR/flash_image.bin"
LOG="$BUILD_DIR/test_output.log"
TIMEOUT_S="${TIMEOUT_S:-120}"

QEMU="${QEMU:-$(command -v qemu-system-xtensa || true)}"
[[ -n "$QEMU" ]] || { echo "qemu-system-xtensa not found (see firmware/README.md)" >&2; exit 1; }
if [[ -f "$REPO_DIR/.venv/bin/activate" ]]; then
    # shellcheck disable=SC1091
    . "$REPO_DIR/.venv/bin/activate"
fi

if [[ "${1:-}" != "--no-build" ]]; then
    (cd "$TEST_DIR" && pio run -e qemu)
fi

# Default partition table: app at 0x10000.
python3 -m esptool --chip esp32s3 merge-bin --fill-flash-size 4MB -o "$IMAGE" \
    0x0 "$BUILD_DIR/bootloader.bin" 0x8000 "$BUILD_DIR/partitions.bin" \
    0x10000 "$BUILD_DIR/firmware.bin" >/dev/null

echo "== running the tests in QEMU (timeout ${TIMEOUT_S}s)"
: > "$LOG"
"$QEMU" -nographic -machine esp32s3 -drive file="$IMAGE",if=mtd,format=raw -nic none \
    > "$LOG" 2>&1 &
QPID=$!
trap 'kill $QPID 2>/dev/null || true' EXIT
for ((i = 0; i < TIMEOUT_S * 2; i++)); do
    grep -q "UNIT TESTS DONE" "$LOG" && break
    kill -0 $QPID 2>/dev/null || break
    sleep 0.5
done
kill $QPID 2>/dev/null || true
wait $QPID 2>/dev/null || true

# Show the test part of the log
sed -n '/== manifest_verify tests/,/UNIT TESTS DONE/p' "$LOG" | tr -d '\r'
if grep -q "UNIT TESTS DONE: PASS" "$LOG" && grep -qE "^[0-9]+ Tests 0 Failures" <(tr -d '\r' < "$LOG"); then
    echo "== PASS"
    exit 0
fi
grep -q "UNIT TESTS DONE" "$LOG" || { echo "== no result within ${TIMEOUT_S}s; full log: $LOG"; tail -30 "$LOG"; }
echo "== FAIL"
exit 1
