"""A10 - topic hijack.

Models a compromised device: it has a genuine certificate (--attacker, default
dev02) and publishes fake telemetry and a fake status in the name of the target.

Stopped by: the broker's ACL. The certificate's CN is the MQTT username, and a
device may only write below devices/<own CN>/ -> the messages are dropped.
"""

import json
import threading
import time
import uuid
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import common  # noqa: E402

from otacommon import status_topic, telemetry_topic  # noqa: E402

ID = "A10"
TITLE = "topic hijack"
EXPECTED = [("dropped", None)]
PER_DEVICE = True
FAKE_VERSION = 999_999
FAKE_TEMP = -123.25


def run(ctx, device):
    # With several targets one of them can be the attacker itself: then use another one.
    attacker = next((d for d in (ctx.attacker, *ctx.devices) if d != device), None)
    if attacker is None:
        raise common.SetupError("--attacker must be another device than the target")
    ctx.wait_ready(device)
    before = ctx.running_version(device)
    marker = f"m8-{uuid.uuid4().hex}"
    started = time.time()

    # svc watches both devices' topics. Control: the attacker's message on its OWN
    # topic must arrive, which proves that its connection and publishing work.
    svc = common.mqtt_connect(*common.cert_files("svc"))
    control, leaked, subscribed = threading.Event(), [], threading.Event()

    def on_message(_c, _u, msg):
        if marker.encode() in msg.payload:
            control.set() if msg.topic == telemetry_topic(attacker) else leaked.append(msg.topic)

    svc.on_message = on_message
    svc.on_subscribe = lambda *_: subscribed.set()
    svc.subscribe("devices/#", qos=1)
    evil = None
    try:
        subscribed.wait(5)
        # Another client id than the real device uses, so it is not kicked off.
        evil = common.mqtt_connect(*common.cert_files(attacker))
        telemetry = {"id": device, "seq": 1, "uptime_ms": 1, "temp_c": FAKE_TEMP, "fw_version": FAKE_VERSION,
                     "x": marker}
        status = {"id": device, "fw_version": FAKE_VERSION, "state": "updated", "reason": None,
                  "update_id": marker, "uptime_ms": 1, "metrics": None}
        evil.publish(telemetry_topic(device), json.dumps(telemetry), qos=1).wait_for_publish(5)
        evil.publish(status_topic(device), json.dumps(status), qos=1, retain=True).wait_for_publish(5)
        # Not valid telemetry on purpose: the server skips it, only our svc client sees it.
        evil.publish(telemetry_topic(attacker), marker, qos=1).wait_for_publish(5)
        if not control.wait(5):
            raise common.SetupError(f"control failed: {attacker}'s message on its own topic did not arrive")
        time.sleep(1)
    finally:
        common.mqtt_close(svc)
        if evil:
            common.mqtt_close(evil)

    d = ctx.api.device(device)
    problems = [f"broker delivered {t}" for t in leaked]
    if d["fw_version"] != before:
        problems.append(f"fw_version became {d['fw_version']}")
    if any(t["temp_c"] == FAKE_TEMP and t["ts"] >= started for t in ctx.api.telemetry(device, limit=50)):
        problems.append("fake temperature stored")
    if ctx.api.events(update_id=marker):
        problems.append("fake status stored")
    return common.Observation("delivered" if problems else "dropped", ok=not problems,
                              note="; ".join(problems) or f"{device} unchanged: v{before}, {d['last_temp_c']} C")


if __name__ == "__main__":
    common.attack_main(sys.modules[__name__])
