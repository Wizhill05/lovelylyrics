#!/usr/bin/env python3
"""Tests for helper/lovelylyrics/server.py (+ ws.py), end to end over real sockets.

Run:  python3 -m unittest tests/test_helper.py -v

Two halves:
  * SecurityTests run anywhere: the helper is started with --bridge /bin/false
    (no D-Bus needed) and probed with raw sockets.
  * IntegrationTests run inside a private D-Bus session (see PrivateBus at the
    bottom, copied from tests/ref/test_bridge.py): the real lyricBridge is
    built once and a pretend MPRIS player (tests/ref/fake_player.py, extended
    in a temp copy with a Previous method, which the original lacks) plays a
    song whose lyrics are a made-up .lrc file next to a dummy .mp3, so the
    lyrics lookup never touches the network.

Everything runs against a helper subprocess on 127.0.0.1:<free port> with
XDG_CACHE_HOME / XDG_DATA_HOME pointing at temp dirs.
"""
import base64
import hashlib
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HELPER = str(ROOT / "helper" / "lovelylyrics-helper")
FAKE_PLAYER = ROOT / "tests" / "ref" / "fake_player.py"
PRIVATE = "LL_HELPER_PRIVATE_BUS"

INDEX_HTML = "<!doctype html><title>lovelylyrics test</title><p>test index page</p>\n"
SECRET = "OUTSIDE-WEB-SECRET-DO-NOT-SERVE"
MADE_UP_LRC = "[00:01.00]First made up line\n[00:03.00]Second invented words\n"
GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def ipv6_loopback_available():
    try:
        s = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
        try:
            s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            s.bind(("::1", 0))
        finally:
            s.close()
        return True
    except (OSError, AttributeError):
        return False


# A minimal stand-in for lyricBridge: connects back to /bridge/<key> (handed to it as
# argv[1]), reports itself, then sends one tick whose embedded lyrics (info.text, the
# xesam:asText path) contain a lone surrogate. json.dumps escapes it as \ud800 on the
# wire, which the helper's json.loads turns back into a surrogate character.
FAKE_BRIDGE_SCRIPT = r'''#!/usr/bin/env python3
import base64
import json
import os
import socket
import struct
import sys
import urllib.parse

url = urllib.parse.urlsplit(sys.argv[1])
key = url.path.rsplit("/", 1)[-1]
sock = socket.create_connection((url.hostname, url.port), timeout=10)
wskey = base64.b64encode(b"0123456789abcdef").decode()
sock.sendall(
    f"GET {url.path} HTTP/1.1\r\nHost: {url.netloc}\r\nUpgrade: websocket\r\n"
    f"Connection: Upgrade\r\nSec-WebSocket-Key: {wskey}\r\nSec-WebSocket-Version: 13\r\n\r\n".encode("latin-1"))
head = b""
while not head.endswith(b"\r\n\r\n"):
    chunk = sock.recv(1)
    if not chunk:
        break
    head += chunk
assert b" 101 " in head.split(b"\r\n")[0] + b" ", head


def send_text(text):
    payload = text.encode("utf-8")
    n = len(payload)
    if n < 126:
        hdr = struct.pack("!BB", 0x81, 0x80 | n)
    elif n <= 0xFFFF:
        hdr = struct.pack("!BBH", 0x81, 0x80 | 126, n)
    else:
        hdr = struct.pack("!BBQ", 0x81, 0x80 | 127, n)
    mask = os.urandom(4)
    body = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
    sock.sendall(hdr + mask + body)


def send_json(obj):
    send_text(json.dumps(obj))


send_json({"type": "pid", "key": f"bridge/{key}"})
bad = chr(0xD800)
send_json({
    "type": "tick", "id": "bad-surrogate-1", "player": "org.mpris.MediaPlayer2.fake",
    "info": {
        "status": "Playing", "position": 0, "length": 200000000,
        "title": "Bad Title", "artist": "Bad Artist", "artists": ["Bad Artist"],
        "album": "", "cover": "", "url": "",
        "text": "[00:01.00]Bad " + bad + " line\n[00:02.00]Second line\n[00:03.00]Third line\n",
    },
})
sock.settimeout(1)
try:
    while sock.recv(4096):
        pass
except OSError:
    pass
'''


def parse_head(data):
    """(status, {lower-name: value}, body) from a raw HTTP response."""
    head, _, body = data.partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    status = int(lines[0].split(" ")[1]) if len(lines[0].split(" ")) > 1 else 0
    headers = {}
    for line in lines[1:]:
        name, _, value = line.partition(":")
        if name.strip():
            headers[name.strip().lower()] = value.strip()
    return status, headers, body


def build_request(port, path="/", host=None, headers=(), method="GET"):
    lines = [f"{method} {path} HTTP/1.1", f"Host: {host or f'127.0.0.1:{port}'}"]
    lines += [f"{k}: {v}" for k, v in headers]
    lines += ["Connection: close", "", ""]
    return "\r\n".join(lines).encode("latin-1")


def raw_request(port, request, timeout=5.0, address="127.0.0.1"):
    """Send raw bytes, read until the server closes. Returns (status, headers, body, raw)."""
    sock = socket.create_connection((address, port), timeout=timeout)
    try:
        sock.settimeout(timeout)
        sock.sendall(request)
        data = b""
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            data += chunk
    finally:
        sock.close()
    status, headers, body = parse_head(data)
    return status, headers, body, data


