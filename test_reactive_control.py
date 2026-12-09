"""Exercise the actual loopback HTTP receiver and its admission boundaries."""
import http.client
import json
import socket
import tempfile
from pathlib import Path
import unittest

from reactive_control import ControlServer, ControlState, ProtocolError, decode_packet, MAX_BODY_BYTES

TOKEN = "plasmaterm-test-token-without-secrets"


def packet(sequence=0, **channels):
    return dict(version=1, sequence=sequence, channels=channels or {"energy": .5})


class ControlStateTests(unittest.TestCase):
    def test_atomic_latest_snapshot_ordering_and_expiry(self):
        state = ControlState(clock=lambda: 10)
        self.assertTrue(state.status()["stale"])
        state.accept(packet(4, energy=.8), now=10)
        with self.assertRaises(ProtocolError) as caught:
            state.accept(packet(3, energy=-1), now=10.1)
        self.assertEqual(caught.exception.code, "out_of_order")
        self.assertEqual(state.snapshot(now=11.999), {"energy": .8})
        self.assertEqual(state.snapshot(now=12), {})
        self.assertEqual(state.status(now=12)["sequence"], 4)
        state.accept(packet(5, kick=1), now=12.1)
        self.assertEqual(state.snapshot(now=12.2), {"kick": 1})
        snapshot = state.snapshot(now=12.3)
        snapshot["kick"] = -1
        self.assertEqual(state.snapshot(now=12.3), {"kick": 1})

    def test_bounded_rate_limit_does_not_consume_sequence(self):
        state = ControlState()
        for i in range(60):
            state.accept(packet(i), now=1)
        with self.assertRaises(ProtocolError) as caught:
            state.accept(packet(60), now=1.1)
        self.assertEqual(caught.exception.status, 429)
        self.assertEqual(state.status(now=1.1)["sequence"], 59)
        self.assertLessEqual(len(state._arrivals), 60)
        state.accept(packet(60), now=2)
        self.assertEqual(state.status(now=2)["accepted"], 61)

    def test_strict_json_and_values(self):
        invalid = [b'{"version":1,"version":1,"sequence":0,"channels":{}}',
                   b'{"version":1,"sequence":0,"channels":{"energy":NaN}}',
                   b'{"version":1,"sequence":0,"channels":{"energy":Infinity}}',
                   b'\xff', b'[]', b'{' * 1500]
        for value in invalid:
            with self.assertRaises(ProtocolError):
                decode_packet(value)
        for key, value in [("version", 2), ("version", True), ("sequence", True),
                           ("sequence", -1), ("sequence", 2**53), ("channels", {"energy": True}),
                           ("channels", {"energy": float("inf")}), ("channels", {"energy": 2}),
                           ("channels", {"__proto__": 0}), ("channels", {str(i): 0 for i in range(17)})]:
            p = packet()
            p[key] = value
            with self.assertRaises(ProtocolError):
                ControlState().accept(p)
        with self.assertRaises(ProtocolError) as caught:
            decode_packet(b" " * (MAX_BODY_BYTES + 1))
        self.assertEqual(caught.exception.status, 413)


