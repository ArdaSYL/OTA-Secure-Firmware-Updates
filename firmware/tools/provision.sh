#!/usr/bin/env bash
# Copy one device's certificates from the PKI into firmware/certs/<id>/ (gitignored),
# where the build embeds them into the firmware (components/certs).
#
#   firmware/tools/provision.sh dev01
#
# Files (fixed names, so the firmware does not depend on the device id):
#   pki/out/ca.crt                -> firmware/certs/<id>/ca.crt           broker CA
#   pki/out/devices/<id>.crt      -> firmware/certs/<id>/device.crt       our client cert (CN = id)
#   pki/out/devices/<id>.key      -> firmware/certs/<id>/device.key       our PRIVATE key
#   pki/out/signing_pub.pem       -> firmware/certs/<id>/signing_pub.pem  manifest signing key (M3)
#
# The private key ends up in flash in plain form. Anyone with the board can read
# it back with esptool. Real products protect it with flash encryption (and secure
# boot), which this project does not use. Never commit firmware/certs/.
set -euo pipefail

die() { echo "provision: $*" >&2; exit 1; }

ID="${1:-}"
[[ -n "$ID" ]] || die "usage: firmware/tools/provision.sh <device_id>"
[[ "$ID" =~ ^[a-z0-9]{3,16}$ ]] || die "device id '$ID' must match ^[a-z0-9]{3,16}$ (contract section 3)"

FW_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PKI="$(cd "$FW_DIR/.." && pwd)/pki/out"
DEST="$FW_DIR/certs/$ID"

declare -A SRC=(
    [ca.crt]="$PKI/ca.crt"
    [device.crt]="$PKI/devices/$ID.crt"
    [device.key]="$PKI/devices/$ID.key"
    [signing_pub.pem]="$PKI/signing_pub.pem"
)

missing=0
for name in ca.crt device.crt device.key signing_pub.pem; do
    if [[ ! -f "${SRC[$name]}" ]]; then
        echo "provision: missing ${SRC[$name]#"$FW_DIR/../"}" >&2
        missing=1
    fi
done
if (( missing )); then
    die "create them first: pki/bootstrap.sh (CA, broker, signing key) and pki/make_client_cert.sh $ID"
fi

# Sanity checks: the cert is for this id and was signed by this CA.
CN="$(openssl x509 -in "${SRC[device.crt]}" -noout -subject -nameopt multiline | sed -n 's/^ *commonName *= *//p')"
[[ "$CN" == "$ID" ]] || die "pki/out/devices/$ID.crt has CN '$CN', expected '$ID'"
openssl verify -CAfile "${SRC[ca.crt]}" "${SRC[device.crt]}" >/dev/null \
    || die "pki/out/devices/$ID.crt is not signed by pki/out/ca.crt"

mkdir -p "$DEST"
chmod 700 "$DEST"
for name in ca.crt device.crt device.key signing_pub.pem; do
    cp "${SRC[$name]}" "$DEST/$name"
done
chmod 600 "$DEST/device.key"

echo "provisioned $ID -> firmware/certs/$ID/ (ca.crt, device.crt, device.key, signing_pub.pem)"
echo "build with: OTA_DEVICE_ID=$ID pio run -e qemu   (or set OTA_DEVICE_ID in firmware/secrets.ini)"
