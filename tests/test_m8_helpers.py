"""Offline unit tests for the M8 helpers (no broker, server or sudo needed)."""

import csv
import sys
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parent / "experiments")]
import common  # noqa: E402
import netem  # noqa: E402
import tls_overhead  # noqa: E402

REJECT = [("rejected", "hash_mismatch")]


def row(**kw):
    obs = common.Observation("rejected", "hash_mismatch", "u1", {"verify_ms": 3, "bytes": 10}, **kw)
    return common.result_row("sim", "dev01", "A1", 1, REJECT, obs)


def test_csv_header_once_and_metrics(tmp_path):
    path = tmp_path / "new" / "r.csv"
    common.append_row(path, row())
    common.append_row(path, row(ok=False, note="changed"))
    rows = list(csv.DictReader(path.open()))
    assert [r["pass"] for r in rows] == ["1", "0"]
    assert rows[0]["verify_ms"] == "3" and rows[0]["download_ms"] == ""


def test_csv_refuses_other_columns(tmp_path):
    path = tmp_path / "r.csv"
    common.append_row(path, row())
    with pytest.raises(common.SetupError):
        common.append_row(path, {**row(), "loss_pct": 5}, extra=("loss_pct",))


def test_pass_needs_state_reason_and_ok():
    assert common.Observation("rejected", "hash_mismatch").matches(REJECT)
    assert not common.Observation("rejected", "downgrade").matches(REJECT)
    assert not common.Observation("rejected", "hash_mismatch", ok=False).matches(REJECT)
    assert not common.Observation("timeout").matches(REJECT)


def test_netem_commands():
    assert netem.Netem("eth0").commands("loss 5%") == [
        ["tc", "qdisc", "add", "dev", "eth0", "root", "netem", "loss", "5%"]]
    lo = [" ".join(c) for c in netem.Netem("lo").commands("loss 5%")]
    assert sum("filter add" in c for c in lo) == 4        # 8883 and 8443, both directions
    assert not any(" 8000 " in c for c in lo)             # the admin API stays clean


def test_netem_refuses_windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    with pytest.raises(common.SetupError, match="Clumsy"):
        netem.check_platform()


def test_route_must_be_direct():
    direct = "192.168.137.87 dev eth2 src 192.168.137.1 uid 1000"
    netem.check_direct_route("192.168.137.87", "eth2", direct)
    for iface, route in (("eth0", direct), ("eth0", ""),
                         ("eth0", "192.168.137.87 via 172.17.32.1 dev eth0 src 172.17.39.226 uid 1000")):
        with pytest.raises(common.SetupError):
            netem.check_direct_route("192.168.137.87", iface, route)


def test_connect_times_from_device_log(tmp_path):
    log = tmp_path / "console.log"
    log.write_text("I (1285) mqtt: connecting to mqtts://10.0.2.2:8883 as dev03\n"
                   "I (2375) mqtt: connected (mutual TLS)\n"
                   "I (900) mqtt: connecting to x\nI (950) mqtt: connecting to x\nI (1450) mqtt: connected (mutual TLS)\n")
    assert tls_overhead.connect_times_from_log(log) == [1090, 500]
