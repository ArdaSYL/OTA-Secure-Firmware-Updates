"""The device algorithm with a fake MQTT publisher and a fake download."""

import json

import pytest

from otacommon import Telemetry
from simulator.device import DONE, IGNORED, NO_UPDATE, REBOOT, ROLL_BACK, VALID
from simulator.flash import Flash

from .conftest import FIRMWARE, VECTORS, DownloadError, FakeDownload, signed

EXPECTED = json.loads((VECTORS / "expected.json").read_text())
MANIFEST_CASES = sorted(k for k in EXPECTED if k.startswith("manifest_"))


def install_v3(make_device):
    """Boot at v2, receive a valid v3 manifest. Returns the manifest's update_id."""
    device, pub, _ = make_device(version=2)
    payload = signed(version=3)
    assert device.handle_manifest(payload) == REBOOT
    return json.loads(payload)["update_id"], pub


# ---------------------------------------------------------------- happy path


def test_valid_update_runs_every_stage_then_reports_updated(make_device, state_dir):
    update_id, pub = install_v3(make_device)
    assert pub.states() == ["downloading", "verifying", "installing", "rebooting"]
    assert all(s["update_id"] == update_id for s in pub.statuses())
    rebooting = pub.last()
    assert rebooting["fw_version"] == 2, "the old firmware sends 'rebooting'"
    assert rebooting["metrics"]["bytes"] == len(FIRMWARE)

    flash = Flash.open(state_dir / "dev01", seed_version=99)
    assert flash.running_slot == "ota_1" and flash.running_version == 3 and flash.pending_verify
    assert flash.data["pending_update_id"] == update_id
    assert (state_dir / "dev01" / "ota_1.bin").read_bytes() == FIRMWARE

    # reboot: the new firmware connects, reads the sensor and passes its self-test
    device, pub, _ = make_device()
    device.on_connected()
    device.send_telemetry()
    assert device.run_selftest(connected=True, sensor_ok=True) == VALID
    assert pub.states() == ["online", "updated"]
    online, updated = pub.statuses()
    assert online["fw_version"] == 3
    assert updated["fw_version"] == 3 and updated["update_id"] == update_id and updated["reason"] is None
    assert set(updated["metrics"]) == {"verify_ms", "download_ms", "total_ms", "bytes"}
    assert updated["metrics"]["bytes"] == len(FIRMWARE)
    assert not Flash.open(state_dir / "dev01", 99).pending_verify


def test_target_star_is_accepted(make_device):
    device, pub, _ = make_device(version=2)
    assert device.handle_manifest(signed(version=3, target="*")) == REBOOT


def test_no_selftest_without_pending_update(make_device):
    device, pub, _ = make_device(version=2)
    assert device.run_selftest(connected=True, sensor_ok=True) == NO_UPDATE
    assert pub.statuses() == []


# ---------------------------------------------------------------- docs/test-vectors (dev01, running v2)


@pytest.mark.parametrize("name", MANIFEST_CASES)
def test_manifest_test_vectors(make_device, name):
    device, pub, dl = make_device(version=2)
    payload = (VECTORS / name).read_bytes()
    result = device.handle_manifest(payload)
    expected = EXPECTED[name]
    if expected["result"] == "accept":
        assert result == REBOOT
        assert pub.states()[-1] == "rebooting"
    else:
        assert result == DONE
        assert pub.states() == ["rejected"], "no status before the manifest check"
        assert pub.last()["reason"] == expected["reason"]
        assert pub.last()["update_id"] == json.loads(payload)["update_id"]
        assert dl.urls == [], "a rejected manifest must not start a download"


def test_tampered_firmware_vector_is_hash_mismatch(make_device):
    tampered = (VECTORS / "firmware_tampered.bin").read_bytes()
    device, pub, _ = make_device(version=2, download=FakeDownload(tampered))
    assert device.handle_manifest((VECTORS / "manifest_valid.json").read_bytes()) == DONE
    assert pub.states() == ["downloading", "verifying", "rejected"]
    assert pub.last()["reason"] == EXPECTED["firmware_tampered.bin"]["reason"] == "hash_mismatch"


# ---------------------------------------------------------------- each rejection reason, freshly signed


@pytest.mark.parametrize(
    "payload, reason",
    [
        (signed(device_model="esp32c3-other"), "bad_model"),
        (signed(target="dev02"), "wrong_target"),
        (signed(version=2), "downgrade"),  # equal to the running version
        (signed(version=1), "downgrade"),
        (json.dumps({**json.loads(signed()), "sig": ""}), "bad_signature"),  # unsigned
        (json.dumps({**json.loads(signed()), "sig": "bm90IGEgc2lnbmF0dXJl"}), "bad_signature"),  # not DER
        (signed()[:-5], "malformed"),  # cut off: not valid JSON
    ],
    ids=["bad_model", "wrong_target", "same_version", "older_version", "unsigned", "sig_not_der", "broken_json"],
)
def test_rejections_before_download(make_device, payload, reason):
    device, pub, dl = make_device(version=2)
    assert device.handle_manifest(payload) == DONE
    assert pub.states() == ["rejected"]
    assert pub.last()["reason"] == reason
    assert pub.last()["fw_version"] == 2
    assert dl.urls == []


def test_malformed_garbage_and_wrong_v(make_device):
    device, pub, _ = make_device(version=2)
    device.handle_manifest(b"\xff not json")
    assert pub.last()["reason"] == "malformed" and pub.last()["update_id"] is None

    m = json.loads(signed())
    m["v"] = 2
    device.handle_manifest(json.dumps(m))
    assert pub.last()["reason"] == "malformed"
    assert pub.last()["update_id"] == m["update_id"], "update_id is echoed even when malformed"

    m = json.loads(signed())
    del m["sha256"]
    device.handle_manifest(json.dumps(m))
    assert pub.last()["reason"] == "malformed"


