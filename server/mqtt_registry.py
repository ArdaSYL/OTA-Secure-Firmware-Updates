"""MQTT side of the server: listens to every device as "svc" and fills the database.

Subscribes to devices/+/status and devices/+/telemetry, parses them with the
otacommon models, and stores them. Also publishes manifests for the admin API.
paho runs its network loop in a background thread and reconnects by itself.
"""

import logging
import threading
import time

import paho.mqtt.client as mqtt

from otacommon import Status, Telemetry
from otacommon.topics import ALL_STATUS, ALL_TELEMETRY, parse_device_topic

from .config import Config
from .db import Database

log = logging.getLogger("server.mqtt")


class PublishError(RuntimeError):
    """The broker did not accept a message (e.g. not connected)."""


def handle_message(db: Database, topic: str, payload: bytes, retained: bool = False, now=None) -> bool:
    """Store one status/telemetry message. Returns False (and logs why) if it was skipped.

    Retained status messages are replayed by the broker every time we (re)subscribe.
    They update the device row but are NOT added to the event log again.
    """
    ts = time.time() if now is None else now
    parsed = parse_device_topic(topic)
    if parsed is None or parsed[1] == "ota":
        log.warning("skip: unexpected topic %r", topic)
        return False
    device_id, kind = parsed
    try:
        msg = Status.from_json(payload) if kind == "status" else Telemetry.from_json(payload)
    except ValueError:
        log.warning("skip: malformed %s from %s: %r", kind, device_id, payload[:200])
        return False
    if msg.id != device_id:
        # The broker ACL stops devices publishing on other topics, but not lying in the payload.
        log.warning("skip: %s on %s claims id %r", kind, topic, msg.id)
        return False
    if kind == "status":
        db.record_status(msg, ts, log_event=not retained)
    else:
        db.record_telemetry(msg, ts)
    return True


class MqttRegistry:
    def __init__(self, cfg: Config, db: Database, client_id: str = "ota-server"):
        self.cfg = cfg
        self.db = db
        self.connected = threading.Event()
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
        c.tls_set(ca_certs=str(cfg.ca_crt), certfile=str(cfg.svc_crt), keyfile=str(cfg.svc_key))
        c.reconnect_delay_set(min_delay=1, max_delay=30)
        c.on_connect = self._on_connect
        c.on_disconnect = self._on_disconnect
        c.on_message = self._on_message
        self._client = c

    def start(self) -> None:
        """Connect in the background; paho keeps retrying until the broker is up."""
        log.info("connecting to mqtts://%s:%s as svc", self.cfg.mqtt_host, self.cfg.mqtt_port)
        self._client.connect_async(self.cfg.mqtt_host, self.cfg.mqtt_port, keepalive=30)
        self._client.loop_start()

    def stop(self) -> None:
        self._client.disconnect()
        self._client.loop_stop()

    def publish(self, topic: str, payload: str, qos: int = 1, retain: bool = False, timeout: float = 5.0) -> None:
        """Publish and wait until the broker has it (PUBACK for QoS 1). Raises PublishError."""
        if not self.connected.is_set():
            raise PublishError("not connected to the MQTT broker")
        info = self._client.publish(topic, payload, qos=qos, retain=retain)
        try:
            info.wait_for_publish(timeout)
        except (ValueError, RuntimeError) as e:
            raise PublishError(str(e)) from e
        if not info.is_published():
            raise PublishError(f"broker did not acknowledge {topic} within {timeout} s")

    # ---------------------------------------------------------------- paho callbacks

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            log.error("MQTT connect refused: %s", reason_code)
            return
        log.info("MQTT connected, subscribing to %s and %s", ALL_STATUS, ALL_TELEMETRY)
        client.subscribe([(ALL_STATUS, 1), (ALL_TELEMETRY, 0)])
        self.connected.set()

    def _on_disconnect(self, client, userdata, flags, reason_code, properties):
        self.connected.clear()
        if reason_code == 0:  # we called disconnect()
            log.info("MQTT disconnected")
        else:
            log.warning("MQTT connection lost (%s), paho will reconnect", reason_code)

    def _on_message(self, client, userdata, msg):
        try:
            handle_message(self.db, msg.topic, msg.payload, retained=bool(msg.retain))
        except Exception:  # never let one bad message kill the network thread
            log.exception("error handling message on %s", msg.topic)
