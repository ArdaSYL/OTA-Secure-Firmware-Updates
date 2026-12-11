"""Start N simulators (dev01 .. devNN) as subprocesses, for load tests.

    python -m simulator.run_many --count 5 --version 1 [--make-certs] [-- extra simulator args]

Each device needs its own certificate. dev01 and dev02 come from
pki/bootstrap.sh; --make-certs creates the missing ones with
pki/make_client_cert.sh. Ctrl+C stops them all (each publishes "offline").
"""

import argparse
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def device_ids(count: int):
    return [f"dev{i:02d}" for i in range(1, count + 1)]


def main(argv=None) -> None:
    p = argparse.ArgumentParser(prog="python -m simulator.run_many")
    p.add_argument("--count", type=int, required=True, help="number of devices (dev01..devNN)")
    p.add_argument("--version", type=int, default=1, help="seed version for new devices (default 1)")
    p.add_argument("--pki", default="pki/out")
    p.add_argument("--make-certs", action="store_true", help="create missing device certs first")
    p.add_argument("extra", nargs=argparse.REMAINDER, help="after --: passed to every simulator")
    args = p.parse_args(argv)
    if not 1 <= args.count <= 99:
        sys.exit("--count must be 1..99")
    extra = [a for a in args.extra if a != "--"]
    pki = ROOT / args.pki if not Path(args.pki).is_absolute() else Path(args.pki)

    ids = device_ids(args.count)
    missing = [i for i in ids if not (pki / "devices" / f"{i}.crt").exists()]
    if missing and args.make_certs:
        for dev in missing:
            subprocess.run([str(ROOT / "pki" / "make_client_cert.sh"), dev], cwd=ROOT, check=True)
    elif missing:
        sys.exit(f"no certificate for {', '.join(missing)}: run with --make-certs "
                 f"(or pki/make_client_cert.sh <id>)")

    procs = []
    for dev in ids:
        cmd = [sys.executable, "-m", "simulator", "--id", dev, "--version", str(args.version),
               "--pki", str(pki), *extra]
        procs.append(subprocess.Popen(cmd, cwd=ROOT))
        time.sleep(0.1)  # do not hit the broker with N TLS handshakes at once
    print(f"started {len(procs)} simulators: {ids[0]}..{ids[-1]} (Ctrl+C to stop)", flush=True)
    try:
        while any(pr.poll() is None for pr in procs):
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        for pr in procs:
            if pr.poll() is None:
                pr.terminate()
        for pr in procs:
            try:
                pr.wait(10)
            except subprocess.TimeoutExpired:
                pr.kill()


if __name__ == "__main__":
    main()