def ws_handshake_headers(port, path="/ws", origin=None, host=None, extra=()):
    return build_request(port, path, host=host, headers=[
        *extra,
        ("Upgrade", "websocket"),
        ("Connection", "Upgrade"),
        ("Sec-WebSocket-Key", base64.b64encode(b"0123456789abcdef").decode()),
        ("Sec-WebSocket-Version", "13"),
        *([("Origin", origin)] if origin is not None else []),
    ])


class WSClient:
    """A tiny hand-written WebSocket client (masked frames, like a browser)."""

    def __init__(self, port, origin=None, host=None, path="/ws", address="127.0.0.1", extra=()):
        self.msgs = []
        self.cond = threading.Condition()
        self.closed = threading.Event()
        self.sock = socket.create_connection((address, port), timeout=10)
        req = ws_handshake_headers(port, path=path, origin=origin, host=host, extra=extra)
        self.sock.sendall(req)
        head = b""
        self.sock.settimeout(10)
        while not head.endswith(b"\r\n\r\n"):
            b = self.sock.recv(1)
            if not b:
                break
            head += b
            if len(head) > 65536:
                break
        self.status, self.headers, _ = parse_head(head)
        if self.status == 101:
            accept = base64.b64encode(
                hashlib.sha1(base64.b64encode(b"0123456789abcdef") + GUID).digest()).decode()
            assert self.headers.get("sec-websocket-accept") == accept, self.headers
            self.sock.settimeout(None)
            threading.Thread(target=self._read_loop, daemon=True).start()
        else:
            self.closed.set()

    # -- receiving -------------------------------------------------------
    def _exact(self, n):
        data = b""
        while len(data) < n:
            chunk = self.sock.recv(n - len(data))
            if not chunk:
                raise ConnectionError("eof")
            data += chunk
        return data

    def _read_loop(self):
        frags, kind = [], None
        try:
            while True:
                h = self._exact(2)
                fin, opcode = h[0] & 0x80, h[0] & 0x0F
                n = h[1] & 0x7F
                if n == 126:
                    n = struct.unpack("!H", self._exact(2))[0]
                elif n == 127:
                    n = struct.unpack("!Q", self._exact(8))[0]
                mask = self._exact(4) if h[1] & 0x80 else None
                data = self._exact(n) if n else b""
                if mask:
                    data = bytes(b ^ mask[i & 3] for i, b in enumerate(data))
                if opcode == 0x8:
                    code = struct.unpack("!H", data[:2])[0] if len(data) >= 2 else 1000
                    self._append({"_close": code})
                    break
                if opcode == 0x9:  # ping -> pong, masked like any client frame
                    self.send_frame(data, opcode=0xA)
                    continue
                if opcode == 0xA:
                    continue
                if opcode in (0x1, 0x2):
                    kind = opcode
                frags.append(data)
                if not fin:
                    continue
                payload, frags = b"".join(frags), []
                if kind == 0x1:
                    text = payload.decode("utf-8", "replace")
                    try:
                        self._append(json.loads(text))
                    except ValueError:
                        self._append({"_raw": text})
                kind = None
        except (OSError, ConnectionError, struct.error):
            pass
        finally:
            self.closed.set()
            with self.cond:
                self.cond.notify_all()

    def _append(self, msg):
        with self.cond:
            self.msgs.append(msg)
            self.cond.notify_all()

    # -- sending ---------------------------------------------------------
    def send_frame(self, payload, opcode=0x1, mask=True, fin=True):
        first = (0x80 if fin else 0) | opcode
        n = len(payload)
        masked_bit = 0x80 if mask else 0
        if n < 126:
            hdr = struct.pack("!BB", first, masked_bit | n)
        elif n <= 0xFFFF:
            hdr = struct.pack("!BBH", first, masked_bit | 126, n)
        else:
            hdr = struct.pack("!BBQ", first, masked_bit | 127, n)
        if mask:
            key = os.urandom(4)
            body = bytes(b ^ key[i & 3] for i, b in enumerate(payload))
            self.sock.sendall(hdr + key + body)
        else:
            self.sock.sendall(hdr + payload)

    def send_text(self, text):
        self.send_frame(text.encode("utf-8"))

    def send_json(self, obj):
        self.send_text(json.dumps(obj, separators=(",", ":")))

    # -- waiting ---------------------------------------------------------
    def mark(self):
        return len(self.msgs)

    def wait(self, pred, timeout=10.0, since=0):
        end = time.monotonic() + timeout
        with self.cond:
            while True:
                for i in range(since, len(self.msgs)):
                    if pred(self.msgs[i]):
                        return self.msgs[i]
                if self.closed.is_set():
                    raise AssertionError(
                        f"connection closed waiting; msgs since mark: {self.msgs[since:]!r}")
                left = end - time.monotonic()
                if left <= 0:
                    raise AssertionError(
                        f"timed out waiting; msgs since mark: {self.msgs[since:]!r}")
                self.cond.wait(min(left, 0.5))

    def wait_for_close(self, timeout=10.0):
        return self.closed.wait(timeout)

    def close(self):
        try:
            self.send_frame(struct.pack("!H", 1000), opcode=0x8)
        except OSError:
            pass
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


