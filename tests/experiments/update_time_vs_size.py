"""Update time for different firmware sizes -> results/update_time_vs_size.csv

Padding: random bytes are appended to the finished image file, for the
simulator and for real firmware alike. No build flag is needed, because an ESP32
image carries its own length: the bootloader and esp_ota_end() check only the
image itself and ignore what follows. The padding is still downloaded, hashed
and written to flash, which is exactly what is measured here. (A padding blob
compiled into the firmware would need a change to the firmware and also make the
boot-time image check longer.)

A real image cannot be smaller than it is (about 0.64 MB for qemu, 1.0 MB for
the board): for a size below that the unpadded image is used, and the CSV has
the true size in "bytes" / "image_bytes".
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import common  # noqa: E402

SLOT_BYTES = 2 * 1024 * 1024   # firmware/partitions.csv
EXTRA = ("size_target", "image_bytes", "update_s")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--sizes", nargs="+", type=common.positive_int, default=[500_000, 1_000_000, 1_500_000],
                   metavar="BYTES")
    p.add_argument("--runs", type=common.positive_int, default=10, help="updates per size and device (default 10)")
    common.add_target_args(p)
    args = p.parse_args()
    if max(args.sizes) > SLOT_BYTES or min(args.sizes) < 100:
        raise common.SetupError(f"sizes must be 100..{SLOT_BYTES} bytes (one OTA slot)")
    csv_path = args.results / "update_time_vs_size.csv"
    with common.Context(args) as ctx:
        for run in range(1, args.runs + 1):
            for size in args.sizes:   # sizes take turns, so a slow phase does not hit only one of them
                for dev in ctx.devices:
                    release = ctx.make_release(dev, size=size)
                    obs = common.measure(lambda: ctx.valid_update(dev, release))
                    row = common.result_row(ctx.kind, dev, "update_size", run, [("updated", None)], obs)
                    row |= {"size_target": size, "image_bytes": release["size"]}
                    if obs.state == "updated":
                        # Server clock, first status ("downloading") to "updated".
                        row["update_s"] = round(obs.events[-1]["ts"] - obs.events[0]["ts"], 3)
                    common.append_row(csv_path, row, extra=EXTRA)
                    print(f"{run}/{args.runs} {dev} {release['size']} bytes: {obs.state} download "
                          f"{obs.metrics.get('download_ms', '-')} ms, total {obs.metrics.get('total_ms', '-')} ms",
                          flush=True)
    print(f"-> {csv_path}")
    return 0


if __name__ == "__main__":
    common.main_guard(main)
