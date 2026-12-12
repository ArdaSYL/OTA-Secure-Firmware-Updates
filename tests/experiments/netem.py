"""Packet loss / delay with Linux `tc netem`, always removed again.

Two modes:
  whole interface  (eth0, wlan0, ...)  every packet LEAVING this machine there
  loopback "lo"    only TCP ports 8883 and 8443, so the admin API (8000) stays
                   clean. On lo BOTH directions leave through the same
                   interface, so requests and answers are each affected.
"""

import os
import re
import shutil
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import common  # noqa: E402

OTA_PORTS = (8883, 8443)
SANITY_MS = 200
TOLERANCE_MS = 60
WINDOWS_HELP = """\
packet loss is made with Linux tc netem, which does not exist on Windows.
Either run this script inside WSL (Ubuntu), or use the tool "Clumsy"
(https://jagt.github.io/clumsy/) on Windows to drop packets there, while this
script runs inside WSL with --manual-loss. See docs/experiments.md."""


def check_platform() -> None:
    if not sys.platform.startswith("linux"):
        raise common.SetupError(WINDOWS_HELP)
    if shutil.which("tc") is None:
        raise common.SetupError("tc not found: sudo apt install iproute2")


class Netem:
    """with Netem("eth0") as n: n.apply("loss 5%") ...  - clean afterwards, also on Ctrl+C / kill."""

    def __init__(self, iface: str):
        self.iface = iface
        self.sudo = [] if os.geteuid() == 0 else ["sudo"]
        self.active = False
        self._stop = threading.Event()

    def commands(self, spec: str) -> list:
        dev = ["dev", self.iface]
        if self.iface != "lo":
            return [["tc", "qdisc", "add", *dev, "root", "netem", *spec.split()]]
        # lo: everything goes to band 1 except our ports, which go to band 3 = netem.
        cmds = [["tc", "qdisc", "add", *dev, "root", "handle", "1:", "prio", "bands", "3",
                 "priomap", *["0"] * 16],
                ["tc", "qdisc", "add", *dev, "parent", "1:3", "handle", "30:", "netem", *spec.split()]]
        for port in OTA_PORTS:
            for side in ("dport", "sport"):
                cmds.append(["tc", "filter", "add", *dev, "parent", "1:", "protocol", "ip", "u32",
                             "match", "ip", "protocol", "6", "0xff",
                             "match", "ip", side, str(port), "0xffff", "flowid", "1:3"])
        return cmds

    def _run(self, cmd, check=True) -> None:
        cmd = [*self.sudo, *cmd]
        print("  $ " + " ".join(cmd), flush=True)
        r = subprocess.run(cmd, stderr=subprocess.PIPE, text=True)
        if check and r.returncode != 0:
            raise common.SetupError(f"{' '.join(cmd)} failed: {r.stderr.strip()}")

    def __enter__(self) -> "Netem":
        show = subprocess.run(["tc", "qdisc", "show", "dev", self.iface], capture_output=True, text=True)
        if show.returncode != 0:
            raise common.SetupError(f"no interface {self.iface!r} (see: ip -br link)")
        # Handle 0: is the kernel's default queue. Anything else was set by somebody.
        if re.search(r"^qdisc \S+ (?!0:)\S+ root", show.stdout, re.M):
            raise common.SetupError(
                f"{self.iface} already has its own queue rule:\n{show.stdout}If it is left over from an "
                f"earlier test, remove it with: sudo tc qdisc del dev {self.iface} root")
        if self.sudo:
            print("packet loss needs root: sudo may ask for your password", flush=True)
            if subprocess.run(["sudo", "-v"]).returncode != 0:
                raise common.SetupError("sudo failed")
            # Keep sudo valid, so that the cleanup hours later does not stop at a password prompt.
            threading.Thread(target=self._keep_sudo, daemon=True).start()
        return self

    def _keep_sudo(self) -> None:
        while not self._stop.wait(60):
            subprocess.run(["sudo", "-n", "-v"], capture_output=True)

    def apply(self, spec: str) -> None:
        self.clear()
        self.active = True   # before the first command: a half-made rule is cleaned up too
        for cmd in self.commands(spec):
            self._run(cmd)

    def clear(self) -> None:
        if self.active:
            self._run(["tc", "qdisc", "del", "dev", self.iface, "root"], check=False)
            left = subprocess.run(["tc", "qdisc", "show", "dev", self.iface], capture_output=True, text=True).stdout
            if "netem" in left:
                raise common.SetupError(f"netem is STILL ACTIVE on {self.iface}! Remove it with: "
                                        f"sudo tc qdisc del dev {self.iface} root")
            self.active = False

    def __exit__(self, *exc) -> None:
        for attempt in range(3):   # a second Ctrl+C must not skip the cleanup
            try:
                self.clear()
                break
            except KeyboardInterrupt:
                if attempt == 2:
                    raise
        self._stop.set()


