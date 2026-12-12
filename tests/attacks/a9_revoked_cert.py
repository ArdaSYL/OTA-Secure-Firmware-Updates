"""A9 - revoked certificate.

Models a stolen or lost device: its certificate was genuine, then the admin
revoked it (pki/revoke.sh) and restarted the broker.

Stopped by: the certificate revocation list that the broker checks (crlfile).
rogue01 gets a fresh certificate first and must be ABLE to connect with it;
only then is it revoked, so the test really shows the effect of the CRL.

Restarts the broker: every device reconnects by itself within about 30 s.
"""

import subprocess
import time
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import common  # noqa: E402

ID = "A9"
TITLE = "revoked certificate"
EXPECTED = [("refused", None)]
PER_DEVICE = False
NAME = "rogue01"


def sh(*cmd):
    r = subprocess.run(cmd, cwd=common.ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=120)
    if r.returncode != 0:
        raise common.SetupError(f"{' '.join(cmd)} failed: {r.stdout[-500:]}")


def wait_broker(timeout=60):
    deadline = time.monotonic() + timeout
    while True:
        try:
            common.mqtt_close(common.mqtt_connect(*common.cert_files("svc")))
            return
        except (common.Refused, common.SetupError):
            if time.monotonic() > deadline:
                raise
            time.sleep(1)


def run(ctx, device):
    sh("pki/make_client_cert.sh", NAME, "--force")
    try:
        common.mqtt_close(common.mqtt_connect(*common.cert_files(NAME)))
    except common.Refused as e:
        raise common.SetupError(f"control failed, {NAME} is refused before the revocation: {e}") from e
    sh("pki/revoke.sh", NAME)
    sh("docker", "compose", "restart", "broker")
    wait_broker()
    try:
        common.mqtt_close(common.mqtt_connect(*common.cert_files(NAME)))
        obs = common.Observation("connected", note="revoked certificate still accepted")
    except common.Refused:
        obs = common.Observation("refused", note="accepted before, refused after the revocation")
    for dev in ctx.devices:   # leave the system as we found it: devices back online
        ctx.wait_ready(dev)
    return obs


if __name__ == "__main__":
    common.attack_main(sys.modules[__name__])
