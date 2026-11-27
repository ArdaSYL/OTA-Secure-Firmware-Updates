#!/usr/bin/env bash
# Create the root CA: pki/out/ca.key, ca.crt, an empty crl.pem and pki/out/ca-db/.
# Usage: pki/make_ca.sh [--force]    (--force throws away the old CA!)
set -euo pipefail
source "$(dirname "$0")/common.sh"
parse_args "$@"
enter_out

if [[ -f ca.key || -f ca.crt ]]; then
    if (( ! FORCE )); then
        info "CA already exists (pki/out/ca.crt), keeping it. Use --force to replace it."
        exit 0
    fi
    info "--force: deleting the old CA. Every cert it issued becomes useless."
    rm -rf ca.key ca.crt crl.pem ca-db
fi

# Database files used by "openssl ca" to track issued and revoked certs.
mkdir -p ca-db/newcerts ca-db/csr
: > ca-db/index.txt
echo "unique_subject = no" > ca-db/index.txt.attr
openssl rand -hex 16 > ca-db/serial     # random start, so a new CA never reuses serials
echo 1000 > ca-db/crlnumber

new_ec_key ca.key

openssl req -x509 -new -sha256 -days 3650 \
    -config "$CNF" -extensions v3_ca \
    -key ca.key -subj "/CN=SecureOTA Student CA" \
    -out ca.crt

# Empty CRL (nothing revoked yet). The broker needs this file to exist.
openssl ca -config "$CNF" -batch -gencrl -out crl.pem 2>/dev/null

info "created pki/out/ca.key, ca.crt, crl.pem and ca-db/"
