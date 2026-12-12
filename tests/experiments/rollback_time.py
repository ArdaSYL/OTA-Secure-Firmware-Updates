"""How long a rollback takes -> results/rollback_time.csv

Pushes genuine releases that fail their self-test. Two values per run:
  rollback_s          server clock: "rebooting" event -> "rolled_back" event
  device_rollback_ms  the device's own total_ms, rolled_back minus rebooting.
                      Real firmware does not count the reset and early boot, so
                      this is shorter: report the server clock.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import common  # noqa: E402

EXTRA = ("rollback_s", "device_rollback_ms")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--runs", type=common.positive_int, default=20, help="rollbacks per device (default 20)")
    common.add_target_args(p)
    args = p.parse_args()
    csv_path = args.results / "rollback_time.csv"
    with common.Context(args) as ctx:
        for run in range(1, args.runs + 1):
            for dev in ctx.devices:
                obs = common.measure(lambda: ctx.faulty_update(dev))
                row = common.result_row(ctx.kind, dev, "rollback", run, [("rolled_back", "selftest_failed")], obs)
                by_state = {e["state"]: e for e in obs.events}
                if obs.state == "rolled_back" and "rebooting" in by_state:
                    start, end = by_state["rebooting"], by_state["rolled_back"]
                    row["rollback_s"] = round(end["ts"] - start["ts"], 3)
                    if start["metrics"] and end["metrics"]:
                        row["device_rollback_ms"] = end["metrics"]["total_ms"] - start["metrics"]["total_ms"]
                common.append_row(csv_path, row, extra=EXTRA)
                print(f"{run}/{args.runs} {dev}: {obs.state} server {row.get('rollback_s', '-')} s, "
                      f"device {row.get('device_rollback_ms', '-')} ms", flush=True)
    print(f"-> {csv_path}")
    return 0


if __name__ == "__main__":
    common.main_guard(main)
