"""Fake A/B flash for the simulator, stored in simulator/state/<id>/state.json.

It mirrors what the ESP32 keeps across reboots:

    real ESP32                                 here
    ----------------------------------------   -------------------------------------
    ota_0 / ota_1 app partitions               "slots" + <slot>.bin files
    otadata (which slot boots)                 "running"
    ESP_OTA_IMG_PENDING_VERIFY                 "pending_verify"
    NVS keys written by the OTA agent (M3)     "pending_update_id", "previous_slot",
                                               "pending_started_at", "pending_metrics",
                                               "rolled_back"

The first five keys are the ones from the M6 spec; the rest are what the real
firmware stores in NVS so it can report the result after a reboot.
"""

import json
import os
from pathlib import Path

SLOTS = ("ota_0", "ota_1")


class Flash:
    def __init__(self, folder: Path, data: dict):
        self.folder = Path(folder)
        self.data = data

    # ---------------------------------------------------------------- load / save

    @classmethod
    def open(cls, folder, seed_version: int) -> "Flash":
        """Load state.json, or create it with seed_version in ota_0 on first start.

        seed_version is only used for a NEW state: afterwards the running slot
        decides the version, like real flash.
        """
        folder = Path(folder)
        path = folder / "state.json"
        if path.exists():
            data = json.loads(path.read_text())
        else:
            data = {
                "slots": {"ota_0": {"version": seed_version}, "ota_1": None},
                "running": "ota_0",
                "pending_verify": False,
                "pending_update_id": None,
            }
        # Keys added for reporting across reboots (see module docstring).
        data.setdefault("previous_slot", None)
        data.setdefault("pending_started_at", None)
        data.setdefault("pending_metrics", None)
        data.setdefault("rolled_back", None)
        flash = cls(folder, data)
        flash.save()
        return flash

    def save(self) -> None:
        """Write atomically, so a crash mid-write never leaves half a file."""
        self.folder.mkdir(parents=True, exist_ok=True)
        tmp = self.folder / "state.json.tmp"
        tmp.write_text(json.dumps(self.data, indent=2) + "\n")
        os.replace(tmp, self.folder / "state.json")

    # ---------------------------------------------------------------- queries

    @property
    def running_slot(self) -> str:
        return self.data["running"]

    @property
    def running_version(self) -> int:
        return self.data["slots"][self.running_slot]["version"]

    @property
    def next_slot(self) -> str:
        """The inactive slot, where the next update is written."""
        return SLOTS[1] if self.running_slot == SLOTS[0] else SLOTS[0]

    @property
    def pending_verify(self) -> bool:
        return bool(self.data["pending_verify"])

    # ---------------------------------------------------------------- changes

    def install(self, image: bytes, version: int, update_id: str, started_at: float, metrics: dict) -> str:
        """Write the image into the inactive slot and boot it next, pending self-test.

        Like esp_ota_end + esp_ota_set_boot_partition + saving the update to NVS.
        """
        slot = self.next_slot
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / f"{slot}.bin").write_bytes(image)
        self.data["slots"][slot] = {"version": version}
        self.data["previous_slot"] = self.running_slot
        self.data["running"] = slot
        self.data["pending_verify"] = True
        self.data["pending_update_id"] = update_id
        self.data["pending_started_at"] = started_at
        self.data["pending_metrics"] = metrics
        self.data["rolled_back"] = None
        self.save()
        return slot

    def mark_valid(self) -> dict:
        """Self-test passed: keep the new slot (esp_ota_mark_app_valid_cancel_rollback).

        Returns the pending update info so the caller can report "updated".
        """
        info = self._pending_info()
        self._clear_pending()
        self.save()
        return info

    def roll_back(self) -> None:
        """Self-test failed: boot the previous slot again (esp_ota_mark_app_invalid_rollback_and_reboot).

        The update info stays in "rolled_back" so the old firmware can report it
        after the reboot.
        """
        info = self._pending_info()
        self.data["running"] = self.data["previous_slot"]
        self._clear_pending()
        self.data["rolled_back"] = info
        self.save()

    def take_rolled_back(self):
        """Return and forget the update that was rolled back (None if there is none)."""
        info = self.data["rolled_back"]
        if info is not None:
            self.data["rolled_back"] = None
            self.save()
        return info

    def _pending_info(self) -> dict:
        return {
            "update_id": self.data["pending_update_id"],
            "started_at": self.data["pending_started_at"],
            "metrics": self.data["pending_metrics"],
        }

    def _clear_pending(self) -> None:
        self.data["pending_verify"] = False
        self.data["pending_update_id"] = None
        self.data["previous_slot"] = None
        self.data["pending_started_at"] = None
        self.data["pending_metrics"] = None
