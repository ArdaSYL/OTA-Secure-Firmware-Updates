"""Command line client for the admin API (the server must be running: python -m server).

    python -m server.cli release firmware.bin --version 3 --note "faster sensor loop"
    python -m server.cli push --version 3 --target dev01
    python -m server.cli devices
    python -m server.cli events --device dev01
"""

import argparse
import json
import os
import sys

import httpx

DEFAULT_URL = f"http://127.0.0.1:{os.environ.get('ADMIN_PORT', '8000')}"


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m server.cli", description="OTA admin API client")
    p.add_argument("--url", default=os.environ.get("ADMIN_URL", DEFAULT_URL), help="admin API base URL")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("release", help="upload a firmware image as a new release")
    r.add_argument("file")
    r.add_argument("--version", type=int, required=True)
    r.add_argument("--note", default="")

    s = sub.add_parser("push", help="sign and publish a manifest")
    s.add_argument("--version", type=int, required=True)
    s.add_argument("--target", required=True, help="device id, or '*' for all known devices")

    sub.add_parser("releases", help="list releases")
    sub.add_parser("devices", help="list devices")

    e = sub.add_parser("events", help="status event log (newest first)")
    e.add_argument("--device")
    e.add_argument("--update-id")
    e.add_argument("--limit", type=int, default=50)

    args = p.parse_args(argv)

    try:
        with httpx.Client(base_url=args.url, timeout=30) as http:
            if args.cmd == "release":
                with open(args.file, "rb") as f:
                    resp = http.post(
                        "/api/releases",
                        files={"file": (os.path.basename(args.file), f, "application/octet-stream")},
                        data={"version": str(args.version), "note": args.note},
                    )
            elif args.cmd == "push":
                resp = http.post("/api/push", json={"version": args.version, "target": args.target})
            elif args.cmd == "releases":
                resp = http.get("/api/releases")
            elif args.cmd == "devices":
                resp = http.get("/api/devices")
            else:
                params = {"limit": args.limit}
                if args.device:
                    params["device_id"] = args.device
                if args.update_id:
                    params["update_id"] = args.update_id
                resp = http.get("/api/events", params=params)
    except httpx.ConnectError:
        print(f"cannot reach {args.url} - is the server running (python -m server)?", file=sys.stderr)
        return 2
    except OSError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    try:
        body = resp.json()
    except ValueError:
        body = resp.text
    print(json.dumps(body, indent=2) if not isinstance(body, str) else body)
    return 0 if resp.is_success else 1


if __name__ == "__main__":
    sys.exit(main())
