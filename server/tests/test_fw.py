import dataclasses
import ssl

import pytest

from server.config import check_public_host
from server.fw_app import fw_tls_options, safe_fw_path

from .conftest import FIRMWARE, REAL_PKI, make_config


@pytest.fixture
def fw_dir(cfg):
    cfg.fw_dir.mkdir(parents=True)
    (cfg.fw_dir / "v3.bin").write_bytes(FIRMWARE)
    (cfg.fw_dir / "v4.bin.part").write_bytes(b"half")
    (cfg.data_dir / "secret.txt").write_bytes(b"TOP SECRET")  # next to fw/, must not be served
    return cfg.fw_dir


def test_download_with_content_length(fw, fw_dir):
    r = fw.get("/fw/v3.bin")
    assert r.status_code == 200
    assert r.content == FIRMWARE
    assert r.headers["content-length"] == str(len(FIRMWARE))
    assert r.headers["content-type"] == "application/octet-stream"


def test_head_reports_length(fw, fw_dir):
    r = fw.head("/fw/v3.bin")
    assert r.status_code == 200 and r.headers["content-length"] == str(len(FIRMWARE))


def test_missing_file_is_404(fw, fw_dir):
    assert fw.get("/fw/v9.bin").status_code == 404


@pytest.mark.parametrize(
    "url",
    [
        "/fw/..%2Fsecret.txt",
        "/fw/%2e%2e%2fsecret.txt",
        "/fw/..%5Csecret.txt",
        "/fw/%2E%2E/secret.txt",
        "/fw/..",
        "/fw/.",
        "/fw/v4.bin.part",
    ],
)
def test_path_traversal_and_partial_files_rejected(fw, fw_dir, url):
    r = fw.get(url)
    assert r.status_code == 404
    assert b"TOP SECRET" not in r.content and b"half" not in r.content


@pytest.mark.parametrize("name", ["", ".", "..", "../secret.txt", "..\\secret.txt", "sub/v3.bin", ".hidden", "v4.bin.part"])
def test_safe_fw_path_rejects(fw_dir, name):
    assert safe_fw_path(fw_dir, name) is None


def test_safe_fw_path_rejects_symlink_out_of_fw_dir(cfg, fw_dir):
    (fw_dir / "link.bin").symlink_to(cfg.data_dir / "secret.txt")
    assert safe_fw_path(fw_dir, "link.bin") is None


def test_safe_fw_path_accepts(fw_dir):
    assert safe_fw_path(fw_dir, "v3.bin") == (fw_dir / "v3.bin").resolve()


def test_tls_options_follow_fw_client_cert(cfg):
    required = fw_tls_options(cfg)
    assert required["ssl_cert_reqs"] == ssl.CERT_REQUIRED
    assert required["ssl_ca_certs"].endswith("ca.crt")
    none = fw_tls_options(dataclasses.replace(cfg, fw_client_cert="none"))
    assert "ssl_cert_reqs" not in none and none["ssl_certfile"].endswith("server.crt")


needs_pki = pytest.mark.skipif(not (REAL_PKI / "server.crt").exists(), reason="run pki/bootstrap.sh first")


@needs_pki
@pytest.mark.parametrize("host", ["192.168.137.1", "10.0.2.2", "127.0.0.1", "localhost"])
def test_public_host_in_server_cert(tmp_path, host):
    check_public_host(make_config(REAL_PKI, tmp_path, public_host=host))


@needs_pki
def test_public_host_not_in_server_cert(tmp_path):
    with pytest.raises(ValueError, match="subjectAltName"):
        check_public_host(make_config(REAL_PKI, tmp_path, public_host="192.168.1.50"))
