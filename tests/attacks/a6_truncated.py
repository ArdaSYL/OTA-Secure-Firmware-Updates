"""A6 - truncated firmware.

Models a cut-off or half-written firmware file: the server delivers only the
first half, without any HTTP error, while the manifest is genuine.

Stopped by: the size check after the download (contract rule 7) -> rejected /
size_mismatch.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import common  # noqa: E402

ID = "A6"
TITLE = "truncated firmware"
EXPECTED = [("rejected", "size_mismatch")]
PER_DEVICE = True


def run(ctx, device):
    release = ctx.latest_release(device)
    image = ctx.release_path(release).read_bytes()
    url = ctx.place_evil("evil-a6.bin", image[: len(image) // 2])
    version = ctx.running_version(device) + 1
    return ctx.push_rejected(device, release["version"], url=url, manifest={"version": version})


if __name__ == "__main__":
    common.attack_main(sys.modules[__name__])
