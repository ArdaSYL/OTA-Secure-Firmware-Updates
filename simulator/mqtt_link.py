"""MQTT over mutual TLS for one simulated device (paho-mqtt 2.x).

Same settings the firmware uses (M2): client_id = device id, our device cert,
the broker checked against ca.crt, a retained "offline" last-will on our
status topic. paho runs its network loop in a background thread and
reconnects by itself; the runner does all the device work in its own thread.
"""

import logging
import threading

import paho.mqtt.client as mqtt

from otacommon import last_will_json
from otacommon.topics import ota_topic, status_topic

KEEPALIVE_S = 15


class MqttLink:
    def __init__(self, device_id, host, port, ca_crt, cert, key, on_manifest):
        self.device_id = device_id
        self.host = host
        self.port = port
        self.on_manifest = on_manifest  # called from paho's thread with the raw payload
        self.log = logging.getLogger(f"sim.{device_id}.mqtt")
        self.connected = threading.Event()
        self.new_connection = threading.Event()  # set on every (re)connect; the runner clears it

        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=device_id)
        c.tls_set(ca_certs=str(ca_crt), certfile=str(cert), keyfile=str(key))  # hostname check stays on
        c.will_set(status_topic(device_id), last_will_json(device_id), qos=1, retain=True)
        c.reconnect_delay_set(min_delay=1, max_delay=30)
        c.on_connect = self._on_connect
        c.on_connect_fail = self._on_connect_fail
        c.on_disconnect = self._on_disconnect
        c.on_message = self._on_message
        self._client = c

    def start(self) -> None:
        self.log.info("connecting to mqtts://%s:%s", self.host, self.port)
        self._client.connect_async(self.host, self.port, keepalive=KEEPALIVE_S)
        self._client.loop_start()

    def subscribe_ota(self) -> None:
        self._client.subscribe(ota_topic(self.device_id), qos=1)

    def publish(self, topic, payload, qos=0, retain=False) -> None:
        """Send one message. For QoS 1, wait (up to 5 s) until the broker has it."""
        if not self.connected.is_set():
            self.log.warning("not connected, dropped message for %s", topic)
            return
        info = self._client.publish(topic, payload, qos=qos, retain=retain)
        if qos > 0:
            try:
                info.wait_for_publish(5)
            except (ValueError, RuntimeError) as e:
                self.log.warning("publish to %s failed: %s", topic, e)

    def stop(self, say_offline: bool = False) -> None:
        """Disconnect cleanly. A clean disconnect does NOT trigger the last-will,
        so say_offline=True publishes the same "offline" message ourselves."""
        if say_offline:
            self.publish(status_topic(self.device_id), last_will_json(self.device_id), qos=1, retain=True)
        self._client.disconnect()
        self._client.loop_stop()
        self.connected.clear()

    # ---------------------------------------------------------------- paho callbacks (paho's thread)

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            self.log.error("broker refused the connection: %s", reason_code)
            return
        self.log.info("connected")
        self.connected.set()
        self.new_connection.set()

    def _on_connect_fail(self, client, userdata):
        # TLS failures land here, e.g. a revoked or foreign certificate.
        self.log.warning("connection to %s:%s failed (TLS or network), retrying", self.host, self.port)

    def _on_disconnect(self, client, userdata, flags, reason_code, properties):
        was = self.connected.is_set()
        self.connected.clear()
        if was and reason_code != 0:
            self.log.warning("connection lost (%s), reconnecting", reason_code)

    def _on_message(self, client, userdata, msg):
        if msg.topic == ota_topic(self.device_id):
            try:
                self.on_manifest(msg.payload)
            except Exception:  # never kill paho's thread
                self.log.exception("error handling manifest")
