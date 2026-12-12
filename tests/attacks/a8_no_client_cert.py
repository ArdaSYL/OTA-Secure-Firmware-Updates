"""A8 - connecting without a valid client certificate.

Models an outsider on the same network: connects to the broker (8883) once
without any client certificate, and once with a certificate from a throwaway
CA that even copies our CA's name and claims CN=dev01.

Stopped by: mutual TLS (require_certificate + our CA as the only trusted one).
A genuine certificate is tried first, so that a broker that refuses everybody
does not count as a defence.
"""

import datetime
import tempfile
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import common  # noqa: E402

from cryptography import x509  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID  # noqa: E402

ID = "A8"
TITLE = "no / foreign client cert"
EXPECTED = [("refused", None)]
PER_DEVICE = False


def foreign_cert(folder: Path, cn: str):
    """A client cert for cn, signed by a new CA with the same name as ours."""
    now = datetime.datetime.now(datetime.timezone.utc)
    real_ca = x509.load_pem_x509_certificate((common.PKI / "ca.crt").read_bytes())
    ca_key, key = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
    cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)]))
        .issuer_name(real_ca.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    crt_file, key_file = folder / "foreign.crt", folder / "foreign.key"
    crt_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    return crt_file, key_file


def attempt(cert=None, key=None) -> str:
    try:
        common.mqtt_close(common.mqtt_connect(cert, key))
        return "connected"
    except common.Refused:
        return "refused"


def run(ctx, device):
    try:
        common.mqtt_close(common.mqtt_connect(*common.cert_files("svc")))
    except common.Refused as e:
        raise common.SetupError(f"control failed, even svc is refused: {e}") from e
    with tempfile.TemporaryDirectory() as tmp:
        results = {"no cert": attempt(), "foreign CA": attempt(*foreign_cert(Path(tmp), "dev01"))}
    both = all(r == "refused" for r in results.values())
    return common.Observation("refused" if both else "connected",
                              note=", ".join(f"{k}: {v}" for k, v in results.items()))


if __name__ == "__main__":
    common.attack_main(sys.modules[__name__])
