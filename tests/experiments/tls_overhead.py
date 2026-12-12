"""What mutual TLS costs, compared with plain MQTT -> results/tls_overhead.csv

Per run, from this machine to the broker:
  handshake_ms  TCP connect (+ TLS handshake with our client cert), client side
  connect_ms    the same, plus MQTT CONNECT -> CONNACK: the device is usable
  rtt_ms        QoS 1 publish -> PUBACK, median of --publishes messages

Transports:
  mtls12  real broker (8883), TLS 1.2 as the ESP32 firmware uses it
  mtls13  real broker (8883), TLS 1.3 as the simulator and the server use it.
          Expect about 40 ms more connect_ms than handshake_ms: that is TCP, not
          cryptography (the broker's small session-ticket packets wait for a
          delayed ACK before the CONNACK goes out).
  plain   benchmark broker (1883), no TLS:
    docker compose --profile bench up -d broker-bench      # off by default
    docker compose --profile bench rm -sf broker-bench     # remove it again

The firmware only speaks mTLS (there is no plain mode, on purpose), so a board
cannot be measured against 1883. With --target-kind device --log FILE the
device's own mTLS connect times are read from its console log (board: pio device
monitor; QEMU: run_qemu.sh output) and added as transport "mtls-device".
"""

import argparse
import re
import socket
import ssl
import statistics
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import common  # noqa: E402
import netem  # noqa: E402
import paho.mqtt.client as mqtt  # noqa: E402

EXTRA = ("transport", "handshake_ms", "connect_ms", "rtt_ms")
TLS = {"mtls12": ssl.TLSVersion.TLSv1_2, "mtls13": ssl.TLSVersion.TLSv1_3}
HOST = "127.0.0.1"


def measure_once(transport: str, publishes: int) -> dict:
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="m8-bench", reconnect_on_failure=False)
    port, topic = 1883, "bench/rtt"
    if transport in TLS:
        port, topic = 8883, "devices/m8probe/ota"
        ctx = ssl.create_default_context(cafile=str(common.PKI / "ca.crt"))
        ctx.load_cert_chain(*map(str, common.cert_files("svc")))
        ctx.minimum_version = ctx.maximum_version = TLS[transport]
        c.tls_set_context(ctx)
    done = threading.Event()
    result = {}

    def on_connect(_c, _u, _f, rc, _p):
        result.update(at=time.perf_counter(), ok=not rc.is_failure)
        done.set()

    c.on_connect = on_connect
    # paho calls this when TCP and TLS are up, before it sends CONNECT.
    c.on_socket_open = lambda *_: result.update(open=time.perf_counter())
    start = time.perf_counter()   # loading the certificates above is not part of connecting
    c.connect(HOST, port)
    c.loop_start()
    try:
        if not done.wait(10) or not result["ok"]:
            raise common.SetupError(f"{transport}: no successful CONNACK on port {port}")
        rtt = statistics.median(netem.mqtt_rtt_ms(c, publishes, topic))
    finally:
        common.mqtt_close(c)
    return {"handshake_ms": round((result["open"] - start) * 1000, 3),
            "connect_ms": round((result["at"] - start) * 1000, 3), "rtt_ms": round(rtt, 3)}


def connect_times_from_log(path: Path) -> list:
    """ms between the firmware's "connecting to mqtts://" and "connected (mutual TLS)" lines."""
    times, start = [], None
    for line in path.read_text(errors="replace").splitlines():
        m = re.search(r"\((\d+)\) mqtt: (connecting to|connected \(mutual TLS\))", line)
        if not m:
            continue
        if m[2] == "connecting to":
            start = int(m[1])
        elif start is not None:
            if int(m[1]) >= start:
                times.append(int(m[1]) - start)
            start = None
    return times


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--runs", type=common.positive_int, default=50, help="connections per transport (default 50)")
    p.add_argument("--publishes", type=common.positive_int, default=20, help="messages per connection (default 20)")
    p.add_argument("--log", type=Path, help="device only: console log to read the device's connect times from")
    common.add_target_args(p)
    args = p.parse_args()
    if args.target_kind == "device" and args.log is None:
        raise common.SetupError("--target-kind device needs --log FILE (the device's console log)")
    for port, hint in ((8883, "docker compose up -d"), (1883, "docker compose --profile bench up -d broker-bench")):
        try:
            socket.create_connection((HOST, port), timeout=2).close()
        except OSError:
            raise common.SetupError(f"nothing listens on {HOST}:{port}: {hint}") from None

    csv_path = args.results / "tls_overhead.csv"

    def save(kind, device, run, transport, values):
        row = common.result_row(kind, device, "tls_overhead", run, [("measured", None)], common.Observation("measured"))
        common.append_row(csv_path, {**row, "transport": transport, **values}, extra=EXTRA)

    values = {"plain": [], **{t: [] for t in TLS}}
    for run in range(args.runs + 1):
        for transport in values:   # taking turns
            v = measure_once(transport, args.publishes)
            if run == 0:
                continue   # warm-up, not recorded
            values[transport].append(v)
            save("host", "", run, transport, v)
    for transport, vs in values.items():
        print(f"{transport:6} handshake {statistics.median(v['handshake_ms'] for v in vs):6.2f} ms   "
              f"connect {statistics.median(v['connect_ms'] for v in vs):7.2f} ms   "
              f"publish round trip {statistics.median(v['rtt_ms'] for v in vs):6.2f} ms   (medians, n={len(vs)})")
    if args.log:
        times = connect_times_from_log(args.log)
        if not times:
            raise common.SetupError(f"no connect/connected pairs in {args.log}")
        for run, ms in enumerate(times, 1):
            save("device", args.device[0], run, "mtls-device", {"connect_ms": ms})
        print(f"device connect {statistics.median(times):.0f} ms (median, n={len(times)})")
    print(f"-> {csv_path}")
    return 0


if __name__ == "__main__":
    common.main_guard(main)
