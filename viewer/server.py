"""Loopback server for the read-only DatsEscape training viewer."""
import argparse
import http.client
import json
import math
import time
from email.utils import parsedate_to_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock


HOST = "127.0.0.1"
TRAINING_HOST = "games.datsteam.dev"
ARENA_PATH = "/api/arena"
MIN_INTERVAL = 0.7
UPSTREAM_TIMEOUT = 5
MAX_BODY = 16 * 1024 * 1024
STATIC = {
    "/": ("index.html", "text/html"),
    "/style.css": ("style.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
    "/arena.js": ("arena.js", "text/javascript"),
    "/map.js": ("map.js", "text/javascript"),
}


def training_arena(token):
    # A direct HTTPS connection makes exactly one GET and never follows redirects.
    connection = http.client.HTTPSConnection(TRAINING_HOST, timeout=UPSTREAM_TIMEOUT)
    try:
        connection.request("GET", ARENA_PATH, headers={
            "X-Auth-Token": token,
            "Accept": "application/json",
            "Accept-Encoding": "identity",
        })
        with connection.getresponse() as response:
            if response.status == 429:
                return response.status, b"", response.getheader("Retry-After")
            if response.status != 200 and not 400 <= response.status < 500:
                return response.status, b"", None
            body = response.read(MAX_BODY + 1)
            if len(body) > MAX_BODY:
                raise ValueError("Arena response too large")
            return response.status, body, None
    finally:
        connection.close()


def retry_delay(header):
    if header:
        try:
            if header.isascii() and header.isdecimal():
                return max(3, int(header))
            return max(3, math.ceil(parsedate_to_datetime(header).timestamp() - time.time()))
        except (ValueError, OverflowError, TypeError, OSError):
            pass
    return 3


class ArenaServer(ThreadingHTTPServer):
    def __init__(self, port, upstream=training_arena):
        super().__init__((HOST, port), ViewerHandler)
        self.upstream = upstream
        self.lock = Lock()
        self.next_start = 0.0
        self.rate_limit_until = 0.0
        self.origin = f"http://{HOST}:{self.server_port}"

    def arena(self, token):
        if not self.lock.acquire(blocking=False):
            return 503, {"error": "busy"}, None
        try:
            now = time.monotonic()
            if now < self.rate_limit_until:
                return 429, {"error": "rate_limit"}, math.ceil(self.rate_limit_until - now)
            if now < self.next_start:
                return 503, {"error": "busy"}, None

            self.next_start = now + MIN_INTERVAL
            try:
                status, body, retry_after = self.upstream(token)
            except TimeoutError:
                return 504, {"error": "timeout"}, None
            except (OSError, http.client.HTTPException):
                return 502, {"error": "network"}, None
            except ValueError:
                return 502, {"error": "invalid_response"}, None

            if status == 429:
                delay = retry_delay(retry_after)
                self.rate_limit_until = time.monotonic() + delay
                return 429, {"error": "rate_limit"}, delay
            if 300 <= status < 400:
                return 502, {"error": "redirect"}, None
            if status in (401, 403):
                return 401, {"error": "authorization"}, None
            if status >= 500:
                return 502, {"error": "upstream"}, None

            try:
                data = json.loads(body)
            except (ValueError, RecursionError):
                return 502, {"error": "invalid_response"}, None
            if not isinstance(data, dict):
                return 502, {"error": "invalid_response"}, None
            if data.get("errCode") == 23:
                return 409, {"error": "no_round"}, None
            if data.get("errCode") == 1:
                return 401, {"error": "authorization"}, None
            if status != 200:
                return 502, {"error": "upstream"}, None
            return 200, body, None
        finally:
            self.lock.release()


class ViewerHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # The request line and headers are never logged.
        pass

    def send_content(self, status, content, content_type, retry_after=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'self'; style-src 'self'; "
            "connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; "
            "base-uri 'none'; form-action 'none'",
        )
        if retry_after is not None:
            self.send_header("Retry-After", str(retry_after))
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(content)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def send_json(self, status, data, retry_after=None):
        body = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_content(status, body, "application/json", retry_after)

    def do_GET(self):
        if self.headers.get("Host") != f"{HOST}:{self.server.server_port}":
            self.send_json(403, {"error": "origin"})
            return
        if self.path in STATIC:
            name, content_type = STATIC[self.path]
            path = Path(__file__).with_name("static") / name
            self.send_content(200, path.read_bytes(), content_type)
            return
        if self.path != ARENA_PATH:
            self.send_json(404, {"error": "not_found"})
            return

        if (
            self.headers.get("Origin", self.server.origin) != self.server.origin
            or self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin"
        ):
            self.send_json(403, {"error": "origin"})
            return
        tokens = self.headers.get_all("X-Auth-Token", [])
        if len(tokens) != 1 or not 1 <= len(tokens[0]) <= 4096 or any(
            not 33 <= ord(char) <= 126 for char in tokens[0]
        ):
            self.send_json(401, {"error": "authorization"})
            return
        self.send_json(*self.server.arena(tokens[0]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    with ArenaServer(args.port) as server:
        print(f"DatsEscape: {server.origin}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
