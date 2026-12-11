"""Fakes for the simulator tests: an MQTT publisher, a downloader and a manifest signer.

Manifests are signed with the TEST-ONLY key in docs/test-vectors/.
"""

import hashlib
import json
import uuid
from pathlib import Path

import pytest

from otacommon import Manifest, Status, sign_manifest
from simulator.device import SimDevice
from simulator.download import DownloadError
from simulator.flash import Flash

ROOT = Path(__file__).resolve().parents[2]
VECTORS = ROOT / "docs" / "test-vectors"
TEST_KEY = VECTORS / "test_signing.key"
TEST_PUB = VECTORS / "test_signing_pub.pem"
FIRMWARE = (VECTORS / "firmware.bin").read_bytes()
MODEL = "esp32s3-sensor"
FINAL_STATES = ("updated", "rejected", "rolled_back", "failed")


class FakePublisher:
    def __init__(self):
        self.sent = []

    def __call__(self, topic, payload, qos=0, retain=False):
        self.sent.append({"topic": topic, "payload": payload, "qos": qos, "retain": retain})

    def statuses(self):
        """Every status message, parsed and validated like the server does."""
        out = []
        for msg in self.sent:
            if msg["topic"].endswith("/status"):
                assert msg["qos"] == 1 and msg["retain"], "status must be QoS 1 + retained"
                Status.from_json(msg["payload"])
                out.append(json.loads(msg["payload"]))
        return out

    def states(self):
        return [s["state"] for s in self.statuses()]

    def last(self):
        return self.statuses()[-1]

    def clear(self):
        self.sent.clear()


class FakeDownload:
    """download(url) -> chunks of `body`, or raises `error`. Counts chunks actually pulled."""

    def __init__(self, body: bytes = FIRMWARE, error: Exception = None, chunk: int = 1024):
        self.body = body
        self.error = error
        self.chunk = chunk
        self.urls = []
        self.chunks_sent = 0
        self.closed = False

    def __call__(self, url):
        self.urls.append(url)
        return self._gen()

    def _gen(self):
        try:
            if self.error:
                raise self.error
            for i in range(0, len(self.body), self.chunk):
                self.chunks_sent += 1
                yield self.body[i:i + self.chunk]
        finally:
            self.closed = True


def signed(version=3, body=FIRMWARE, target="dev01", url="https://127.0.0.1:8443/fw/v3.bin", **fields) -> str:
    """A manifest JSON for body, signed with the test key. **fields change it before signing."""
    m = Manifest(v=1, update_id=str(uuid.uuid4()), device_model=MODEL, target=target, version=version,
                 url=url, size=len(body), sha256=hashlib.sha256(body).hexdigest())
    m = Manifest(**{**m.to_dict(), **fields})
    return sign_manifest(m, TEST_KEY).to_json()


@pytest.fixture
def state_dir(tmp_path):
    return tmp_path / "state"


@pytest.fixture
def make_device(state_dir):
    """make_device(version=2, download=None, fail_selftest=False) -> (device, publisher, download).

    Each call is a new "boot" on the same fake flash folder.
    """

    def _make(version=2, download=None, fail_selftest=False, device_id="dev01"):
        flash = Flash.open(state_dir / device_id, seed_version=version)
        pub = FakePublisher()
        dl = download or FakeDownload()
        device = SimDevice(device_id, flash, TEST_PUB, pub, dl, model=MODEL, fail_selftest=fail_selftest)
        return device, pub, dl

    return _make


__all__ = ["DownloadError", "FakeDownload", "FakePublisher", "FINAL_STATES", "FIRMWARE", "MODEL",
           "ROOT", "TEST_PUB", "VECTORS", "signed"]
