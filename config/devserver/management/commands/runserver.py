"""Serve local Django development traffic over TLS, including static files."""
import socket
import ssl
from datetime import datetime, timedelta, timezone
from ipaddress import ip_address
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from django.conf import settings
from django.contrib.staticfiles.management.commands.runserver import Command as StaticCommand
from django.core.servers.basehttp import WSGIServer


def local_context(directory):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    key_path = directory / "localhost.key"
    cert_path = directory / "localhost.crt"
    now = datetime.now(timezone.utc)
    if not key_path.exists() or not cert_path.exists() or (
        x509.load_pem_x509_certificate(cert_path.read_bytes()).not_valid_after_utc
        <= now + timedelta(days=1)
    ):
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
        cert = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(days=365))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.SubjectAlternativeName([
                x509.DNSName("localhost"),
                x509.IPAddress(ip_address("127.0.0.1")),
                x509.IPAddress(ip_address("::1")),
            ]), critical=False)
            .sign(key, hashes.SHA256())
        )
        key_path.touch(mode=0o600)
        key_path.write_bytes(key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ))
        cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert_path, key_path)
    return context


class LocalHTTPSServer(WSGIServer):
    def server_bind(self):
        # Windows address reuse can send requests to two different checkouts.
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.allow_reuse_address = False
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()
        self.base_environ["HTTPS"] = "on"
        self.context = local_context(Path.home() / ".study-assistant" / "tls")

    def get_request(self):
        client, address = super().get_request()
        # Defer negotiation to the request thread so idle browser sockets cannot block accepts.
        return self.context.wrap_socket(
            client, server_side=True, do_handshake_on_connect=False,
        ), address

    def finish_request(self, request, client_address):
        try:
            request.settimeout(10)
            request.do_handshake()
        except (ssl.SSLError, TimeoutError, ConnectionError):
            return
        request.settimeout(None)
        super().finish_request(request, client_address)


class Command(StaticCommand):
    help = "Start the Django development server with local HTTPS."
    protocol = "https"
    server_cls = LocalHTTPSServer

    def handle(self, *args, **options):
        settings.SESSION_COOKIE_SECURE = True
        settings.CSRF_COOKIE_SECURE = True
        return super().handle(*args, **options)
