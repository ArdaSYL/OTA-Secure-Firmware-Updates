"""Run all attacks (A1-A10), print a table and append to results/attacks.csv.

    python tests/attacks/run_all.py                         # simulators, started here
    python tests/attacks/run_all.py --target-kind device    # board dev01, online
    python tests/attacks/run_all.py --only A1 A4 --repeat 5

Exit code 0 only if every attack was stopped in the expected way.
"""

import argparse
import importlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import common  # noqa: E402

MODULES = ("a1_tampered_firmware", "a2_wrong_key", "a3_unsigned", "a4_downgrade", "a5_replay", "a6_truncated",
           "a7_faulty_firmware", "a8_no_client_cert", "a9_revoked_cert", "a10_topic_hijack")


def load(only=None):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    modules = [importlib.import_module(m) for m in MODULES]
    return [m for m in modules if not only or m.ID in only]


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--repeat", type=common.positive_int, default=1, metavar="N", help="run everything N times")
    p.add_argument("--only", nargs="+", metavar="A1", choices=[f"A{i}" for i in range(1, 11)],
                   help="only these attacks")
    common.add_target_args(p)
    args = p.parse_args()
    modules = load(args.only)
    rows = []
    with common.Context(args) as ctx:
        for run in range(1, args.repeat + 1):
            for m in modules:
                for dev in ctx.devices if m.PER_DEVICE else ctx.devices[:1]:
                    print(f"[{run}/{args.repeat}] {m.ID} {m.TITLE} ({dev}) ...", flush=True)
                    rows.append(common.run_attack(m, ctx, dev, run, ctx.results / "attacks.csv"))
    print()
    common.print_table(rows)
    passed = sum(r["pass"] for r in rows)
    print(f"\n{passed}/{len(rows)} PASS -> {args.results / 'attacks.csv'}")
    return 0 if passed == len(rows) else 1


if __name__ == "__main__":
    common.main_guard(main)
