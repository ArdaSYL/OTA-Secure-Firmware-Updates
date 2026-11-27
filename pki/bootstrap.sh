#!/usr/bin/env bash
# Create the whole project PKI in one go. Safe to run again: existing files are kept.
# Usage: pki/bootstrap.sh [--force]    (--force regenerates EVERYTHING)
set -euo pipefail
source "$(dirname "$0")/common.sh"
parse_args "$@"

F=()
(( FORCE )) && F=(--force)

bash "$PKI_DIR/make_ca.sh"           "${F[@]}"
bash "$PKI_DIR/make_server_cert.sh"  "${F[@]}"
for name in svc dev01 dev02 rogue01; do
    bash "$PKI_DIR/make_client_cert.sh" "$name" "${F[@]}"
done
bash "$PKI_DIR/make_signing_key.sh"  "${F[@]}"

enter_out
echo
echo "PKI in pki/out/:"
for crt in ca.crt server.crt svc.crt devices/*.crt; do
    subject="$(openssl x509 -in "$crt" -noout -subject)"
    enddate="$(openssl x509 -in "$crt" -noout -enddate)"
    printf "  %-22s %-32s valid until %s\n" "$crt" "${subject#subject=}" "${enddate#notAfter=}"
done
echo "  crl.pem                certificate revocation list"
echo "  signing.key            firmware signing key (NEVER leaves the laptop)"
echo "  signing_pub.pem        firmware signing public key (goes into the firmware)"
