"""MQTT topic names and device id rules (contract sections 3 and 5)."""

import re

# Device ids: 3-16 characters, lowercase letters and digits only.
DEVICE_ID_RE = re.compile(r"^[a-z0-9]{3,16}$")


def is_valid_device_id(device_id) -> bool:
    # fullmatch, because "$" alone would also accept a trailing "\n".
    return isinstance(device_id, str) and DEVICE_ID_RE.fullmatch(device_id) is not None


def _check(device_id: str) -> str:
    if not is_valid_device_id(device_id):
        raise ValueError(f"invalid device id: {device_id!r}")
    return device_id


def telemetry_topic(device_id: str) -> str:
    """Device publishes Telemetry here (QoS 0)."""
    return f"devices/{_check(device_id)}/telemetry"


def status_topic(device_id: str) -> str:
    """Device publishes Status here (QoS 1, retained). Also the last-will topic."""
    return f"devices/{_check(device_id)}/status"


def ota_topic(device_id: str) -> str:
    """svc publishes Manifests here (QoS 1, NOT retained)."""
    return f"devices/{_check(device_id)}/ota"


# Subscriptions used by svc to listen to every device.
ALL_STATUS = "devices/+/status"
ALL_TELEMETRY = "devices/+/telemetry"

TOPIC_KINDS = ("telemetry", "status", "ota")


def parse_device_topic(topic: str):
    """"devices/dev01/status" -> ("dev01", "status"); None if it is not a valid device topic."""
    parts = topic.split("/")
    if len(parts) != 3 or parts[0] != "devices":
        return None
    device_id, kind = parts[1], parts[2]
    if not is_valid_device_id(device_id) or kind not in TOPIC_KINDS:
        return None
    return device_id, kind
