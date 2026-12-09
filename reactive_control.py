"""Explicit opt-in, authenticated loopback control and a small static evaluator.

There is no background telemetry, network discovery, command execution or file
API. The receiver retains only the latest complete packet and expires it after
two seconds. The original configuration watcher remains independent.
"""
from collections import deque
from http.server import BaseHTTPRequestHandler, HTTPServer
import hmac
import json
import math
from pathlib import Path
import secrets
import threading
import time
from urllib.parse import urlsplit

from reactive_modulation import validate_channels

PROTOCOL_VERSION = 1
MAX_BODY_BYTES = 8192
MAX_SEQUENCE = 2**53 - 1
MAX_PACKETS_PER_SECOND = 60
DEFAULT_EXPIRY = 2.0
STATIC_FILES = {
    "/instrument-web/": "instrument-web/index.html",
    "/instrument-web/index.html": "instrument-web/index.html",
    "/instrument-web/reactive.html": "instrument-web/reactive.html",
    "/instrument-web/reactive-app.mjs": "instrument-web/reactive-app.mjs",
    "/instrument-web/reactive.css": "instrument-web/reactive.css",
    "/instrument-web/field.mjs": "instrument-web/field.mjs",
    "/instrument-web/reactive-fields.mjs": "instrument-web/reactive-fields.mjs",
    "/instrument-web/reactive-modulation.mjs": "instrument-web/reactive-modulation.mjs",
    "/instrument-web/reactive-document.mjs": "instrument-web/reactive-document.mjs",
    "/instrument-web/reactive-presentation.mjs": "instrument-web/reactive-presentation.mjs",
    "/instrument-v1.json": "instrument-v1.json",
    "/instrument-v2.json": "instrument-v2.json",
    "/examples/recorded-modulation-v1.json": "examples/recorded-modulation-v1.json",
    "/examples/self-cpu-recording-v1.json": "examples/self-cpu-recording-v1.json",
    "/browser-legacy/web/": "browser-legacy/web/index.html",
    "/browser-legacy/web/index.html": "browser-legacy/web/index.html",
    "/browser-legacy/web/plasma-browser.js": "browser-legacy/web/plasma-browser.js",
    "/browser-legacy/web/plasma-worker.js": "browser-legacy/web/plasma-worker.js",
    "/browser-legacy/web/plasma-colourway.mjs": "browser-legacy/web/plasma-colourway.mjs",
    "/browser-legacy/web/plasma-lut-editor.mjs": "browser-legacy/web/plasma-lut-editor.mjs",
    "/browser-legacy/web/og.png": "browser-legacy/web/og.png",
    "/browser-legacy/plasma.py": "browser-legacy/plasma.py",
    "/browser-legacy/plasma_config_gen.py": "browser-legacy/plasma_config_gen.py",
    "/browser-legacy/plasma.conf.example": "browser-legacy/plasma.conf.example",
}
_MIME = {".html": "text/html; charset=utf-8", ".mjs": "text/javascript; charset=utf-8",
         ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".json": "application/json; charset=utf-8", ".png": "image/png",
         ".py": "text/plain; charset=utf-8", ".example": "text/plain; charset=utf-8"}


def _encode_catalogue_override(catalogue):
    """Take a bounded immutable snapshot of one explicitly supplied document."""
    from reactive_document import MAX_DOCUMENT_BYTES, parse_document
    if not isinstance(catalogue, dict):
        raise ValueError("catalogue override must be an instrument document")
    chunks, size = [], 0
    encoder = json.JSONEncoder(ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    try:
        for chunk in encoder.iterencode(catalogue):
            size += len(chunk)  # ensure_ascii makes character and byte counts equal.
            if size > MAX_DOCUMENT_BYTES:
                raise ValueError("catalogue override exceeds 1,000,000 bytes")
            chunks.append(chunk)
    except (TypeError, RecursionError) as error:
        raise ValueError("catalogue override is not bounded JSON") from error
    encoded = "".join(chunks).encode("ascii")
    # Parsing validates an independent snapshot; caller mutations cannot change it.
    parse_document(encoded)
    return encoded


class ProtocolError(ValueError):
    def __init__(self, status, code):
        super().__init__(code)
        self.status, self.code = status, code


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _no_constant(_value):
    raise ValueError("non-finite JSON constant")


def decode_packet(raw):
    if not isinstance(raw, bytes) or len(raw) > MAX_BODY_BYTES:
        raise ProtocolError(413, "packet_too_large")
    try:
        packet = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object, parse_constant=_no_constant)
    except (ValueError, UnicodeError, RecursionError):
        raise ProtocolError(400, "invalid_json") from None
    validate_packet(packet)
    return packet


