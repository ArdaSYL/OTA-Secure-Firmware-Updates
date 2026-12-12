"""Shared helpers for the M8 attack and experiment scripts.

Two kinds of target, chosen with --target-kind:
  sim     simulated devices. The scripts start and stop them themselves
          (own fake flash in results/sim-state, logs in results/logs).
  device  a real ESP32-S3 or the firmware in QEMU, already running and online.
          New releases are real firmware, built with firmware/tools/build_release.sh.

Needs the broker (docker compose up -d) and the update server (python -m server)
on this machine. Scripts read the server's data folder (--data-dir) for two
things the admin API does not offer: placing evil files next to the releases,
and reading back the exact JSON of an earlier push (replay).
"""

import argparse
import csv
import datetime
import os
import re
import secrets
import signal
import sqlite3
import ssl
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402
import paho.mqtt.client as mqtt  # noqa: E402

from otacommon import DEVICE_MODEL, Manifest, is_valid_device_id, sha256_file  # noqa: E402

PKI = ROOT / "pki" / "out"
RESULTS = ROOT / "results"
FINAL_STATES = ("updated", "rejected", "rolled_back", "failed")
BUSY_STATES = ("downloading", "verifying", "installing", "rebooting")
METRICS = ("verify_ms", "download_ms", "total_ms", "bytes")
BASE_COLUMNS = ("timestamp", "target_kind", "device", "scenario", "run", "update_id", "expected",
                "observed_state", "observed_reason", "pass", *METRICS, "note")
SIM_IMAGE_BYTES = 200_000


class SetupError(RuntimeError):
    """Something the tests need is missing (server down, wrong folder, ...)."""


class NotReady(SetupError):
    """The device did not come (back) online in time. Under packet loss this is a result."""


# ------------------------------------------------------------------ CSV

