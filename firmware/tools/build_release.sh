#!/usr/bin/env bash
# Build a release image with FW_VERSION=<version> and copy it to
# firmware/releases/v<version>[-<fault>].bin (gitignored).
#
#   firmware/tools/build_release.sh <version> [--fault selftest_fail|crash_on_boot]
#                                   [--env qemu|esp32s3] [--upload] [--note TEXT]
#
#   --env     qemu (default) or esp32s3 (real board, Wi-Fi from secrets.ini)
#   --fault   build a test image that must roll back after the OTA
#   --upload  also upload it as release <version>: python -m server.cli release
#             (the update server's admin API must be running)
#
# Other build settings (OTA_DEVICE_ID, OTA_BROKER_HOST, ...) come from env vars
# or firmware/secrets.ini, as for any build (tools/build_overrides.py). The
# image is the same for every device of an env: the device id only picks the
# embedded certificate, so build with the id of the device you will update.
set -euo pipefail

FW_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPO_DIR="$(cd "$FW_DIR/.." && pwd)"

usage() { sed -n '2,17p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }
die() { echo "build_release: $*" >&2; exit 1; }

VERSION="" FAULT=none ENV_NAME=qemu UPLOAD=0 NOTE=""
while (( $# )); do
    case "$1" in
        --fault)  FAULT="${2:-}"; shift 2 ;;
        --env)    ENV_NAME="${2:-}"; shift 2 ;;
        --upload) UPLOAD=1; shift ;;
        --note)   NOTE="${2:-}"; shift 2 ;;
        -h|--help) usage 0 ;;
        -*) die "unknown option $1" ;;
        *)  [[ -z "$VERSION" ]] || die "only one version"; VERSION="$1"; shift ;;
    esac
done
[[ "$VERSION" =~ ^[0-9]{1,9}$ ]] || { echo "build_release: <version> must be a non-negative integer" >&2; usage 1; }
case "$FAULT" in none|selftest_fail|crash_on_boot) ;; *) die "--fault must be selftest_fail or crash_on_boot" ;; esac
case "$ENV_NAME" in qemu|esp32s3) ;; *) die "--env must be qemu or esp32s3" ;; esac

if [[ -f "$REPO_DIR/.venv/bin/activate" ]]; then
    # shellcheck disable=SC1091
    . "$REPO_DIR/.venv/bin/activate"
fi

echo "== building v$VERSION (env $ENV_NAME, fault $FAULT)"
(cd "$FW_DIR" && OTA_FW_VERSION="$VERSION" OTA_FAULT_MODE="$FAULT" pio run -e "$ENV_NAME")

NAME="v$VERSION"
[[ "$FAULT" == none ]] || NAME="$NAME-$FAULT"
[[ "$ENV_NAME" == qemu ]] || NAME="$NAME-$ENV_NAME"
mkdir -p "$FW_DIR/releases"
OUT="$FW_DIR/releases/$NAME.bin"
cp "$FW_DIR/.pio/build/$ENV_NAME/firmware.bin" "$OUT"
echo "== $OUT"
echo "   $(stat -c %s "$OUT") bytes, sha256 $(sha256sum "$OUT" | cut -d' ' -f1)"

if (( UPLOAD )); then
    [[ -n "$NOTE" ]] || NOTE="$NAME ($ENV_NAME)"
    echo "== uploading as release $VERSION"
    (cd "$REPO_DIR" && python -m server.cli release "$OUT" --version "$VERSION" --note "$NOTE")
fi
