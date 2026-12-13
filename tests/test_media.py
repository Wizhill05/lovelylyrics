"""Media sources: player-name rule, pick_source (lazy, missing-friendly),
the per-OS same-user parsing, and a fake in-process source end to end over a
real socket (a page gets its ticks and a pause command round-trips).

Run:  python3 -m unittest tests/test_media.py -v
"""
import asyncio
import contextlib
import ipaddress
import os
import socket
import struct
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "helper"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from lovelylyrics import media, server  # noqa: E402
import test_helper  # noqa: E402  (sibling test utilities: WSClient, raw_request)


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class PlayerNameTests(unittest.TestCase):
    def test_accepts_linux_windows_and_mac_names(self):
        for name in ("org.mpris.MediaPlayer2.spotify", "org.mpris.MediaPlayer2.org.vlc.vlc",
                     "win:Spotify.exe", "win:Microsoft.Media.Player", "win:a!b",
                     "mac:spotify", "mac:music"):
            with self.subTest(name=name):
                self.assertIsNotNone(server.PLAYER_NAME_RE.match(name))

    def test_refuses_quotes_commas_braces_and_the_rest(self):
        for name in ('win:Spotify".exe', "win:Spotify,.exe", "win:{Spotify}", "win:Spotify exe",
                     "win:", "mac:vlc", "mac:Spotify", "mac:spotifyx", "spotify",
                     "org.mpris.MediaPlayer2.", "org.mpris.MediaPlayer2.a,b",
                     'org.mpris.MediaPlayer2.a"; rm -rf /', "", "win:" + "x" * 201):
            with self.subTest(name=name):
                self.assertIsNone(server.PLAYER_NAME_RE.match(name))


class PickSourceTests(unittest.TestCase):
    def test_linux_uses_the_c_bridge(self):
        with mock.patch.object(sys, "platform", "linux"):
            self.assertIsNone(media.pick_source(SimpleNamespace(players="spotify")))

    def test_windows_source_imported_lazily(self):
        fake_mod = types.ModuleType("lovelylyrics.media_windows")
        made = {}

        class WindowsMediaSource(media.MediaSource):
            name = "windows"

            def __init__(self, emit, players=""):
                super().__init__(emit, players)
                made["players"] = players

        fake_mod.WindowsMediaSource = WindowsMediaSource
        emit = lambda msg: None  # noqa: E731
        with mock.patch.object(sys, "platform", "win32"), \
                mock.patch.dict(sys.modules, {"lovelylyrics.media_windows": fake_mod}):
            src = media.pick_source(SimpleNamespace(players="spotify"), emit)
        self.assertIsInstance(src, WindowsMediaSource)
        self.assertIs(src.emit, emit)
        self.assertEqual(made["players"], "spotify")

    def test_missing_module_or_package_means_missing_source(self):
        fake_mod = types.ModuleType("lovelylyrics.media_macos")

        class MacMediaSource(media.MediaSource):
            def __init__(self, emit, players=""):
                raise RuntimeError("osascript not found")

        fake_mod.MacMediaSource = MacMediaSource
        # (media.log.error is mocked: the log line is the point, keep output clean)
        with mock.patch.object(sys, "platform", "darwin"), \
                mock.patch.dict(sys.modules, {"lovelylyrics.media_macos": fake_mod}), \
                mock.patch.object(media.log, "error"):
            src = media.pick_source(SimpleNamespace(players=""))
        self.assertIsInstance(src, media.MissingMediaSource)
        self.assertTrue(src.missing)
        self.assertEqual(src.name, "macos")

    def test_base_class_contract(self):
        src = media.MediaSource(lambda msg: None, "spotify")
        with self.assertRaises(NotImplementedError):
            asyncio.run(src.run())
        with self.assertRaises(NotImplementedError):
            src.command({"cmd": "play", "player": "win:x", "posMs": 0, "seq": "1"})