class HelperProcess:
    """The helper as a subprocess with temp web/lyrics/offsets and a free port."""

    def __init__(self, tmp, bridge, extra_args=()):
        self.tmp = Path(tmp)
        self.web = self.tmp / "web"
        self.web.mkdir(parents=True, exist_ok=True)
        (self.web / "index.html").write_text(INDEX_HTML, encoding="utf-8")
        self.lyrics_dir = self.tmp / "lyrics"
        self.lyrics_dir.mkdir(exist_ok=True)
        self.offsets_file = self.tmp / "offsets.json"
        self.port = free_port()
        self.origin = f"http://127.0.0.1:{self.port}"
        env = dict(os.environ)
        env["XDG_CACHE_HOME"] = str(self.tmp / "cache")
        env["XDG_DATA_HOME"] = str(self.tmp / "data")
        env["PYTHONUNBUFFERED"] = "1"
        self.log_lines = []
        self.proc = subprocess.Popen(
            [sys.executable, HELPER,
             "--port", str(self.port),
             "--no-save",
             "--config", str(self.tmp / "no-such-config.json"),
             "--bridge", bridge,
             "--web-dir", str(self.web),
             "--lyrics-dir", str(self.lyrics_dir),
             "--offsets-file", str(self.offsets_file), *extra_args],
            env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE, text=True)
        threading.Thread(target=self._read_log, daemon=True).start()
        self.wait_ready()

    def _read_log(self):
        try:
            for line in self.proc.stderr:
                self.log_lines.append(line.rstrip())
        except ValueError:
            pass

    def wait_ready(self, timeout=15.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.proc.poll() is not None:
                raise AssertionError(f"helper exited early ({self.proc.returncode}): "
                                     f"{self.log_lines[-8:]}")
            try:
                status, _, body, _ = raw_request(self.port, build_request(self.port, "/"))
                if status == 200 and b"test index page" in body:
                    return
            except OSError:
                pass
            time.sleep(0.05)
        raise AssertionError(f"helper did not come up; log: {self.log_lines[-8:]}")

    def get(self, path, host=None, headers=()):
        status, headers, body, _ = raw_request(
            self.port, build_request(self.port, path, host=host, headers=headers))
        return status, headers, body

    def connect_page(self, host=None, address="127.0.0.1"):
        return WSClient(self.port, origin=self.origin, host=host, address=address)

    def stop(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(5)
        try:
            self.proc.stderr.close()
        except Exception:
            pass


class SecurityTests(unittest.TestCase):
    """No D-Bus: the helper runs with a bridge that does nothing (/bin/false)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        # A secret sitting next to (not inside) the web dir, for traversal probes.
        Path(self.tmp.name, "secret.txt").write_text(SECRET, encoding="utf-8")
        self.helper = HelperProcess(self.tmp.name, bridge="/bin/false")
        self.addCleanup(self.helper.stop)
        self.port = self.helper.port

    def run_helper_expect_failure(self, port, extra_args=()):
        """Start a helper (same shape as HelperProcess) that must refuse to start.
        Returns (exit code, stderr text)."""
        tmp = Path(self.tmp.name)
        env = dict(os.environ)
        env["XDG_CACHE_HOME"] = str(tmp / "cache")
        env["XDG_DATA_HOME"] = str(tmp / "data")
        env["PYTHONUNBUFFERED"] = "1"
        proc = subprocess.Popen(
            [sys.executable, HELPER, "--port", str(port), "--no-save",
             "--config", str(tmp / "no-such-config.json"), "--bridge", "/bin/false",
             "--web-dir", str(tmp / "web"), "--lyrics-dir", str(tmp / "lyrics"),
             "--offsets-file", str(tmp / "offsets.json"), *extra_args],
            env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE, text=True)
        try:
            _, err = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            _, err = proc.communicate()
            self.fail(f"helper on port {port} started instead of refusing: {err!r}")
        return proc.returncode, err

    # 1. Origin allow-list on /ws ------------------------------------------------
    def test_ws_refused_origins(self):
        bad = [None, "https://evil.example", "null", f"http://127.0.0.1:{free_port()}",
               "http://localhost:1", "", "http://evil.example", "http://lyrics.example",
               "https://lyrics.example", f"http://[::1]:{self.port}"]
        for origin in bad:
            with self.subTest(origin=origin):
                status, _, body, raw = raw_request(
                    self.port, ws_handshake_headers(self.port, origin=origin))
                self.assertEqual(status, 403)
                self.assertNotIn(b"101", raw.split(b"\r\n")[0])
                self.assertNotIn(b"tick", body)

    def test_ws_accepted_origins(self):
        for origin in [self.helper.origin, f"http://localhost:{self.port}"]:
            with self.subTest(origin=origin):
                client = WSClient(self.port, origin=origin)
                try:
                    self.assertEqual(client.status, 101)
                    hello = client.wait(lambda m: m.get("type") == "hello")
                    self.assertEqual(hello["app"], "lovelylyrics")
                finally:
                    client.close()

    def test_allow_origin_option_removed(self):
        # There is no hosted copy and no configurable origin list any more:
        # --allow-origin is not a helper option.
        rc, err = self.run_helper_expect_failure(
            free_port(), extra_args=("--allow-origin", "https://lyrics.example"))
        self.assertNotEqual(rc, 0)
        self.assertIn("--allow-origin", err)

    # 1b. IPv6 loopback ---------------------------------------------------------------
    @unittest.skipUnless(ipv6_loopback_available(), "no IPv6 loopback on this machine")
    def test_ipv6_loopback_listener_and_ws_same_user(self):
        status, _, body, _ = raw_request(
            self.port, build_request(self.port, "/", host=f"localhost:{self.port}"),
            address="::1")
        self.assertEqual(status, 200)
        self.assertIn(b"test index page", body)
        # The same-user check over ::1 (via /proc/net/tcp6): allowed Origin succeeds.
        client = self.helper.connect_page(address="::1")
        try:
            self.assertEqual(client.status, 101)
            self.assertEqual(client.wait(lambda m: m.get("type") == "hello")["app"],
                             "lovelylyrics")
        finally:
            client.close()

    @unittest.skipUnless(ipv6_loopback_available(), "no IPv6 loopback on this machine")
    def test_helper_refuses_to_start_when_ipv6_loopback_taken(self):
        port = free_port()
        occupier = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
        try:
            occupier.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            occupier.bind(("::1", port))
            occupier.listen(1)
        except OSError as exc:
            occupier.close()
            self.skipTest(f"cannot occupy [::1]:{port}: {exc}")
        try:
            rc, err = self.run_helper_expect_failure(port)
        finally:
            occupier.close()
        self.assertNotEqual(rc, 0)
        self.assertIn("::1", err)

    # 2. Host check (DNS rebinding) ------------------------------------------------
    def test_bad_host_refused_on_static_ws_and_cover(self):
        for host in ["evil.example", f"127.0.0.1:{free_port()}", "localhost:1"]:
            for path in ["/", "/index.html", "/cover/whatever/1"]:
                with self.subTest(host=host, path=path):
                    status, _, _ = self.helper.get(path, host=host)
                    self.assertEqual(status, 403)
            with self.subTest(host=host, path="/ws"):
                status, _, _, raw = raw_request(self.port, ws_handshake_headers(
                    self.port, origin=self.helper.origin, host=host))
                self.assertEqual(status, 403)
                self.assertNotIn(b"101 Switching", raw)

    def test_duplicate_host_header_refused(self):
        for path in ["/", "/ws"]:
            with self.subTest(path=path):
                extra = []
                if path == "/ws":
                    extra = [("Upgrade: websocket"), ("Connection: Upgrade"),
                             ("Sec-WebSocket-Key: " + base64.b64encode(b"0123456789abcdef").decode()),
                             ("Sec-WebSocket-Version: 13"),
                             (f"Origin: {self.helper.origin}")]
                req = (f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
                       f"Host: 127.0.0.1:{self.port}\r\n" +
                       "".join(f"{h}\r\n" for h in extra) + "Connection: close\r\n\r\n")
                status, _, _, raw = raw_request(self.port, req.encode("latin-1"))
                # 400 exactly: refused as ambiguous when read, not by luck in the Host comparison.
                self.assertEqual(status, 400)
                self.assertNotIn(b"101 Switching", raw)

    # 3. A refused page learns nothing ---------------------------------------------
    def test_refused_page_receives_no_tick_or_lyrics(self):
        for origin, host in [("https://evil.example", None), (None, None),
                             (self.helper.origin, "evil.example")]:
            with self.subTest(origin=origin, host=host):
                status, _, body, _ = raw_request(self.port, ws_handshake_headers(
                    self.port, origin=origin, host=host))
                self.assertIn(status, (400, 403))
                for needle in (b'"tick"', b'"lyrics"', b"Made", b"title"):
                    self.assertNotIn(needle, body)

    # 4. /bridge/<key> --------------------------------------------------------------
    @unittest.skipUnless(sys.platform.startswith("linux"), "the C bridge (/bridge) runs on Linux only")
    def test_bridge_wrong_key_or_browser_origin_refused(self):
        cases = [
            ("/bridge/wrong-secret", None),
            ("/bridge/anything-at-all", self.helper.origin),
            ("/bridge/anything-at-all", "https://lyrics.example"),
            ("/bridge/", self.helper.origin),
        ]
        for path, origin in cases:
            with self.subTest(path=path, origin=origin):
                status, _, _, raw = raw_request(self.port, ws_handshake_headers(
                    self.port, path=path, origin=origin))
                self.assertEqual(status, 403)
                self.assertNotIn(b"101 Switching", raw)

    # 5. Static files: traversal, 404, security headers -----------------------------
    def test_static_traversal_never_escapes_web_dir(self):
        probes = ["/../secret.txt", "/%2e%2e/secret.txt", "/%2e%2e%2fsecret.txt",
                  "//etc/passwd", "/index.html/../../secret.txt",
                  "/....//....//secret.txt", "/../helper/lovelylyrics/server.py",
                  "/%2e%2e/helper/lovelylyrics/server.py"]
        for path in probes:
            with self.subTest(path=path):
                status, _, body = self.helper.get(path)
                self.assertEqual(status, 404, f"{path} -> {status} {body[:80]!r}")
                self.assertNotIn(SECRET.encode(), body)
                self.assertNotIn(b"root:", body)
                self.assertNotIn(b"lovelylyrics helper: tells a web page", body)

    def test_static_404_and_security_headers(self):
        status, headers, body = self.helper.get("/")
        self.assertEqual(status, 200)
        self.assertIn(b"test index page", body)
        self.assertIn("default-src 'self'", headers.get("content-security-policy", ""))
        self.assertEqual(headers.get("x-frame-options"), "DENY")
        self.assertEqual(headers.get("x-content-type-options"), "nosniff")
        self.assertTrue(headers.get("x-lovelylyrics"), "missing X-Lovelylyrics version header")

        status, headers, _ = self.helper.get("/index.html")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("x-frame-options"), "DENY")
        self.assertEqual(headers.get("x-content-type-options"), "nosniff")
        self.assertTrue(headers.get("x-lovelylyrics"))

        status, headers, _ = self.helper.get("/no-such-file.txt")
        self.assertEqual(status, 404)
        self.assertEqual(headers.get("x-content-type-options"), "nosniff")
        self.assertTrue(headers.get("x-lovelylyrics"))

    def test_static_byte_ranges(self):
        status, headers, whole = self.helper.get("/index.html")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("accept-ranges"), "bytes")
        n = len(whole)
        status, headers, body = self.helper.get("/index.html", headers=[("Range", "bytes=2-5")])
        self.assertEqual(status, 206)
        self.assertEqual(body, whole[2:6])
        self.assertEqual(headers.get("content-range"), f"bytes 2-5/{n}")
        status, _, body = self.helper.get("/index.html", headers=[("Range", "bytes=3-")])
        self.assertEqual((status, body), (206, whole[3:]))
        status, _, body = self.helper.get("/index.html", headers=[("Range", "bytes=-4")])
        self.assertEqual((status, body), (206, whole[-4:]))
        status, headers, _ = self.helper.get("/index.html", headers=[("Range", f"bytes={n}-")])
        self.assertEqual(status, 416)
        self.assertEqual(headers.get("content-range"), f"bytes */{n}")
        # Anything but one plain byte range gets the whole file.
        for value in ("bytes=0-1,4-5", "items=0-1", "bytes=x-y"):
            with self.subTest(range=value):
                status, _, body = self.helper.get("/index.html", headers=[("Range", value)])
                self.assertEqual((status, body), (200, whole))

    # 6. Oversized / unmasked / junk page messages -----------------------------------
    def test_oversized_page_message_closes_connection(self):
        client = self.helper.connect_page()
        self.assertEqual(client.wait(lambda m: m.get("type") == "hello")["app"], "lovelylyrics")
        # Declare a 20000-byte masked text frame (over the 16 KiB page limit) and
        # start sending it; the server must close on the declared length alone.
        payload_len = 20000
        hdr = struct.pack("!BBH", 0x81, 0x80 | 126, payload_len) + os.urandom(4)
        client.sock.sendall(hdr + b"x" * 64)
        self.assertTrue(client.wait_for_close(10), "oversized message did not close the connection")
        client.close()
        # ... and the helper itself is still fine.
        self.assertEqual(self.helper.get("/")[0], 200)

    def test_unmasked_client_frame_closes_connection(self):
        client = self.helper.connect_page()
        client.wait(lambda m: m.get("type") == "hello")
        client.send_frame(b"hello", opcode=0x1, mask=False)
        self.assertTrue(client.wait_for_close(10), "unmasked frame did not close the connection")
        client.close()
        self.assertEqual(self.helper.get("/")[0], 200)

    def test_junk_messages_do_nothing_and_helper_stays_up(self):
        client = self.helper.connect_page()
        self.addCleanup(client.close)
        client.wait(lambda m: m.get("type") == "hello")
        since = client.mark()
        client.send_text("this is not json{{{")
        client.send_text('{"cmd":"seek","seq":"j1","posMs":"1; rm -rf"}')
        client.send_json({"cmd": "rm"})
        client.send_json({"cmd": "play", "seq": "j2", "player": "org.mpris.MediaPlayer2.other"})
        client.send_json({"cmd": "seek", "seq": "j3", "posMs": "60000"})
        client.send_json({"cmd": "offset", "trackId": "x", "ms": "250"})
        time.sleep(0.7)
        results = [m for m in client.msgs[since:]
                   if isinstance(m, dict) and m.get("type") == "cmd_result"]
        self.assertTrue(all(not r.get("ok") for r in results),
                        f"a junk command reported success: {results}")
        # Still serving: sync gets a fresh state dump on the same connection,
        # and static files still work.
        client.send_json({"cmd": "sync"})
        client.wait(lambda m: m.get("type") == "hello" or m.get("type") == "status", since=since)
        status, _, body = self.helper.get("/")
        self.assertEqual(status, 200)
        self.assertIn(b"test index page", body)

    # 7. /cover/<token>/<n> ------------------------------------------------------------
    def test_cover_wrong_token_is_404(self):
        for path in ["/cover/wrong-token/1", "/cover/wrong-token/0", "/cover//1", "/cover/x/y/z"]:
            with self.subTest(path=path):
                status, _, _ = self.helper.get(path)
                self.assertEqual(status, 404)

    # 8. Connection flood: silent clients cannot lock everyone else out ----------------
    def test_pending_connection_cap_still_answers_normal_request(self):
        silent = []
        try:
            for _ in range(70):
                silent.append(socket.create_connection(("127.0.0.1", self.port), timeout=5))
            time.sleep(0.5)  # let the helper accept them and evict the oldest pending ones
            started = time.monotonic()
            status, _, body = self.helper.get("/")
            elapsed = time.monotonic() - started
            self.assertEqual(status, 200)
            self.assertIn(b"test index page", body)
            self.assertLess(elapsed, 5, f"normal request took {elapsed:.1f}s behind silent clients")
        finally:
            for s in silent:
                try:
                    s.close()
                except OSError:
                    pass

    # 9. Lone surrogates in lyrics -------------------------------------------------------
    @unittest.skipUnless(sys.platform.startswith("linux"), "the C bridge (/bridge) runs on Linux only")
    def test_lyrics_with_lone_surrogate_keep_page_connected(self):
        sub = Path(self.tmp.name) / "surrogate"
        sub.mkdir(exist_ok=True)
        bridge = sub / "fake_bridge.py"
        bridge.write_text(FAKE_BRIDGE_SCRIPT, encoding="utf-8")
        bridge.chmod(0o755)
        helper = HelperProcess(str(sub), bridge=str(bridge))
        self.addCleanup(helper.stop)
        client = helper.connect_page()
        self.addCleanup(client.close)
        bad = chr(0xD800)

        def has_bad_line(m):
            if m.get("type") != "lyrics" or m.get("status") != "found":
                return False
            for line in m.get("lines") or []:
                text = line.get("line", "") if isinstance(line, dict) else str(line)
                if bad in text:
                    return True
            return False

        client.wait(has_bad_line)
        self.assertFalse(client.closed.is_set(), "page was disconnected by surrogate lyrics")
        since = client.mark()
        client.send_json({"cmd": "sync"})
        client.wait(lambda m: m.get("type") == "status", since=since)
        self.assertFalse(client.closed.is_set())

    # 10. WebSocket fragmentation / control-frame caps ------------------------------------
    def test_ws_fragment_cap_closes_connection(self):
        client = self.helper.connect_page()
        self.addCleanup(client.close)
        client.wait(lambda m: m.get("type") == "hello")
        client.send_frame(b"", opcode=0x1, fin=False)
        try:
            for _ in range(1100):
                client.send_frame(b"", opcode=0x0, fin=False)
        except OSError:
            pass
        self.assertTrue(client.wait_for_close(10), "1100 fragments did not close the connection")
        closes = [m.get("_close") for m in client.msgs if isinstance(m, dict)]
        self.assertTrue(any(c in (1008, 1009) for c in closes), f"close codes: {closes}")
        self.assertEqual(self.helper.get("/")[0], 200)

    def test_ws_control_frame_cap_closes_connection(self):
        client = self.helper.connect_page()
        self.addCleanup(client.close)
        client.wait(lambda m: m.get("type") == "hello")
        try:
            for _ in range(70):
                client.send_frame(b"", opcode=0x9)
        except OSError:
            pass
        self.assertTrue(client.wait_for_close(10), "70 pings in a row did not close the connection")
        closes = [m.get("_close") for m in client.msgs if isinstance(m, dict)]
        self.assertIn(1008, closes)
        self.assertEqual(self.helper.get("/")[0], 200)


# ---- Integration (private bus) -----------------------------------------------------------


def missing():
    if not shutil.which("gcc") or not shutil.which("dbus-run-session"):
        return "gcc or dbus-run-session missing"
    if subprocess.run(["pkg-config", "--exists", "libsystemd"]).returncode:
        return "libsystemd headers missing"
    if subprocess.run([sys.executable, "-c", "import dbus, gi"], capture_output=True).returncode:
        return "python-dbus or python-gobject missing"
    return ""


def extended_fake_player(dst):
    """tests/ref/fake_player.py has no Previous method, so a previous command
    could never be observed on it. Write a temp copy with Previous added;
    the reference file itself is left untouched."""
    src = FAKE_PLAYER.read_text(encoding="utf-8")
    anchor = ('    @dbus.service.method(PLAYER)\n'
              '    def Next(self):\n'
              '        self.log("Next")\n')
    assert anchor in src, "fake_player.py Next() block not found"
    extra = ('\n    @dbus.service.method(PLAYER)\n'
             '    def Previous(self):\n'
             '        self.log("Previous")\n')
    Path(dst).write_text(src.replace(anchor, anchor + extra), encoding="utf-8")
    return str(dst)


class FakePlayer:
    def __init__(self, script, tmp, name="fakeplayer"):
        media = Path(tmp) / "media"
        media.mkdir(parents=True, exist_ok=True)
        song = media / "song.mp3"
        song.write_bytes(b"not really audio, the fake player never reads it")
        (media / "song.lrc").write_text(MADE_UP_LRC, encoding="utf-8")
        cfg = dict(title="Made Up Title", artist=["Made Up Artist"], album="Made Up Album",
                   url=song.as_uri(), art="", length_ms=200000, status="Playing",
                   position_ms=1000)
        self.calls = []
        self.cond = threading.Condition()
        self.p = subprocess.Popen([sys.executable, script, name, json.dumps(cfg)],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        ready = self.p.stdout.readline()
        assert ready == "ready\n", f"fake player did not start: {ready!r} rc={self.p.poll()}"
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        try:
            for line in self.p.stdout:
                with self.cond:
                    self.calls.append(line.strip())
                    self.cond.notify_all()
        except ValueError:
            pass

    def wait_call(self, pred, timeout=10.0):
        end = time.monotonic() + timeout
        with self.cond:
            while True:
                for c in self.calls:
                    if pred(c):
                        return c
                left = end - time.monotonic()
                if left <= 0:
                    raise AssertionError(f"fake player never got the call; calls={self.calls!r}")
                self.cond.wait(min(left, 0.5))

    def quit(self):
        if self.p.poll() is None:
            try:
                self.p.stdin.write(json.dumps({"quit": True}) + "\n")
                self.p.stdin.flush()
                self.p.wait(3)
            except (OSError, subprocess.TimeoutExpired):
                self.p.kill()
                self.p.wait(5)
        for stream in (self.p.stdin, self.p.stdout):
            try:
                stream.close()
            except Exception:
                pass


@unittest.skipIf(missing(), missing())
@unittest.skipUnless(os.environ.get(PRIVATE), "runs inside PrivateBus")
class IntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build_tmp = tempfile.TemporaryDirectory()
        cls.bridge = str(Path(cls.build_tmp.name) / "lyricBridge")
        flags = subprocess.check_output(
            ["pkg-config", "--cflags", "--libs", "libsystemd"], text=True).split()
        subprocess.check_call(
            ["gcc", "-O2", "-Wall", "-Wextra", str(ROOT / "bridge" / "lyric-bridge.c"),
             "-o", cls.bridge, *flags])

    @classmethod
    def tearDownClass(cls):
        cls.build_tmp.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.fake = FakePlayer(extended_fake_player(Path(self.tmp.name) / "fake_player_ext.py"),
                               self.tmp.name)
        self.addCleanup(self.fake.quit)
        self.helper = HelperProcess(self.tmp.name, bridge=self.bridge)
        self.addCleanup(self.helper.stop)
        self.pages = []
        self.page = self.connect()
        tick = self.page.wait(lambda m: m.get("type") == "tick" and m.get("id")
                              and (m.get("info") or {}).get("title") == "Made Up Title")
        self.track_id = tick["id"]
        self.assertTrue(self.track_id)

    def connect(self, origin=None):
        page = WSClient(self.helper.port, origin=origin or self.helper.origin)
        self.pages.append(page)
        return page

    def tearDown(self):
        for page in self.pages:
            page.close()

    def cmd_result(self, page, since):
        return page.wait(lambda m: m.get("type") == "cmd_result", since=since)

    # 8. Tick + file lyrics ---------------------------------------------------------
    def test_tick_and_file_lyrics(self):
        tick = self.page.wait(lambda m: m.get("type") == "tick" and m.get("id")
                              and (m.get("info") or {}).get("title") == "Made Up Title")
        info = tick["info"]
        self.assertEqual(info["status"], "Playing")
        self.assertEqual(info["artists"], ["Made Up Artist"])
        self.assertIn("fakeplayer", tick["player"])
        lyrics = self.page.wait(lambda m: m.get("type") == "lyrics"
                                and m.get("status") == "found" and m.get("origin") == "file")
        self.assertEqual(lyrics["trackId"], self.track_id)
        texts = []
        for line in lyrics["lines"]:
            texts.append(line.get("line", "") if isinstance(line, dict) else str(line))
        self.assertIn("First made up line", texts)
        self.assertIn("Second invented words", texts)

    # 9. pause / play ---------------------------------------------------------------
    def test_pause_then_play(self):
        since = self.page.mark()
        self.page.send_json({"cmd": "pause", "seq": "p1"})
        result = self.cmd_result(self.page, since)
        self.assertEqual(result["seq"], "p1")
        self.assertTrue(result["ok"], result)
        self.fake.wait_call(lambda c: c == "Pause")
        tick = self.page.wait(lambda m: m.get("type") == "tick" and m.get("id")
                              and (m.get("info") or {}).get("status") == "Paused", since=since)
        self.assertEqual(tick["info"]["status"], "Paused")

        since = self.page.mark()
        self.page.send_json({"cmd": "play", "seq": "p2"})
        result = self.cmd_result(self.page, since)
        self.assertEqual(result["seq"], "p2")
        self.assertTrue(result["ok"], result)
        self.fake.wait_call(lambda c: c == "Play")
        self.page.wait(lambda m: m.get("type") == "tick" and m.get("id")
                       and (m.get("info") or {}).get("status") == "Playing", since=since)

    # 10. seek + clamping -------------------------------------------------------------
    def test_seek_and_clamp_beyond_length(self):
        since = self.page.mark()
        self.page.send_json({"cmd": "seek", "seq": "s1", "posMs": 60000})
        result = self.cmd_result(self.page, since)
        self.assertEqual(result["seq"], "s1")
        self.assertTrue(result["ok"], result)
        self.fake.wait_call(lambda c: c.startswith("SetPosition") or c.startswith("Seek"))
        self.assertIn("SetPosition 60000", self.fake.calls)
        tick = self.page.wait(lambda m: m.get("type") == "tick" and m.get("id")
                              and 50_000_000_000 <= (m.get("info") or {}).get("position", 0)
                              <= 80_000_000_000, since=since)
        self.assertGreaterEqual(tick["info"]["position"], 55_000_000_000)

        # Far beyond the 200 s length: clamped to the length (200000 ms).
        since = self.page.mark()
        calls_before = len(self.fake.calls)
        self.page.send_json({"cmd": "seek", "seq": "s2", "posMs": 999_999_999})
        self.assertTrue(self.cmd_result(self.page, since)["ok"])
        self.fake.wait_call(lambda c: c == "SetPosition 200000")
        self.assertNotIn("SetPosition 999999999", self.fake.calls[calls_before:])
        tick = self.page.wait(lambda m: m.get("type") == "tick" and m.get("id")
                              and (m.get("info") or {}).get("position", 0) >= 190_000_000_000,
                              since=since)
        self.assertLess(tick["info"]["position"], 220_000_000_000)

    # 11. next / previous ---------------------------------------------------------------
    def test_next_and_previous_reach_player(self):
        since = self.page.mark()
        self.page.send_json({"cmd": "next", "seq": "n1"})
        result = self.cmd_result(self.page, since)
        self.assertEqual(result["seq"], "n1")
        self.assertTrue(result["ok"], result)
        self.fake.wait_call(lambda c: c == "Next")

        since = self.page.mark()
        self.page.send_json({"cmd": "previous", "seq": "n2"})
        result = self.cmd_result(self.page, since)
        self.assertEqual(result["seq"], "n2")
        self.assertTrue(result["ok"], result)
        self.fake.wait_call(lambda c: c == "Previous")

    def test_junk_commands_never_reach_player(self):
        """With a real player present, junk must not reach it (the security
        half only proves the helper stays up)."""
        self.page.wait(lambda m: m.get("type") == "tick" and m.get("id"))
        calls_before = list(self.fake.calls)
        since = self.page.mark()
        self.page.send_json({"cmd": "play", "seq": "j1", "player": "org.mpris.MediaPlayer2.other"})
        result = self.cmd_result(self.page, since)
        self.assertEqual(result["seq"], "j1")
        self.assertFalse(result["ok"], result)
        self.page.send_text("not json at all")
        self.page.send_json({"cmd": "seek", "seq": "j2", "posMs": "1; rm -rf"})
        self.page.send_json({"cmd": "rm"})
        time.sleep(0.8)
        self.assertEqual(self.fake.calls, calls_before)
        # Helper is alive and in sync on the same connection.
        self.page.send_json({"cmd": "sync"})
        self.page.wait(lambda m: m.get("type") == "tick" and m.get("id"), since=since)

    # 12. offset ---------------------------------------------------------------------------
    def test_offset_broadcast_reconnect_persist_and_clamp(self):
        since = self.page.mark()
        self.page.send_json({"cmd": "offset", "trackId": self.track_id, "ms": 250})
        msg = self.page.wait(lambda m: m.get("type") == "offset" and m.get("ms") == 250, since=since)
        self.assertEqual(msg["trackId"], self.track_id)

        # A reconnecting page is told the saved offset straight away.
        page2 = self.connect(origin=f"http://localhost:{self.helper.port}")
        got = page2.wait(lambda m: m.get("type") == "offset")
        self.assertEqual(got["ms"], 250)
        self.assertEqual(got["trackId"], self.track_id)

        # ... and it lands in the offsets file.
        end = time.monotonic() + 10
        saved = []
        while time.monotonic() < end:
            try:
                data = json.loads(self.helper.offsets_file.read_text(encoding="utf-8"))
                saved = [e.get("ms") for e in (data.get("offsets") or {}).values()
                         if isinstance(e, dict)]
            except (OSError, ValueError):
                saved = []
            if 250 in saved:
                break
            time.sleep(0.1)
        self.assertIn(250, saved, f"offsets file never held 250 ms: {saved}")

        # Absurd values are clamped to the 30 s limit.
        since = self.page.mark()
        self.page.send_json({"cmd": "offset", "trackId": self.track_id, "ms": 999999})
        msg = self.page.wait(lambda m: m.get("type") == "offset" and m.get("ms") == 30000,
                             since=since)
        self.assertEqual(msg["ms"], 30000)

    # 13. two pages at once ------------------------------------------------------------------
    def test_two_pages_both_get_ticks(self):
        page2 = self.connect(origin=f"http://localhost:{self.helper.port}")
        page2.wait(lambda m: m.get("type") == "tick" and m.get("id")
                   and (m.get("info") or {}).get("title") == "Made Up Title")
        since1, since2 = self.page.mark(), page2.mark()
        self.page.send_json({"cmd": "pause", "seq": "two1"})
        for page, since in [(self.page, since1), (page2, since2)]:
            tick = page.wait(lambda m: m.get("type") == "tick" and m.get("id")
                             and (m.get("info") or {}).get("status") == "Paused", since=since)
            self.assertEqual(tick["info"]["status"], "Paused")

    # 14. player quits --------------------------------------------------------------------------
    def test_player_quit_gives_empty_tick(self):
        since = self.page.mark()
        self.fake.quit()
        tick = self.page.wait(lambda m: m.get("type") == "tick" and m.get("id") == "", since=since)
        self.assertEqual(tick["id"], "")


@unittest.skipIf(missing(), missing())
@unittest.skipIf(os.environ.get(PRIVATE), "already inside")
class PrivateBus(unittest.TestCase):
    """Re-runs IntegrationTests inside dbus-run-session (pattern copied from
    tests/ref/test_bridge.py), so nothing touches the user's real players."""

    def test_helper_integration(self):
        r = subprocess.run(["dbus-run-session", "--", sys.executable,
                            str(Path(__file__).resolve()), "IntegrationTests"],
                           env=dict(os.environ, **{PRIVATE: "1"}),
                           capture_output=True, text=True, timeout=300)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
