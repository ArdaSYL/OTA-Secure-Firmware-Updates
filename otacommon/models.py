"""Message formats from docs/contract.md as Python dataclasses.

Every class has:
  - validate()        -> raises ValueError("malformed") if a field is wrong
  - to_json()         -> compact JSON string
  - from_json(text)   -> parse + validate (str or bytes)
"""

import json
import re
from dataclasses import asdict, dataclass
from typing import Optional

from .topics import is_valid_device_id

DEVICE_MODEL = "esp32s3-sensor"

STATES = (
    "online", "offline", "downloading", "verifying", "installing",
    "rebooting", "updated", "rejected", "rolled_back", "failed",
)

REASONS = (
    "malformed", "bad_signature", "bad_model", "wrong_target", "downgrade",
    "size_mismatch", "hash_mismatch", "download_failed", "selftest_failed",
)

METRIC_KEYS = ("verify_ms", "download_ms", "total_ms", "bytes")

SHA256_RE = re.compile(r"[0-9a-f]{64}")


# ---------------------------------------------------------------- helpers

def _malformed():
    return ValueError("malformed")


def _is_int(x) -> bool:
    # bool is a subclass of int in Python, but JSON true/false is not a number.
    return isinstance(x, int) and not isinstance(x, bool)


def _is_str(x) -> bool:
    return isinstance(x, str) and x != ""


def _parse_object(text) -> dict:
    """Parse JSON text into a dict, or raise ValueError("malformed")."""
    try:
        data = json.loads(text)
    except (ValueError, TypeError):  # JSONDecodeError and UnicodeDecodeError are ValueErrors
        raise _malformed() from None
    if not isinstance(data, dict):
        raise _malformed()
    return data


def _pick(data: dict, names, optional=()) -> dict:
    """Return only the known fields. Required fields must exist; unknown keys are ignored."""
    for name in names:
        if name not in data and name not in optional:
            raise _malformed()
    return {name: data.get(name) for name in names}


def _dumps(obj) -> str:
    return json.dumps(obj, separators=(",", ":"))


# ---------------------------------------------------------------- Manifest

@dataclass(frozen=True)
class Manifest:
    """OTA manifest, published by svc on devices/<id>/ota (contract section 8)."""

    v: int
    update_id: str
    device_model: str
    target: str
    version: int
    url: str
    size: int
    sha256: str
    sig: str = ""  # empty until sign_manifest() fills it in

    FIELDS = ("v", "update_id", "device_model", "target", "version", "url", "size", "sha256", "sig")

    def validate(self) -> None:
        """Fields/types check and v == 1. Both failures are reported as "malformed"."""
        text_fields = (self.update_id, self.device_model, self.target, self.url, self.sha256)
        if not all(_is_str(x) for x in text_fields):
            raise _malformed()
        # A "\n" inside a field could fake extra lines in the signing string.
        if any("\n" in x for x in text_fields):
            raise _malformed()
        if not isinstance(self.sig, str):
            raise _malformed()
        if not (_is_int(self.v) and _is_int(self.version) and _is_int(self.size)):
            raise _malformed()
        if self.version < 0 or self.size <= 0:
            raise _malformed()
        if not self.url.startswith("https://"):
            raise _malformed()
        if not SHA256_RE.fullmatch(self.sha256):
            raise _malformed()
        if self.v != 1:
            raise _malformed()

    def to_dict(self) -> dict:
        return asdict(self)

    def to_json(self) -> str:
        return _dumps(self.to_dict())

    @classmethod
    def from_dict(cls, data: dict) -> "Manifest":
        if not isinstance(data, dict):
            raise _malformed()
        m = cls(**_pick(data, cls.FIELDS))
        m.validate()
        return m

    @classmethod
    def from_json(cls, text) -> "Manifest":
        return cls.from_dict(_parse_object(text))


# ---------------------------------------------------------------- Status

@dataclass(frozen=True)
class Status:
    """Device status, retained on devices/<id>/status (contract section 7).

    fw_version and uptime_ms may be None only for the last-will message
    {"id": <id>, "state": "offline"}.
    """

    id: str
    fw_version: Optional[int]
    state: str
    reason: Optional[str] = None
    update_id: Optional[str] = None
    uptime_ms: Optional[int] = None
    metrics: Optional[dict] = None

    FIELDS = ("id", "fw_version", "state", "reason", "update_id", "uptime_ms", "metrics")

    def validate(self) -> None:
        if not is_valid_device_id(self.id):
            raise _malformed()
        if self.state not in STATES:
            raise _malformed()
        if self.reason is not None and self.reason not in REASONS:
            raise _malformed()
        if self.update_id is not None and not _is_str(self.update_id):
            raise _malformed()
        for value in (self.fw_version, self.uptime_ms):
            if value is None and self.state == "offline":
                continue  # allowed in the last-will message
            if not _is_int(value):
                raise _malformed()
        if self.metrics is not None:
            if not isinstance(self.metrics, dict):
                raise _malformed()
            if not all(_is_int(self.metrics.get(k)) for k in METRIC_KEYS):
                raise _malformed()

    def to_json(self) -> str:
        return _dumps(asdict(self))

    @classmethod
    def from_json(cls, text) -> "Status":
        data = _parse_object(text)
        optional = ("reason", "update_id", "metrics")
        if data.get("state") == "offline":
            optional += ("fw_version", "uptime_ms")
        s = cls(**_pick(data, cls.FIELDS, optional))
        s.validate()
        return s


def last_will_json(device_id: str) -> str:
    """Exact last-will payload a device registers when it connects."""
    if not is_valid_device_id(device_id):
        raise _malformed()
    return _dumps({"id": device_id, "state": "offline"})


# ---------------------------------------------------------------- Telemetry

@dataclass(frozen=True)
class Telemetry:
    """Sensor reading on devices/<id>/telemetry (contract section 6)."""

    id: str
    seq: int
    uptime_ms: int
    temp_c: float
    fw_version: int

    FIELDS = ("id", "seq", "uptime_ms", "temp_c", "fw_version")

    def validate(self) -> None:
        if not is_valid_device_id(self.id):
            raise _malformed()
        if not (_is_int(self.seq) and _is_int(self.uptime_ms) and _is_int(self.fw_version)):
            raise _malformed()
        # JSON "23" and "23.0" are both valid numbers for temp_c.
        if not (_is_int(self.temp_c) or isinstance(self.temp_c, float)):
            raise _malformed()

    def to_json(self) -> str:
        return _dumps(asdict(self))

    @classmethod
    def from_json(cls, text) -> "Telemetry":
        t = cls(**_pick(_parse_object(text), cls.FIELDS))
        t.validate()
        return Telemetry(t.id, t.seq, t.uptime_ms, float(t.temp_c), t.fw_version)