def append_row(path: Path, row: dict, extra=()) -> None:
    """Append one row; write the header if the file is new. extra: more column names."""
    columns = [*BASE_COLUMNS, *extra]
    unknown = set(row) - set(columns)
    if unknown:
        raise ValueError(f"unknown CSV columns {sorted(unknown)}")
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists() or path.stat().st_size == 0
    if not new:
        with path.open(newline="") as f:
            header = next(csv.reader(f))
        if header != columns:
            raise SetupError(f"{path} has other columns (older script version?): move it away first")
    with path.open("a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=columns, restval="", lineterminator="\n")
        if new:
            w.writeheader()
        w.writerow({k: "" if v is None else v for k, v in row.items()})


def now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds")


# ------------------------------------------------------------------ admin API

class Api:
    """The server's admin API (http://127.0.0.1:8000)."""

    def __init__(self, url: str):
        self.url = url
        self.http = httpx.Client(base_url=url, timeout=30)

    def _call(self, method: str, path: str, **kw):
        try:
            r = self.http.request(method, path, **kw)
        except httpx.TransportError as e:
            raise SetupError(f"cannot reach the update server at {self.url}: {e}") from e
        if not r.is_success:
            raise SetupError(f"{method} {path}: HTTP {r.status_code} {r.text[:300]}")
        return r.json()

    def health(self) -> dict:
        return self._call("GET", "/api/health")

    def releases(self) -> list:
        return self._call("GET", "/api/releases")

    def device(self, device_id: str) -> Optional[dict]:
        for d in self._call("GET", "/api/devices"):
            if d["id"] == device_id:
                return d
        return None

    def telemetry(self, device_id: str, limit: int = 1) -> list:
        return self._call("GET", f"/api/devices/{device_id}/telemetry", params={"limit": limit})

    def events(self, **filters) -> list:
        """Newest first."""
        return self._call("GET", "/api/events", params=filters)

    def upload(self, path: Path, version: int, note: str) -> dict:
        with path.open("rb") as f:
            return self._call("POST", "/api/releases", data={"version": str(version), "note": note},
                              files={"file": (path.name, f, "application/octet-stream")})

    def push(self, version: int, target: str, *, url: Optional[str] = None,
             manifest: Optional[dict] = None) -> dict:
        """Push a release. url -> url_override, manifest -> manifest_override (docs: server/admin_app.py)."""
        body = {"version": version, "target": target}
        if url is not None:
            body["url_override"] = url
        if manifest is not None:
            body["manifest_override"] = manifest
        return self._call("POST", "/api/push", json=body)


@dataclass
class Observation:
    """What one attack / update ended with."""
    state: str
    reason: Optional[str] = None
    update_id: Optional[str] = None
    metrics: dict = field(default_factory=dict)
    ok: bool = True   # extra conditions besides state/reason, e.g. "still on the old version"
    note: str = ""
    events: list = field(default_factory=list)   # this update's events, oldest first

    def matches(self, expected) -> bool:
        return self.ok and (self.state, self.reason) in expected


def expected_text(expected) -> str:
    return " or ".join(f"{s}/{r}" if r else s for s, r in expected)


def result_row(kind, device, scenario, run, expected, obs: Observation) -> dict:
    return {
        "timestamp": now_iso(), "target_kind": kind, "device": device, "scenario": scenario, "run": run,
        "update_id": obs.update_id, "expected": expected_text(expected),
        "observed_state": obs.state, "observed_reason": obs.reason,
        "pass": int(obs.matches(expected)), **{k: obs.metrics.get(k) for k in METRICS}, "note": obs.note,
    }


# ------------------------------------------------------------------ simulators

class Simulator:
    """One `python -m simulator` process."""

    def __init__(self, device_id: str, state_dir: Path, log_dir: Path):
        self.device_id = device_id
        self.state_dir = state_dir
        self.log_path = log_dir / f"sim-{device_id}.log"
        self.fail_selftest = False
        self.proc = None

    def start(self, fail_selftest: bool = False) -> None:
        self.fail_selftest = fail_selftest
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        cmd = [sys.executable, "-m", "simulator", "--id", self.device_id, "--version", "1",
               "--interval", "1", "--state-dir", str(self.state_dir)]
        if fail_selftest:
            cmd.append("--fail-selftest")
        with self.log_path.open("ab") as log:
            # Own session: Ctrl+C reaches only our script, which then stops the simulator itself.
            self.proc = subprocess.Popen(cmd, cwd=ROOT, stdout=log, stderr=log, start_new_session=True)

    def check(self) -> None:
        if self.proc is not None and self.proc.poll() is not None:
            raise SetupError(f"simulator {self.device_id} exited, see {self.log_path}")

    def stop(self) -> None:
        if self.proc is None:
            return
        if self.proc.poll() is None:
            self.proc.terminate()   # publishes "offline"
            try:
                self.proc.wait(15)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self.proc = None


# ------------------------------------------------------------------ context

class Context:
    """Everything a script needs; use it as `with Context(args) as ctx:`."""

    def __init__(self, args):
        self.kind = args.target_kind
        self.devices = args.device
        self.attacker = args.attacker
        self.timeout = args.timeout
        self.fw_env = args.fw_env
        self.fw_host = args.fw_host or ("127.0.0.1" if self.kind == "sim"
                                        else os.environ.get("PUBLIC_HOST", "192.168.137.1"))
        self.results = args.results
        self.data_dir = args.data_dir
        self.fw_dir = self.data_dir / "fw"
        self.api = Api(args.admin_url)
        self.start_sims = self.kind == "sim" and not args.no_start_sim
        self.sims = {}
        self._evil = []

    # ---- start / stop

    def __enter__(self) -> "Context":
        # kill / systemd stop must clean up like Ctrl+C does.
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
        try:
            self._check_setup()
            if self.start_sims:
                for dev in dict.fromkeys([*self.devices, self.attacker]):
                    self._refuse_if_online(dev)
                    sim = Simulator(dev, self.results / "sim-state", self.results / "logs")
                    sim.start()
                    self.sims[dev] = sim
            for dev in self.devices:
                self.wait_ready(dev, timeout=30)
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *exc) -> None:
        for sim in self.sims.values():
            sim.stop()
        for path in self._evil:
            path.unlink(missing_ok=True)

    def _check_setup(self) -> None:
        for dev in [*self.devices, self.attacker]:
            if not is_valid_device_id(dev):
                raise SetupError(f"invalid device id {dev!r}")
        if not self.api.health()["mqtt_connected"]:
            raise SetupError("the server is not connected to the broker: docker compose up -d")
        # Is --data-dir the folder this server really uses? Compare with what the API reports.
        releases = self.api.releases()
        if releases:
            r = releases[-1]
            f = self.fw_dir / r["filename"]
            if not f.is_file() or sha256_file(f) != r["sha256"]:
                raise SetupError(f"{self.fw_dir} does not hold release v{r['version']}: pass the server's "
                                 "DATA_DIR with --data-dir")
        elif not self.fw_dir.is_dir() and not (self.data_dir / "ota.db").is_file():
            raise SetupError(f"{self.data_dir} is not a server data folder: pass it with --data-dir")

    def _refuse_if_online(self, dev: str) -> None:
        """A second client with the same id would fight the first one over the connection."""
        d = self.api.device(dev)
        if d and d["online"]:
            t0 = time.time()
            while time.time() - t0 < 7:
                d = self.api.device(dev)
                if not d["online"]:
                    return
                if d["last_seen"] > t0:
                    raise SetupError(f"{dev} is already online (a board, QEMU or another simulator). Stop it, "
                                     "use another --device, or --target-kind device")
                time.sleep(0.5)

    # ---- device state

    def running_version(self, dev: str) -> int:
        d = self.api.device(dev)
        if d is None or d["fw_version"] is None:
            raise SetupError(f"{dev} has never reported a firmware version")
        return d["fw_version"]

    def wait_ready(self, dev: str, timeout: float = 90) -> None:
        """Wait for a telemetry message that is newer than now, with no update running.

        Only then is the device surely subscribed again: manifests are not
        retained, so one pushed too early would simply be lost.
        """
        t0 = time.time()
        d = None
        while time.time() - t0 < timeout:
            if dev in self.sims:
                self.sims[dev].check()
            d = self.api.device(dev)
            if d and d["online"] and d["state"] not in BUSY_STATES:
                t = self.api.telemetry(dev)
                if t and t[0]["ts"] > t0:
                    return
            time.sleep(0.2)
        raise NotReady(f"{dev} is not ready after {timeout:.0f} s (last known: {d and d['state']}). "
                         "Is it running and connected?")

    def restart_sim(self, dev: str, fail_selftest: bool) -> None:
        sim = self.sims[dev]
        if sim.fail_selftest != fail_selftest:
            sim.stop()
            sim.start(fail_selftest=fail_selftest)

    # ---- releases

    def next_version(self) -> int:
        versions = [r["version"] for r in self.api.releases()]
        versions += [self.running_version(d) for d in self.devices]
        return max(versions) + 1

    def _tag(self, dev: str) -> str:
        # A firmware image embeds one device's certificate, so it only fits that device.
        return "[m8 sim]" if self.kind == "sim" else f"[m8 {self.fw_env} {dev}]"

    def make_release(self, dev: str, fault: Optional[str] = None, size: Optional[int] = None) -> dict:
        """Create and upload a NEW release for dev. size: pad the image to this many bytes."""
        version = self.next_version()
        build = self.results / "builds"
        build.mkdir(parents=True, exist_ok=True)
        path = build / f"v{version}.bin"
        if self.kind == "sim":
            head = f"simulated firmware v{version}\n".encode()
            path.write_bytes(head + secrets.token_bytes((size or SIM_IMAGE_BYTES) - len(head)))
        else:
            path.write_bytes(self._build_firmware(dev, version, fault))
            have = path.stat().st_size
            if size and size > have:
                with path.open("ab") as f:   # see update_time_vs_size.py for why this is fine
                    f.write(secrets.token_bytes(size - have))
        # Only plain valid releases may be reused later (valid_release looks for this note).
        kind = f"fault {fault}" if fault else f"padded to {size}" if size else "valid"
        note = f"{self._tag(dev)} {kind}"
        try:
            return self.api.upload(path, version, note)
        finally:
            path.unlink()

    def _build_firmware(self, dev: str, version: int, fault: Optional[str]) -> bytes:
        cmd = [str(ROOT / "firmware/tools/build_release.sh"), str(version), "--env", self.fw_env]
        if fault:
            cmd += ["--fault", fault]
        print(f"  building firmware v{version} for {dev} ({self.fw_env}{', ' + fault if fault else ''}) ...", flush=True)
        r = subprocess.run(cmd, cwd=ROOT, env={**os.environ, "OTA_DEVICE_ID": dev},
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        out = re.search(r"^== (/.*\.bin)$", r.stdout, re.M)
        if r.returncode != 0 or not out:
            raise SetupError("firmware build failed:\n" + r.stdout[-2000:])
        return Path(out.group(1)).read_bytes()

    def valid_release(self, dev: str) -> dict:
        """The oldest unused valid release for dev that is newer than what it runs, or a new one."""
        running = self.running_version(dev)
        note = f"{self._tag(dev)} valid"
        for r in self.api.releases():
            if r["version"] > running and r["note"] == note:
                return r
        return self.make_release(dev)

    def prepare_releases(self, dev: str, count: int) -> None:
        """Have at least count unused valid releases ready, so builds do not mix with measurements."""
        running = self.running_version(dev)
        note = f"{self._tag(dev)} valid"
        have = sum(r["version"] > running and r["note"] == note for r in self.api.releases())
        for _ in range(count - have):
            self.make_release(dev)

    def latest_release(self, dev: str) -> dict:
        releases = self.api.releases()
        return releases[-1] if releases else self.make_release(dev)

    def release_path(self, release: dict) -> Path:
        return self.fw_dir / release["filename"]

    def place_evil(self, name: str, data: bytes) -> str:
        """Put a file next to the real releases; returns its download URL. Removed on exit."""
        path = self.fw_dir / name
        path.write_bytes(data)
        self._evil.append(path)
        return f"https://{self.fw_host}:{os.environ.get('HTTPS_PORT', '8443')}/fw/{name}"

    # ---- pushing

    def forge_manifest(self, dev: str, release: dict, version: int, url: Optional[str] = None) -> Manifest:
        """A valid-looking, unsigned manifest for release, as the server would write it."""
        return Manifest(v=1, update_id=str(uuid.uuid4()), device_model=DEVICE_MODEL, target=dev, version=version,
                        url=url or f"https://{self.fw_host}:8443/fw/{release['filename']}",
                        size=release["size"], sha256=release["sha256"])

    def wait_final(self, dev: str, update_id: str, since: float, timeout: Optional[float] = None) -> Observation:
        """Poll /api/events until dev reports a final status for update_id (after since)."""
        timeout = timeout or self.timeout
        deadline = time.monotonic() + timeout
        events = []
        while time.monotonic() < deadline:
            events = [e for e in self.api.events(device_id=dev, update_id=update_id) if e["ts"] >= since]
            for e in events:   # newest first
                if e["state"] in FINAL_STATES:
                    return Observation(e["state"], e["reason"], update_id, e["metrics"] or {}, events=events[::-1])
            time.sleep(0.2)
        last = events[0]["state"] if events else "no status at all"
        return Observation("timeout", None, update_id, note=f"no final status in {timeout:.0f} s, last: {last}",
                           events=events[::-1])

    def push_and_wait(self, dev: str, version: int, *, url=None, manifest=None) -> Observation:
        self.wait_ready(dev)
        since = time.time()
        pushed = self.api.push(version, dev, url=url, manifest=manifest)
        obs = self.wait_final(dev, pushed["update_id"], since)
        if obs.state == "failed":
            host = urlparse(pushed["manifest"]["url"]).hostname
            obs.note = f"download host {host}"
            if host != self.fw_host:
                obs.note += f", expected {self.fw_host}: start the server with PUBLIC_HOST={self.fw_host}"
        return obs

    def push_rejected(self, dev: str, version: int, **kw) -> Observation:
        """push_and_wait for an attack: the device must also keep its old version."""
        before = self.running_version(dev)
        obs = self.push_and_wait(dev, version, **kw)
        after = self.running_version(dev)
        if after != before:
            obs.ok = False
            obs.note = f"ATTACK SUCCEEDED? firmware changed v{before} -> v{after}"
        return obs

    def valid_update(self, dev: str, release: Optional[dict] = None) -> Observation:
        """One normal update; expected result: updated, running the new version."""
        self.wait_ready(dev)
        release = release or self.valid_release(dev)
        obs = self.push_and_wait(dev, release["version"])
        if obs.state == "updated" and self.running_version(dev) != release["version"]:
            obs.ok = False
            obs.note = f"reports v{self.running_version(dev)} instead of v{release['version']}"
        return obs

    def faulty_update(self, dev: str) -> Observation:
        """A correctly signed release that fails its self-test. Must roll back to the old version."""
        if self.kind == "sim":
            if not self.start_sims:
                raise SetupError("needs a simulator started with --fail-selftest: drop --no-start-sim")
            self.restart_sim(dev, fail_selftest=True)
        self.wait_ready(dev)
        before = self.running_version(dev)
        release = self.make_release(dev, fault="selftest_fail")
        obs = self.push_and_wait(dev, release["version"])
        self.wait_ready(dev)
        after = self.running_version(dev)
        obs.ok = after == before
        obs.note = f"v{release['version']} installed, back on v{after}" if obs.ok else f"runs v{after}, expected v{before}"
        return obs

    def pushed_manifest(self, update_id: str) -> str:
        """The exact JSON text the server published for update_id (pushes table, read-only)."""
        con = sqlite3.connect(f"file:{self.data_dir / 'ota.db'}?mode=ro", uri=True)
        try:
            row = con.execute("SELECT manifest_json FROM pushes WHERE update_id = ?", (update_id,)).fetchone()
        finally:
            con.close()
        if row is None:
            raise SetupError(f"no push {update_id} in {self.data_dir / 'ota.db'}")
        return row[0]


# ------------------------------------------------------------------ MQTT over TLS

class Refused(Exception):
    """The broker did not accept the connection."""


def cert_files(name: str):
    base = PKI if name == "svc" else PKI / "devices"
    return base / f"{name}.crt", base / f"{name}.key"


def mqtt_connect(cert=None, key=None, host="127.0.0.1", port=8883, timeout=5.0, client_id=None) -> mqtt.Client:
    """Connect with a client cert (or none) and wait for the CONNACK. Raises Refused only
    if the broker turned us away; a broker that is not there at all is a SetupError."""
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id or f"m8-{uuid.uuid4().hex[:8]}",
                    reconnect_on_failure=False)
    c.tls_set(ca_certs=str(PKI / "ca.crt"), certfile=cert and str(cert), keyfile=key and str(key))
    done = threading.Event()
    result = {}

    def on_connect(_c, _u, _flags, rc, _props):
        result["rc"] = rc
        done.set()

    c.on_connect = on_connect
    c.on_disconnect = lambda *_: done.set()   # TLS 1.3: the cert is refused after the handshake
    try:
        c.connect(host, port, keepalive=30)
    except (ssl.SSLError, ConnectionResetError) as e:
        raise Refused(f"TLS: {e}") from e
    except OSError as e:
        raise SetupError(f"broker not reachable on {host}:{port}: {e}") from e
    c.loop_start()
    done.wait(timeout)
    rc = result.get("rc")
    if rc is None or rc.is_failure:
        c.loop_stop()
        c.disconnect()
        raise Refused(str(rc) if rc is not None else "connection closed before CONNACK (certificate refused)")
    return c