class ControlHTTPTests(unittest.TestCase):
    def setUp(self):
        self.server = ControlServer(token=TOKEN, control_enabled=True).start()

    def tearDown(self):
        self.server.close()

    def request(self, method="GET", path="/v1/signals", body=None, headers=None, auth=True):
        request_headers = {"Authorization": "Bearer " + TOKEN} if auth else {}
        if body is not None and not isinstance(body, (bytes, str)):
            body = json.dumps(body)
            request_headers["Content-Type"] = "application/json"
        request_headers.update(headers or {})
        connection = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=3)
        try:
            connection.request(method, path, body, request_headers)
            response = connection.getresponse()
            data = response.read()
            return response.status, dict(response.getheaders()), data
        finally:
            connection.close()

    def test_real_http_round_trip_and_replay_refusal(self):
        status, _, body = self.request("POST", "/v1/control", packet(0, energy=.75, kick=-.1))
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["sequence"], 0)
        status, headers, body = self.request()
        data = json.loads(body)
        self.assertEqual(status, 200)
        self.assertEqual(data["channels"], {"energy": .75, "kick": -.1})
        self.assertFalse(data["stale"])
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertNotIn("Access-Control-Allow-Origin", headers)
        self.assertEqual(self.request("POST", "/v1/control", packet(0))[0], 409)
        self.assertEqual(self.server.snapshot(), {"energy": .75, "kick": -.1})

    def test_authentication_host_origin_and_query_refusal(self):
        self.assertEqual(self.request(auth=False)[0], 401)
        self.assertEqual(self.request(headers={"Authorization": "Bearer wrong"})[0], 401)
        for host in ("attacker.invalid", "127.0.0.1:1", "localhost.attacker.invalid"):
            self.assertEqual(self.request(headers={"Host": host})[0], 403)
        for origin in ("null", "https://attacker.invalid", "http://127.0.0.1:1", self.server.url + "/"):
            self.assertEqual(self.request(headers={"Origin": origin})[0], 403)
        self.assertEqual(self.request(headers={"Origin": self.server.url})[0], 200)
        self.assertEqual(self.request(path="/v1/signals?token=" + TOKEN)[0], 400)
        self.assertEqual(self.request("POST", "/v1/control", packet(), auth=False)[0], 401)
        self.assertEqual(self.server.status()["sequence"], -1)

    def test_disabled_by_default_and_no_start_side_effect(self):
        server = ControlServer(token=TOKEN)
        self.assertIsNone(server._server)
        self.server.close()
        self.server = server.start()
        self.assertEqual(self.request("POST", "/v1/control", packet())[0], 403)
        self.assertEqual(self.server.snapshot(), {})
        self.assertFalse(json.loads(self.request()[2])["control_enabled"])

    def test_http_size_type_encoding_and_unknown_route_refusal(self):
        self.assertEqual(self.request("POST", "/v1/control", "{}", {"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.request("POST", "/v1/control", "{}", {"Content-Type": "application/json", "Content-Length": str(MAX_BODY_BYTES + 1)})[0], 413)
        self.assertEqual(self.request("POST", "/v1/control", "{}", {"Content-Type": "application/json", "Content-Length": "9" * 5000})[0], 413)
        self.assertEqual(self.request("POST", "/v1/control", "{}", {"Content-Type": "application/json", "Transfer-Encoding": "chunked"})[0], 400)
        self.assertEqual(self.request("POST", "/v1/control", b"\xff", {"Content-Type": "application/json"})[0], 400)
        self.assertEqual(self.request("POST", "/v1/control", '{"version":1,"sequence":0,"channels":{"energy":NaN}}', {"Content-Type": "application/json"})[0], 400)
        self.assertEqual(self.request("POST", "/execute", packet())[0], 404)
        self.assertEqual(self.request(path="/README.md")[0], 404)
        self.assertEqual(self.request(path="/%2e%2e/.git/config")[0], 404)

    def test_invalid_absolute_request_target_is_gracefully_refused(self):
        # http.client refuses this URL before sending; exercise the wire parser.
        raw = ("GET http://[ HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nConnection: close\r\n\r\n" % self.server.port).encode()
        with socket.create_connection(("127.0.0.1", self.server.port), timeout=3) as connection:
            connection.sendall(raw)
            chunks = []
            while True:
                chunk = connection.recv(2048)
                if not chunk:
                    break
                chunks.append(chunk)
        response = b"".join(chunks)
        self.assertIn(b" 400 ", response.split(b"\r\n")[0])

    def test_duplicate_headers_are_not_accepted(self):
        body = json.dumps(packet()).encode()
        raw = ("POST /v1/control HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nHost: attacker.invalid\r\nAuthorization: Bearer %s\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n" % (self.server.port, TOKEN, len(body))).encode() + body
        with socket.create_connection(("127.0.0.1", self.server.port), timeout=3) as connection:
            connection.sendall(raw)
            chunks = []
            while True:
                chunk = connection.recv(2048)
                if not chunk:
                    break
                chunks.append(chunk)
            response = b"".join(chunks)
        self.assertIn(b" 403 ", response.split(b"\r\n")[0])
        self.assertEqual(self.server.snapshot(), {})

    def test_static_files_are_enumerated_and_symlinks_are_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "instrument-web").mkdir()
            (root / "instrument-web" / "reactive.html").write_text("<!doctype html><title>fixture</title>")
            (root / "README.md").write_text("private fixture")
            self.server.close()
            self.server = ControlServer(token=TOKEN, static_root=root).start()
            status, headers, body = self.request(path="/instrument-web/reactive.html", auth=False)
            self.assertEqual(status, 200)
            self.assertTrue(headers["Content-Type"].startswith("text/html"))
            self.assertIn(b"fixture", body)
            for path in ("/README.md", "/instrument-web/../README.md", "/.git/config", "/instrument-web"):
                self.assertEqual(self.request(path=path, auth=False)[0], 404)
            try:
                (root / "instrument-v2.json").symlink_to(root / "README.md")
            except OSError:
                return
            self.assertEqual(self.request(path="/instrument-v2.json", auth=False)[0], 404)

    def test_bare_origin_redirect_preserves_bootstrap_and_relative_assets(self):
        from urllib.parse import urljoin
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "instrument-web").mkdir()
            (root / "instrument-web" / "reactive.html").write_text(
                '<!doctype html><link rel="stylesheet" href="./reactive.css">'
                '<script type="module" src="./reactive-app.mjs"></script>')
            (root / "instrument-web" / "reactive.css").write_text("body {color: white}")
            (root / "instrument-web" / "reactive-app.mjs").write_text("export const ready = true;")
            self.server.close()
            self.server = ControlServer(token=TOKEN, static_root=root).start()
            for path in ("/", "/?scene=19&demo=synthetic"):
                status, headers, body = self.request(path=path, auth=False)
                self.assertEqual(status, 307)
                self.assertEqual(headers["Location"], "/instrument-web/reactive.html" + path[1:])
                self.assertEqual(headers["Cache-Control"], "no-store")
                self.assertEqual(body, b"")
                self.assertEqual(self.request(path=headers["Location"], auth=False)[0], 200)
                for relative in ("./reactive.css", "./reactive-app.mjs"):
                    self.assertEqual(self.request(path=urljoin(headers["Location"], relative), auth=False)[0], 200)
            self.assertEqual(self.request("HEAD", "/", auth=False)[0], 307)
            self.assertEqual(self.request(path="/", headers={"Origin": "https://attacker.invalid"}, auth=False)[0], 403)
            self.assertFalse(self.server.status()["control_enabled"])

    def test_explicit_loopback_origin_is_only_cors_exception(self):
        self.server.close()
        origin = "http://127.0.0.1:8765"
        self.server = ControlServer(token=TOKEN, control_enabled=True, allowed_origins=[origin]).start()
        status, headers, _ = self.request(headers={"Origin": origin})
        self.assertEqual(status, 200)
        self.assertEqual(headers["Access-Control-Allow-Origin"], origin)
        self.assertNotEqual(headers["Access-Control-Allow-Origin"], "*")
        self.assertEqual(self.request("OPTIONS", "/v1/control", headers={"Origin": origin}, auth=False)[0], 204)


    def test_custom_catalogue_override_is_bounded_copied_and_one_asset_only(self):
        from reactive_document import load_document
        from plasma_instrument import ROOT
        catalogue = load_document(ROOT / "instrument-v1.json")
        catalogue["scenes"][0]["name"] = "Custom override"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "instrument-v1.json").write_text('{"bundled":"unchanged"}')
            (root / "README.md").write_text("not served")
            self.server.close()
            self.server = ControlServer(token=TOKEN, static_root=root, catalogue=catalogue).start()
            catalogue["scenes"][0]["name"] = "Caller changed this later"
            status, _, body = self.request(path="/instrument-v2.json", auth=False)
            self.assertEqual(status, 200)
            served = json.loads(body)
            self.assertEqual(served["version"], 1)
            self.assertEqual(served["scenes"][0]["name"], "Custom override")
            self.assertEqual(json.loads(self.request(path="/instrument-v1.json", auth=False)[2]), {"bundled": "unchanged"})
            self.assertEqual(self.request(path="/README.md", auth=False)[0], 404)
            self.assertEqual(self.request(path="/custom.json", auth=False)[0], 404)
            self.assertEqual(self.request(path="/../instrument-v2.json", auth=False)[0], 404)
        with self.assertRaises(ValueError):
            ControlServer(catalogue={"version": 9})
        with self.assertRaisesRegex(ValueError, "exceeds"):
            ControlServer(catalogue={"too_large": "x" * 1_000_001})
        v2 = load_document()
        v2["scenes"][0]["name"] = "Custom v2"
        self.server.close()
        self.server = ControlServer(token=TOKEN, catalogue=v2).start()
        status, _, body = self.request(path="/instrument-v2.json", auth=False)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["scenes"][0]["name"], "Custom v2")

    def test_bind_scope_tokens_and_origins(self):
        for kwargs in (dict(host="0.0.0.0"), dict(host="::"), dict(token="short"), dict(port=True),
                       dict(allowed_origins=["https://example.com"]), dict(allowed_origins=["http://user:pass@127.0.0.1:80"]),
                       dict(allowed_origins=["http://127.0.0.1:80/path"])):
            with self.assertRaises(ValueError):
                ControlServer(**kwargs)


if __name__ == "__main__":
    unittest.main()
