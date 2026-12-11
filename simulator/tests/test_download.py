"""Real HTTPS downloads (mutual TLS) against the server's firmware app on a local port.

Needs the PKI from pki/bootstrap.sh; no broker needed.
"""

import socket
import threading
import time

import pytest
import uvicorn

from server.fw_app import create_fw_app, fw_tls_options
from server.tests.conftest import make_config
from simulator.device import REBOOT, SimDevice
from simulator.download import DownloadError, HttpsDownloader, make_tls_context
from simulator.flash import Flash

from .conftest import FIRMWARE, MODEL, ROOT, TEST_PUB, FakePublisher, signed

PKI = ROOT / "pki" / "out"
pytestmark = pytest.mark.skipif(not (PKI / "devices" / "dev01.crt").exists(),
                                reason="no PKI: run pki/bootstrap.sh")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def fw_server(tmp_path_factory):
    """The real firmware app over HTTPS with client certs required, serving v3.bin."""
    cfg = make_config(PKI, tmp_path_factory.mktemp("data"), public_host="127.0.0.1")
    cfg.fw_dir.mkdir(parents=True)
    (cfg.fw_dir / "v3.bin").write_bytes(FIRMWARE)
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(create_fw_app(cfg), host="127.0.0.1", port=port,
                                           log_level="warning", **fw_tls_options(cfg)))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started
    yield f"https://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(5)


def downloader(device="dev01", kbps=0) -> HttpsDownloader:
    tls = make_tls_context(PKI / "ca.crt", PKI / "devices" / f"{device}.crt", PKI / "devices" / f"{device}.key")
    return HttpsDownloader(tls, kbps=kbps, timeout=5)


def test_download_with_device_cert(fw_server):
    assert b"".join(downloader()(f"{fw_server}/fw/v3.bin")) == FIRMWARE


def test_missing_file_is_download_error(fw_server):
    with pytest.raises(DownloadError, match="404"):
        b"".join(downloader()(f"{fw_server}/fw/v9.bin"))


def test_wrong_hostname_is_download_error(fw_server):
    # "127.0.0.2" is not in server.crt's subjectAltName -> hostname check fails
    url = fw_server.replace("127.0.0.1", "127.0.0.2") + "/fw/v3.bin"
    with pytest.raises(DownloadError):
        b"".join(downloader()(url))


def test_slow_download_is_throttled(fw_server):
    t0 = time.monotonic()
    b"".join(downloader(kbps=8)(f"{fw_server}/fw/v3.bin"))  # 4 KiB at 8 KiB/s
    assert time.monotonic() - t0 >= 0.4


def test_full_update_over_real_https(fw_server, tmp_path):
    pub = FakePublisher()
    flash = Flash.open(tmp_path / "dev01", seed_version=2)
    device = SimDevice("dev01", flash, TEST_PUB, pub, downloader(), model=MODEL)
    assert device.handle_manifest(signed(version=3, url=f"{fw_server}/fw/v3.bin")) == REBOOT
    assert pub.states() == ["downloading", "verifying", "installing", "rebooting"]
    assert (tmp_path / "dev01" / "ota_1.bin").read_bytes() == FIRMWARE
