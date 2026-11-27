#!/usr/bin/env bash
# Create the firmware/manifest signing key: pki/out/signing.key, signing_pub.pem.
# This key is NOT part of the CA. signing.key never leaves the laptop;
# only signing_pub.pem is compiled into the firmware.
# Usage: pki/make_signing_key.sh [--force]
set -euo pipefail
source "$(dirname "$0")/common.sh"
parse_args "$@"
enter_out

if [[ -f signing.key ]] && (( ! FORCE )); then
    info "signing.key already exists, keeping it. Use --force to replace it."
    exit 0
fi
if (( FORCE )); then
    info "--force: new signing key. Firmware must be rebuilt with the new signing_pub.pem!"
fi

new_ec_key signing.key
openssl pkey -in signing.key -pubout -out signing_pub.pem

info "created pki/out/signing.key and signing_pub.pem (ECDSA P-256)"
