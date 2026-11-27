#!/usr/bin/env bash
# Revoke a client cert and regenerate pki/out/crl.pem.
# Usage: pki/revoke.sh <svc|device-id>
set -euo pipefail
source "$(dirname "$0")/common.sh"
parse_args "$@"
(( ${#ARGS[@]} == 1 )) || die "usage: revoke.sh <svc|device-id>"
NAME="${ARGS[0]}"
client_paths "$NAME"
enter_out
require_ca
[[ -f "$CRT" ]] || die "pki/out/$CRT not found"

SERIAL="$(openssl x509 -in "$CRT" -noout -serial)"
SERIAL="${SERIAL#serial=}"

# "openssl ca -status" prints e.g. "4F2A...=Revoked (R)"; it exits non-zero
# for unknown serials, so ignore the exit code and just look at the text.
STATUS="$(openssl ca -config "$CNF" -status "$SERIAL" 2>&1 || true)"
if [[ "$STATUS" == *"Revoked"* ]]; then
    info "$CRT (serial $SERIAL) is already revoked"
else
    openssl ca -config "$CNF" -batch -revoke "$CRT" -crl_reason keyCompromise 2>/dev/null
    info "revoked $CRT (serial $SERIAL)"
fi

openssl ca -config "$CNF" -batch -gencrl -out crl.pem 2>/dev/null
info "regenerated pki/out/crl.pem"
echo
echo "REMINDER: the broker only reads crl.pem at start-up. Restart it now:"
echo "    docker compose restart broker"
