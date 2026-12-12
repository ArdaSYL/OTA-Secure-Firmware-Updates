"""A2 - manifest signed with the wrong key.

Models an attacker who can publish on the device's OTA topic (e.g. stole the
svc certificate) but not the signing key: the manifest is perfect in every
field, but signed with a throwaway ECDSA P-256 key.

Stopped by: the signature check against the public key compiled into the
firmware (contract rule 3) -> rejected / bad_signature, before any download.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import common  # noqa: E402

from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402

from otacommon import sign_manifest  # noqa: E402

ID = "A2"
TITLE = "wrong signing key"
EXPECTED = [("rejected", "bad_signature")]
PER_DEVICE = True


def run(ctx, device):
    release = ctx.latest_release(device)
    forged = ctx.forge_manifest(device, release, ctx.running_version(device) + 1)
    signed = sign_manifest(forged, ec.generate_private_key(ec.SECP256R1()))
    return ctx.push_rejected(device, release["version"], manifest=signed.to_dict())


if __name__ == "__main__":
    common.attack_main(sys.modules[__name__])