class SameUserParsingTests(unittest.TestCase):
    def test_lsof_uid_parsing(self):
        out = "p1234\nu501\nf0\ntIPv4\np5678\nu1000\nf5\n"
        self.assertEqual(server.parse_lsof_uids(out), [501, 1000])
        self.assertEqual(server.parse_lsof_uids(""), [])
        self.assertEqual(server.parse_lsof_uids("p1\nf0\nuabc\n"), [])

    def test_macos_same_user_compares_uid(self):
        uid = os.getuid()
        seen = {}

        def fake_run(args, **kw):
            seen["args"] = args
            return SimpleNamespace(stdout=f"p42\nu{uid}\n", stderr="", returncode=0)

        with mock.patch.object(server.subprocess, "run", side_effect=fake_run):
            self.assertTrue(server._macos_same_user("127.0.0.1", 54321, 47523))
        joined = " ".join(seen["args"])
        self.assertIn("-iTCP@127.0.0.1:54321", joined)
        self.assertIn("-sTCP:ESTABLISHED", joined)
        self.assertIn("-F u", joined.replace("  ", " ") if False else " ".join(seen["args"]))
        with mock.patch.object(server.subprocess, "run",
                               return_value=SimpleNamespace(stdout="p9\nu99999\n", stderr="", returncode=0)):
            self.assertFalse(server._macos_same_user("127.0.0.1", 54321, 47523))
        with mock.patch.object(server.subprocess, "run", side_effect=OSError("no lsof")):
            self.assertFalse(server._macos_same_user("127.0.0.1", 54321, 47523))

    @staticmethod
    def _v4_row(local_ip, local_port, remote_ip, remote_port, pid, state=12):
        def dword_ip(ip):
            return struct.unpack("<I", ipaddress.IPv4Address(ip).packed)[0]

        def dword_port(port):
            return struct.unpack("<I", port.to_bytes(2, "big") + b"\x00\x00")[0]

        return struct.pack("<IIIIII", state, dword_ip(local_ip), dword_port(local_port),
                           dword_ip(remote_ip), dword_port(remote_port), pid)

    def test_tcp_table_v4_decoding_and_owner_lookup(self):
        buf = struct.pack("<I", 2) \
            + self._v4_row("127.0.0.1", 1111, "127.0.0.1", 47523, 777) \
            + self._v4_row("127.0.0.1", 54321, "127.0.0.1", 47523, 4242)
        rows = server.parse_tcp_table(buf)
        self.assertEqual(rows[1]["local_port"], 54321)
        self.assertEqual(rows[1]["remote_port"], 47523)
        self.assertEqual(server.find_tcp_owner_pid(rows, "127.0.0.1", 54321, 47523), 4242)
        self.assertIsNone(server.find_tcp_owner_pid(rows, "127.0.0.1", 9999, 47523))
        self.assertIsNone(server.find_tcp_owner_pid(rows, "127.0.0.1", 54321, 47524))

    def test_tcp_table_v6_decoding(self):
        def port_bytes(port):
            return port.to_bytes(2, "big") + b"\x00\x00"

        row = bytearray(56)
        row[0:16] = ipaddress.IPv6Address("::1").packed
        row[20:24] = port_bytes(54321)
        row[24:40] = ipaddress.IPv6Address("::1").packed
        row[44:48] = port_bytes(47523)
        struct.pack_into("<II", row, 48, 12, 31337)
        buf = struct.pack("<I", 1) + bytes(row)
        rows = server.parse_tcp_table(buf, ipv6=True)
        self.assertEqual(rows[0]["local_ip"], "::1")
        self.assertEqual(rows[0]["local_port"], 54321)
        self.assertEqual(server.find_tcp_owner_pid(rows, "::1", 54321, 47523), 31337)

    def test_windows_check_refuses_quietly_off_windows(self):
        if sys.platform.startswith("win"):
            self.skipTest("running on Windows")
        with mock.patch.object(sys, "platform", "win32"):
            self.assertFalse(server.peer_is_same_user("127.0.0.1", 54321, 47523))


# ---- A fake in-process media source, end to end -----------------------------------------------

FAKE_LYRICS = ("[00:01.00]Fake first line\n[00:03.00]Fake second line\n"
               "[00:05.00]Fake third line\n")


class FakeSource(media.MediaSource):
    name = "fake"

    def __init__(self, emit, players=""):
        super().__init__(emit, players)
        self.commands = []

    def _tick(self, status="Playing"):
        return {
            "type": "tick", "id": "win-0123456789abcdef", "player": "win:Spotify.exe",
            "info": {
                "status": status, "position": 1_000_000_000, "length": 200_000_000_000,
                "title": "Fake Title", "artist": "Fake Artist", "artists": ["Fake Artist"],
                "album": "Fake Album", "cover": "", "url": "", "text": FAKE_LYRICS,
            },
        }

    async def run(self):
        self.emit(self._tick())
        self._never = asyncio.Event()
        await self._never.wait()

    def command(self, msg):
        self.commands.append(dict(msg))
        self.emit({"type": "cmd_result", "ok": True, "action": msg.get("cmd", ""),
                   "seq": msg.get("seq", ""), "error": ""})
        if msg.get("cmd") == "pause":
            self.emit(self._tick(status="Paused"))


class FailingSource(media.MediaSource):
    name = "failing"

    async def run(self):
        raise RuntimeError("boom")

    def command(self, msg):
        raise RuntimeError("boom")


