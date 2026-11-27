"""Manifest signing and verification (contract sections 8.1 and 8.2).

sig = base64( DER( ECDSA-P256( SHA-256(signing_string) ) ) )
"""

import base64
import binascii
import dataclasses
import hashlib
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from .models import Manifest

SIGNING_PREFIX = "ota-manifest-v1"


def signing_string(m: Manifest) -> bytes:
    """The exact bytes that get signed: fields joined by "\\n", no trailing newline."""
    parts = [
        SIGNING_PREFIX,
        m.update_id,
        m.device_model,
        m.target,
        str(m.version),
        m.url,
        str(m.size),
        m.sha256,
    ]
    return "\n".join(parts).encode("utf-8")


# ---------------------------------------------------------------- keys

def load_private_key(path) -> ec.EllipticCurvePrivateKey:
    """Load an ECDSA P-256 private key from a PEM file (e.g. pki/out/signing.key)."""
    return _private_key(Path(path).read_bytes())


def load_public_key(path) -> ec.EllipticCurvePublicKey:
    """Load an ECDSA P-256 public key from a PEM file (e.g. pki/out/signing_pub.pem)."""
    return _public_key(Path(path).read_bytes())


def _private_key(key) -> ec.EllipticCurvePrivateKey:
    """Accept a key object, PEM bytes, or a path to a PEM file."""
    if isinstance(key, (str, Path)):
        return load_private_key(key)
    if isinstance(key, bytes):
        key = serialization.load_pem_private_key(key, password=None)
    _require_p256(key, ec.EllipticCurvePrivateKey)
    return key


def _public_key(key) -> ec.EllipticCurvePublicKey:
    """Accept a key object, PEM bytes, or a path to a PEM file."""
    if isinstance(key, (str, Path)):
        return load_public_key(key)
    if isinstance(key, bytes):
        key = serialization.load_pem_public_key(key)
    _require_p256(key, ec.EllipticCurvePublicKey)
    return key


def _require_p256(key, kind) -> None:
    if not isinstance(key, kind) or not isinstance(key.curve, ec.SECP256R1):
        raise ValueError("signing key must be ECDSA P-256")


# ---------------------------------------------------------------- sign / verify

def sign_manifest(m: Manifest, private_key_pem) -> Manifest:
    """Return a copy of m with sig filled in. private_key_pem: PEM bytes, path, or key."""
    key = _private_key(private_key_pem)
    der = key.sign(signing_string(m), ec.ECDSA(hashes.SHA256()))
    return dataclasses.replace(m, sig=base64.b64encode(der).decode("ascii"))


def verify_manifest(m: Manifest, public_key_pem) -> bool:
    """True if m.sig is a valid signature of m. public_key_pem: PEM bytes, path, or key."""
    key = _public_key(public_key_pem)
    try:
        der = base64.b64decode(m.sig, validate=True)
        key.verify(der, signing_string(m), ec.ECDSA(hashes.SHA256()))
        return True
    except (InvalidSignature, binascii.Error, ValueError, TypeError):
        return False


# ---------------------------------------------------------------- files

def sha256_file(path) -> str:
    """SHA-256 of a file as 64 lowercase hex characters."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(64 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()
