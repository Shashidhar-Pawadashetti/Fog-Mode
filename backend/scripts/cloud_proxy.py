"""Loopback-only demo proxy: signs allowlisted API calls with temporary AWS credentials.
Not a public multi-user server. Run after aws sso login; never put credentials in VITE_*.
"""
import argparse
import json
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.httpsession import URLLib3Session

HOST = re.compile(r"[a-z0-9]+[.]execute-api[.]([a-z0-9-]+)[.]amazonaws[.]com")
READ = re.compile(r"/trip-state/[a-zA-Z0-9_-]{1,100}")
WRITE = {"/planner/trains", "/create-trip", "/sim/delay", "/sim/freeze", "/sim/reset"}


def demo_profile():
    return os.environ.get("AWS_PROFILE") or "fog-demo"


def parse_target(url):
    parts = urlsplit(url.rstrip("/"))
    match = HOST.fullmatch(parts.netloc)
    if (parts.scheme != "https" or not match or parts.query or parts.fragment
            or not re.fullmatch(r"/[a-zA-Z0-9_-]+", parts.path)):
        raise ValueError("Use the HTTPS API Gateway stage URL from SAM Outputs")
    return url.rstrip("/"), match[1]


def allowed(method, path):
    return (method == "GET" and READ.fullmatch(path) is not None) or (method == "POST" and path in WRITE)


def signed_request(session, url, region, method, payload):
    creds = session.get_credentials()
    if creds is None:
        raise RuntimeError("No AWS credentials. Log in with your SSO profile.")
    headers = {"Content-Type": "application/json"} if method == "POST" else {}
    req = AWSRequest(method=method, url=url, data=payload, headers=headers)
    SigV4Auth(creds.get_frozen_credentials(), "execute-api", region).add_auth(req)
    return req.prepare()


def api_request(session, base, region, method, path, payload=None):
    if not allowed(method, path):
        raise ValueError("Route not allowed")
    request = signed_request(session, base + path, region, method, payload)
    # Botocore transport does not follow redirects.
    client = URLLib3Session(timeout=28 if path == "/create-trip" else 10)
    try:
        resp = client.send(request)
        return resp.status_code, resp.content, resp.headers.get("content-type", "application/json")
    finally:
        client.close()


def allowed_origin(origin, web_port):
    return origin in {None, f"http://127.0.0.1:{web_port}", f"http://localhost:{web_port}"}


def make_handler(base, region, session, web_port=5174):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            # BaseHTTPRequestHandler otherwise logs raw URLs and malformed request lines.
            pass

        def respond(self, status, data, content_type="application/json"):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def fail(self, status, message):
            self.respond(status, json.dumps({"error": message}).encode())

        def relay(self):
            # Vite runs on loopback; reject requests from external web origins.
            if self.headers.get("Host") not in {"127.0.0.1:3002", "localhost:3002"}:
                return self.fail(403, "Invalid host")
            if not allowed_origin(self.headers.get("Origin"), web_port):
                return self.fail(403, "Invalid origin")
            if self.headers.get("Sec-Fetch-Site") == "cross-site":
                return self.fail(403, "Cross-site request rejected")
            if not allowed(self.command, self.path):
                return self.fail(404, "Route not allowed")
            payload = None
            try:
                if self.command == "POST":
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 < size <= 16384 or self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                        return self.fail(400, "Expected a small JSON body")
                    payload = self.rfile.read(size)
                    if not isinstance(json.loads(payload), dict):
                        return self.fail(400, "Expected a JSON object")
                self.respond(*api_request(session, base, region, self.command, self.path, payload))
            except (ValueError, TypeError):
                self.fail(400, "Invalid request")
            except Exception:
                # Never print signed headers or AWS credentials.
                self.fail(502, "AWS request failed. Check SSO login and stage URL.")

        do_GET = relay
        do_POST = relay

    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-url", required=True)
    parser.add_argument("--profile", default=demo_profile())
    parser.add_argument("--web-port", type=int, default=5174, help="Loopback port of the Vite cloud demo")
    args = parser.parse_args()
    if not 1 <= args.web_port <= 65535:
        parser.error("--web-port must be in the range 1..65535")
    base, region = parse_target(args.api_url)
    session = boto3.Session(profile_name=args.profile, region_name=region)
    # Validate credential availability on startup; refreshed per signed request.
    if session.get_credentials() is None:
        raise SystemExit("No AWS credentials available")
    print("Signed cloud demo proxy listening on http://127.0.0.1:3002", flush=True)
    ThreadingHTTPServer(("127.0.0.1", 3002), make_handler(base, region, session, args.web_port)).serve_forever()


if __name__ == "__main__":
    main()
