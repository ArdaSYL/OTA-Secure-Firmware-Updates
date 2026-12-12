# Experiments (M8)

Attack tests and measurements for the report. Run them against the simulator
first (minutes), then against the boards. All commands start in the repository
root inside WSL with `.venv` active.

## 1. Setup

```bash
docker compose up -d                                        # broker
mkdir -p /tmp/m8-data
PUBLIC_HOST=127.0.0.1 DATA_DIR=/tmp/m8-data python -m server   # own terminal
export DATA_DIR=/tmp/m8-data                                # in the terminal of the scripts
```

The scripts create many releases, so use a separate `DATA_DIR` and keep
`server/data` for the demo. Server and scripts must use the same folder (the
scripts check this).

| Target | `PUBLIC_HOST` | Options |
|--------|---------------|---------|
| simulator | `127.0.0.1` | none; the scripts start and stop the simulators |
| QEMU | `10.0.2.2` | `--target-kind device --fw-env qemu --device dev03` |
| real board | `192.168.137.1` (default) | `--target-kind device --device dev01` |

Every script has `--help`. Useful for all: `--device ID [ID ...]`, `--timeout S`,
`--results DIR`. CSV files are appended to: **move `results/` away before the final
measurement**, otherwise test runs end up in the plots.

### Real boards

1. Flash the M6 firmware over USB and check that the board is online in the dashboard.
   The running version must be lower than the releases you push; the scripts pick
   the next free number themselves.
2. Start the server with the default `PUBLIC_HOST` and the hotspot on.
3. Every valid update and every faulty one needs its own firmware build, because the
   version is compiled in. The scripts build them (`firmware/tools/build_release.sh`),
   with the certificate of the device that is tested. The first build takes
   minutes, later ones well under a minute. Built valid releases are reused if a
   run is repeated.
4. `--attacker dev02` (A10) uses dev02's certificate from this machine. The real
   dev02 loses its connection for a moment; switch it off or ignore it.
5. A9 restarts the broker; the boards reconnect by themselves.

An update takes longer on a board than in the simulator: Wi-Fi, flash writing and a
self-test that waits at least 10 s. Estimate the duration with one run
before starting 50.

## 2. The experiments

### 2.1 Attacks

```bash
python tests/attacks/run_all.py                                      # simulator
python tests/attacks/run_all.py --target-kind device --device dev01  # board
```

Report: the table (attack, defence, expected, observed, result).

### 2.2 Detection rate and false rejections

```bash
python tests/experiments/detection_rate.py --repeat 20
```

20 rounds of A1-A7 plus 20 valid updates. Report: detected / attempts per attack and
accepted / attempts for valid updates, always **with the counts**. 20 of 20 does
not prove 100 %: with 0 failures in n runs the 95 % upper bound of the failure
rate is about 3/n (15 % for n = 20).

### 2.3 Success rate under packet loss

```bash
python tests/experiments/success_rate.py --loss 0 5 10 20 --runs 50                  # simulator, on lo
python tests/experiments/success_rate.py --target-kind device --device dev01 \
    --iface eth2 --device-ip 192.168.137.87 --loss 0 5 10 20 --runs 50               # board
```

The loss is made with Linux `tc netem`. It needs sudo; the script prints every
command. The rule is removed at the end, also after Ctrl+C, `kill` or an error. Only
`kill -9` or a crash of WSL can leave it behind: `sudo tc qdisc del dev lo root`.

**Sanity check.** Before the measurement the script adds 200 ms of delay and checks
that the round trip to the target rises by about 200 ms. If not, it stops: netem is
not on the device's traffic path and the result would be meaningless.

What the loss applies to (say this in the report):

- `lo` (simulator, QEMU): only ports 8883 and 8443, in **both** directions. 10 %
  means 10 % of the requests and 10 % of the answers. Packets on lo are up to 64 KB,
  so a 1 MB download has few of them.
- other interfaces: only packets **leaving** the laptop, i.e. the firmware
  download and the manifests, not the board's ACKs and status messages. Packets are
  up to 1500 bytes there.

**Boards and WSL networking.** Whether netem reaches a board depends on the mode:

| Mode | Works? |
|------|--------|
| NAT (default) with a Windows port proxy | **No.** Windows ends the board's TCP connections; loss in WSL only hits the hop WSL - Windows. A ping does get slower, which is misleading, so the script checks the route and stops |
| mirrored | Expected to work: WSL then has the hotspot interface itself. **Not tried yet**; the sanity check decides |

Mirrored mode: put the following into `%UserProfile%\.wslconfig`, delete the port
proxies for 8883 and 8443 (they occupy the ports), run `wsl --shutdown`, turn on the
hotspot, and find the interface with the address 192.168.137.1 using `ip -br addr`.

```ini
[wsl2]
networkingMode=mirrored
```

