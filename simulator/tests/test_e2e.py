"""End to end: broker + update server + a real simulator for dev01.

Needs, in other terminals:
    docker compose up -d
    PUBLIC_HOST=127.0.0.1 python -m server

Skipped if either is not running. It uploads a NEW release to the real server
(the next free version number) and pushes it to dev01. Stop any other dev01
simulator first: two clients with the same id keep kicking each other off.
"""

import socket
import threading
import time
from urllib.parse import urlparse

import httpx
import pytest

from simulator.runner import Runner, SimConfig

from .conftest import FINAL_STATES, ROOT

PKI = ROOT / "pki" / "out"
ADMIN = "http://127.0.0.1:8000"


def broker_up() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", 8883), timeout=1):
            return True
    except OSError:
        return False


def server_up() -> bool:
    try:
        return httpx.get(f"{ADMIN}/api/releases", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


pytestmark = [
    pytest.mark.skipif(not (PKI / "devices" / "dev01.crt").exists(), reason="no PKI: run pki/bootstrap.sh"),
    pytest.mark.skipif(not broker_up(), reason="broker not reachable on 127.0.0.1:8883: docker compose up -d"),
    pytest.mark.skipif(not server_up(), reason="server not reachable on 127.0.0.1:8000: PUBLIC_HOST=127.0.0.1 python -m server"),
]


def wait_for(fn, timeout, what):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = fn()
        if value:
            return value
        time.sleep(0.2)
    pytest.fail(f"timed out after {timeout} s waiting for {what}")


def test_release_push_and_update_dev01(tmp_path):
    api = httpx.Client(base_url=ADMIN, timeout=10)
    versions = [r["version"] for r in api.get("/api/releases").json()]
    new = max(versions, default=0) + 1
    image = f"simulator e2e test image v{new}\n".encode() * 200
    r = api.post("/api/releases", files={"file": ("fw.bin", image)},
                 data={"version": str(new), "note": "simulator e2e test"})
    assert r.status_code == 201, r.text

    cfg = SimConfig(device_id="dev01", seed_version=new - 1, broker="127.0.0.1", port=8883,
                    ca_crt=PKI / "ca.crt", cert=PKI / "devices" / "dev01.crt",
                    key=PKI / "devices" / "dev01.key", signing_pub=PKI / "signing_pub.pem",
                    state_dir=tmp_path, interval=1.0, reboot_delay=0.5)
    runner = Runner(cfg)
    stop = threading.Event()
    thread = threading.Thread(target=runner.run, args=(stop,), daemon=True)
    thread.start()
    try:
        def online():
            d = api.get("/api/devices/dev01")
            return d.status_code == 200 and d.json()["state"] == "online" and d.json()["fw_version"] == new - 1
        wait_for(online, 15, f"dev01 online with v{new - 1}")
        time.sleep(0.5)  # the OTA subscription goes out right after "online"

        r = api.post("/api/push", json={"version": new, "target": "dev01"})
        assert r.status_code == 200, r.text
        push = r.json()
        host = urlparse(push["manifest"]["url"]).hostname
        if host not in ("127.0.0.1", "localhost"):
            pytest.skip(f"server puts {host} into manifest URLs; restart it with PUBLIC_HOST=127.0.0.1")
        update_id = push["update_id"]

        def final_event():
            events = api.get("/api/events", params={"update_id": update_id}).json()
            done = [e for e in events if e["state"] in FINAL_STATES]
            return (done[0], events) if done else None
        final, events = wait_for(final_event, 30, f"a final status for {update_id}")

        assert final["state"] == "updated", final
        states = [e["state"] for e in reversed(events)]  # API returns newest first
        assert states == ["downloading", "verifying", "installing", "rebooting", "updated"]
        assert final["metrics"]["bytes"] == len(image)
        assert api.get("/api/devices/dev01").json()["fw_version"] == new
    finally:
        stop.set()
        thread.join(10)
