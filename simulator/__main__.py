"""python -m simulator --id dev01 --version 1 [options]   (Ctrl+C to stop)"""

import argparse
import logging
import signal
import sys
import threading
from pathlib import Path

from otacommon import is_valid_device_id

from .runner import Runner, SimConfig

ROOT = Path(__file__).resolve().parents[1]


def _path(p: str) -> Path:
    """Relative paths are relative to the repo root, like the server's."""
    path = Path(p)
    return path if path.is_absolute() else ROOT / path


def parse_args(argv=None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="python -m simulator", description="Simulated ESP32-S3 OTA device")
    p.add_argument("--id", required=True, help="device id, e.g. dev01 (cert CN)")
    p.add_argument("--version", type=int, default=1,
                   help="firmware version for a NEW device only; afterwards the fake flash decides (default 1)")
    p.add_argument("--broker", default="127.0.0.1", help="broker host (default 127.0.0.1)")
    p.add_argument("--port", type=int, default=8883, help="broker port (default 8883)")
    p.add_argument("--pki", default="pki/out", help="PKI folder (default pki/out)")
    p.add_argument("--cert", help="client cert instead of <pki>/devices/<id>.crt (rogue tests)")
    p.add_argument("--key", help="client key instead of <pki>/devices/<id>.key (rogue tests)")
    p.add_argument("--interval", type=float, default=5.0, help="seconds between telemetry messages (default 5)")
    p.add_argument("--fail-selftest", action="store_true", help="every new firmware fails its self-test -> rollback")
    p.add_argument("--slow-download", type=float, default=0, metavar="KBPS",
                   help="throttle firmware downloads to KBPS KiB/s")
    p.add_argument("--state-dir", default="simulator/state", help="fake flash folder (default simulator/state)")
    p.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    return p.parse_args(argv)


def build_config(args) -> SimConfig:
    if not is_valid_device_id(args.id):
        sys.exit(f"invalid device id {args.id!r}: must match ^[a-z0-9]{{3,16}}$")
    pki = _path(args.pki)
    cfg = SimConfig(
        device_id=args.id,
        seed_version=args.version,
        broker=args.broker,
        port=args.port,
        ca_crt=pki / "ca.crt",
        cert=_path(args.cert) if args.cert else pki / "devices" / f"{args.id}.crt",
        key=_path(args.key) if args.key else pki / "devices" / f"{args.id}.key",
        signing_pub=pki / "signing_pub.pem",
        state_dir=_path(args.state_dir),
        interval=args.interval,
        fail_selftest=args.fail_selftest,
        slow_download_kbps=args.slow_download,
    )
    for name in ("ca_crt", "cert", "key", "signing_pub"):
        f = getattr(cfg, name)
        if not f.is_file():
            hint = f"pki/make_client_cert.sh {args.id}" if name in ("cert", "key") else "pki/bootstrap.sh"
            sys.exit(f"missing {f} - run {hint}")
    return cfg


def main(argv=None) -> None:
    args = parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    cfg = build_config(args)
    if cfg.fail_selftest:
        logging.getLogger("sim").warning("FAULT MODE: --fail-selftest, every update will roll back")

    stop = threading.Event()
    # Ctrl+C and kill (run_many.py) both stop cleanly and publish "offline".
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    worker = threading.Thread(target=Runner(cfg).run, args=(stop,), name=f"sim-{cfg.device_id}")
    worker.start()
    try:
        while worker.is_alive():
            worker.join(0.5)
    except KeyboardInterrupt:
        stop.set()
        worker.join(10)


if __name__ == "__main__":
    main()
