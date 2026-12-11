"""The device algorithm, without any networking (so it can be unit-tested).

SimDevice does what the ESP32 firmware will do: it builds status and telemetry
messages, runs the OTA steps in contract order (docs/contract.md section 9) and
the self-test after a reboot (section 11). The runner (runner.py) plugs in a
real MQTT publisher and HTTPS downloader; the tests plug in fakes.

    publish(topic, payload, qos, retain)   sends one MQTT message
    download(url)                          yields the firmware in chunks,
                                           raises DownloadError on HTTP/TLS errors
"""

import hashlib
import json
import logging
import math
import random
import threading
import time

from otacommon import DEVICE_MODEL, Manifest, Status, Telemetry, check_manifest, load_public_key
from otacommon.topics import status_topic, telemetry_topic

from .flash import Flash

# Possible results of handle_manifest()
DONE = "done"  # final status published, device keeps running
REBOOT = "reboot"  # new image installed, the runner must "reboot"
IGNORED = "ignored"  # another update was already running

# Possible results of run_selftest()
NO_UPDATE = "no_update"
VALID = "valid"
ROLL_BACK = "roll_back"


def _ms(seconds: float) -> int:
    return int(round(seconds * 1000))


def peek_update_id(payload):
    """Best-effort update_id from a manifest that may be malformed, so a
    "rejected / malformed" status can still be matched to the push."""
    try:
        value = json.loads(payload).get("update_id")
    except (ValueError, TypeError, AttributeError):
        return None
    if isinstance(value, str) and value and "\n" not in value:
        return value
    return None


