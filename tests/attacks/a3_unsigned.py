"""A3 - unsigned manifest.

Models an attacker who simply leaves the signature empty and hopes that the
device treats "no signature" as "nothing to check".

Stopped by: the signature check (contract rule 3). By the contract an empty
"sig" is still a string, so the reason is bad_signature; malformed would also
stop the attack, and the CSV records which one it was.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import common  # noqa: E402

ID = "A3"
TITLE = "unsigned manifest"
EXPECTED = [("rejected", "bad_signature"), ("rejected", "malformed")]
PER_DEVICE = True


def run(ctx, device):
    release = ctx.latest_release(device)
    version = ctx.running_version(device) + 1
    return ctx.push_rejected(device, release["version"], manifest={"version": version, "sig": ""})


if __name__ == "__main__":
    common.attack_main(sys.modules[__name__])
