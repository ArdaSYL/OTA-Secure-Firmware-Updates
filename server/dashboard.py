"""Dashboard (M7): HTML pages served by the admin app on 127.0.0.1:8000.

The pages are Jinja2 templates (auto-escaped) plus plain JavaScript in
server/web/static/ that polls the admin API every 2 s. The dashboard never
talks to MQTT: it only reads and calls the API in admin_app.py.

Device data comes from devices and could be hostile, so:
  - templates auto-escape everything; the JS only writes text with textContent,
  - there are no inline scripts or inline event handlers,
  - every page sends a Content-Security-Policy that only allows our own scripts.
"""

import time
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from otacommon import STATES

from .db import Database

WEB = Path(__file__).resolve().parent / "web"

CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)

# State -> badge colour (contract states only, so data can never pick a CSS class).
BADGE = {
    "online": "green", "updated": "green",
    "downloading": "blue", "verifying": "blue", "installing": "blue", "rebooting": "blue",
    "rejected": "red", "failed": "red",
    "rolled_back": "orange",
    "offline": "grey",
}


def add_dashboard(app: FastAPI, db: Database) -> None:
    templates = Jinja2Templates(directory=str(WEB / "templates"))
    templates.env.globals["badge"] = lambda state: BADGE.get(state, "grey")
    # ?v=<server start time> on static links: a restarted server never serves stale cached JS/CSS.
    templates.env.globals["v"] = str(int(time.time()))
    app.mount("/static", StaticFiles(directory=str(WEB / "static")), name="static")

    def page(request: Request, name: str, **context) -> HTMLResponse:
        response = templates.TemplateResponse(request, name, {"states": STATES, **context})
        response.headers["Content-Security-Policy"] = CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def devices_page(request: Request):
        # Rendered once on the server (escaped by Jinja2), then refreshed by devices.js.
        return page(request, "devices.html", nav="devices", devices=db.devices())

    @app.get("/devices/{device_id}", response_class=HTMLResponse, include_in_schema=False)
    def device_page(request: Request, device_id: str):
        return page(request, "device.html", nav="devices", device_id=device_id, device=db.device(device_id))

    @app.get("/releases", response_class=HTMLResponse, include_in_schema=False)
    def releases_page(request: Request):
        return page(request, "releases.html", nav="releases")

    @app.get("/events", response_class=HTMLResponse, include_in_schema=False)
    def events_page(request: Request):
        return page(request, "events.html", nav="events")
