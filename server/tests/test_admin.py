import hashlib
import json

import pytest

from otacommon import Manifest, check_manifest, verify_manifest
from server.mqtt_registry import handle_message

from .conftest import FIRMWARE, upload

MODEL = "esp32s3-sensor"


def status(device_id, state="online", fw_version=2, **extra) -> bytes:
    return json.dumps(
        {"id": device_id, "fw_version": fw_version, "state": state, "reason": None,
         "update_id": None, "uptime_ms": 1000, "metrics": None, **extra}
    ).encode()


def push(admin, **body):
    return admin.post("/api/push", json={"version": 3, "target": "dev01", **body})


# ---------------------------------------------------------------- releases


def test_upload_release_stores_file_size_and_hash(admin, cfg):
    r = upload(admin, 3, note="first")
    assert r.status_code == 201, r.text
    row = r.json()
    assert row["version"] == 3
    assert row["filename"] == "v3.bin"
    assert row["size"] == len(FIRMWARE)
    assert row["sha256"] == hashlib.sha256(FIRMWARE).hexdigest()
    assert row["note"] == "first"
    assert (cfg.fw_dir / "v3.bin").read_bytes() == FIRMWARE
    assert not list(cfg.fw_dir.glob("*.part"))


def test_list_releases(admin):
    upload(admin, 3)
    upload(admin, 5)
    assert [r["version"] for r in admin.get("/api/releases").json()] == [3, 5]


@pytest.mark.parametrize("second", [3, 2])  # duplicate, then lower
def test_non_increasing_version_is_409(admin, cfg, second):
    assert upload(admin, 3).status_code == 201
    r = upload(admin, second, data=b"other image")
    assert r.status_code == 409
    assert (cfg.fw_dir / "v3.bin").read_bytes() == FIRMWARE  # original untouched


def test_empty_firmware_is_422(admin):
    assert upload(admin, 3, data=b"").status_code == 422


def test_negative_version_is_422(admin):
    assert upload(admin, -1).status_code == 422


# ---------------------------------------------------------------- push


def test_push_publishes_signed_manifest(admin, cfg, db, publisher):
    upload(admin, 3)
    r = push(admin)
    assert r.status_code == 200, r.text
    body = r.json()

    assert len(publisher.sent) == 1
    sent = publisher.sent[0]
    assert sent["topic"] == "devices/dev01/ota"
    assert sent["qos"] == 1 and sent["retain"] is False

    m = Manifest.from_json(sent["payload"])
    assert verify_manifest(m, cfg.signing_pub)  # signing_pub.pem from PKI_DIR
    assert m.v == 1 and m.device_model == MODEL and m.target == "dev01" and m.version == 3
    assert m.url == "https://192.168.137.1:8443/fw/v3.bin"
    assert m.size == len(FIRMWARE) and m.sha256 == hashlib.sha256(FIRMWARE).hexdigest()
    assert body["update_id"] == m.update_id and body["signed"] is True and body["replay"] is False

    # what a dev01 running version 2 would decide
    assert check_manifest(sent["payload"], cfg.signing_pub, "dev01", MODEL, 2) is None

    row = db.push(m.update_id)
    assert row["device_id"] == "dev01" and row["version"] == 3
    assert json.loads(row["manifest_json"]) == m.to_dict()


def test_each_push_gets_a_new_update_id(admin, publisher):
    upload(admin, 3)
    ids = {push(admin).json()["update_id"] for _ in range(3)}
    assert len(ids) == 3


def test_push_unknown_version_is_404(admin, publisher):
    assert push(admin).status_code == 404
    assert publisher.sent == []


@pytest.mark.parametrize("target", ["Dev01", "dev-01", "+", "#", "a"])
def test_push_bad_target_is_422(admin, publisher, target):
    upload(admin, 3)
    assert push(admin, target=target).status_code == 422
    assert publisher.sent == []


def test_push_star_without_devices_is_409(admin):
    upload(admin, 3)
    assert push(admin, target="*").status_code == 409


