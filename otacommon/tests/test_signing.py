import base64
import dataclasses
import hashlib

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from otacommon import Manifest, sha256_file, sign_manifest, signing_string, verify_manifest

FIXED = Manifest(
    v=1,
    update_id="3f2b8c1e-7a4d-4e9b-9c2a-5d6e7f8a9b0c",
    device_model="esp32s3-sensor",
    target="dev01",
    version=3,
    url="https://192.168.137.1:8443/fw/esp32s3-sensor-3.bin",
    size=4096,
    sha256="ab" * 32,
)


@pytest.fixture(scope="module")
def keys():
    """A fresh P-256 key pair as PEM bytes (private, public)."""
    key = ec.generate_private_key(ec.SECP256R1())
    priv = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    pub = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return priv, pub


def test_signing_string_exact_bytes():
    expected = (
        b"ota-manifest-v1\n"
        b"3f2b8c1e-7a4d-4e9b-9c2a-5d6e7f8a9b0c\n"
        b"esp32s3-sensor\n"
        b"dev01\n"
        b"3\n"
        b"https://192.168.137.1:8443/fw/esp32s3-sensor-3.bin\n"
        b"4096\n" + b"ab" * 32
    )
    assert signing_string(FIXED) == expected
    assert not signing_string(FIXED).endswith(b"\n")


def test_signing_string_ignores_sig():
    assert signing_string(FIXED) == signing_string(dataclasses.replace(FIXED, sig="xyz"))


def test_sign_verify_round_trip(keys):
    priv, pub = keys
    signed = sign_manifest(FIXED, priv)
    assert signed.sig != ""
    assert verify_manifest(signed, pub)
    # signature survives a JSON round trip
    assert verify_manifest(Manifest.from_json(signed.to_json()), pub)


def test_sig_is_standard_base64_der(keys):
    signed = sign_manifest(FIXED, keys[0])
    der = base64.b64decode(signed.sig, validate=True)
    assert der[0] == 0x30  # DER SEQUENCE


def test_verify_with_key_file_paths(keys, tmp_path):
    priv_path, pub_path = tmp_path / "s.key", tmp_path / "s_pub.pem"
    priv_path.write_bytes(keys[0])
    pub_path.write_bytes(keys[1])
    signed = sign_manifest(FIXED, priv_path)
    assert verify_manifest(signed, str(pub_path))


def test_verify_fails_on_changed_field(keys):
    signed = sign_manifest(FIXED, keys[0])
    assert not verify_manifest(dataclasses.replace(signed, version=4), keys[1])


def test_verify_fails_on_other_key(keys):
    other = ec.generate_private_key(ec.SECP256R1())
    signed = sign_manifest(FIXED, other)
    assert not verify_manifest(signed, keys[1])


@pytest.mark.parametrize("sig", ["", "not base64!!", "AAAA", "MEUCIQ"])
def test_verify_fails_on_garbage_sig(keys, sig):
    assert not verify_manifest(dataclasses.replace(FIXED, sig=sig), keys[1])


def test_sha256_file(tmp_path):
    data = bytes(i % 251 for i in range(4096))
    path = tmp_path / "fw.bin"
    path.write_bytes(data)
    assert sha256_file(path) == hashlib.sha256(data).hexdigest()