def test_signed_field_changed_afterwards_is_bad_signature(make_device):
    device, pub, _ = make_device(version=2)
    m = json.loads(signed(version=3))
    m["version"] = 4
    device.handle_manifest(json.dumps(m))
    assert pub.last()["reason"] == "bad_signature"


# ---------------------------------------------------------------- download problems


def test_oversized_download_is_aborted_early(make_device):
    big = FakeDownload(body=FIRMWARE * 10)  # 40 KiB served, 4 KiB promised
    device, pub, _ = make_device(version=2, download=big)
    assert device.handle_manifest(signed(version=3)) == DONE
    assert pub.states() == ["downloading", "rejected"]
    assert pub.last()["reason"] == "size_mismatch"
    assert big.chunks_sent == 5, "stop at the first chunk past 4096 bytes"
    assert big.closed, "the download stream must be closed"
    assert pub.last()["metrics"]["bytes"] == 5 * 1024


def test_short_download_is_size_mismatch(make_device):
    device, pub, _ = make_device(version=2, download=FakeDownload(body=FIRMWARE[:2048]))
    device.handle_manifest(signed(version=3))
    assert pub.states() == ["downloading", "verifying", "rejected"]
    assert pub.last()["reason"] == "size_mismatch"


def test_download_error_is_failed_download_failed(make_device):
    device, pub, _ = make_device(version=2, download=FakeDownload(error=DownloadError("TLS handshake failed")))
    assert device.handle_manifest(signed(version=3)) == DONE
    assert pub.states() == ["downloading", "failed"]
    assert pub.last()["reason"] == "download_failed"
    assert device.fw_version == 2 and not device.busy


# ---------------------------------------------------------------- self-test and rollback


def test_failed_selftest_rolls_back_to_old_version(make_device, state_dir):
    update_id, _ = install_v3(make_device)

    # boot 2: new firmware (v3) fails its self-test
    device, pub, _ = make_device(fail_selftest=True)
    assert device.fw_version == 3
    device.on_connected()
    assert device.run_selftest(connected=True, sensor_ok=True) == ROLL_BACK
    assert "updated" not in pub.states()
    flash = Flash.open(state_dir / "dev01", 99)
    assert flash.running_slot == "ota_0" and flash.running_version == 2 and not flash.pending_verify

    # boot 3: old firmware (v2) reports the rollback after reconnecting
    device, pub, _ = make_device(fail_selftest=True)
    device.on_connected()
    assert pub.states() == ["online", "rolled_back"]
    rb = pub.last()
    assert rb["reason"] == "selftest_failed" and rb["fw_version"] == 2 and rb["update_id"] == update_id
    assert rb["metrics"]["bytes"] == len(FIRMWARE)

    # boot 4: reported once only
    device, pub, _ = make_device()
    device.on_connected()
    assert pub.states() == ["online"]


@pytest.mark.parametrize("connected, sensor_ok", [(False, False), (True, False)])
def test_selftest_needs_mqtt_and_a_sensor_value(make_device, connected, sensor_ok):
    install_v3(make_device)
    device, _, _ = make_device()
    assert device.run_selftest(connected=connected, sensor_ok=sensor_ok) == ROLL_BACK
    assert device.fw_version == 2


def test_update_after_rollback_uses_the_free_slot_again(make_device, state_dir):
    install_v3(make_device)
    device, _, _ = make_device(fail_selftest=True)
    device.run_selftest(True, True)  # rolled back to ota_0 / v2
    device, pub, _ = make_device()
    assert device.handle_manifest(signed(version=4)) == REBOOT
    flash = Flash.open(state_dir / "dev01", 99)
    assert flash.running_slot == "ota_1" and flash.running_version == 4


# ---------------------------------------------------------------- one update at a time, persistence, telemetry


def test_manifest_during_update_is_ignored(make_device):
    device, pub, dl = make_device(version=2)
    assert device.try_claim()  # an update is running
    assert device.handle_manifest(signed(version=3)) == IGNORED
    assert pub.sent == [] and dl.urls == []
    device.release()
    assert device.handle_manifest(signed(version=3)) == REBOOT


def test_device_is_free_again_after_a_rejection(make_device):
    device, _, _ = make_device(version=2)
    device.handle_manifest(signed(version=1))
    assert not device.busy


def test_state_persists_across_restarts(state_dir):
    flash = Flash.open(state_dir / "dev01", seed_version=1)
    assert flash.running_version == 1 and flash.running_slot == "ota_0"
    assert Flash.open(state_dir / "dev01", seed_version=7).running_version == 1, "--version only seeds"

    flash.install(FIRMWARE, 2, "u-1", started_at=0.0, metrics={"verify_ms": 1, "download_ms": 2, "bytes": 3})
    again = Flash.open(state_dir / "dev01", seed_version=7)
    assert again.running_version == 2 and again.pending_verify and again.data["pending_update_id"] == "u-1"
    again.mark_valid()
    final = Flash.open(state_dir / "dev01", seed_version=7)
    assert final.running_version == 2 and not final.pending_verify
    assert final.data["slots"] == {"ota_0": {"version": 1}, "ota_1": {"version": 2}}


def test_telemetry_follows_the_contract(make_device):
    device, pub, _ = make_device(version=2)
    first = device.send_telemetry()
    second = device.send_telemetry()
    assert (first.seq, second.seq) == (1, 2)
    msg = pub.sent[-1]
    assert msg["topic"] == "devices/dev01/telemetry" and msg["qos"] == 0 and not msg["retain"]
    t = Telemetry.from_json(msg["payload"])
    assert t.fw_version == 2 and 20.0 < t.temp_c < 24.0
