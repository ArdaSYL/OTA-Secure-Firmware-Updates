"""Check the committed files in docs/test-vectors/ against expected.json.

The firmware team runs the same vectors in C, so if this passes both
implementations are tested against identical inputs.
"""

import json
from pathlib import Path

import pytest

from otacommon import Manifest, check_manifest, load_public_key, sha256_file, signing_string

VECTORS = Path(__file__).resolve().parents[2] / "docs" / "test-vectors"
EXPECTED = json.loads((VECTORS / "expected.json").read_text(encoding="utf-8"))
DEVICE = EXPECTED["_device"]
PUB = load_public_key(VECTORS / EXPECTED["_public_key"])

MANIFESTS = [n for n in EXPECTED if n.startswith("manifest_")]
FIRMWARE = [n for n in EXPECTED if n.endswith(".bin")]


def run_check(raw) -> str | None:
    try:
        check_manifest(raw, PUB, DEVICE["id"], DEVICE["model"], DEVICE["running_version"])
        return None
    except ValueError as e:
        return str(e)


@pytest.mark.parametrize("name", MANIFESTS)
def test_manifest_vector(name):
    raw = (VECTORS / name).read_bytes()
    assert run_check(raw) == EXPECTED[name].get("reason")


@pytest.mark.parametrize("name", FIRMWARE)
def test_firmware_vector(name):
    m = Manifest.from_json((VECTORS / EXPECTED[name]["manifest"]).read_bytes())
    path = VECTORS / name
    assert path.stat().st_size == m.size
    matches = sha256_file(path) == m.sha256
    assert matches == (EXPECTED[name]["result"] == "accept")


def test_firmware_bytes_pattern():
    data = (VECTORS / "firmware.bin").read_bytes()
    assert data == bytes(i % 251 for i in range(4096))


def test_signing_string_vector():
    info = EXPECTED["signing_string_valid.txt"]
    m = Manifest.from_json((VECTORS / info["manifest"]).read_bytes())
    assert (VECTORS / "signing_string_valid.txt").read_bytes() == signing_string(m)
