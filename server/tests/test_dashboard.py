"""Dashboard (M7) pages and the endpoints added for it."""

import csv
import io
import threading

import pytest
from fastapi.testclient import TestClient

from otacommon import Status, Telemetry
from server.admin_app import CSV_COLUMNS, create_admin_app

from .conftest import upload

HOSTILE = '<script>alert("x")</script>'


def status(db, device_id="dev01", state="online", ts=1000.0, **kw):
    fields = {"fw_version": 1, "reason": None, "update_id": None, "uptime_ms": 5, "metrics": None, **kw}
    # Built directly, without validate(): lets the tests store data a real device could not send.
    db.record_status(Status(id=device_id, state=state, **fields), ts)


@pytest.mark.parametrize("path", ["/", "/devices/dev01", "/devices/never-seen", "/releases", "/events"])
def test_pages_return_html(admin, db, path):
    status(db)
    r = admin.get(path)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    assert "script-src 'self'" in r.headers["content-security-policy"]
    for link in ('href="/"', 'href="/releases"', 'href="/events"'):
        assert link in r.text  # top bar
    assert 'id="health"' in r.text
    assert "onclick" not in r.text.lower() and "onload" not in r.text.lower()


def test_static_files_and_vendored_chart_js(admin):
    for path in ("/static/app.css", "/static/common.js", "/static/device.js"):
        assert admin.get(path).status_code == 200, path
    chart = admin.get("/static/vendor/chart.umd.min.js")
    assert chart.status_code == 200 and "Chart.js v4" in chart.text[:200]


def test_devices_page_escapes_hostile_device_id(admin, db):
    status(db, device_id=HOSTILE, reason=None)
    html = admin.get("/").text
    assert HOSTILE not in html
    assert "&lt;script&gt;" in html


def test_device_page_escapes_its_id(admin):
    r = admin.get("/devices/%3Cimg%20src%3Dx%20onerror%3Dalert(1)%3E")
    assert r.status_code == 200
    assert "<img src=x" not in r.text
    assert "&lt;img src=x onerror=alert(1)&gt;" in r.text


def test_devices_page_server_renders_state_and_temperature(admin, db):
    status(db, state="rejected", reason="bad_signature")
    db.record_telemetry(Telemetry(id="dev01", seq=1, uptime_ms=1, temp_c=23.46, fw_version=1), 1001.0)
    html = admin.get("/").text
    assert 'href="/devices/dev01"' in html
    assert "badge red" in html and "bad_signature" in html and "23.5 °C" in html


def test_health_without_and_with_mqtt(cfg, db, admin):
    h = admin.get("/api/health").json()
    assert h["server"] == "ok" and h["mqtt_connected"] is None  # fake publisher, no MQTT client
    assert {k: h[k] for k in ("devices", "online", "releases", "pushes", "events")} == {
        "devices": 0, "online": 0, "releases": 0, "pushes": 0, "events": 0}

    class Registry:  # looks like MqttRegistry
        def __init__(self):
            self.connected = threading.Event()

        def publish(self, *a, **kw):
            pass

    reg = Registry()
    client = TestClient(create_admin_app(cfg, db, reg))
    assert client.get("/api/health").json()["mqtt_connected"] is False
    reg.connected.set()
    status(db)
    upload(client, 1)
    h = client.get("/api/health").json()
    assert h["mqtt_connected"] is True and h["devices"] == 1 and h["online"] == 1 and h["releases"] == 1


def test_events_csv_has_header_and_rows(admin, db):
    assert admin.get("/api/events.csv").text.splitlines() == [",".join(CSV_COLUMNS)]

    metrics = {"verify_ms": 3, "download_ms": 40, "total_ms": 900, "bytes": 4096}
    status(db, state="updated", update_id="u1", metrics=metrics, ts=1000.5)
    status(db, device_id="dev02", state="rejected", reason="downgrade", update_id="u2", ts=1001.0)
    r = admin.get("/api/events.csv")
    assert r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(r.text)))
    assert [row["state"] for row in rows] == ["rejected", "updated"]  # newest first
    assert rows[1]["total_ms"] == "900" and rows[1]["bytes"] == "4096" and rows[0]["reason"] == "downgrade"

    only = list(csv.DictReader(io.StringIO(admin.get("/api/events.csv", params={"device_id": "dev02"}).text)))
    assert [row["device_id"] for row in only] == ["dev02"]


def test_events_csv_neutralises_formulas(admin, db):
    status(db, state="downloading", update_id="=HYPERLINK(\"http://evil\")")
    row = next(csv.DictReader(io.StringIO(admin.get("/api/events.csv").text)))
    assert row["update_id"].startswith("'=")


def test_events_state_filter(admin, db):
    status(db, state="online", ts=1)
    status(db, state="rejected", reason="downgrade", update_id="u1", ts=2)
    assert [e["state"] for e in admin.get("/api/events", params={"state": "rejected"}).json()] == ["rejected"]


def test_pushes_endpoint_lists_device_and_broadcast_pushes(admin, db):
    status(db)
    status(db, device_id="dev02")
    upload(admin, 1)
    a = admin.post("/api/push", json={"version": 1, "target": "dev01"}).json()["update_id"]
    b = admin.post("/api/push", json={"version": 1, "target": "dev02"}).json()["update_id"]
    c = admin.post("/api/push", json={"version": 1, "target": "*"}).json()["update_id"]
    got = admin.get("/api/pushes", params={"device_id": "dev01"}).json()
    assert [p["update_id"] for p in got] == [c, a]
    assert got[0]["version"] == 1 and "manifest_json" not in got[0]
    assert len(admin.get("/api/pushes").json()) == 3 and b


def test_devices_api_has_last_temperature(admin, db):
    status(db)
    assert admin.get("/api/devices").json()[0]["last_temp_c"] is None
    db.record_telemetry(Telemetry(id="dev01", seq=1, uptime_ms=1, temp_c=21.0, fw_version=1), 10.0)
    db.record_telemetry(Telemetry(id="dev01", seq=2, uptime_ms=2, temp_c=22.5, fw_version=1), 20.0)
    assert admin.get("/api/devices/dev01").json()["last_temp_c"] == 22.5