def validate_packet(packet):
    if not isinstance(packet, dict) or set(packet) != {"version", "sequence", "channels"}:
        raise ProtocolError(400, "invalid_packet_schema")
    if type(packet["version"]) is not int or packet["version"] != PROTOCOL_VERSION:
        raise ProtocolError(400, "unsupported_version")
    if type(packet["sequence"]) is not int or not 0 <= packet["sequence"] <= MAX_SEQUENCE:
        raise ProtocolError(400, "invalid_sequence")
    try:
        validate_channels(packet["channels"])
    except ValueError:
        raise ProtocolError(400, "invalid_channels") from None
    return packet


class ControlState:
    """One bounded snapshot; all acceptance decisions are atomic."""
    def __init__(self, expiry=DEFAULT_EXPIRY, clock=time.monotonic):
        if type(expiry) not in (int, float) or not math.isfinite(expiry) or not .1 <= expiry <= 10:
            raise ValueError("expiry must be between 0.1 and 10 seconds")
        self.expiry, self.clock = expiry, clock
        self._lock = threading.Lock()
        self._sequence, self._received, self._channels = -1, None, {}
        self._arrivals = deque(maxlen=MAX_PACKETS_PER_SECOND)
        self.accepted, self.rejected, self.rate_limited = 0, 0, 0

    def _now(self, now):
        now = self.clock() if now is None else now
        if type(now) not in (int, float) or not math.isfinite(now) or now < 0:
            raise ValueError("invalid monotonic time")
        return now

    def accept(self, packet, now=None):
        try:
            validate_packet(packet)
        except ProtocolError:
            with self._lock:
                self.rejected += 1
            raise
        now = self._now(now)
        with self._lock:
            if self._received is not None and now < self._received:
                self.rejected += 1
                raise ProtocolError(409, "clock_rewound")
            if packet["sequence"] <= self._sequence:
                self.rejected += 1
                raise ProtocolError(409, "out_of_order")
            while self._arrivals and now - self._arrivals[0] >= 1:
                self._arrivals.popleft()
            if len(self._arrivals) >= MAX_PACKETS_PER_SECOND:
                self.rejected += 1
                self.rate_limited += 1
                raise ProtocolError(429, "rate_limited")
            self._arrivals.append(now)
            self._sequence, self._received = packet["sequence"], now
            self._channels = dict(packet["channels"])
            self.accepted += 1
        return {"version": PROTOCOL_VERSION, "accepted": True, "sequence": packet["sequence"]}

    def status(self, now=None):
        now = self._now(now)
        with self._lock:
            age = None if self._received is None else max(0, now - self._received)
            stale = age is None or age >= self.expiry
            return {"version": PROTOCOL_VERSION, "sequence": self._sequence,
                    "age_ms": None if age is None else round(age * 1000, 3), "stale": stale,
                    "channels": {} if stale else dict(self._channels), "accepted": self.accepted,
                    "rejected": self.rejected, "rate_limited": self.rate_limited}

    def snapshot(self, now=None):
        return self.status(now)["channels"]


class _BoundedHTTPServer(HTTPServer):
    allow_reuse_address = True
    request_queue_size = 4

    def get_request(self):
        sock, address = super().get_request()
        sock.settimeout(1.0)
        return sock, address


