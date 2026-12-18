import sys
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
MOCKUP = ROOT / "data" / "public-rackmount1"


class _RedfishHandler(SimpleHTTPRequestHandler):
    """Serves a short-form mockup folder as /redfish/v1/... JSON, like the DMTF server."""

    def do_GET(self):
        path = self.path.split("?", 1)[0].rstrip("/")
        if not path.startswith("/redfish/v1"):
            self.send_error(404)
            return
        f = Path(self.directory) / path[len("/redfish/v1"):].lstrip("/") / "index.json"
        if not f.is_file():
            self.send_error(404)
            return
        body = f.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def redfish_server():
    """Start a local Redfish mockup server for a folder; yields a function(folder) -> base URL."""
    servers = []

    def start(folder):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), partial(_RedfishHandler, directory=str(folder)))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servers.append(srv)
        return f"http://127.0.0.1:{srv.server_address[1]}"

    yield start
    for s in servers:
        s.shutdown()
