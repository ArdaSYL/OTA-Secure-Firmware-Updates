"""SQLite storage for releases, devices, telemetry, events and pushes.

All timestamps are Unix time in seconds (float), so experiments can subtract them.
One connection is shared by the MQTT thread and the web threads, guarded by a lock.
"""

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Optional

from otacommon import Status, Telemetry

SCHEMA = """
CREATE TABLE IF NOT EXISTS releases (
    version    INTEGER PRIMARY KEY,
    filename   TEXT NOT NULL,
    size       INTEGER NOT NULL,
    sha256     TEXT NOT NULL,
    created_at REAL NOT NULL,
    note       TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS devices (
    id         TEXT PRIMARY KEY,
    fw_version INTEGER,
    state      TEXT,
    reason     TEXT,
    update_id  TEXT,
    last_seen  REAL,
    online     INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS telemetry (
    id         TEXT NOT NULL,
    ts         REAL NOT NULL,
    seq        INTEGER,
    temp_c     REAL,
    fw_version INTEGER
);
CREATE INDEX IF NOT EXISTS telemetry_id_ts ON telemetry (id, ts);
-- Every status message is one row: this is the experiment log.
CREATE TABLE IF NOT EXISTS events (
    ts           REAL NOT NULL,
    device_id    TEXT NOT NULL,
    update_id    TEXT,
    state        TEXT NOT NULL,
    reason       TEXT,
    metrics_json TEXT
);
CREATE INDEX IF NOT EXISTS events_device_ts ON events (device_id, ts);
CREATE INDEX IF NOT EXISTS events_update_id ON events (update_id);
CREATE TABLE IF NOT EXISTS pushes (
    update_id     TEXT PRIMARY KEY,
    ts            REAL NOT NULL,
    device_id     TEXT NOT NULL,
    version       INTEGER NOT NULL,
    manifest_json TEXT NOT NULL
);
"""


