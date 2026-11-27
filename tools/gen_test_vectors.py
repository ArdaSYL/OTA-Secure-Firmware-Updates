"""Generate TEST-ONLY vectors into docs/test-vectors/.

    python tools/gen_test_vectors.py

Everything is deterministic (fixed key, fixed firmware bytes, fixed
update_id) EXCEPT the signatures: ECDSA uses a random nonce, so every run
produces different (but equally valid) "sig" values.

!!! test_signing.key is PUBLIC. It must NEVER be used to sign real firmware. !!!
"""

import base64
import dataclasses
import hashlib
import json
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))  # so "import otacommon" works when run as a script

from otacommon import DEVICE_MODEL, Manifest, check_manifest, sign_manifest, signing_string  # noqa: E402

OUT = ROOT / "docs" / "test-vectors"

DEVICE_ID = "dev01"
RUNNING_VERSION = 2
FW_SIZE = 4096
UPDATE_ID = "3f2b8c1e-7a4d-4e9b-9c2a-5d6e7f8a9b0c"  # fixed uuid4 so the vectors are stable


def test_key() -> ec.EllipticCurvePrivateKey:
    """Deterministic P-256 key derived from a public phrase. TEST ONLY."""
    seed = hashlib.sha256(b"ota-test-vectors: TEST ONLY, NEVER USE IN PRODUCTION").digest()
    return ec.derive_private_key(int.from_bytes(seed, "big"), ec.SECP256R1())


def write_json(name: str, data: dict) -> None:
    (OUT / name).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n")


def flip_last_sig_byte(sig_b64: str) -> str:
    """Flip one bit in the last byte of the DER signature (keeps the DER structure valid)."""
    der = bytearray(base64.b64decode(sig_b64))
    der[-1] ^= 0x01
    return base64.b64encode(bytes(der)).decode("ascii")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)

    # --- key pair
    key = test_key()
    priv_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    pub_pem = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    (OUT / "test_signing.key").write_bytes(priv_pem)
    (OUT / "test_signing_pub.pem").write_bytes(pub_pem)

    # --- fake firmware: bytes i % 251, and a copy with one byte changed
    firmware = bytes(i % 251 for i in range(FW_SIZE))
    tampered = bytearray(firmware)
    tampered[1000] ^= 0xFF
    (OUT / "firmware.bin").write_bytes(firmware)
    (OUT / "firmware_tampered.bin").write_bytes(bytes(tampered))

    # --- the valid manifest for dev01, version 3
    base = Manifest(
        v=1,
        update_id=UPDATE_ID,
        device_model=DEVICE_MODEL,
        target=DEVICE_ID,
        version=RUNNING_VERSION + 1,
        url="https://192.168.137.1:8443/fw/esp32s3-sensor-3.bin",
        size=FW_SIZE,
        sha256=hashlib.sha256(firmware).hexdigest(),
    )
    valid = sign_manifest(base, key)

    manifests = {
        "manifest_valid.json": valid,
        "manifest_bad_sig.json": dataclasses.replace(valid, sig=flip_last_sig_byte(valid.sig)),
        "manifest_tampered_field.json": dataclasses.replace(valid, version=4),  # changed AFTER signing
        "manifest_wrong_model.json": sign_manifest(
            dataclasses.replace(base, device_model="esp32c3-other"), key
        ),
        "manifest_wrong_target.json": sign_manifest(dataclasses.replace(base, target="dev02"), key),
        "manifest_downgrade.json": sign_manifest(dataclasses.replace(base, version=1), key),
    }
    for name, m in manifests.items():
        write_json(name, m.to_dict())

    (OUT / "signing_string_valid.txt").write_bytes(signing_string(valid))

    # --- what a device dev01 running version 2 must do with each file
    expected = {
        "_device": {"id": DEVICE_ID, "model": DEVICE_MODEL, "running_version": RUNNING_VERSION},
        "_public_key": "test_signing_pub.pem",
        "manifest_valid.json": {"result": "accept"},
        "manifest_bad_sig.json": {"result": "reject", "reason": "bad_signature"},
        "manifest_tampered_field.json": {"result": "reject", "reason": "bad_signature"},
        "manifest_wrong_model.json": {"result": "reject", "reason": "bad_model"},
        "manifest_wrong_target.json": {"result": "reject", "reason": "wrong_target"},
        "manifest_downgrade.json": {"result": "reject", "reason": "downgrade"},
        "firmware.bin": {"manifest": "manifest_valid.json", "result": "accept"},
        "firmware_tampered.bin": {
            "manifest": "manifest_valid.json",
            "result": "reject",
            "reason": "hash_mismatch",
        },
        "signing_string_valid.txt": {"manifest": "manifest_valid.json", "result": "signing_string"},
    }
    write_json("expected.json", expected)

    # --- self-check: the reference implementation must agree with expected.json
    for name, m in manifests.items():
        want = expected[name].get("reason")
        try:
            check_manifest(m, key.public_key(), DEVICE_ID, DEVICE_MODEL, RUNNING_VERSION)
            got = None
        except ValueError as e:
            got = str(e)
        assert got == want, f"{name}: expected {want}, got {got}"

    print(f"Wrote {len(list(OUT.iterdir()))} files to {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