If mirrored mode does not work with the hotspot, use **Clumsy** on Windows
(https://jagt.github.io/clumsy/) with the filter `ip.DstAddr == 192.168.137.87`,
function Drop. The script then waits before every level until you have set the value:

```bash
python tests/experiments/success_rate.py --target-kind device --device dev01 --manual-loss
```

There is no sanity check in this mode. Do it by hand: set Clumsy's Lag to 200 ms and
compare `ping 192.168.137.87` in PowerShell before and after. Such rows have
`iface = manual` in the CSV.

Report: successful / attempted per level and the update time per level. TCP repairs
most losses, so expect the **time** to rise long before updates fail.

### 2.4 Rollback time

```bash
python tests/experiments/rollback_time.py --runs 20
```

Pushes genuine firmware that fails its self-test. Two values per run:

- `rollback_s`: server clock, from the `rebooting` to the `rolled_back` message;
- `device_rollback_ms`: the same interval from the device's own `total_ms`.

**Use the server clock as the result.** The firmware starts counting only when its OTA
code starts, about 1.3 s into each boot (QEMU), and cannot see the reset and the
bootloader. Its value is therefore too short: in QEMU 11.5 s against 22.5 s on the
server clock. That QEMU value in turn contains an artificial pause of about 2 s per
reset (`run_qemu.sh` starts a new process), so it is not a hardware result either.
The same gap exists, for one reboot, between `total_ms` and `update_s` in 2.5.

Report: median, minimum and maximum, n. The interval covers two reboots, the failed
self-test and the new MQTT connection. The simulator's value only shows its fixed
waiting times; it says nothing about hardware.

### 2.5 Update time and firmware size

```bash
python tests/experiments/update_time_vs_size.py --runs 10
```

The sizes are made by **appending random bytes to the finished image**, for the
simulator and the boards alike. An ESP32 image contains its own length, so the
bootloader ignores the padding, but the device still downloads, hashes and flashes
it, which is what we measure. A build flag would have changed the firmware under
test. A real image cannot get smaller than it is: the 0.5 MB point becomes the
unpadded image (about 0.64 MB for QEMU, 1.0 MB for the board). For the board use
for example `--sizes 1100000 1500000 1900000` (slot size: 2 MB). `image_bytes` has
the true size.

`download_ms` is the device's clock, `update_s` the server's (first status message to
`updated`).

Report: mean per size, the slope (s per MB) and the constant part (reboot, self-test).

### 2.6 Cost of mutual TLS

```bash
docker compose --profile bench up -d broker-bench     # plain MQTT, 127.0.0.1:1883
python tests/experiments/tls_overhead.py --runs 50
docker compose --profile bench rm -sf broker-bench    # remove it again
```

`broker-bench` is for this benchmark only: no TLS, no login, reachable only from
this machine, off by default, and a separate broker without access to the real one.

Measured from the laptop over loopback, so this is the pure computing cost with
almost no network delay. On Wi-Fi every extra round trip of the handshake adds to it.
TLS 1.2 is what the firmware uses, TLS 1.3 what the simulator and server use. With 1.3
the connection is ready about 40 ms later although the handshake is faster:
the broker's session tickets wait for a delayed TCP ACK. That is a TCP effect, not
the cost of the cryptography; report it as such or use the handshake time.

The firmware has no plain mode (on purpose), so a board gives only the mTLS connect
time. Record its console and pass the file:

```bash
cd firmware && pio device monitor -e esp32s3 | tee /tmp/dev01.log    # press reset a few times
python tests/experiments/tls_overhead.py --target-kind device --device dev01 --log /tmp/dev01.log
```

## 3. Plots

```bash
python tests/experiments/plot.py        # results/*.csv -> results/plots/
```

`success_rate.png`, `update_time_vs_loss.png`, `rollback_time.png`,
`detection_table.png` + `.csv`, `update_time_vs_size.png`, `tls_overhead.png`.
Simulator and device rows are shown separately. QEMU also counts as "device":
do not mix QEMU and board runs in one results folder (`--results results/qemu`).

## 4. CSV columns

Every row: `timestamp` (UTC), `target_kind`, `device`, `scenario`, `run`,
`update_id`, `expected`, `observed_state`, `observed_reason`, `pass` (1/0),
`verify_ms`, `download_ms`, `total_ms`, `bytes`, `note`, then columns of the
experiment. `observed_state` can also be `timeout` (no final status in time),
`not_ready` (device not back online before the next push) or `error` (the test itself
failed; read `note`, fix it and repeat). Count `timeout` and `not_ready` as failed
updates; do not delete such rows.

## 5. Results template for the report

Fill in from the final run on the boards. Keep simulator values in a separate column
or table. Conditions to state: date, git commit, board, firmware size, distance to the
hotspot, WSL networking mode, loss tool.

**Attacks and false rejections**

| Scenario | Defence | Expected | Simulator (n/N) | Board (n/N) |
|----------|---------|----------|-----------------|-------------|
| A1 tampered firmware | SHA-256 in the signed manifest | hash_mismatch | | |
| A2 wrong signing key | ECDSA signature | bad_signature | | |
| A3 unsigned manifest | ECDSA signature | bad_signature | | |
| A4 downgrade | version check | downgrade | | |
| A5 replay | version check | downgrade | | |
| A6 truncated firmware | size in the signed manifest | size_mismatch | | |
| A7 faulty firmware | self-test + rollback | rolled_back | | |
| A8 no / foreign certificate | mutual TLS | refused | | |
| A9 revoked certificate | CRL in the broker | refused | | |
| A10 topic hijack | broker ACL | dropped | | |
| Valid update | - | updated | | |

**Packet loss**

| Loss | Successful / attempted | Median update time (s) | Max (s) |
|------|------------------------|------------------------|---------|
| 0 % | | | |
| 5 % | | | |
| 10 % | | | |
| 20 % | | | |

**Times**

| Quantity | n | Median | Min | Max |
|----------|---|--------|-----|-----|
| Rollback, server clock (s) | | | | |
| Rollback, device clock (s) | | | | |
| Update, size 1: ____ MB (s) | | | | |
| Update, size 2: ____ MB (s) | | | | |
| Update, size 3: ____ MB (s) | | | | |
| mTLS connect on the board (ms) | | | | |

**TLS overhead (laptop)**

| | Plain | mTLS 1.2 | mTLS 1.3 |
|---|---|---|---|
| Handshake (ms) | | | |
| Until MQTT connected (ms) | | | |
| Publish round trip (ms) | | | |