def mqtt_close(c: mqtt.Client) -> None:
    c.disconnect()
    c.loop_stop()


# ------------------------------------------------------------------ command line

def add_target_args(p: argparse.ArgumentParser) -> argparse.ArgumentParser:
    g = p.add_argument_group("target")
    g.add_argument("--target-kind", choices=("sim", "device"), default="sim",
                   help="sim: simulators, started by the script; device: real board or QEMU (default sim)")
    g.add_argument("--device", nargs="+", default=["dev01"], metavar="ID", help="target device(s), default dev01")
    g.add_argument("--attacker", default="dev02", help="second device identity, used by A10 (default dev02)")
    g.add_argument("--fw-env", choices=("esp32s3", "qemu"), default="esp32s3",
                   help="device only: build env of new firmware (default esp32s3)")
    g.add_argument("--fw-host", help="host in forged download URLs = the server's PUBLIC_HOST "
                   "(default 127.0.0.1 for sim, $PUBLIC_HOST or 192.168.137.1 for device)")
    g.add_argument("--no-start-sim", action="store_true", help="sim only: use simulators that already run")
    g.add_argument("--timeout", type=float, default=120, help="seconds to wait for a final status (default 120)")
    g.add_argument("--admin-url", default=os.environ.get("ADMIN_URL", "http://127.0.0.1:8000"))
    g.add_argument("--data-dir", type=Path, default=Path(os.environ.get("DATA_DIR", ROOT / "server/data")),
                   help="the server's DATA_DIR (default server/data)")
    g.add_argument("--results", type=Path, default=RESULTS, help="output folder (default results/)")
    return p


