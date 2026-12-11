"""Runs one simulated device: boot, connect, telemetry loop, updates, reboots.

One boot = one SimDevice + one MQTT connection. After an install or a failed
self-test the device "reboots": it disconnects, waits 1 s and boots again from
the fake flash, all in the same process.
"""

import logging
import queue
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .device import REBOOT, ROLL_BACK, SimDevice
from .download import HttpsDownloader, make_tls_context
from .flash import Flash
from .mqtt_link import MqttLink

STOP = "stop"


@dataclass
class SimConfig:
    device_id: str
    seed_version: int
    broker: str
    port: int
    ca_crt: Path
    cert: Path
    key: Path
    signing_pub: Path
    state_dir: Path
    interval: float = 5.0
    fail_selftest: bool = False
    slow_download_kbps: float = 0
    selftest_timeout: float = 60.0  # contract section 11
    reboot_delay: float = 1.0


class Runner:
    def __init__(self, cfg: SimConfig):
        self.cfg = cfg
        self.log = logging.getLogger(f"sim.{cfg.device_id}")
        self.device = None
        self.link = None
        self.boots = 0
        tls = make_tls_context(cfg.ca_crt, cfg.cert, cfg.key)
        self.downloader = HttpsDownloader(tls, kbps=cfg.slow_download_kbps)

    def run(self, stop: threading.Event) -> None:
        """Boot again and again until stop is set."""
        while not stop.is_set():
            if self._boot(stop) == STOP:
                return
            self.log.info("rebooting in %.0f s ...", self.cfg.reboot_delay)
            stop.wait(self.cfg.reboot_delay)

    # ---------------------------------------------------------------- one boot

    def _boot(self, stop: threading.Event) -> str:
        cfg = self.cfg
        self.boots += 1
        flash = Flash.open(cfg.state_dir / cfg.device_id, cfg.seed_version)
        inbox = queue.Queue()
        link = MqttLink(cfg.device_id, cfg.broker, cfg.port, cfg.ca_crt, cfg.cert, cfg.key,
                        on_manifest=lambda payload: self._on_manifest(payload, inbox))
        device = SimDevice(cfg.device_id, flash, cfg.signing_pub, link.publish, self.downloader,
                           fail_selftest=cfg.fail_selftest)
        self.device = device
        self.link = link
        self.log.info("boot #%d: fw v%s from %s%s", self.boots, device.fw_version, flash.running_slot,
                      " (PENDING VERIFY)" if flash.pending_verify else "")
        link.start()

        # Self-test after an update: network + MQTT + one sensor value within 60 s.
        if flash.pending_verify:
            connected = self._wait_connected(link, cfg.selftest_timeout, stop)
            sensor_ok = False
            if connected:
                link.new_connection.clear()
                device.on_connected()
                device.send_telemetry()
                sensor_ok = True
            if stop.is_set():
                link.stop(say_offline=True)
                return STOP
            if device.run_selftest(connected, sensor_ok) == ROLL_BACK:
                link.stop()
                return REBOOT
            link.subscribe_ota()

        next_telemetry = time.monotonic()
        while not stop.is_set():
            if link.new_connection.is_set():  # first connect, or back after a broker restart
                link.new_connection.clear()
                device.on_connected()
                link.subscribe_ota()
            now = time.monotonic()
            if now >= next_telemetry:
                if link.connected.is_set():
                    device.send_telemetry()
                next_telemetry = now + cfg.interval
            try:
                payload = inbox.get(timeout=min(0.2, max(0.01, next_telemetry - now)))
            except queue.Empty:
                continue
            if device.handle_manifest(payload, claimed=True) == REBOOT:
                link.stop()
                return REBOOT
        link.stop(say_offline=True)
        return STOP

    def _on_manifest(self, payload: bytes, inbox: queue.Queue) -> None:
        """paho thread: queue the manifest, unless an update is already running."""
        device = self.device
        if device is None or not device.try_claim():
            self.log.warning("manifest ignored: an update is already running")
            return
        inbox.put(payload)

    @staticmethod
    def _wait_connected(link: MqttLink, timeout: float, stop: threading.Event) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and not stop.is_set():
            if link.connected.wait(0.2):
                return True
        return False
