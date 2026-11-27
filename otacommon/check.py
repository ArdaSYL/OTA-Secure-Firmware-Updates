"""Device-side manifest acceptance rules (contract section 9, rules 1-6).

The download checks (size_mismatch, hash_mismatch, download_failed) happen
later, while and after the firmware is downloaded, so they are not here.
"""

from .models import Manifest
from .signing import verify_manifest


def check_manifest(m, pubkey, device_id: str, model: str, running_version: int) -> None:
    """Return None if the device should accept m, else raise ValueError(reason).

    m may be a Manifest, a dict, or the raw JSON (str/bytes) from MQTT.
    pubkey may be PEM bytes, a path to a PEM file, or a loaded public key.
    """
    # 1 + 2: parse, fields, types, v == 1
    if isinstance(m, (str, bytes, bytearray)):
        m = Manifest.from_json(m)
    elif isinstance(m, dict):
        m = Manifest.from_dict(m)
    elif isinstance(m, Manifest):
        m.validate()
    else:
        raise ValueError("malformed")

    # 3: signature
    if not verify_manifest(m, pubkey):
        raise ValueError("bad_signature")

    # 4: model
    if m.device_model != model:
        raise ValueError("bad_model")

    # 5: target
    if m.target != "*" and m.target != device_id:
        raise ValueError("wrong_target")

    # 6: only strictly newer versions are installed
    if m.version <= running_version:
        raise ValueError("downgrade")
