#!/usr/bin/env bash
# Create a client cert with CN=<name>.
#   svc      -> pki/out/svc.crt, svc.key
#   <id>     -> pki/out/devices/<id>.crt, devices/<id>.key
# Usage: pki/make_client_cert.sh <name> [--force]
set -euo pipefail
source "$(dirname "$0")/common.sh"
parse_args "$@"
(( ${#ARGS[@]} == 1 )) || die "usage: make_client_cert.sh <svc|device-id> [--force]"
NAME="${ARGS[0]}"
client_paths "$NAME"     # validates NAME, sets CRT and KEY
enter_out
require_ca
mkdir -p devices

if cert_is_current "$CRT" && [[ -f "$KEY" ]] && (( ! FORCE )); then
    info "$CRT already exists, keeping it. Use --force to re-issue."
    exit 0
fi

new_ec_key "$KEY"
openssl req -new -config "$CNF" -key "$KEY" -subj "/CN=$NAME" -out "ca-db/csr/$NAME.csr"
openssl ca -config "$CNF" -batch -notext -days 730 -extensions client_ext \
    -in "ca-db/csr/$NAME.csr" -out "$CRT" 2>/dev/null

info "created pki/out/$CRT (CN=$NAME, clientAuth)"
