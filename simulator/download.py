"""HTTPS firmware download, like esp_http_client on the ESP32.

Port 8443 uses mutual TLS (docs/contract.md section 2): the device checks the
server against ca.crt (hostname check on) and presents its own device cert.
"""

import ssl
import time

import httpx

CHUNK = 4096


class DownloadError(Exception):
    """Any HTTP or TLS problem. The device reports failed / download_failed."""


def make_tls_context(ca_crt, cert, key) -> ssl.SSLContext:
    ctx = ssl.create_default_context(cafile=str(ca_crt))  # verifies the server cert + hostname
    ctx.load_cert_chain(str(cert), str(key))  # our device cert, for the server to check
    return ctx


class HttpsDownloader:
    """Callable: download(url) yields the response body in chunks.

    The caller counts bytes and stops early (closing the stream) when the
    image gets bigger than the manifest says.
    """

    def __init__(self, tls: ssl.SSLContext, kbps: float = 0, timeout: float = 15.0):
        self.tls = tls
        self.kbps = kbps  # 0 = full speed; otherwise throttle to this many KiB/s
        self.timeout = timeout

    def __call__(self, url: str):
        started = time.monotonic()
        received = 0
        try:
            with httpx.Client(verify=self.tls, timeout=self.timeout) as http:
                with http.stream("GET", url) as r:
                    if r.status_code != 200:
                        raise DownloadError(f"HTTP {r.status_code} for {url}")
                    for chunk in r.iter_bytes(CHUNK):
                        received += len(chunk)
                        yield chunk
                        self._throttle(started, received)
        except httpx.HTTPError as e:  # TLS, connection, timeout, protocol errors
            raise DownloadError(f"{type(e).__name__}: {e}") from e

    def _throttle(self, started: float, received: int) -> None:
        if self.kbps <= 0:
            return
        should_have_taken = received / (self.kbps * 1024)
        ahead = should_have_taken - (time.monotonic() - started)
        if ahead > 0:
            time.sleep(ahead)
