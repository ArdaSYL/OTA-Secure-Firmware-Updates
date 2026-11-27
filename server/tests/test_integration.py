"""Integration tests with the real PKI (pki/out) and, for MQTT, the running broker.

    docker compose up -d            # broker on localhost:8883
    python -m pytest server/tests/test_integration.py -v
"""

import json
import queue
import socket
import ssl
import threading
import time
import uuid

import httpx
import paho.mqtt.client as mqtt
import pytest
import uvicorn
from fastapi.testclient import TestClient

from otacommon import Manifest, check_manifest, verify_manifest
from otacommon.topics import ota_topic, status_topic
from server.admin_app import create_admin_app
from server.db import Database
from server.fw_app import create_fw_app, fw_tls_options
from server.mqtt_registry import MqttRegistry

from .conftest import FIRMWARE, REAL_PKI, make_config, upload

MODEL = "esp32s3-sensor"


def broker_up() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", 8883), timeout=1):
            return True
    except OSError:
        return False


needs_pki = pytest.mark.skipif(not (REAL_PKI / "svc.crt").exists(), reason="no PKI: run pki/bootstrap.sh")
needs_broker = pytest.mark.skipif(not broker_up(), reason="broker not reachable on 127.0.0.1:8883: docker compose up -d")


@pytest.fixture
def real_cfg(tmp_path):
    return make_config(REAL_PKI, tmp_path / "data", public_host="127.0.0.1")


def device_client(device_id: str) -> mqtt.Client:
    """A paho client that connects as a device using its cert from pki/out."""
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"test-{device_id}-{uuid.uuid4().hex[:6]}")
    c.tls_set(
        ca_certs=str(REAL_PKI / "ca.crt"),
        certfile=str(REAL_PKI / "devices" / f"{device_id}.crt"),
        keyfile=str(REAL_PKI / "devices" / f"{device_id}.key"),
    )
    connected = threading.Event()
    c.on_connect = lambda cl, u, f, rc, p: connected.set() if not rc.is_failure else None
    c.connect("127.0.0.1", 8883, keepalive=30)
    c.loop_start()
    assert connected.wait(5), f"{device_id} could not connect"
    return c


# ---------------------------------------------------------------- MQTT (needs broker)


@needs_pki
@needs_broker
def test_push_reaches_dev01_and_status_reaches_registry(real_cfg):
    db = Database(real_cfg.db_path)
    registry = MqttRegistry(real_cfg, db, client_id=f"test-server-{uuid.uuid4().hex[:6]}")
    registry.start()
    dev01 = device_client("dev01")
    try:
        assert registry.connected.wait(10), "registry did not connect as svc"

        inbox = queue.Queue()
        subscribed = threading.Event()
        dev01.on_message = lambda c, u, msg: inbox.put((msg.topic, msg.payload))
        dev01.on_subscribe = lambda c, u, mid, rcs, p: subscribed.set()
        dev01.subscribe(ota_topic("dev01"), qos=1)
        assert subscribed.wait(5)

        admin = TestClient(create_admin_app(real_cfg, db, registry))
        assert upload(admin, 3).status_code == 201
        r = admin.post("/api/push", json={"version": 3, "target": "dev01"})
        assert r.status_code == 200, r.text
        update_id = r.json()["update_id"]

        # dev01 receives the manifest and accepts it (running version 2)
        topic, payload = inbox.get(timeout=5)
        assert topic == "devices/dev01/ota"
        m = Manifest.from_json(payload)
        assert m.update_id == update_id
        assert verify_manifest(m, REAL_PKI / "signing_pub.pem")
        assert check_manifest(payload, REAL_PKI / "signing_pub.pem", "dev01", MODEL, 2) is None

        # dev01 reports progress; the registry stores it. (Not retained, to keep the broker clean.)
        report = {"id": "dev01", "fw_version": 2, "state": "downloading", "reason": None,
                  "update_id": update_id, "uptime_ms": 1234, "metrics": None}
        dev01.publish(status_topic("dev01"), json.dumps(report), qos=1).wait_for_publish(5)
        deadline = time.monotonic() + 5
        while not db.events(update_id=update_id) and time.monotonic() < deadline:
            time.sleep(0.1)
        [event] = db.events(update_id=update_id)
        assert event["state"] == "downloading" and event["device_id"] == "dev01"
        assert db.device("dev01")["update_id"] == update_id
    finally:
        dev01.disconnect()
        dev01.loop_stop()
        registry.stop()
        db.close()


# ---------------------------------------------------------------- HTTPS download (no broker needed)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def https_server(real_cfg, request):
    """Run the firmware app over real TLS on a free port, in a thread."""
    import dataclasses

    cfg = dataclasses.replace(real_cfg, fw_client_cert=request.param)
    cfg.fw_dir.mkdir(parents=True)
    (cfg.fw_dir / "v3.bin").write_bytes(FIRMWARE)
    port = free_port()
    server = uvicorn.Server(
        uvicorn.Config(create_fw_app(cfg), host="127.0.0.1", port=port, log_level="warning", **fw_tls_options(cfg))
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started
    yield f"https://localhost:{port}"
    server.should_exit = True
    thread.join(5)


def tls_context(with_client_cert: bool) -> ssl.SSLContext:
    ctx = ssl.create_default_context(cafile=str(REAL_PKI / "ca.crt"))
    if with_client_cert:
        ctx.load_cert_chain(str(REAL_PKI / "devices" / "dev01.crt"), str(REAL_PKI / "devices" / "dev01.key"))
    return ctx


@needs_pki
@pytest.mark.parametrize("https_server", ["required"], indirect=True)
def test_https_download_requires_client_cert(https_server):
    with httpx.Client(verify=tls_context(True)) as http:
        r = http.get(f"{https_server}/fw/v3.bin")
    assert r.status_code == 200 and r.content == FIRMWARE
    assert r.headers["content-length"] == str(len(FIRMWARE))

    with pytest.raises(httpx.TransportError):
        with httpx.Client(verify=tls_context(False)) as http:
            http.get(f"{https_server}/fw/v3.bin")


@needs_pki
@pytest.mark.parametrize("https_server", ["none"], indirect=True)
def test_https_download_without_client_cert_when_disabled(https_server):
    with httpx.Client(verify=tls_context(False)) as http:
        r = http.get(f"{https_server}/fw/v3.bin")
    assert r.status_code == 200 and r.content == FIRMWARE
