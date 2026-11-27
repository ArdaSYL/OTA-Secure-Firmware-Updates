import json

import pytest

from otacommon import (
    DEVICE_ID_RE,
    Status,
    Telemetry,
    is_valid_device_id,
    last_will_json,
    ota_topic,
    status_topic,
    telemetry_topic,
)
from otacommon.topics import ALL_STATUS, ALL_TELEMETRY, parse_device_topic

# ---------------------------------------------------------------- topics


@pytest.mark.parametrize(
    "topic, expected",
    [
        ("devices/dev01/status", ("dev01", "status")),
        ("devices/dev02/telemetry", ("dev02", "telemetry")),
        ("devices/rogue01/ota", ("rogue01", "ota")),
        ("devices/Dev01/status", None),
        ("devices/dev01/other", None),
        ("devices/dev01/status/extra", None),
        ("things/dev01/status", None),
        ("devices/+/status", None),
    ],
)
def test_parse_device_topic(topic, expected):
    assert parse_device_topic(topic) == expected


def test_wildcards():
    assert ALL_STATUS == "devices/+/status"
    assert ALL_TELEMETRY == "devices/+/telemetry"


def test_topics():
    assert telemetry_topic("dev01") == "devices/dev01/telemetry"
    assert status_topic("dev01") == "devices/dev01/status"
    assert ota_topic("rogue01") == "devices/rogue01/ota"


@pytest.mark.parametrize("good", ["dev01", "dev02", "rogue01", "abc", "a" * 16])
def test_valid_device_ids(good):
    assert is_valid_device_id(good)
    assert DEVICE_ID_RE.match(good)


@pytest.mark.parametrize("bad", ["ab", "a" * 17, "Dev01", "dev-01", "dev01\n", "+", "#", "", None])
def test_invalid_device_ids(bad):
    assert not is_valid_device_id(bad)


def test_topic_rejects_wildcards():
    with pytest.raises(ValueError):
        ota_topic("+")


# ---------------------------------------------------------------- telemetry


def test_telemetry_round_trip():
    t = Telemetry(id="dev01", seq=7, uptime_ms=1234, temp_c=23.5, fw_version=2)
    assert Telemetry.from_json(t.to_json()) == t


def test_telemetry_int_temperature_becomes_float():
    t = Telemetry.from_json('{"id":"dev01","seq":1,"uptime_ms":5,"temp_c":23,"fw_version":2}')
    assert isinstance(t.temp_c, float)


@pytest.mark.parametrize(
    "raw",
    [
        '{"id":"dev01","seq":1,"uptime_ms":5,"temp_c":23.5}',  # missing fw_version
        '{"id":"dev01","seq":"1","uptime_ms":5,"temp_c":23.5,"fw_version":2}',
        '{"id":"DEV","seq":1,"uptime_ms":5,"temp_c":23.5,"fw_version":2}',
        '{"id":"dev01","seq":1,"uptime_ms":5,"temp_c":"hot","fw_version":2}',
        "nope",
    ],
)
def test_telemetry_malformed(raw):
    with pytest.raises(ValueError, match="malformed"):
        Telemetry.from_json(raw)


# ---------------------------------------------------------------- status


def test_status_round_trip_with_metrics():
    s = Status(
        id="dev01",
        fw_version=3,
        state="updated",
        update_id="3f2b8c1e-7a4d-4e9b-9c2a-5d6e7f8a9b0c",
        uptime_ms=5120,
        metrics={"verify_ms": 12, "download_ms": 840, "total_ms": 3900, "bytes": 4096},
    )
    assert Status.from_json(s.to_json()) == s


def test_status_rejected_with_reason():
    s = Status(id="dev01", fw_version=2, state="rejected", reason="bad_signature", uptime_ms=9)
    assert Status.from_json(s.to_json()).reason == "bad_signature"


def test_status_json_has_all_fields():
    s = Status(id="dev01", fw_version=2, state="online", uptime_ms=1)
    assert set(json.loads(s.to_json())) == set(Status.FIELDS)


def test_last_will_payload():
    assert json.loads(last_will_json("dev01")) == {"id": "dev01", "state": "offline"}
    s = Status.from_json(last_will_json("dev01"))
    assert s.state == "offline" and s.fw_version is None


@pytest.mark.parametrize(
    "raw",
    [
        '{"id":"dev01","fw_version":2,"state":"sleeping","uptime_ms":1}',  # unknown state
        '{"id":"dev01","fw_version":2,"state":"rejected","reason":"oops","uptime_ms":1}',
        '{"id":"dev01","state":"online"}',  # only "offline" may omit fields
        '{"id":"dev01","fw_version":2,"state":"updated","uptime_ms":1,"metrics":{"bytes":1}}',
        '{"id":"dev01","fw_version":true,"state":"online","uptime_ms":1}',
    ],
)
def test_status_malformed(raw):
    with pytest.raises(ValueError, match="malformed"):
        Status.from_json(raw)
