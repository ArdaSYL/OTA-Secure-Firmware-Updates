"""Detection rate and false rejections -> results/detection_rate.csv

Each round runs the attacks A1-A7 once plus one valid update (scenario
"valid"). The detection rate is the share of attacks stopped in the expected
way; a valid update that is not installed counts as a false rejection.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "attacks"))
import common  # noqa: E402
import run_all  # noqa: E402


class ValidUpdate:
    ID = "valid"
    EXPECTED = [("updated", None)]

    @staticmethod
    def run(ctx, device):
        return ctx.valid_update(device)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--repeat", type=common.positive_int, default=20, metavar="N", help="rounds per device (default 20)")
    common.add_target_args(p)
    args = p.parse_args()
    modules = [ValidUpdate, *run_all.load([f"A{i}" for i in range(1, 8)])]
    csv_path = args.results / "detection_rate.csv"
    score = {m.ID: [0, 0] for m in modules}
    with common.Context(args) as ctx:
        for run in range(1, args.repeat + 1):
            for dev in ctx.devices:
                rows = [common.run_attack(m, ctx, dev, run, csv_path) for m in modules]
                for r in rows:
                    score[r["scenario"]][0] += r["pass"]
                    score[r["scenario"]][1] += 1
                bad = [f"{r['scenario']}: {r['observed_state']}/{r['observed_reason']} {r['note']}"
                       for r in rows if not r["pass"]]
                print(f"round {run}/{args.repeat} {dev}: " + ("; ".join(bad) or "all as expected"), flush=True)
    for name, (good, total) in score.items():
        print(f"  {name:6} {good}/{total} " + ("accepted" if name == "valid" else "detected"))
    print(f"-> {csv_path}")
    return 0


if __name__ == "__main__":
    common.main_guard(main)
