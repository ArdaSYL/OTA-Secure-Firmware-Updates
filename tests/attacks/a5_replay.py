"""A5 - replay of an old manifest.

Models an attacker who recorded a genuine manifest earlier and sends the very
same bytes again (the signature in it is and stays valid).

Stopped by: the version check (contract rule 6). The device already runs that
version or a newer one -> rejected / downgrade.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import common  # noqa: E402

ID = "A5"
TITLE = "replayed manifest"
EXPECTED = [("rejected", "downgrade")]
PER_DEVICE = True


def run(ctx, device):
    done = ctx.api.events(device_id=device, state="updated", limit=1)
    if not done:   # nothing to replay yet: make one genuine update first
        first = ctx.valid_update(device)
        if first.state != "updated":
            raise common.SetupError(f"the update to be replayed ended as {first.state}/{first.reason}")
        done = [{"update_id": first.update_id}]
    original = ctx.pushed_manifest(done[0]["update_id"])
    manifest = json.loads(original)
    # With its own "sig" the server publishes it as is, in the same key order.
    if json.dumps(manifest) != original:
        raise common.SetupError("the replay would not be byte-identical to the original manifest")
    return ctx.push_rejected(device, manifest["version"], manifest=manifest)


if __name__ == "__main__":
    common.attack_main(sys.modules[__name__])