class Database:
    def __init__(self, path: Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._conn.executescript(SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ---------------------------------------------------------------- helpers

    def _write(self, *statements) -> None:
        """Run (sql, params) pairs in one transaction."""
        with self._lock, self._conn:
            for sql, params in statements:
                self._conn.execute(sql, params)

    def _all(self, sql: str, params=()) -> list:
        with self._lock:
            return [dict(row) for row in self._conn.execute(sql, params)]

    def _one(self, sql: str, params=()) -> Optional[dict]:
        rows = self._all(sql, params)
        return rows[0] if rows else None

    # ---------------------------------------------------------------- releases

    def add_release(self, version: int, filename: str, size: int, sha256: str, note: str = "") -> dict:
        """Raises sqlite3.IntegrityError if the version already exists."""
        self._write(
            (
                "INSERT INTO releases (version, filename, size, sha256, created_at, note) VALUES (?,?,?,?,?,?)",
                (version, filename, size, sha256, time.time(), note),
            )
        )
        return self.release(version)

    def release(self, version: int) -> Optional[dict]:
        return self._one("SELECT * FROM releases WHERE version = ?", (version,))

    def releases(self) -> list:
        return self._all("SELECT * FROM releases ORDER BY version")

    def latest_release_version(self) -> Optional[int]:
        row = self._one("SELECT MAX(version) AS v FROM releases")
        return row["v"]

    # ---------------------------------------------------------------- devices

    def record_status(self, s: Status, ts: float, log_event: bool = True) -> None:
        """Mirror the device's latest status; optionally append it to the event log."""
        statements = [
            (
                # The last-will {"id","state":"offline"} has no fw_version: keep the old one.
                """INSERT INTO devices (id, fw_version, state, reason, update_id, last_seen, online)
                   VALUES (?,?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET
                     fw_version = COALESCE(excluded.fw_version, devices.fw_version),
                     state = excluded.state, reason = excluded.reason,
                     update_id = excluded.update_id, last_seen = excluded.last_seen,
                     online = excluded.online""",
                (s.id, s.fw_version, s.state, s.reason, s.update_id, ts, int(s.state != "offline")),
            )
        ]
        if log_event:
            metrics = json.dumps(s.metrics) if s.metrics is not None else None
            statements.append(
                (
                    "INSERT INTO events (ts, device_id, update_id, state, reason, metrics_json) VALUES (?,?,?,?,?,?)",
                    (ts, s.id, s.update_id, s.state, s.reason, metrics),
                )
            )
        self._write(*statements)

    def record_telemetry(self, t: Telemetry, ts: float) -> None:
        self._write(
            (
                "INSERT INTO telemetry (id, ts, seq, temp_c, fw_version) VALUES (?,?,?,?,?)",
                (t.id, ts, t.seq, t.temp_c, t.fw_version),
            ),
            (
                # A device that sends telemetry is online, whatever its last status said.
                """INSERT INTO devices (id, fw_version, state, last_seen, online)
                   VALUES (?, ?, 'online', ?, 1)
                   ON CONFLICT(id) DO UPDATE SET
                     fw_version = excluded.fw_version, last_seen = excluded.last_seen, online = 1,
                     state = CASE WHEN devices.state IS NULL OR devices.state = 'offline'
                                  THEN 'online' ELSE devices.state END""",
                (t.id, t.fw_version, ts),
            ),
        )

    # last_temp_c: the newest telemetry value, for the dashboard's device table.
    _DEVICE_SQL = """SELECT d.*, (SELECT t.temp_c FROM telemetry t WHERE t.id = d.id
                                  ORDER BY t.ts DESC LIMIT 1) AS last_temp_c
                     FROM devices d"""

    def devices(self) -> list:
        return [_device(d) for d in self._all(self._DEVICE_SQL + " ORDER BY d.id")]

    def device(self, device_id: str) -> Optional[dict]:
        d = self._one(self._DEVICE_SQL + " WHERE d.id = ?", (device_id,))
        return _device(d) if d else None

    def telemetry(self, device_id: str, limit: int = 100) -> list:
        """Newest first."""
        return self._all(
            "SELECT * FROM telemetry WHERE id = ? ORDER BY ts DESC LIMIT ?", (device_id, limit)
        )

    def events(self, device_id: Optional[str] = None, update_id: Optional[str] = None, limit: int = 1000,
               state: Optional[str] = None) -> list:
        """Newest first. Filters are optional."""
        sql, params = "SELECT * FROM events WHERE 1=1", []
        if device_id is not None:
            sql += " AND device_id = ?"
            params.append(device_id)
        if update_id is not None:
            sql += " AND update_id = ?"
            params.append(update_id)
        if state is not None:
            sql += " AND state = ?"
            params.append(state)
        sql += " ORDER BY ts DESC LIMIT ?"
        params.append(limit)
        rows = self._all(sql, params)
        for r in rows:
            r["metrics"] = json.loads(r.pop("metrics_json")) if r["metrics_json"] else None
        return rows

    # ---------------------------------------------------------------- pushes

    def add_push(self, update_id: str, device_id: str, version: int, manifest_json: str) -> bool:
        """Record a published manifest. Returns False if update_id was already recorded (a replay)."""
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO pushes (update_id, ts, device_id, version, manifest_json) VALUES (?,?,?,?,?)",
                (update_id, time.time(), device_id, version, manifest_json),
            )
            return cur.rowcount == 1

    def push(self, update_id: str) -> Optional[dict]:
        return self._one("SELECT * FROM pushes WHERE update_id = ?", (update_id,))

    def pushes(self, device_id: Optional[str] = None, limit: int = 200) -> list:
        """Newest first, without the manifest JSON. With device_id: pushes to it or to "*"."""
        sql, params = "SELECT update_id, ts, device_id, version FROM pushes", []
        if device_id is not None:
            sql += " WHERE device_id IN (?, '*')"
            params.append(device_id)
        sql += " ORDER BY ts DESC LIMIT ?"
        params.append(limit)
        return self._all(sql, params)

    # ---------------------------------------------------------------- health

    def counts(self) -> dict:
        row = self._one(
            """SELECT (SELECT COUNT(*) FROM devices) AS devices,
                      (SELECT COUNT(*) FROM devices WHERE online = 1) AS online,
                      (SELECT COUNT(*) FROM releases) AS releases,
                      (SELECT COUNT(*) FROM pushes) AS pushes,
                      (SELECT COUNT(*) FROM events) AS events"""
        )
        return dict(row)


def _device(row: dict) -> dict:
    row["online"] = bool(row["online"])
    return row
