"""Firmware download app: GET /fw/<file> over HTTPS on HTTPS_PORT (default 8443).

Serves only files directly inside DATA_DIR/fw/. Devices download the URL from
a signed manifest and check size + SHA-256 themselves, so this app is simple.
"""

import ssl
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

from .config import Config


def safe_fw_path(fw_dir: Path, filename: str) -> Optional[Path]:
    """Path of fw_dir/filename, or None if the name could escape fw_dir or is not a file."""
    if not filename or filename.startswith(".") or "/" in filename or "\\" in filename:
        return None
    if filename.endswith(".part"):  # an upload still being written
        return None
    base = fw_dir.resolve()
    path = (base / filename).resolve()
    if path.parent != base or not path.is_file():
        return None
    return path


def create_fw_app(cfg: Config) -> FastAPI:
    # No /docs page on the device-facing port.
    app = FastAPI(title="OTA firmware download", docs_url=None, redoc_url=None, openapi_url=None)

    @app.api_route("/fw/{filename}", methods=["GET", "HEAD"])
    def download(filename: str):
        path = safe_fw_path(cfg.fw_dir, filename)
        if path is None:
            raise HTTPException(status_code=404, detail="not found")
        # FileResponse sends Content-Length, which devices use to pre-check the size.
        return FileResponse(path, media_type="application/octet-stream")

    return app


def fw_tls_options(cfg: Config) -> dict:
    """uvicorn keyword arguments for HTTPS with the server cert from PKI_DIR."""
    opts = {"ssl_certfile": str(cfg.server_crt), "ssl_keyfile": str(cfg.server_key)}
    if cfg.fw_client_cert == "required":
        # docs/contract.md section 2: 8443 uses client certificates signed by our CA.
        opts["ssl_ca_certs"] = str(cfg.ca_crt)
        opts["ssl_cert_reqs"] = ssl.CERT_REQUIRED
    return opts
