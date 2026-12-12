"""Update success rate under packet loss (tc netem) -> results/success_rate.csv

    python tests/experiments/success_rate.py --loss 0 5 10 20 --runs 50            # simulator, on lo
    python tests/experiments/success_rate.py --target-kind device --iface eth0 --device-ip 192.168.137.87

Every run pushes a valid release that is newer than the running one. A device
never goes back, so the versions keep increasing and the updates alternate
between the two OTA slots. All releases are made before the first measurement.

Needs sudo for tc; the exact commands are printed. The rule is removed at the
end, also after Ctrl+C or an error.
"""

import argparse
import contextlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import common  # noqa: E402
import netem  # noqa: E402


def percent(text: str) -> float:
    v = float(text)
    if not 0 <= v < 100:
        raise argparse.ArgumentTypeError("loss must be 0..99 (percent)")
    return v


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--loss", nargs="+", type=percent, default=[0, 5, 10, 20], metavar="PCT")
    p.add_argument("--runs", type=common.positive_int, default=50, help="updates per loss level and device (default 50)")
    p.add_argument("--iface", help="interface to disturb (default lo for sim; required for device)")
    p.add_argument("--device-ip", help="ping this address in the sanity check (needed for real boards)")
    p.add_argument("--manual-loss", action="store_true",
                   help="do not use tc: wait until you have set the loss in another tool (Clumsy on Windows)")
    common.add_target_args(p)
    args = p.parse_args()
    netem.check_platform()
    if args.manual_loss:
        return experiment(args, None, "manual")
    iface = args.iface or ("lo" if args.target_kind == "sim" else None)
    if iface is None:
        raise common.SetupError("--iface is required for a device (QEMU on this machine: lo)")
    if iface != "lo" and args.target_kind == "device" and not args.device_ip:
        raise common.SetupError("--device-ip is required to check that netem reaches the board")
    if args.device_ip and len(args.device) > 1:
        raise common.SetupError("--device-ip checks one board: run the experiment per board")

    return experiment(args, netem.Netem(iface), iface)


def experiment(args, net, iface) -> int:
    csv_path = args.results / "success_rate.csv"
    with net or contextlib.nullcontext(), common.Context(args) as ctx:
        if net:
            netem.sanity_check(net, args.device_ip)
        print("preparing releases ...", flush=True)
        for dev in ctx.devices:
            ctx.prepare_releases(dev, len(args.loss) * args.runs)
        for loss in args.loss:
            print(f"== loss {loss:g}% on {iface}", flush=True)
            if net is None:
                input(f"   set {loss:g}% packet loss in your tool now, then press Enter ")
            elif loss:
                net.apply(f"loss {loss:g}%")
            good = total = 0
            for run in range(1, args.runs + 1):
                for dev in ctx.devices:
                    obs = common.measure(lambda: ctx.valid_update(dev))
                    row = common.result_row(ctx.kind, dev, "success_rate", run, [("updated", None)], obs)
                    common.append_row(csv_path, {**row, "loss_pct": f"{loss:g}", "iface": iface},
                                      extra=("loss_pct", "iface"))
                    good, total = good + row["pass"], total + 1
                    print(f"  {run}/{args.runs} {dev}: {obs.state}{'/' + obs.reason if obs.reason else ''} "
                          f"{obs.metrics.get('total_ms', '-')} ms {obs.note}", flush=True)
            if net:
                net.clear()
            print(f"   {good}/{total} updated", flush=True)
    print(f"-> {csv_path}")
    return 0


if __name__ == "__main__":
    common.main_guard(main)