# ------------------------------------------------------------------ is the rule on the device's path?

def ping_ms(host: str) -> float:
    r = subprocess.run(["ping", "-n", "-c", "5", "-i", "0.3", "-W", "2", host], capture_output=True, text=True)
    times = [float(t) for t in re.findall(r"time=([\d.]+)", r.stdout)]
    if not times:
        raise common.SetupError(
            f"no ping answer from {host}. In WSL's default NAT mode the hotspot network is usually not "
            "reachable from WSL; use networkingMode=mirrored (see docs/experiments.md)")
    return statistics.median(times)


def check_direct_route(device_ip: str, iface: str, route: str) -> None:
    """route = output of `ip route get <device_ip>`. A ping alone can be misleading:

    behind a Windows port proxy (WSL NAT mode) the ping does get slower, but the
    proxy ends the board's TCP connections, so the board never sees a lost packet.
    """
    dev = re.search(r"\bdev (\S+)", route)
    if dev is None:
        raise common.SetupError(f"no route to {device_ip}")
    if dev[1] != iface:
        raise common.SetupError(f"{device_ip} is reached through {dev[1]}, not through {iface}")
    if " via " in route:
        raise common.SetupError(
            f"{device_ip} is not on the network of {iface} but behind a gateway ({route.split(' src ')[0].strip()}). "
            "In WSL's NAT mode that is Windows, whose port proxy ends the board's TCP connections: the board "
            "would not see the lost packets. Use networkingMode=mirrored, or Clumsy on Windows with "
            "--manual-loss; see docs/experiments.md")


def mqtt_rtt_ms(client, n: int = 5, topic: str = "devices/m8probe/ota", size: int = 200) -> list:
    """Times from publish (QoS 1) to the broker's PUBACK."""
    acked = threading.Event()
    end = [0.0]

    def on_publish(*_):
        end[0] = time.perf_counter()
        acked.set()

    client.on_publish = on_publish
    out = []
    for _ in range(n):
        acked.clear()
        start = time.perf_counter()
        client.publish(topic, b"x" * size, qos=1)
        if not acked.wait(20):
            raise common.SetupError("no PUBACK from the broker within 20 s")
        out.append((end[0] - start) * 1000)
    return out


def sanity_check(netem: Netem, device_ip=None) -> None:
    """Add a delay and check that the round trip really gets about 200 ms longer."""
    if device_ip:
        check_direct_route(device_ip, netem.iface, subprocess.run(
            ["ip", "route", "get", device_ip], capture_output=True, text=True).stdout)
        what = f"ping {device_ip}"
        probe, close = (lambda: ping_ms(device_ip)), (lambda: None)
    else:
        what = "MQTT publish -> PUBACK on 127.0.0.1:8883"
        client = common.mqtt_connect(*common.cert_files("svc"))
        probe, close = (lambda: statistics.median(mqtt_rtt_ms(client))), (lambda: common.mqtt_close(client))
    # lo delays both directions: half the delay each gives the same 200 ms per round trip.
    delay = SANITY_MS // 2 if netem.iface == "lo" else SANITY_MS
    print(f"sanity check: +{SANITY_MS} ms round trip on {netem.iface}, measured with {what}")
    try:
        before = probe()
        netem.apply(f"delay {delay}ms")
        during = probe()
    finally:
        try:
            netem.clear()
        finally:
            close()
    rise = during - before
    print(f"  {before:.1f} ms -> {during:.1f} ms (+{rise:.1f} ms)")
    if abs(rise - SANITY_MS) > TOLERANCE_MS:
        raise common.SetupError(
            f"the round trip rose by {rise:.0f} ms instead of about {SANITY_MS} ms: netem on {netem.iface} is NOT "
            "on the device's traffic path, so packet loss there would not reach the device. This depends on "
            "the WSL networking mode; see docs/experiments.md")
    print("  ok, the interface carries the device's traffic")
