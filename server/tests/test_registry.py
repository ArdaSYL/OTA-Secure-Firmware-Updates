import json

import pytest

from server.config import ROOT, Config
from server.mqtt_registry import handle_message


def status(**fields) -> bytes:
    base = {"id": "dev01", "fw_version": 2, "state": "online", "reason": None,
            "update_id": None, "uptime_ms": 1000, "metrics": None}
    return json.dumps({**base, **fields}).encode()


TELEMETRY = json.dumps({"id": "dev01", "seq": 1, "uptime_ms": 10, "temp_c": 22.5, "fw_version": 2}).encode()


def test_status_updates_device_and_logs_event(db):
    metrics = {"verify_ms": 12, "download_ms": 840, "total_ms": 3900, "bytes": 4096}
    assert handle_message(db, "devices/dev01/status", status(state="updated", fw_version=3, update_id="u1", metrics=metrics), now=100.0)
    d = db.device("dev01")
    assert (d["fw_version"], d["state"], d["update_id"], d["last_seen"], d["online"]) == (3, "updated", "u1", 100.0, True)
    [e] = db.events()
    assert (e["ts"], e["device_id"], e["state"], e["update_id"], e["metrics"]) == (100.0, "dev01", "updated", "u1", metrics)


def test_rejected_status_keeps_reason(db):
    handle_message(db, "devices/dev01/status", status(state="rejected", reason="bad_signature", update_id="u2"))
    assert db.device("dev01")["reason"] == "bad_signature"
    assert db.events()[0]["reason"] == "bad_signature"


def test_telemetry_stored_and_device_online(db):
    assert handle_message(db, "devices/dev01/telemetry", TELEMETRY, now=50.0)
    [t] = db.telemetry("dev01")
    assert (t["ts"], t["seq"], t["temp_c"], t["fw_version"]) == (50.0, 1, 22.5, 2)
    d = db.device("dev01")
    assert d["online"] is True and d["state"] == "online" and d["fw_version"] == 2


def test_last_will_marks_offline_and_keeps_fw_version(db):
    handle_message(db, "devices/dev01/status", status(fw_version=3))
    assert handle_message(db, "devices/dev01/status", json.dumps({"id": "dev01", "state": "offline"}).encode())
    d = db.device("dev01")
    assert d["online"] is False and d["state"] == "offline" and d["fw_version"] == 3
    assert [e["state"] for e in db.events()] == ["offline", "online"]  # newest first


def test_telemetry_after_offline_brings_device_back_online(db):
    handle_message(db, "devices/dev01/status", json.dumps({"id": "dev01", "state": "offline"}).encode())
    handle_message(db, "devices/dev01/telemetry", TELEMETRY)
    d = db.device("dev01")
    assert d["online"] is True and d["state"] == "online"


def test_retained_status_updates_device_but_is_not_a_new_event(db):
    assert handle_message(db, "devices/dev01/status", status(state="updated"), retained=True)
    assert db.device("dev01")["state"] == "updated"
    assert db.events() == []


@pytest.mark.parametrize(
    "topic, payload",
    [
        ("devices/dev01/status", b"{not json"),
        ("devices/dev01/status", status(state="sleeping")),  # unknown state
        ("devices/dev01/status", status(fw_version="2")),  # wrong type
        ("devices/dev01/telemetry", b'{"id":"dev01"}'),  # missing fields
        ("devices/dev01/status", status(id="dev02")),  # payload id != topic id
        ("devices/dev01/ota", status()),  # not a topic we handle
        ("devices/DEV/status", status()),
        ("other/topic", status()),
    ],
)
def test_bad_messages_are_skipped(db, topic, payload):
    assert handle_message(db, topic, payload) is False
    assert db.devices() == [] and db.events() == []


def test_events_newest_first_with_limit(db):
    for i, state in enumerate(["downloading", "verifying", "installing"]):
        handle_message(db, "devices/dev01/status", status(state=state, update_id="u1"), now=float(i))
    assert [e["state"] for e in db.events(limit=2)] == ["installing", "verifying"]


# ---------------------------------------------------------------- config


def test_config_defaults(monkeypatch):
    for name in ("PKI_DIR", "DATA_DIR", "MQTT_HOST", "MQTT_PORT", "PUBLIC_HOST", "HTTPS_PORT",
                 "ADMIN_PORT", "DEVICE_MODEL", "FW_CLIENT_CERT"):
        monkeypatch.delenv(name, raising=False)
    c = Config.from_env()
    assert c.pki_dir == ROOT / "pki" / "out" and c.data_dir == ROOT / "server" / "data"
    assert (c.mqtt_host, c.mqtt_port, c.public_host) == ("127.0.0.1", 8883, "192.168.137.1")
    assert (c.https_port, c.admin_port, c.device_model) == (8443, 8000, "esp32s3-sensor")
    assert c.fw_client_cert == "required"
    assert c.firmware_url("v3.bin") == "https://192.168.137.1:8443/fw/v3.bin"


def test_config_from_env(monkeypatch, tmp_path):
    monkeypatch.setenv("PUBLIC_HOST", "10.0.2.2")
    monkeypatch.setenv("HTTPS_PORT", "9443")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    c = Config.from_env()
    assert c.firmware_url("v3.bin") == "https://10.0.2.2:9443/fw/v3.bin"
    assert c.data_dir == tmp_path


@pytest.mark.parametrize("name, value", [("MQTT_PORT", "abc"), ("FW_CLIENT_CERT", "maybe")])
def test_config_rejects_bad_values(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match=name):
        Config.from_env()