class ControlServer:
    """Loopback-only server. Construct/start explicitly; control is off by default.

    snapshot() returns current channels or an empty map when stale.
    status() adds diagnostics. static_root exposes only STATIC_FILES.
    A single bounded worker avoids unbounded request threads.
    """
    def __init__(self, host="127.0.0.1", port=0, token=None, *, control_enabled=False,
                 static_root=None, expiry=DEFAULT_EXPIRY, clock=time.monotonic,
                 allowed_origins=(), catalogue=None):
        if host != "127.0.0.1":
            raise ValueError("control binds only to 127.0.0.1")
        if type(port) is not int or not 0 <= port <= 65535:
            raise ValueError("invalid control port")
        if type(control_enabled) is not bool:
            raise ValueError("invalid control enable flag")
        if token is None:
            token = secrets.token_urlsafe(24)
        if not isinstance(token, str) or not 24 <= len(token) <= 128 or not all(c.isascii() and (c.isalnum() or c in "-_") for c in token):
            raise ValueError("token must contain 24-128 ASCII letters, digits, '-' or '_'")
        if not isinstance(allowed_origins, (list, tuple)) or len(allowed_origins) > 4:
            raise ValueError("invalid origin allowlist")
        origins = set()
        for origin in allowed_origins:
            if not isinstance(origin, str):
                raise ValueError("invalid origin")
            parsed = urlsplit(origin)
            if (parsed.scheme != "http" or parsed.hostname not in ("localhost", "127.0.0.1")
                    or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment
                    or parsed.port is None):
                raise ValueError("allowed origins must be explicit HTTP loopback origins")
            origins.add(origin)
        self.host, self.port, self.token = host, port, token
        self.control_enabled = control_enabled
        self.static_root = None if static_root is None else Path(static_root).resolve(strict=True)
        if self.static_root is not None and not self.static_root.is_dir():
            raise ValueError("static root is not a directory")
        self.allowed_origins = origins
        self._catalogue = None if catalogue is None else _encode_catalogue_override(catalogue)
        self.state = ControlState(expiry, clock)
        self._server, self._thread = None, None

    @property
    def url(self):
        return "http://127.0.0.1:" + str(self.port)

    def snapshot(self, now=None):
        return self.state.snapshot(now) if self.control_enabled else {}

    def status(self, now=None):
        result = self.state.status(now)
        result["control_enabled"] = self.control_enabled
        return result

    def start(self):
        if self._server is not None:
            return self
        owner = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "PlasmaTermLoopback/1"
            sys_version = ""

            def log_message(self, _format, *_args):
                # Tokens and untrusted URLs never enter stdout/stderr logs.
                pass

            def _reply(self, status, body, mime="application/json; charset=utf-8", location=None):
                if isinstance(body, dict):
                    body = json.dumps(body, separators=(",", ":"), allow_nan=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Cross-Origin-Resource-Policy", "same-origin")
                self.send_header("Connection", "close")
                if location is not None:
                    self.send_header("Location", location)
                origin = self.headers.get("Origin")
                if origin and origin in owner.allowed_origins:
                    self.send_header("Access-Control-Allow-Origin", origin)
                    self.send_header("Vary", "Origin")
                if self.command == "OPTIONS" and status == 204:
                    self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                    self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
                    self.send_header("Access-Control-Max-Age", "60")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)
                self.close_connection = True

            def _error(self, status, code):
                self._reply(status, {"version": PROTOCOL_VERSION, "error": code})

            def _guard(self, authenticate=False):
                hosts = self.headers.get_all("Host", [])
                valid_hosts = {"127.0.0.1:" + str(owner.port), "localhost:" + str(owner.port)}
                if len(hosts) != 1 or hosts[0].lower() not in valid_hosts:
                    self._error(403, "invalid_host")
                    return False
                origins = self.headers.get_all("Origin", [])
                valid_origins = {"http://" + host for host in valid_hosts} | owner.allowed_origins
                if len(origins) > 1 or origins and origins[0] not in valid_origins:
                    self._error(403, "invalid_origin")
                    return False
                if authenticate:
                    auth = self.headers.get_all("Authorization", [])
                    expected = "Bearer " + owner.token
                    if len(auth) != 1 or not hmac.compare_digest(auth[0].encode("utf-8"), expected.encode("ascii")):
                        self._error(401, "unauthorized")
                        return False
                return True

            def do_GET(self):
                if not self._guard():
                    return
                try:
                    parsed = urlsplit(self.path)
                except ValueError:
                    self._error(400, "invalid_path")
                    return
                if parsed.scheme or parsed.netloc or parsed.fragment:
                    self._error(400, "invalid_path")
                    return
                if parsed.path == "/" and owner.static_root is not None:
                    # Relative stylesheet/module URLs require the canonical directory.
                    target = "/instrument-web/reactive.html"
                    if parsed.query:
                        target += "?" + parsed.query
                    self._reply(307, b"", location=target)
                    return
                if parsed.path in ("/v1/status", "/v1/signals"):
                    if parsed.query:
                        self._error(400, "query_not_supported")
                    elif self._guard(authenticate=True):
                        self._reply(200, owner.status())
                    return
                if parsed.path == "/instrument-v2.json" and owner._catalogue is not None:
                    self._reply(200, owner._catalogue)
                    return
                relative = STATIC_FILES.get(parsed.path)
                if owner.static_root is None or relative is None:
                    self._error(404, "not_found")
                    return
                candidate = owner.static_root / relative
                current = owner.static_root
                for part in Path(relative).parts:
                    current = current / part
                    if current.is_symlink():
                        self._error(404, "not_found")
                        return
                try:
                    resolved = candidate.resolve(strict=True)
                    resolved.relative_to(owner.static_root)
                    if not resolved.is_file() or resolved.stat().st_size > 2_000_000:
                        raise OSError("not an allowed file")
                    body = resolved.read_bytes()
                except (OSError, ValueError):
                    self._error(404, "not_found")
                    return
                self._reply(200, body, _MIME.get(candidate.suffix, "application/octet-stream"))

            def do_HEAD(self):
                self.do_GET()

            def do_OPTIONS(self):
                if not self._guard():
                    return
                if self.path not in ("/v1/control", "/v1/status", "/v1/signals"):
                    self._error(404, "not_found")
                else:
                    self._reply(204, b"")

            def do_POST(self):
                if not self._guard(authenticate=True):
                    return
                if self.path != "/v1/control":
                    self._error(404, "not_found")
                    return
                if not owner.control_enabled:
                    self._error(403, "control_disabled")
                    return
                if self.headers.get("Transfer-Encoding") is not None:
                    self._error(400, "chunked_not_supported")
                    return
                content_types = self.headers.get_all("Content-Type", [])
                if len(content_types) != 1 or content_types[0].split(";", 1)[0].strip().lower() != "application/json":
                    self._error(415, "json_required")
                    return
                lengths = self.headers.get_all("Content-Length", [])
                if len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdigit():
                    self._error(411, "content_length_required")
                    return
                # Bound decimal parsing before int(), including hostile headers.
                if len(lengths[0]) > 5:
                    self._error(413, "packet_too_large")
                    return
                length = int(lengths[0])
                if length > MAX_BODY_BYTES:
                    self._error(413, "packet_too_large")
                    return
                try:
                    raw = self.rfile.read(length)
                    if len(raw) != length:
                        raise ProtocolError(400, "incomplete_packet")
                    packet = decode_packet(raw)
                    result = owner.state.accept(packet)
                except (TimeoutError, OSError):
                    self._error(408, "request_timeout")
                    return
                except ProtocolError as error:
                    self._error(error.status, error.code)
                    return
                self._reply(200, result)

        self._server = _BoundedHTTPServer((self.host, self.port), Handler)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever,
                                        kwargs={"poll_interval": .05}, name="plasmaterm-loopback", daemon=True)
        self._thread.start()
        return self

    def close(self):
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._thread.join(timeout=2)
            self._server, self._thread = None, None

    def __enter__(self):
        return self.start()

    def __exit__(self, *_args):
        self.close()
