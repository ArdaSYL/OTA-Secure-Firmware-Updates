#!/usr/bin/env bash
# Shared helpers, sourced by the other pki/ scripts. Not meant to be run directly.
set -euo pipefail

PKI_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="$PKI_DIR/out"
CNF="../openssl-ca.cnf"                 # relative to $OUT
DEVICE_ID_RE='^[a-z0-9]{3,16}$'         # docs/contract.md section 3

info() { echo "[pki] $*"; }
die()  { echo "[pki] error: $*" >&2; exit 1; }

# parse_args "$@": sets FORCE=1 if --force is given, the rest goes into ARGS.
FORCE=0
ARGS=()
parse_args() {
    local a
    for a in "$@"; do
        case "$a" in
            --force) FORCE=1 ;;
            -*)      die "unknown option: $a" ;;
            *)       ARGS+=("$a") ;;
        esac
    done
}

# All work happens inside pki/out (only our user may enter it).
enter_out() {
    mkdir -p "$OUT"
    chmod 700 "$OUT"
    cd "$OUT"
}

require_ca() {
    [[ -f ca.crt && -f ca.key ]] || die "no CA found, run pki/make_ca.sh first"
}

# new_ec_key <file>: new ECDSA P-256 private key (PKCS#8 PEM), readable only by us.
new_ec_key() {
    (umask 077 && openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out "$1" 2>/dev/null)
    chmod 600 "$1"
}

# cert_is_current <crt>: true if the file exists and was signed by the current CA.
# (Revocation is not checked here, so a revoked cert is NOT silently re-issued.)
cert_is_current() {
    [[ -f "$1" ]] && openssl verify -CAfile ca.crt "$1" >/dev/null 2>&1
}

# client_paths <name>: sets CRT and KEY for a client name ("svc" or a device id).
client_paths() {
    local name="$1"
    if [[ "$name" == "svc" ]]; then
        CRT="svc.crt"; KEY="svc.key"
    elif [[ "$name" =~ $DEVICE_ID_RE ]]; then
        CRT="devices/$name.crt"; KEY="devices/$name.key"
    else
        die "invalid name '$name': must be 'svc' or match $DEVICE_ID_RE"
    fi
}