class SimDevice:
    def __init__(
        self,
        device_id: str,
        flash: Flash,
        pubkey,
        publish,
        download,
        model: str = DEVICE_MODEL,
        fail_selftest: bool = False,
        clock=time.monotonic,
        wall=time.time,
    ):
        self.id = device_id
        self.flash = flash
        self.pubkey = load_public_key(pubkey) if not hasattr(pubkey, "verify") else pubkey
        self.publish = publish
        self.download = download
        self.model = model
        self.fail_selftest = fail_selftest
        self.clock = clock
        self.wall = wall
        self.boot_at = clock()  # "power on": uptime counts from here
        self.seq = 0
        self.log = logging.getLogger(f"sim.{device_id}")
        self._lock = threading.Lock()
        self.busy = False  # True while an update runs; extra manifests are ignored

    # ---------------------------------------------------------------- basics

    @property
    def fw_version(self) -> int:
        return self.flash.running_version

    def uptime_ms(self) -> int:
        return _ms(self.clock() - self.boot_at)

    def report(self, state, reason=None, update_id=None, metrics=None, fw_version=None) -> None:
        """Publish a Status (QoS 1, retained), as the contract requires."""
        status = Status(
            id=self.id,
            fw_version=self.fw_version if fw_version is None else fw_version,
            state=state,
            reason=reason,
            update_id=update_id,
            uptime_ms=self.uptime_ms(),
            metrics=metrics,
        )
        status.validate()  # never send something the server would drop
        self.log.info("status %-11s %s v%s%s", state, reason or "", status.fw_version,
                      f" update={update_id}" if update_id else "")
        self.publish(status_topic(self.id), status.to_json(), qos=1, retain=True)

    def read_temp_c(self) -> float:
        """Fake sensor: 22.0 + slow sine wave (+-0.5) + a little noise."""
        t = self.clock()
        return round(22.0 + 0.5 * math.sin(t / 60.0) + random.gauss(0, 0.05), 2)

    def send_telemetry(self) -> Telemetry:
        self.seq += 1
        t = Telemetry(id=self.id, seq=self.seq, uptime_ms=self.uptime_ms(),
                      temp_c=self.read_temp_c(), fw_version=self.fw_version)
        t.validate()
        self.publish(telemetry_topic(self.id), t.to_json(), qos=0, retain=False)
        return t

    # ---------------------------------------------------------------- connect / boot

    def on_connected(self) -> None:
        """Called every time the MQTT connection comes up."""
        self.report("online")
        # After a rollback, the OLD firmware reports what happened to the update.
        info = self.flash.take_rolled_back()
        if info is not None:
            self.report("rolled_back", "selftest_failed", info["update_id"],
                        self._final_metrics(info))

    def run_selftest(self, connected: bool, sensor_ok: bool) -> str:
        """Self-test after an update (contract section 11). Call once after boot.

        connected: the MQTT connection came up within 60 s (network + MQTT).
        sensor_ok: one sensor value was read and published.
        """
        if not self.flash.pending_verify:
            return NO_UPDATE
        if self.fail_selftest or not connected or not sensor_ok:
            why = "--fail-selftest" if self.fail_selftest else ("no MQTT connection" if not connected else "no sensor value")
            self.log.warning("self-test FAILED (%s): rolling back to %s", why, self.flash.data["previous_slot"])
            self.flash.roll_back()
            return ROLL_BACK
        info = self.flash.mark_valid()
        self.log.info("self-test passed: v%s on %s is now valid", self.fw_version, self.flash.running_slot)
        self.report("updated", None, info["update_id"], self._final_metrics(info))
        return VALID

    def _final_metrics(self, info: dict) -> dict:
        """Metrics saved before the reboot, plus total_ms from manifest to now."""
        metrics = dict(info.get("metrics") or {"verify_ms": 0, "download_ms": 0, "bytes": 0})
        started = info.get("started_at")
        metrics["total_ms"] = _ms(self.wall() - started) if started else metrics.get("total_ms", 0)
        return metrics

    # ---------------------------------------------------------------- OTA

    def try_claim(self) -> bool:
        """Reserve the device for one update. False if an update is already running."""
        with self._lock:
            if self.busy:
                return False
            self.busy = True
            return True

    def release(self) -> None:
        with self._lock:
            self.busy = False

    def handle_manifest(self, payload, claimed: bool = False) -> str:
        """Run one update for a manifest from devices/<id>/ota. Returns DONE, REBOOT or IGNORED."""
        if not claimed and not self.try_claim():
            self.log.warning("manifest ignored: an update is already running")
            return IGNORED
        result = DONE
        try:
            result = self._update(payload)
        finally:
            if result != REBOOT:  # after REBOOT the device restarts anyway
                self.release()
        return result

    def _update(self, payload) -> str:
        t0 = self.clock()
        started_at = self.wall()
        verify_s = 0.0
        download_s = 0.0
        received = 0

        def metrics():
            return {"verify_ms": _ms(verify_s), "download_ms": _ms(download_s),
                    "total_ms": _ms(self.clock() - t0), "bytes": received}

        # Rules 1-6: format, v, signature, model, target, version. No status before this.
        update_id = peek_update_id(payload)
        try:
            m = Manifest.from_json(payload)
            update_id = m.update_id
            check_manifest(m, self.pubkey, self.id, self.model, self.fw_version)
        except ValueError as e:
            verify_s = self.clock() - t0
            reason = str(e) if str(e) in ("malformed", "bad_signature", "bad_model", "wrong_target", "downgrade") else "malformed"
            self.log.warning("manifest rejected: %s", reason)
            self.report("rejected", reason, update_id, metrics())
            return DONE
        verify_s = self.clock() - t0
        self.log.info("manifest accepted: v%s -> v%s from %s (%d bytes)", self.fw_version, m.version, m.url, m.size)

        # Download, hashing while we go. Stop as soon as it is bigger than promised.
        self.report("downloading", None, update_id)
        t_dl = self.clock()
        image = bytearray()
        sha = hashlib.sha256()
        too_big = False
        try:
            chunks = self.download(m.url)
            try:
                for chunk in chunks:
                    image += chunk
                    sha.update(chunk)
                    received = len(image)
                    if received > m.size:
                        too_big = True
                        break
            finally:
                close = getattr(chunks, "close", None)
                if close:
                    close()  # closes the HTTPS stream early on overflow
        except Exception as e:  # DownloadError, or anything unexpected while downloading
            download_s = self.clock() - t_dl
            self.log.warning("download failed: %s", e)
            self.report("failed", "download_failed", update_id, metrics())
            return DONE
        download_s = self.clock() - t_dl
        if too_big:
            self.log.warning("download aborted: more than %d bytes", m.size)
            self.report("rejected", "size_mismatch", update_id, metrics())
            return DONE

        # Rules 7-8: size, then hash.
        self.report("verifying", None, update_id)
        t_v = self.clock()
        bad = None
        if received != m.size:
            bad = "size_mismatch"
        elif sha.hexdigest() != m.sha256:
            bad = "hash_mismatch"
        verify_s += self.clock() - t_v
        if bad:
            self.log.warning("image rejected: %s", bad)
            self.report("rejected", bad, update_id, metrics())
            return DONE

        # Install into the inactive slot and reboot into it.
        self.report("installing", None, update_id)
        saved = {"verify_ms": _ms(verify_s), "download_ms": _ms(download_s), "bytes": received}
        old_version = self.fw_version
        slot = self.flash.install(bytes(image), m.version, update_id, started_at, saved)
        self.log.info("installed v%s into %s, rebooting", m.version, slot)
        # Still the old firmware talking: the new one only runs after the reboot.
        self.report("rebooting", None, update_id, metrics(), fw_version=old_version)
        return REBOOT
