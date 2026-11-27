"""Shared code for the OTA project. See docs/contract.md."""

from .check import check_manifest
from .models import DEVICE_MODEL, REASONS, STATES, Manifest, Status, Telemetry, last_will_json
from .signing import (
    load_private_key,
    load_public_key,
    sha256_file,
    sign_manifest,
    signing_string,
    verify_manifest,
)
from .topics import DEVICE_ID_RE, is_valid_device_id, ota_topic, status_topic, telemetry_topic

__all__ = [
    "check_manifest",
    "DEVICE_MODEL", "REASONS", "STATES", "Manifest", "Status", "Telemetry", "last_will_json",
    "load_private_key", "load_public_key", "sha256_file", "sign_manifest", "signing_string",
    "verify_manifest",
    "DEVICE_ID_RE", "is_valid_device_id", "ota_topic", "status_topic", "telemetry_topic",
]
