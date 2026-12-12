# tests/attacks/ (M8)

One script per attack. Each runs alone or through `run_all.py`; the docstring of
each file says what it models and which defence stops it.

```bash
python tests/attacks/run_all.py                                # simulator dev01, attacker dev02
python tests/attacks/run_all.py --device dev01 dev02 --repeat 5
python tests/attacks/run_all.py --only A2 A5
python tests/attacks/a4_downgrade.py --target-kind device --device dev01   # real board, already online
```

| # | Attack | Expected |
|---|--------|----------|
| A1 | firmware file with one changed byte | `rejected / hash_mismatch` |
| A2 | manifest signed with another key | `rejected / bad_signature` |
| A3 | manifest with an empty signature | `rejected / bad_signature` (or `malformed`) |
| A4 | properly signed old version | `rejected / downgrade` |
| A5 | recorded manifest sent again | `rejected / downgrade` |
| A6 | firmware cut in half | `rejected / size_mismatch` |
| A7 | genuine but faulty firmware | `rolled_back / selftest_failed`, old version runs |
| A8 | MQTT without a cert / cert of another CA | connection refused |
| A9 | revoked certificate (`rogue01`) | connection refused |
| A10 | `dev02` publishes as `dev01` | dropped by the broker ACL |

Results: a table on screen and `results/attacks.csv`. The exit code is 0 only if
everything passed. A broken test (server down, time-out) is never a PASS. A8-A10
also check that the same connection works with the genuine certificate, so
"refused" cannot just mean "broker is down".

**A9 changes the PKI and restarts the broker:** it issues a new `rogue01`
certificate, revokes it and restarts the broker container. `rogue01` stays revoked.

Needs the broker, the server and (device only) an online device: see
[docs/experiments.md](../../docs/experiments.md).
