"""A4 - downgrade.

Models an attacker (or a careless admin) who pushes an old, correctly signed
firmware version to bring back a known bug.

Stopped by: the version check (contract rule 6): only strictly newer versions
are installed -> rejected / downgrade, although the signature is valid.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import common  # noqa: E402

ID = "A4"
TITLE = "downgrade"
EXPECTED = [("rejected", "downgrade")]
PER_DEVICE = True


def run(ctx, device):
    release = ctx.latest_release(device)
    old = max(ctx.running_version(device) - 1, 0)
    # No "sig" in the override: the server signs this manifest with the real key.
    return ctx.push_rejected(device, release["version"], manifest={"version": old})


if __name__ == "__main__":
    common.attack_main(sys.modules[__name__])
