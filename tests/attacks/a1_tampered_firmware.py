"""A1 - tampered firmware.

Models an attacker who can change the firmware file on the server (or on the
way to the device) but does not have the signing key: one byte of the image is
flipped, the manifest is the genuine one for the original file.

Stopped by: SHA-256 of the download compared with the hash in the signed
manifest (contract rule 8) -> rejected / hash_mismatch. Nothing is booted.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import common  # noqa: E402

ID = "A1"
TITLE = "tampered firmware"
EXPECTED = [("rejected", "hash_mismatch")]
PER_DEVICE = True


def run(ctx, device):
    release = ctx.latest_release(device)
    image = bytearray(ctx.release_path(release).read_bytes())
    image[len(image) // 2] ^= 0x01
    url = ctx.place_evil("evil-a1.bin", bytes(image))
    # Signed by the server for the ORIGINAL size and hash. The version is set above
    # the running one, so that only the hash check can stop this.
    version = ctx.running_version(device) + 1
    return ctx.push_rejected(device, release["version"], url=url, manifest={"version": version})


if __name__ == "__main__":
    common.attack_main(sys.modules[__name__])
