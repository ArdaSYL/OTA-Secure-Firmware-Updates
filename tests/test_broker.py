"""Security tests for the Mosquitto broker (mutual TLS + ACL).

Needs the PKI and a running broker:
    bash pki/bootstrap.sh
    docker compose up -d broker
    python -m pytest tests/test_broker.py            # fast tests
    python -m pytest tests/test_broker.py -m slow    # revocation test (restarts the broker)
"""

import datetime
import queue
import shutil
import socket
import subprocess
import threading
import time
import uuid
from pathlib import Path

import paho.mqtt.client as mqtt
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from otacommon.topics import ota_topic, telemetry_topic

ROOT = Path(__file__).resolve().parents[1]
PKI = ROOT / "pki" / "out"
CA_CRT = PKI / "ca.crt"
HOST, PORT = "localhost", 8883
TIMEOUT = 5.0  # seconds to wait for CONNACK / SUBACK / a message


def broker_reachable() -> bool:
    try:
        with socket.create_connection((HOST, PORT), timeout=1):
            return True
    except OSError:
        return False


pytestmark = [
    pytest.mark.skipif(not CA_CRT.exists(), reason="no PKI in pki/out: run `bash pki/bootstrap.sh` first"),
    pytest.mark.skipif(
        not broker_reachable(),
        reason=f"broker not reachable on {HOST}:{PORT}: start it with `docker compose up -d broker`",
    ),
]


# ---------------------------------------------------------------- helpers


class Refused(Exception):
    """The broker did not accept the connection."""


def cert_files(name: str) -> tuple[Path, Path]:
    """(cert, key) for a cert name, using the file names from docs/contract.md."""
    if name == "svc":
        return PKI / "svc.crt", PKI / "svc.key"
    return PKI / "devices" / f"{name}.crt", PKI / "devices" / f"{name}.key"


def connect(name=None, *, certfile=None, keyfile=None) -> mqtt.Client:
    """Connect over TLS as cert <name> and wait for a successful CONNACK.

    name=None and no certfile -> connect WITHOUT a client certificate.
    Raises Refused if the TLS handshake or the MQTT connect fails.
    """
    if name is not None:
        certfile, keyfile = cert_files(name)
    client_id = f"test-{name or 'nocert'}-{uuid.uuid4().hex[:8]}"
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
    client.tls_set(
        ca_certs=str(CA_CRT),
        certfile=str(certfile) if certfile else None,
        keyfile=str(keyfile) if keyfile else None,
    )

    done = threading.Event()
    result = {}

    def on_connect(c, userdata, flags, reason_code, properties):
        result["rc"] = reason_code
        done.set()

    def on_disconnect(c, userdata, flags, reason_code, properties):
        done.set()  # e.g. TLS 1.3: the server rejects the cert after the handshake

    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    try:
        client.connect(HOST, PORT, keepalive=30)
    except OSError as e:  # ssl.SSLError is an OSError
        raise Refused(f"TLS/socket error: {e!r}") from e

    client.loop_start()
    done.wait(TIMEOUT)
    rc = result.get("rc")
    if rc is None or rc.is_failure:
        client.loop_stop()
        client.disconnect()
        raise Refused(f"no successful CONNACK (reason code: {rc})")
    return client


@pytest.fixture
def clients():
    """Factory: clients(name) connects and disconnects automatically after the test."""
    made = []

    def _connect(name=None, **kwargs):
        c = connect(name, **kwargs)
        made.append(c)
        return c

    yield _connect
    for c in made:
        c.disconnect()
        c.loop_stop()


def subscribe(client: mqtt.Client, *topics: str) -> "queue.Queue[tuple[str, bytes]]":
    """Subscribe to topics (QoS 1), wait for SUBACK, return a queue of (topic, payload)."""
    inbox = queue.Queue()
    acked = threading.Event()
    client.on_message = lambda c, u, msg: inbox.put((msg.topic, msg.payload))
    client.on_subscribe = lambda c, u, mid, reason_codes, props: acked.set()
    client.subscribe([(t, 1) for t in topics])
    assert acked.wait(TIMEOUT), "no SUBACK"
    return inbox


def publish(client: mqtt.Client, topic: str, payload: bytes, qos: int) -> None:
    client.publish(topic, payload, qos=qos).wait_for_publish(TIMEOUT)


