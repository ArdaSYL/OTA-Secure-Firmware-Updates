"""Admin API on 127.0.0.1:ADMIN_PORT (default 8000). Plain HTTP, local only.

The dashboard (M7, dashboard.py) is mounted at / and only reads this API.

All manifests are built, signed and hashed with otacommon. The two
"override" fields on POST /api/push exist ONLY for the attack scripts (M8);
normal pushes never use them.
"""

import csv
import io
import json
import os
import shutil
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from typing import Optional, Protocol

from fastapi import FastAPI, File, Form, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel

from otacommon import Manifest, is_valid_device_id, load_private_key, sha256_file, sign_manifest
from otacommon.topics import ota_topic

from .config import Config
from .dashboard import add_dashboard
from .db import Database
from .mqtt_registry import PublishError


class Publisher(Protocol):
    """What the push endpoint needs from MQTT (MqttRegistry, or a fake in tests)."""

    def publish(self, topic: str, payload: str, qos: int = 1, retain: bool = False) -> None: ...


class PushRequest(BaseModel):
    version: int
    target: str  # a device id, or "*" for every known device
    # ---- M8 attack scripts only -------------------------------------------
    # url_override: replaces the download URL; the manifest is still signed.
    url_override: Optional[str] = None
    # manifest_override: keys merged into the manifest after the URL.
    #   - without a "sig" key: the result is signed normally (e.g. a validly
    #     signed manifest with a wrong model, a downgrade, v=2, ...)
    #   - with a "sig" key: NOT signed, published exactly as given
    #     (e.g. a forged or tampered signature)
    manifest_override: Optional[dict] = None


