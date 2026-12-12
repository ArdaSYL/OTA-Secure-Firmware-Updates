# tests/experiments/ (M8)

| Script | Measures | Output |
|--------|----------|--------|
| `success_rate.py` | update success under packet loss (`tc netem`, sudo) | `results/success_rate.csv` |
| `rollback_time.py` | time from reboot to `rolled_back` | `results/rollback_time.csv` |
| `detection_rate.py` | A1-A7 detected, valid updates accepted | `results/detection_rate.csv` |
| `update_time_vs_size.py` | update time for 0.5 / 1 / 1.5 MB | `results/update_time_vs_size.csv` |
| `tls_overhead.py` | mutual TLS against plain MQTT | `results/tls_overhead.csv` |
| `plot.py` | - | `results/plots/*.png`, `detection_table.csv` |

`netem.py` is the packet loss helper. How to run everything, also on the real
boards, and what to report: [docs/experiments.md](../../docs/experiments.md).