def wait_for(inbox, topic: str, payload: bytes) -> list:
    """Wait until (topic, payload) arrives; return everything received up to then."""
    seen = []
    deadline = time.monotonic() + TIMEOUT
    while time.monotonic() < deadline:
        try:
            msg = inbox.get(timeout=0.1)
        except queue.Empty:
            continue
        seen.append(msg)
        if msg == (topic, payload):
            time.sleep(0.3)  # catch anything that might still be in flight
            while not inbox.empty():
                seen.append(inbox.get())
            return seen
    raise AssertionError(f"did not receive {payload!r} on {topic}; got {seen}")


def marker(label: str) -> bytes:
    """A unique payload, so messages from other tests/clients cannot confuse us."""
    return f"{label}-{uuid.uuid4().hex}".encode()


def make_foreign_client_cert(directory: Path, cn: str = "dev01") -> tuple[Path, Path]:
    """A throwaway CA (same name as ours, different key) and a client cert signed by it."""
    now = datetime.datetime.now(datetime.timezone.utc)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "SecureOTA Student CA")])
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(ca_key, hashes.SHA256())
    )
    key = ec.generate_private_key(ec.SECP256R1())
    cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)]))
        .issuer_name(ca_cert.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    crt_path, key_path = directory / f"{cn}.crt", directory / f"{cn}.key"
    crt_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return crt_path, key_path


# ---------------------------------------------------------------- authentication


def test_svc_connects(clients):
    clients("svc")


def test_dev01_connects(clients):
    clients("dev01")


def test_no_client_cert_refused():
    with pytest.raises(Refused):
        connect(None)


def test_cert_from_foreign_ca_refused(tmp_path):
    crt, key = make_foreign_client_cert(tmp_path)
    with pytest.raises(Refused):
        connect(certfile=crt, keyfile=key)


# ---------------------------------------------------------------- authorisation (ACL)


def test_device_telemetry_reaches_svc(clients):
    svc, dev01 = clients("svc"), clients("dev01")
    inbox = subscribe(svc, "devices/#")
    msg = marker("telemetry")
    publish(dev01, telemetry_topic("dev01"), msg, qos=0)
    wait_for(inbox, telemetry_topic("dev01"), msg)


def test_device_cannot_publish_as_other_device(clients):
    svc, dev01 = clients("svc"), clients("dev01")
    inbox = subscribe(svc, "devices/#")
    forged, good = marker("forged"), marker("good")
    publish(dev01, telemetry_topic("dev02"), forged, qos=0)  # must be dropped by the ACL
    publish(dev01, telemetry_topic("dev01"), good, qos=0)  # sent after, arrives after
    seen = wait_for(inbox, telemetry_topic("dev01"), good)
    assert all(payload != forged for _, payload in seen)


def test_device_receives_only_own_ota(clients):
    svc, dev01 = clients("svc"), clients("dev01")
    # The ACL may refuse the second subscription outright; either way nothing may arrive.
    inbox = subscribe(dev01, ota_topic("dev01"), ota_topic("dev02"))
    other, own = marker("ota-dev02"), marker("ota-dev01")
    publish(svc, ota_topic("dev02"), other, qos=1)
    publish(svc, ota_topic("dev01"), own, qos=1)
    seen = wait_for(inbox, ota_topic("dev01"), own)
    assert all(topic != ota_topic("dev02") for topic, _ in seen)


# ---------------------------------------------------------------- revocation


def wait_for_broker(timeout: float = 30.0) -> None:
    """After a restart, wait until svc can connect again."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            c = connect("svc")
            c.disconnect()
            c.loop_stop()
            return
        except Refused:
            if time.monotonic() > deadline:
                raise
            time.sleep(1)


@pytest.mark.slow
def test_revoked_cert_refused(clients):
    if shutil.which("docker") is None:
        pytest.skip("docker not found")
    subprocess.run([str(ROOT / "pki" / "revoke.sh"), "rogue01"], cwd=ROOT, check=True, timeout=60)
    subprocess.run(["docker", "compose", "restart", "broker"], cwd=ROOT, check=True, timeout=120)
    wait_for_broker()

    with pytest.raises(Refused):
        connect("rogue01")
    clients("dev01")  # a cert that is not revoked still works