def positive_int(text: str) -> int:
    n = int(text)
    if n < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return n


def main_guard(fn) -> None:
    """Run fn(), turning setup problems into one clear line instead of a traceback."""
    try:
        sys.exit(fn())
    except SetupError as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(2)
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        sys.exit(130)


# ------------------------------------------------------------------ attacks

def run_attack(module, ctx: Context, device: str, run: int, csv_path: Path) -> dict:
    """Run one attack module once, append the CSV row and return it."""
    try:
        obs = module.run(ctx, device)
    except (SetupError, OSError, subprocess.SubprocessError) as e:
        obs = Observation("error", note=str(e), ok=False)   # a broken test is never a PASS
    row = result_row(ctx.kind, device, module.ID, run, module.EXPECTED, obs)
    append_row(csv_path, row)
    return row


def measure(fn) -> Observation:
    """Run one update of an experiment; a device that stays away becomes a result row."""
    try:
        return fn()
    except NotReady as e:
        return Observation("not_ready", note=str(e), ok=False)


def print_table(rows) -> None:
    lines = [("attack", "device", "expected", "observed", "result", "note")]
    for r in rows:
        seen = r["observed_state"] + (f"/{r['observed_reason']}" if r["observed_reason"] else "")
        lines.append((r["scenario"], r["device"], r["expected"], seen, "PASS" if r["pass"] else "FAIL", r["note"]))
    widths = [max(len(line[i]) for line in lines) for i in range(5)]
    for line in lines:
        print("  ".join(c.ljust(w) for c, w in zip(line, widths)) + "  " + line[5])


def attack_main(module) -> None:
    """Command line for one attack file on its own."""
    def go():
        p = add_target_args(argparse.ArgumentParser(description=module.__doc__,
                                                    formatter_class=argparse.RawDescriptionHelpFormatter))
        args = p.parse_args()
        with Context(args) as ctx:
            devices = ctx.devices if module.PER_DEVICE else ctx.devices[:1]
            rows = [run_attack(module, ctx, dev, 1, ctx.results / "attacks.csv") for dev in devices]
        print_table(rows)
        return 0 if all(r["pass"] for r in rows) else 1
    main_guard(go)