@contextlib.contextmanager
def running_helper(source):
    """A Helper with `source` running on its own event-loop thread (the test
    thread then drives real WebSocket clients, like a browser would)."""
    tmp = tempfile.TemporaryDirectory()
    web = Path(tmp.name, "web")
    web.mkdir(parents=True)
    (web / "index.html").write_text("<!doctype html><title>test</title>\n", encoding="utf-8")
    port = free_port()
    env = mock.patch.dict(os.environ, {
        "XDG_DATA_HOME": str(Path(tmp.name, "data")),
        "XDG_CACHE_HOME": str(Path(tmp.name, "cache")),
        "XDG_CONFIG_HOME": str(Path(tmp.name, "config")),
    })
    box = {}
    ready = threading.Event()

    async def main():
        settings = server.Settings(
            port=port, web_dir=str(web), bridge="/bin/false", save_lyrics=False,
            lyrics_dir=str(Path(tmp.name, "lyrics")),
            offsets_file=str(Path(tmp.name, "offsets.json")))
        helper = server.Helper(settings, media_source=source)
        box["helper"] = helper
        box["loop"] = asyncio.get_running_loop()
        box["stop"] = asyncio.Event()
        await helper.start()
        ready.set()
        await box["stop"].wait()
        await helper.stop()

    thread = threading.Thread(target=lambda: asyncio.run(main()), daemon=True)
    env.start()
    thread.start()
    try:
        env.stop()  # the loop thread has what it needs; the client side does not care
        if not ready.wait(15):
            raise AssertionError("helper did not start")
        box["port"] = port
        yield box
    finally:
        stop = box.get("stop")
        loop = box.get("loop")
        if stop is not None and loop is not None:
            loop.call_soon_threadsafe(stop.set)
        thread.join(15)
        tmp.cleanup()


class InProcessSourceTests(unittest.TestCase):
    def test_fake_source_drives_a_page(self):
        source = FakeSource(lambda msg: None)
        with running_helper(source) as box:
            port = box["port"]
            # /bridge/ is gone when a source runs in-process.
            status, headers, _, _ = test_helper.raw_request(
                port, test_helper.build_request(port, "/bridge/anything-at-all"))
            self.assertEqual(status, 404)
            self.assertTrue(headers.get("x-lovelylyrics"))

            client = test_helper.WSClient(port, origin=f"http://127.0.0.1:{port}")
            try:
                hello = client.wait(lambda m: m.get("type") == "hello")
                self.assertEqual(hello["app"], "lovelylyrics")
                tick = client.wait(lambda m: m.get("type") == "tick" and m.get("id"))
                self.assertEqual(tick["player"], "win:Spotify.exe")
                self.assertEqual(tick["info"]["title"], "Fake Title")
                lyrics = client.wait(lambda m: m.get("type") == "lyrics" and m.get("status") == "found")
                texts = [line.get("line", "") if isinstance(line, dict) else str(line)
                         for line in lyrics["lines"]]
                self.assertIn("Fake first line", texts)

                since = client.mark()
                client.send_json({"cmd": "pause", "seq": "f1"})
                result = client.wait(lambda m: m.get("type") == "cmd_result", since=since)
                self.assertTrue(result["ok"], result)
                self.assertEqual(result["seq"], "f1")
                paused = client.wait(
                    lambda m: m.get("type") == "tick" and (m.get("info") or {}).get("status") == "Paused",
                    since=since)
                self.assertEqual(paused["info"]["status"], "Paused")
                self.assertEqual(source.commands[-1]["cmd"], "pause")
                self.assertEqual(source.commands[-1]["player"], "win:Spotify.exe")
            finally:
                client.close()

    def test_missing_source_reports_missing_and_bridge_404(self):
        source = media.MissingMediaSource("windows", lambda msg: None)
        with running_helper(source) as box:
            port = box["port"]
            self.assertEqual(box["helper"].bridge_state, "missing")
            status, _, _, _ = test_helper.raw_request(
                port, test_helper.build_request(port, "/bridge/anything"))
            self.assertEqual(status, 404)
            client = test_helper.WSClient(port, origin=f"http://127.0.0.1:{port}")
            try:
                status_msg = client.wait(lambda m: m.get("type") == "status")
                self.assertEqual(status_msg["bridge"], "missing")
            finally:
                client.close()

    def test_failing_source_reports_failing(self):
        with running_helper(FailingSource(lambda msg: None)) as box:
            deadline = threading.Event()
            import time
            end = time.monotonic() + 10
            while time.monotonic() < end:
                if box["helper"].bridge_state == "failing":
                    break
                deadline.wait(0.05)
            self.assertEqual(box["helper"].bridge_state, "failing")


if __name__ == "__main__":
    unittest.main()
