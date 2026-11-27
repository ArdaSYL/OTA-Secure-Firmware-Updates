#!/usr/bin/env bash
# Create the broker / HTTPS server cert: pki/out/server.key, server.crt.
# Usage: [EXTRA_SANS="DNS:mypc,IP:192.168.1.20"] pki/make_server_cert.sh [--force]
set -euo pipefail
source "$(dirname "$0")/common.sh"
parse_args "$@"
enter_out
require_ca

# The four hosts from docs/contract.md section 1, plus any extras.
SANS="IP:192.168.137.1,IP:10.0.2.2,IP:127.0.0.1,DNS:localhost"
if [[ -n "${EXTRA_SANS:-}" ]]; then
    SANS="$SANS,$EXTRA_SANS"
fi

if cert_is_current server.crt && [[ -f server.key ]] && (( ! FORCE )); then
    info "server.crt already exists, keeping it. Use --force to re-issue (e.g. new EXTRA_SANS)."
    exit 0
fi

new_ec_key server.key

cat > ca-db/server-ext.cnf <<EOF
[ server_ext ]
basicConstraints       = critical, CA:false
keyUsage               = critical, digitalSignature
extendedKeyUsage       = serverAuth
subjectKeyIdentifier   = hash
authorityKeyIdentifier = keyid
subjectAltName         = $SANS
EOF

openssl req -new -config "$CNF" -key server.key -subj "/CN=ota-server" -out ca-db/csr/server.csr
openssl ca -config "$CNF" -batch -notext -days 730 \
    -extfile ca-db/server-ext.cnf -extensions server_ext \
    -in ca-db/csr/server.csr -out server.crt 2>/dev/null

info "created pki/out/server.crt (CN=ota-server, SAN=$SANS)"
