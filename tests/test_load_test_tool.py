"""The load tool must reach the API behind the local proxy, which serves it under /api."""

import importlib.util
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "load_test_tool", Path(__file__).resolve().parents[1] / "scripts" / "load_test.py"
)
tool = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(tool)


@pytest.fixture
def server():
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.path)
            self.send_response(204)
            self.end_headers()

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}", seen
    httpd.shutdown()
    httpd.server_close()


@pytest.mark.parametrize(
    ("suffix", "requested"), [("", "/ready"), ("/api", "/api/ready"), ("/api/", "/api/ready")]
)
def test_a_path_in_the_base_url_prefixes_every_request(server, suffix, requested):
    base, seen = server

    status, *_ = tool.Client(base + suffix).call("GET", "/ready")

    assert (status, seen) == (204, [requested])


def test_a_non_loopback_target_is_still_refused():
    with pytest.raises(SystemExit, match="loopback"):
        tool.Client("http://192.0.2.10/api")
