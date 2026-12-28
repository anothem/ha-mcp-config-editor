"""A website on this machine that the sound tools take for one on the internet.

Everything but the lookup of names is real: the certificate is checked, and the
redirects, limits and address checks of download.py run as they are.
"""

from contextlib import asynccontextmanager
import datetime
import io
import ipaddress
import socket
import ssl
import tempfile
from unittest.mock import patch
import wave

from aiohttp import web
from aiohttp.abc import AbstractResolver
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

DOWNLOAD = "custom_components.mcp_config_editor.download"


def tone(seconds: float = 1) -> bytes:
    """Return a WAV file."""
    out = io.BytesIO()
    with wave.open(out, "wb") as file:
        file.setparams((1, 2, 8000, 0, "NONE", ""))
        file.writeframes(b"\0\x10" * int(8000 * seconds))
    return out.getvalue()


def _certificate(names: list[str]) -> bytes:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, names[0])])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(n) for n in names]), False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
        .sign(key, hashes.SHA256())
    )
    return cert.public_bytes(serialization.Encoding.PEM) + key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )


@asynccontextmanager
async def website(handler, names: dict[str, str | list[str]]):
    """Serve handler as https://sounds.test, and resolve names to the given addresses."""
    from custom_components.mcp_config_editor import download

    with tempfile.NamedTemporaryFile(suffix=".pem") as file:
        file.write(_certificate(["sounds.test"]))
        file.flush()
        server_ssl = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        server_ssl.load_cert_chain(file.name)
        client_ssl = ssl.create_default_context(cafile=file.name)

    app = web.Application()
    app.router.add_get("/{path:.*}", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    # An address of its own, so that 127.0.0.1 itself is still refused
    await web.TCPSite(runner, "127.0.0.77", 0, ssl_context=server_ssl).start()
    port = runner.addresses[0][1]
    names = {"sounds.test": "127.0.0.77", **names}

    class Lookup(AbstractResolver):
        async def resolve(self, host, port_=0, family=socket.AF_INET):
            if host not in names:
                raise OSError("unknown name")
            found = names[host] if isinstance(names[host], list) else [names[host]]
            return [
                {
                    "hostname": host, "host": ip, "port": port, "proto": 0,
                    "flags": socket.AI_NUMERICHOST,
                    "family": socket.AF_INET6 if ipaddress.ip_address(ip).version == 6 else socket.AF_INET,
                }
                for ip in found
            ]

        async def close(self):
            pass

    real = download.is_public
    try:
        with (
            patch(f"{DOWNLOAD}.ThreadedResolver", Lookup),
            patch(f"{DOWNLOAD}._ssl_context", lambda: client_ssl),
            patch(f"{DOWNLOAD}.is_public", lambda ip: ip == "127.0.0.77" or real(ip)),
        ):
            yield
    finally:
        await runner.cleanup()
