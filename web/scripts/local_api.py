"""Loopback-only development adapter for the backend's Moto test fixture."""
import os
import sys
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

root = Path(__file__).resolve().parents[1]
backend = root.parent / "backend"
if not backend.exists():
    backend = root / ".cache/phase6/backend"
sys.path[:0] = [str(backend / name) for name in ("src", "tests")]
for key in list(os.environ):
    if key.startswith("AWS_"):
        del os.environ[key]
os.environ.update(AWS_ACCESS_KEY_ID="testing", AWS_SECRET_ACCESS_KEY="testing",
                  AWS_EC2_METADATA_DISABLED="true", AWS_DEFAULT_REGION="ap-south-1",
                  AWS_CONFIG_FILE=os.devnull, AWS_SHARED_CREDENTIALS_FILE=os.devnull)
from pytest import MonkeyPatch
from test_backend import app, resources


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")

    def dispatch(self, method):
        if self.headers.get("Host") != "127.0.0.1:3001":
            return self.send_error(403)
        parts = self.path.strip("/").split("/")
        # Only this loopback Moto adapter supplies a synthetic gateway principal.
        event = {"pathParameters": {}, "requestContext": {"authorizer": {"principalId": "local-demo"}}}
        if method == "GET" and len(parts) == 2 and parts[0] == "trip-state":
            event["pathParameters"]["tripId"] = parts[1]
            fn = app.state_handler
        elif method == "POST" and self.path in ("/create-trip", "/sim/delay", "/sim/freeze", "/sim/reset"):
            if self.headers.get_content_type() != "application/json":
                return self.send_error(415)
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 8192:
                return self.send_error(400)
            event["body"] = self.rfile.read(size).decode()
            event["pathParameters"]["action"] = parts[-1]
            fn = app.create_handler if parts[0] == "create-trip" else app.simulator_handler
        else:
            return self.send_error(404)
        result = fn(event, None)
        # A simulator command can cancel an in-flight browser poll.
        try:
            self.send_response(result["statusCode"])
            for name, value in result["headers"].items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(result["body"].encode())
        except ConnectionError:
            self.close_connection = True


if __name__ == "__main__":
    with MonkeyPatch.context() as patch, contextmanager(resources.__wrapped__)(patch):
        with HTTPServer(("127.0.0.1", 3001), Handler) as server:
            print("Moto backend on http://127.0.0.1:3001", flush=True)
            server.serve_forever()
