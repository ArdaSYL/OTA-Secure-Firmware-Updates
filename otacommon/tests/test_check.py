import dataclasses
import json

import pytest
from cryptography.hazmat.primitives.asymmetric import ec

from otacommon import Manifest, check_manifest, sign_manifest

DEVICE = "dev01"
MODEL = "esp32s3-sensor"
RUNNING = 2

KEY = ec.generate_private_key(ec.SECP256R1())
PUB = KEY.public_key()

BASE = Manifest(
    v=1,
    update_id="3f2b8c1e-7a4d-4e9b-9c2a-5d6e7f8a9b0c",
    device_model=MODEL,
    target=DEVICE,
    version=3,
    url="https://192.168.137.1:8443/fw/esp32s3-sensor-3.bin",
    size=4096,
    sha256="ab" * 32,
)


def signed(**changes) -> Manifest:
    return sign_manifest(dataclasses.replace(BASE, **changes), KEY)


def reason_of(m) -> str:
    with pytest.raises(ValueError) as exc:
        check_manifest(m, PUB, DEVICE, MODEL, RUNNING)
    return str(exc.value)


def signed_dict(**changes) -> dict:
    return signed().to_dict() | changes


# ---------------------------------------------------------------- accepted

def test_valid_manifest_accepted():
    assert check_manifest(signed(), PUB, DEVICE, MODEL, RUNNING) is None


def test_valid_raw_json_accepted():
    assert check_manifest(signed().to_json(), PUB, DEVICE, MODEL, RUNNING) is None


def test_json_key_order_does_not_matter():
    d = signed().to_dict()
    reordered = json.dumps(dict(reversed(list(d.items()))))
    assert check_manifest(reordered, PUB, DEVICE, MODEL, RUNNING) is None


def test_broadcast_target_accepted():
    assert check_manifest(signed(target="*"), PUB, DEVICE, MODEL, RUNNING) is None


def test_unknown_extra_keys_ignored():
    raw = json.dumps(signed_dict(extra="hello"))
    assert check_manifest(raw, PUB, DEVICE, MODEL, RUNNING) is None


# ---------------------------------------------------------------- malformed

@pytest.mark.parametrize(
    "raw",
    [
        "{not json",
        "[]",
        "null",
        b"\xff\xfe",
        json.dumps({k: v for k, v in signed_dict().items() if k != "sha256"}),  # missing field
        json.dumps({k: v for k, v in signed_dict().items() if k != "sig"}),  # missing sig
        json.dumps(signed_dict(version="3")),  # string instead of int
        json.dumps(signed_dict(version=3.0)),  # float instead of int
        json.dumps(signed_dict(size=True)),  # bool instead of int
        json.dumps(signed_dict(size=0)),
        json.dumps(signed_dict(version=-1)),
        json.dumps(signed_dict(url="http://192.168.137.1/fw.bin")),  # not https
        json.dumps(signed_dict(sha256="AB" * 32)),  # uppercase hex
        json.dumps(signed_dict(sha256="ab" * 31)),  # too short
        json.dumps(signed_dict(target="dev01\n*")),  # newline would fake a field
        json.dumps(signed_dict(update_id="")),
        json.dumps(signed_dict(v=2)),  # wrong manifest version
        json.dumps(signed_dict(v="1")),
    ],
)
def test_malformed(raw):
    assert reason_of(raw) == "malformed"


def test_malformed_dataclass_with_wrong_v():
    assert reason_of(dataclasses.replace(signed(), v=2)) == "malformed"


def test_malformed_other_type():
    assert reason_of(12345) == "malformed"


# ---------------------------------------------------------------- bad_signature

def test_bad_signature_tampered_field():
    assert reason_of(dataclasses.replace(signed(), version=99)) == "bad_signature"


def test_bad_signature_tampered_url():
    m = dataclasses.replace(signed(), url="https://evil.example/fw.bin")
    assert reason_of(m) == "bad_signature"


def test_bad_signature_other_key():
    other = ec.generate_private_key(ec.SECP256R1())
    assert reason_of(sign_manifest(BASE, other)) == "bad_signature"


def test_bad_signature_empty_sig():
    assert reason_of(BASE) == "bad_signature"


# ---------------------------------------------------------------- remaining rules

def test_bad_model():
    assert reason_of(signed(device_model="esp32c3-other")) == "bad_model"


def test_wrong_target():
    assert reason_of(signed(target="dev02")) == "wrong_target"


@pytest.mark.parametrize("version", [0, 1, RUNNING])
def test_downgrade_or_same_version(version):
    assert reason_of(signed(version=version)) == "downgrade"


# ---------------------------------------------------------------- order of rules

def test_order_signature_before_model():
    m = dataclasses.replace(signed(), device_model="esp32c3-other")  # model wrong AND sig broken
    assert reason_of(m) == "bad_signature"


def test_order_model_before_target():
    assert reason_of(signed(device_model="other", target="dev02")) == "bad_model"


def test_order_target_before_downgrade():
    assert reason_of(signed(target="dev02", version=1)) == "wrong_target"


def test_order_malformed_before_signature():
    assert reason_of(json.dumps(signed_dict(v=2, sig="garbage"))) == "malformed"
