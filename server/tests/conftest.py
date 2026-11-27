"""Shared fixtures: a temp DATA_DIR, a throwaway signing key and a fake MQTT publisher."""

import dataclasses
import io

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from server.admin_app import create_admin_app
from server.config import ROOT, Config
from server.db import Database
from server.fw_app import create_fw_app
from server.mqtt_registry import PublishError

FIRMWARE = bytes(i % 251 for i in range(4096))
REAL_PKI = ROOT / "pki" / "out"


class FakePublisher:
    """Records what would have been published. Set .fail = True to simulate a broker outage."""

    def __init__(self):
        self.sent = []
        self.fail = False

    def publish(self, topic, payload, qos=1, retain=False):
        if self.fail:
            raise PublishError("broker down (fake)")
        self.sent.append({"topic": topic, "payload": payload, "qos": qos, "retain": retain})


def make_config(pki_dir, data_dir, **changes) -> Config:
    cfg = Config(
        pki_dir=pki_dir,
        data_dir=data_dir,
        mqtt_host="127.0.0.1",
        mqtt_port=8883,
        public_host="192.168.137.1",
        https_port=8443,
        admin_port=8000,
        device_model="esp32s3-sensor",
        fw_client_cert="required",
    )
    return dataclasses.replace(cfg, **changes)


@pytest.fixture
def cfg(tmp_path) -> Config:
    """Config with a temp DATA_DIR and a temp PKI_DIR holding only a fresh signing key pair."""
    pki = tmp_path / "pki"
    pki.mkdir()
    key = ec.generate_private_key(ec.SECP256R1())
    (pki / "signing.key").write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
    )
    (pki / "signing_pub.pem").write_bytes(
        key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
    )
    return make_config(pki, tmp_path / "data")


@pytest.fixture
def db(cfg):
    d = Database(cfg.db_path)
    yield d
    d.close()


@pytest.fixture
def publisher():
    return FakePublisher()


@pytest.fixture
def admin(cfg, db, publisher):
    return TestClient(create_admin_app(cfg, db, publisher))


@pytest.fixture
def fw(cfg):
    return TestClient(create_fw_app(cfg))


def upload(admin, version, data=FIRMWARE, note=""):
    return admin.post(
        "/api/releases",
        files={"file": ("fw.bin", io.BytesIO(data), "application/octet-stream")},
        data={"version": str(version), "note": note},
    )
