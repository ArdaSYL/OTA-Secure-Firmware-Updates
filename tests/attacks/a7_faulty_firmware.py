"""A7 - faulty firmware.

Models a bad release that is completely genuine (right key, right hash) but
does not work: its self-test fails after the reboot. With --target-kind device
it is built with OTA_FAULT_MODE=selftest_fail; with sim the simulator runs with
--fail-selftest.

Stopped by: self-test + A/B slot rollback (contract section 11) -> the old
version runs again and reports rolled_back / selftest_failed.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import common  # noqa: E402

ID = "A7"
TITLE = "faulty firmware"
EXPECTED = [("rolled_back", "selftest_failed")]
PER_DEVICE = True


def run(ctx, device):
    try:
        return ctx.faulty_update(device)
    finally:
        if device in ctx.sims:
            ctx.restart_sim(device, fail_selftest=False)


if __name__ == "__main__":
    common.attack_main(sys.modules[__name__])
