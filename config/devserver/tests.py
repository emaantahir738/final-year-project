import ssl
from http.client import HTTPSConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch

from django.core.management import get_commands
from django.core.servers.basehttp import WSGIRequestHandler
from django.test import SimpleTestCase

from .management.commands.runserver import LocalHTTPSServer, local_context


class DevelopmentHTTPSTests(SimpleTestCase):
    def test_second_server_cannot_share_the_same_address(self):
        home = Path(self.enterContext(TemporaryDirectory()))
        with patch.object(Path, "home", return_value=home):
            with LocalHTTPSServer(("127.0.0.1", 0), WSGIRequestHandler) as server:
                with self.assertRaises(OSError):
                    self.enterContext(LocalHTTPSServer(server.server_address, WSGIRequestHandler))

    def test_runserver_reuses_certificate_and_reports_https(self):
        self.assertEqual(get_commands()["runserver"], "config.devserver")
        home = Path(self.enterContext(TemporaryDirectory()))
        directory = home / ".study-assistant" / "tls"
        local_context(directory)
        client_context = ssl.create_default_context(cafile=str(directory / "localhost.crt"))

        def application(environ, start_response):
            start_response("200 OK", [("Content-Type", "text/plain")])
            return [environ["wsgi.url_scheme"].encode()]

        with patch.object(Path, "home", return_value=home):
            server = LocalHTTPSServer(("127.0.0.1", 0), WSGIRequestHandler)
        with server:
            server.set_app(application)
            server.timeout = 5
            worker = Thread(target=server.handle_request)
            worker.start()
            client = HTTPSConnection("127.0.0.1", server.server_port, context=client_context, timeout=5)
            try:
                client.request("GET", "/", headers={"Connection": "close"})
                self.assertEqual(client.getresponse().read(), b"https")
            finally:
                client.close()
                worker.join(timeout=6)
