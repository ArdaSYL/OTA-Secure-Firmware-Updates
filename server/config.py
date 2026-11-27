"""Server settings from environment variables. Defaults come from docs/contract.md.

Relative paths (PKI_DIR, DATA_DIR) are relative to the repo root, so the
server works no matter which folder you start it from.
"""

import ipaddress
import os
from dataclasses import dataclass
from pathlib import Path

from cryptography import x509

ROOT = Path(__file__).resolve().parents[1]

# FW_CLIENT_CERT: the contract says port 8443 uses client certificates.
FW_CLIENT_CERT_MODES = ("required", "none")


def _path(name: str, default: str) -> Path:
    p = Path(os.environ.get(name, default))
    return p if p.is_absolute() else ROOT / p


def _int(name: str, default: int) -> int:
    value = os.environ.get(name, str(default))
    try:
        return int(value)
    except ValueError:
        raise ValueError(f"{name} must be an integer, got {value!r}") from None


@dataclass(frozen=True)
class Config:
    pki_dir: Path
    data_dir: Path
    mqtt_host: str
    mqtt_port: int
    public_host: str  # host written into manifest URLs
    https_port: int
    admin_port: int
    device_model: str
    fw_client_cert: str  # "required" or "none"

    @classmethod
    def from_env(cls) -> "Config":
        cfg = cls(
            pki_dir=_path("PKI_DIR", "pki/out"),
            data_dir=_path("DATA_DIR", "server/data"),
            mqtt_host=os.environ.get("MQTT_HOST", "127.0.0.1"),
            mqtt_port=_int("MQTT_PORT", 8883),
            public_host=os.environ.get("PUBLIC_HOST", "192.168.137.1"),
            https_port=_int("HTTPS_PORT", 8443),
            admin_port=_int("ADMIN_PORT", 8000),
            device_model=os.environ.get("DEVICE_MODEL", "esp32s3-sensor"),
            fw_client_cert=os.environ.get("FW_CLIENT_CERT", "required"),
        )
        if cfg.fw_client_cert not in FW_CLIENT_CERT_MODES:
            raise ValueError(f"FW_CLIENT_CERT must be one of {FW_CLIENT_CERT_MODES}")
        return cfg

    # ---- files in PKI_DIR (names from docs/contract.md section 4)
    @property
    def ca_crt(self) -> Path:
        return self.pki_dir / "ca.crt"

    @property
    def server_crt(self) -> Path:
        return self.pki_dir / "server.crt"

    @property
    def server_key(self) -> Path:
        return self.pki_dir / "server.key"

    @property
    def svc_crt(self) -> Path:
        return self.pki_dir / "svc.crt"

    @property
    def svc_key(self) -> Path:
        return self.pki_dir / "svc.key"

    @property
    def signing_key(self) -> Path:
        return self.pki_dir / "signing.key"

    @property
    def signing_pub(self) -> Path:
        return self.pki_dir / "signing_pub.pem"

    # ---- files in DATA_DIR
    @property
    def fw_dir(self) -> Path:
        return self.data_dir / "fw"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "ota.db"

    def firmware_url(self, filename: str) -> str:
        return f"https://{self.public_host}:{self.https_port}/fw/{filename}"


def server_cert_hosts(cert_path: Path) -> set:
    """All DNS names and IP addresses in the subjectAltName of a certificate."""
    cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
    san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    hosts = set(san.get_values_for_type(x509.DNSName))
    hosts |= {str(ip) for ip in san.get_values_for_type(x509.IPAddress)}
    return hosts


def check_public_host(cfg: Config) -> None:
    """Devices verify the server cert against the URL host, so PUBLIC_HOST must be a SAN."""
    hosts = server_cert_hosts(cfg.server_crt)
    host = cfg.public_host
    try:
        host = str(ipaddress.ip_address(host))  # normalise IP spelling
    except ValueError:
        pass
    if host not in hosts:
        raise ValueError(
            f"PUBLIC_HOST={cfg.public_host!r} is not in server.crt subjectAltName {sorted(hosts)}; "
            "devices would reject the TLS certificate. Use one of those, or re-issue the "
            "server cert with EXTRA_SANS."
        )