def create_admin_app(cfg: Config, db: Database, publisher: Publisher) -> FastAPI:
    signing_key = load_private_key(cfg.signing_key)  # fail at start-up, not on the first push
    release_lock = threading.Lock()
    app = FastAPI(title="OTA admin API")

    # ---------------------------------------------------------------- releases

    @app.post("/api/releases", status_code=201)
    def upload_release(file: UploadFile = File(...), version: int = Form(...), note: str = Form("")):
        if version < 0:
            raise HTTPException(422, "version must be >= 0")
        with release_lock:
            latest = db.latest_release_version()
            if latest is not None and version <= latest:
                raise HTTPException(409, f"version must be greater than the latest release ({latest})")
            cfg.fw_dir.mkdir(parents=True, exist_ok=True)
            filename = f"v{version}.bin"
            final = cfg.fw_dir / filename
            part = cfg.fw_dir / (filename + ".part")
            with part.open("wb") as out:
                shutil.copyfileobj(file.file, out)
            size = part.stat().st_size
            if size == 0:
                part.unlink()
                raise HTTPException(422, "firmware file is empty")
            sha256 = sha256_file(part)
            os.replace(part, final)
            try:
                return db.add_release(version, filename, size, sha256, note)
            except sqlite3.IntegrityError:
                raise HTTPException(409, f"version {version} already exists") from None

    @app.get("/api/releases")
    def list_releases():
        return db.releases()

    # ---------------------------------------------------------------- push

    @app.post("/api/push")
    def push(req: PushRequest):
        release = db.release(req.version)
        if release is None:
            raise HTTPException(404, f"no release with version {req.version}")
        if req.target == "*":
            topics = [ota_topic(d["id"]) for d in db.devices()]
            if not topics:
                raise HTTPException(409, "target '*' but no devices are known yet")
        elif is_valid_device_id(req.target):
            topics = [ota_topic(req.target)]
        else:
            raise HTTPException(422, "target must be a device id or '*'")

        manifest = Manifest(
            v=1,
            update_id=str(uuid.uuid4()),
            device_model=cfg.device_model,
            target=req.target,
            version=release["version"],
            url=req.url_override or cfg.firmware_url(release["filename"]),
            size=release["size"],
            sha256=release["sha256"],
        )

        if req.manifest_override is None:
            signed = sign_manifest(manifest, signing_key)
            if req.url_override is None:
                signed.validate()  # a normal push must always be a valid manifest
            data, is_signed = signed.to_dict(), True
        else:
            data, is_signed = _apply_override(manifest, req.manifest_override, signing_key)

        payload = json.dumps(data)
        for topic in topics:
            try:
                publisher.publish(topic, payload, qos=1, retain=False)
            except PublishError as e:
                raise HTTPException(503, f"publish to {topic} failed: {e}") from None

        update_id = str(data.get("update_id"))
        first_time = db.add_push(update_id, req.target, req.version, payload)
        return {
            "update_id": update_id,
            "target": req.target,
            "topics": topics,
            "signed": is_signed,
            "replay": not first_time,  # same update_id pushed before (only possible via overrides)
            "manifest": data,
        }

    # ---------------------------------------------------------------- devices / events

    @app.get("/api/devices")
    def list_devices():
        return db.devices()

    @app.get("/api/devices/{device_id}")
    def get_device(device_id: str):
        device = db.device(device_id)
        if device is None:
            raise HTTPException(404, f"unknown device {device_id!r}")
        return device

    @app.get("/api/devices/{device_id}/telemetry")
    def device_telemetry(device_id: str, limit: int = Query(100, ge=1, le=10000)):
        return db.telemetry(device_id, limit)

    @app.get("/api/events")
    def list_events(
        device_id: Optional[str] = None,
        update_id: Optional[str] = None,
        state: Optional[str] = None,
        limit: int = Query(1000, ge=1, le=100000),
    ):
        return db.events(device_id=device_id, update_id=update_id, state=state, limit=limit)

    @app.get("/api/events.csv")
    def events_csv(
        device_id: Optional[str] = None,
        update_id: Optional[str] = None,
        state: Optional[str] = None,
        limit: int = Query(100000, ge=1, le=1000000),
    ):
        """The event log as CSV for the report (newest first, same filters as /api/events)."""
        rows = db.events(device_id=device_id, update_id=update_id, state=state, limit=limit)
        return Response(
            _events_csv(rows),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="events.csv"'},
        )

    @app.get("/api/pushes")
    def list_pushes(device_id: Optional[str] = None, limit: int = Query(200, ge=1, le=10000)):
        """Published manifests, newest first. With device_id: pushes to it and to "*"."""
        return db.pushes(device_id=device_id, limit=limit)

    @app.get("/api/health")
    def health():
        """For the dashboard's status light: is the server up, is it connected to the broker?"""
        connected = getattr(publisher, "connected", None)
        mqtt_ok = connected.is_set() if hasattr(connected, "is_set") else None  # None: no real MQTT client
        return {"server": "ok", "mqtt_connected": mqtt_ok, **db.counts()}

    add_dashboard(app, db)  # pages at /, /devices/{id}, /releases, /events (M7)
    return app


CSV_COLUMNS = ("ts", "time_utc", "device_id", "update_id", "state", "reason",
               "verify_ms", "download_ms", "total_ms", "bytes")


def _csv_cell(value):
    """Device data could be hostile: stop spreadsheets from running "=..." as a formula."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def _events_csv(rows) -> str:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(CSV_COLUMNS)
    for r in rows:
        m = r.get("metrics") or {}
        when = datetime.fromtimestamp(r["ts"], timezone.utc).isoformat(timespec="milliseconds")
        w.writerow([_csv_cell(v) for v in (
            f"{r['ts']:.3f}", when, r["device_id"], r["update_id"], r["state"], r["reason"],
            m.get("verify_ms"), m.get("download_ms"), m.get("total_ms"), m.get("bytes"),
        )])
    return out.getvalue()


def _apply_override(manifest: Manifest, override: dict, signing_key):
    """M8 only: merge override keys into the manifest; sign unless it brings its own "sig"."""
    data = manifest.to_dict()
    data.update(override)
    if "sig" in override:
        return data, False  # published exactly as given, no signature computed
    known = {k: data[k] for k in Manifest.FIELDS if k != "sig"}
    extra = {k: v for k, v in data.items() if k not in Manifest.FIELDS}
    try:
        signed = sign_manifest(Manifest(**known), signing_key)
    except (TypeError, AttributeError) as e:
        # e.g. update_id=123: the signing string needs text. Send your own "sig" instead.
        raise HTTPException(422, f"cannot sign this override ({e}); add a 'sig' key to publish it raw") from None
    return {**signed.to_dict(), **extra}, True