def test_push_star_goes_to_every_known_device(admin, db, publisher):
    handle_message(db, "devices/dev01/status", status("dev01"))
    handle_message(db, "devices/dev02/status", status("dev02"))
    upload(admin, 3)
    r = push(admin, target="*")
    assert r.status_code == 200
    assert sorted(s["topic"] for s in publisher.sent) == ["devices/dev01/ota", "devices/dev02/ota"]
    assert Manifest.from_json(publisher.sent[0]["payload"]).target == "*"


def test_push_when_broker_down_is_503_and_not_recorded(admin, db, publisher):
    upload(admin, 3)
    publisher.fail = True
    r = push(admin)
    assert r.status_code == 503
    assert db._all("SELECT * FROM pushes") == []


# ---------------------------------------------------------------- M8 overrides


def test_url_override_is_still_signed(admin, cfg, publisher):
    upload(admin, 3)
    r = push(admin, url_override="https://10.0.2.2:8443/fw/evil.bin")
    m = Manifest.from_json(publisher.sent[0]["payload"])
    assert r.json()["signed"] is True
    assert m.url == "https://10.0.2.2:8443/fw/evil.bin"
    assert verify_manifest(m, cfg.signing_pub)


def test_manifest_override_without_sig_is_signed(admin, cfg, publisher):
    upload(admin, 3)
    push(admin, manifest_override={"device_model": "esp32c3-other"})
    raw = publisher.sent[0]["payload"]
    with pytest.raises(ValueError, match="bad_model"):  # signature fine, model wrong
        check_manifest(raw, cfg.signing_pub, "dev01", MODEL, 2)


def test_manifest_override_keeps_extra_keys(admin, publisher):
    upload(admin, 3)
    push(admin, manifest_override={"extra": "x"})
    assert json.loads(publisher.sent[0]["payload"])["extra"] == "x"


def test_manifest_override_with_sig_is_published_as_is(admin, cfg, publisher):
    upload(admin, 3)
    r = push(admin, manifest_override={"sig": "AAAA", "version": 99})
    assert r.json()["signed"] is False
    data = json.loads(publisher.sent[0]["payload"])
    assert data["sig"] == "AAAA" and data["version"] == 99
    with pytest.raises(ValueError, match="bad_signature"):
        check_manifest(publisher.sent[0]["payload"], cfg.signing_pub, "dev01", MODEL, 2)


def test_unsignable_override_is_422(admin, publisher):
    upload(admin, 3)
    assert push(admin, manifest_override={"update_id": 123}).status_code == 422
    assert publisher.sent == []


def test_replay_of_an_old_manifest(admin, publisher):
    upload(admin, 3)
    original = push(admin).json()["manifest"]
    r = push(admin, manifest_override=original)  # contains "sig": re-sent byte for byte
    assert r.json()["replay"] is True
    assert json.loads(publisher.sent[1]["payload"]) == original


# ---------------------------------------------------------------- devices / events


def test_device_and_event_endpoints(admin, db):
    handle_message(db, "devices/dev01/status", status("dev01", "downloading", update_id="u1"))
    handle_message(db, "devices/dev02/status", status("dev02"))
    tele = {"id": "dev01", "seq": 7, "uptime_ms": 5, "temp_c": 21.5, "fw_version": 2}
    handle_message(db, "devices/dev01/telemetry", json.dumps(tele).encode())

    assert [d["id"] for d in admin.get("/api/devices").json()] == ["dev01", "dev02"]
    d = admin.get("/api/devices/dev01").json()
    assert d["state"] == "downloading" and d["update_id"] == "u1" and d["online"] is True
    assert admin.get("/api/devices/nope01").status_code == 404

    t = admin.get("/api/devices/dev01/telemetry", params={"limit": 5}).json()
    assert [(x["seq"], x["temp_c"]) for x in t] == [(7, 21.5)]

    assert len(admin.get("/api/events").json()) == 2
    assert [e["device_id"] for e in admin.get("/api/events", params={"device_id": "dev02"}).json()] == ["dev02"]
    by_update = admin.get("/api/events", params={"update_id": "u1"}).json()
    assert [e["state"] for e in by_update] == ["downloading"]


def test_dashboard_is_mounted_at_root(admin):
    # GET / used to be kept free for M7; the dashboard now lives there (see test_dashboard.py).
    r = admin.get("/")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
