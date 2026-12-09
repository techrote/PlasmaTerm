"""Standalone example for a future native DashMinimix control sender.

No DashMinimix files are imported or modified. Running this example explicitly
sends synthetic channels to an already enabled PlasmaTerm loopback receiver.
Replace only the three normalized input values with approved mixer envelopes.
"""
import argparse
import getpass
import json
import math
import re
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, ProxyHandler, build_opener


class PlasmaTermControls:
    def __init__(self, origin, token):
        parsed = urlsplit(origin)
        if (parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or parsed.port is None
                or parsed.username or parsed.password or parsed.path not in ("", "/")
                or parsed.query or parsed.fragment):
            raise ValueError("Use an explicit http://127.0.0.1:PORT origin")
        if not isinstance(token, str) or re.fullmatch(r"[A-Za-z0-9_-]{24,128}", token) is None:
            raise ValueError("Use the receiver's per-run bearer token")
        self.origin = "http://127.0.0.1:" + str(parsed.port)
        self.token = token
        self.http = build_opener(ProxyHandler({}))
        status = self._request("/v1/status")
        if status.get("version") != 1 or not status.get("control_enabled"):
            raise ValueError("PlasmaTerm control is not enabled")
        sequence = status.get("sequence")
        if type(sequence) is not int or not -1 <= sequence < 2**53 - 1:
            raise ValueError("Receiver sequence is invalid or exhausted")
        self.sequence = sequence + 1

    def _request(self, path, packet=None):
        data = None if packet is None else json.dumps(packet, allow_nan=False, separators=(",", ":")).encode("utf-8")
        headers = {"Authorization": "Bearer " + self.token}
        if data is not None:
            if len(data) > 8192:
                raise ValueError("Packet exceeds 8192 bytes")
            headers["Content-Type"] = "application/json"
        request = Request(self.origin + path, data=data, headers=headers,
                          method="GET" if packet is None else "POST")
        with self.http.open(request, timeout=1) as response:
            body = response.read(8193)
        if len(body) > 8192:
            raise ValueError("Unexpectedly large response")
        return json.loads(body)

    def send(self, channels):
        """Send one complete latest snapshot. The caller chooses the update rate."""
        if not isinstance(channels, dict) or len(channels) > 16:
            raise ValueError("Use at most 16 channels")
        for name, value in channels.items():
            if not isinstance(name, str) or re.fullmatch(r"[a-z][a-z0-9_.-]{0,47}", name) is None or name in ("constructor", "prototype"):
                raise ValueError("Invalid channel name")
            if type(value) not in (int, float) or not math.isfinite(value) or not -1 <= value <= 1:
                raise ValueError("Channels must be finite numbers in [-1,1]")
        if type(self.sequence) is not int or not 0 <= self.sequence <= 2**53 - 1:
            raise ValueError("Sequence exhausted or invalid")
        response = self._request("/v1/control", {"version": 1, "sequence": self.sequence, "channels": channels})
        if response != {"version": 1, "accepted": True, "sequence": self.sequence}:
            raise ValueError("Receiver did not acknowledge the submitted snapshot")
        self.sequence += 1
        return response


def mixer_channels(normalized_rms, onset_envelope, pan):
    """Explicit mapping: two unipolar envelopes become bipolar visual controls."""
    for value in (normalized_rms, onset_envelope, pan):
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError("Mixer input must be finite")
    return {"energy": 2 * max(0, min(1, normalized_rms)) - 1,
            "kick": 2 * max(0, min(1, onset_envelope)) - 1,
            "tilt": max(-1, min(1, pan))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", default="http://127.0.0.1:8765")
    parser.add_argument("--seconds", type=float, default=6)
    args = parser.parse_args()
    if not math.isfinite(args.seconds) or not .1 <= args.seconds <= 60:
        parser.error("seconds must be 0.1..60")
    token = getpass.getpass("PlasmaTerm per-run control token: ")
    client = PlasmaTermControls(args.origin, token)
    start, next_tick = time.monotonic(), time.monotonic()
    sent = 0
    while time.monotonic() - start < args.seconds:
        t = time.monotonic() - start
        # Explicitly synthetic stand-ins, not captured audio.
        channels = mixer_channels(.5 + .4 * math.sin(t), math.exp(-10 * ((1.5 * t) % 1)), .7 * math.sin(t / 3))
        try:
            client.send(channels)
        except HTTPError as error:
            # Stop on conflicts/authentication errors; do not seize another stream.
            raise SystemExit("Receiver refused a packet (HTTP %d). Stop and inspect the receiver status." % error.code) from None
        sent += 1
        next_tick += .05  # 20 Hz; no queue of historical snapshots.
        delay = next_tick - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        else:
            next_tick = time.monotonic()
    print("Sent %d explicitly synthetic packets. Receiver falls back after expiry." % sent)


if __name__ == "__main__":
    main()
