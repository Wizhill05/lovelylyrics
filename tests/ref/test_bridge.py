#!/usr/bin/env python3
"""Tests for src/lyric-bridge.c against pretend players on a private D-Bus session.

Run:  python3 -m unittest tests/test_bridge.py -v     (skipped without gcc, sd-bus or python-dbus)
Nothing here touches the players that are really running.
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

ROOT = Path(__file__).resolve().parents[2]
FAKE = str(Path(__file__).with_name("fake_player.py"))
PRIVATE = "SPICY_PRIVATE_BUS"


def missing():
    if not shutil.which("gcc") or not shutil.which("dbus-run-session"):
        return "gcc or dbus-run-session missing"
    if subprocess.run(["pkg-config", "--exists", "libsystemd"]).returncode:
        return "libsystemd headers missing"
    if subprocess.run([sys.executable, "-c", "import dbus, gi"], capture_output=True).returncode:
        return "python-dbus or python-gobject missing"
    return ""


class Widget:
    """The widget's side of the WebSocket. `start(url)` starts the helper."""

    def __init__(self, start):
        srv = socket.create_server(("127.0.0.1", 0))
        self.proc = start(f"ws://127.0.0.1:{srv.getsockname()[1]}/secret")
        srv.settimeout(5)
        self.sock, _ = srv.accept()
        srv.close()
        head = b""
        while not head.endswith(b"\r\n\r\n"):
            head += self.sock.recv(1)
        key = head.split(b"Sec-WebSocket-Key: ")[1].split(b"\r\n")[0]
        acc = base64.b64encode(hashlib.sha1(key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest())
        self.sock.sendall(b"HTTP/1.1 101 Switching\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                          b"Sec-WebSocket-Accept: " + acc + b"\r\n\r\n")
        self.msgs, self.cond = [], threading.Condition()
        threading.Thread(target=self._read, daemon=True).start()

    def _exact(self, n):
        b = b""
        while len(b) < n:
            c = self.sock.recv(n - len(b))
            if not c:
                raise ConnectionError
            b += c
        return b

    def _read(self):
        try:
            while True:
                h = self._exact(2)
                n = h[1] & 127
                if n == 126:
                    n = struct.unpack("!H", self._exact(2))[0]
                elif n == 127:
                    n = struct.unpack("!Q", self._exact(8))[0]
                mask = self._exact(4)
                data = bytes(b ^ mask[i & 3] for i, b in enumerate(self._exact(n)))
                with self.cond:
                    self.msgs.append((time.monotonic(), json.loads(data)))
                    self.cond.notify_all()
        except (OSError, ConnectionError):
            pass

    def send(self, **msg):
        data = json.dumps(msg, separators=(",", ":")).encode()
        self.sock.sendall(bytes([0x81, len(data)]) + data)

    def wait(self, pred, timeout=4.0, since=0):
        end = time.monotonic() + timeout
        with self.cond:
            while True:
                for i in range(since, len(self.msgs)):
                    if pred(self.msgs[i][1]):
                        return self.msgs[i][1]
                if not self.cond.wait(max(0, end - time.monotonic())) and time.monotonic() >= end:
                    raise AssertionError(f"timed out; last: {[m for _, m in self.msgs[-4:]]}")

    def tick(self, timeout=4.0, since=0, **want):
        def ok(m):
            info = m.get("info") or {}
            return m["type"] == "tick" and all((info.get(k) if k in info or k != "id" else m.get(k)) == v for k, v in want.items())
        return self.wait(ok, timeout, since)

    def position_ms(self):
        """Where the widget would think the song is right now."""
        at, m = [x for x in self.msgs if x[1]["type"] == "tick" and x[1]["id"]][-1]
        run = (time.monotonic() - at) * 1000 if m["info"]["status"] == "Playing" else 0
        return m["info"]["position"] / 1e6 + run

    def close(self):
        try:
            self.sock.shutdown(socket.SHUT_RDWR)  # a bare close() waits for the reader thread
        except OSError:
            pass
        self.sock.close()
        return self.proc.wait(5) if self.proc else None


class Fake:
    def __init__(self, name, **cfg):
        self.name = "org.mpris.MediaPlayer2." + name
        self.calls = []
        self.p = subprocess.Popen([sys.executable, FAKE, name, json.dumps(cfg)], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, text=True)
        assert self.p.stdout.readline() == "ready\n"
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        try:
            for line in self.p.stdout:
                self.calls.append(line.strip())
        except ValueError:
            pass  # closed by quit()

    def set(self, **kw):
        self.p.stdin.write(json.dumps({"set": kw}) + "\n")
        self.p.stdin.flush()

    def quit(self):
        if self.p.poll() is None:
            self.p.kill()
        self.p.wait()
        self.p.stdin.close()
        self.p.stdout.close()


SONG = dict(title="Song", artist=["Singer", "Guest"], album="Album", url="spotify:track:x")


@unittest.skipIf(missing(), missing())
@unittest.skipUnless(os.environ.get(PRIVATE), "runs inside PrivateBus")
class BridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.bin = cls.tmp.name + "/lyricBridge"
        flags = subprocess.check_output(["pkg-config", "--cflags", "--libs", "libsystemd"], text=True).split()
        subprocess.check_call(["gcc", "-g", "-fsanitize=address,undefined", "-fno-sanitize-recover", "-Wall", "-Wextra",
                               "-Werror", str(ROOT / "bridge/lyric-bridge.c"), "-o", cls.bin, *flags])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.fakes = []

    def tearDown(self):
        for f in self.fakes:
            f.quit()
        if hasattr(self, "w"):
            self.w.close()
            self.assertIn(self.w.proc.returncode, (0, 1))

    def fake(self, name, **cfg):
        self.fakes.append(Fake(name, **dict(SONG, **cfg)))
        return self.fakes[-1]

    def widget(self, players=""):
        self.w = Widget(lambda url: subprocess.Popen([self.bin, url, players]))
        return self.w

    def command(self, cmd, fake, seq="1", **kw):
        n = len(self.w.msgs)
        self.w.send(cmd=cmd, player=fake.name, seq=seq, **kw)
        return self.w.wait(lambda m: m["type"] == "cmd_result" and m["seq"] == seq, since=n)

    def test_reports_song(self):
        self.fake("spotty", title='A "quoted" \\ ünï', position_ms=5000)
        t = self.widget().tick(status="Playing")
        self.assertEqual(self.w.msgs[0][1]["key"], "secret")
        self.assertEqual(t["info"]["title"], 'A "quoted" \\ ünï')
        self.assertEqual(t["info"]["artists"], ["Singer", "Guest"])
        self.assertEqual(t["info"]["length"], 200000 * 1_000_000)
        self.assertGreaterEqual(t["info"]["position"], 5000 * 1_000_000)

    def test_play_pause_is_confirmed(self):
        f = self.fake("spotty")
        w = self.widget()
        w.tick(status="Playing")
        self.assertTrue(self.command("pause", f)["ok"])
        w.tick(status="Paused")
        # Pausing something that is already paused must not start it (PlayPause would).
        self.assertTrue(self.command("pause", f, "2")["ok"])
        time.sleep(0.3)
        self.assertNotIn("PlayPause", f.calls)
        n = len(w.msgs)
        self.assertTrue(self.command("play", f, "3")["ok"])
        w.tick(status="Playing", since=n)

    def test_play_goes_to_the_paused_player_not_another(self):
        browser = self.fake("brave.instance77", title="Reel", artist=["Someone"], album="", status="Paused")
        other = self.fake("vlc", title="Film", status="Paused")
        f = self.fake("spotty", title="Mine")
        w = self.widget()
        w.tick(title="Mine")
        self.command("pause", f)
        time.sleep(0.5)
        self.assertEqual(w.msgs[-1][1].get("info", {}).get("title", "Mine"), "Mine")
        self.command("play", f, "2")
        self.assertEqual((browser.calls, other.calls), ([], []))

    def test_player_that_ignores_play(self):
        f = self.fake("odd", quirk="ignore-play", status="Paused")
        self.widget().tick(status="Paused")
        self.assertTrue(self.command("play", f)["ok"])
        self.assertEqual(f.calls, ["Play", "PlayPause"])

    def test_player_without_signals(self):
        f = self.fake("silent", quirk="silent")
        w = self.widget()
        w.tick(status="Playing")
        f.set(status="Paused")
        w.tick(status="Paused", timeout=2.5)

    def test_failed_command_is_reported_and_state_resent(self):
        self.fake("spotty")
        w = self.widget()
        w.tick(status="Playing")
        w.send(cmd="pause", player="org.mpris.MediaPlayer2.gone", seq="9")
        self.assertFalse(w.wait(lambda m: m["type"] == "cmd_result")["ok"])

    def test_switches_to_what_plays(self):
        a = self.fake("one", title="One")
        w = self.widget()
        w.tick(title="One")
        a.set(status="Paused")
        w.tick(status="Paused")
        self.fake("two", title="Two", position_ms=90000)
        t = w.tick(title="Two")
        # The position belongs to the new player, not the one that was first.
        self.assertGreater(t["info"]["position"], 89e9)

    def test_restarted_player_is_picked_up_again(self):
        a = self.fake("one")
        w = self.widget()
        w.tick(title="Song")
        a.quit()
        w.wait(lambda m: m["type"] == "tick" and m["id"] == "")
        n = len(w.msgs)
        self.fake("one", title="Back")
        w.tick(title="Back", since=n)

    def test_short_stop_between_songs_does_not_flash(self):
        a = self.fake("one")
        w = self.widget()
        w.tick(title="Song")
        a.set(status="Stopped")
        time.sleep(0.6)
        a.set(status="Playing", title="Next song")
        w.tick(title="Next song")
        self.assertFalse([m for _, m in w.msgs if m["type"] == "tick" and not m["id"]])

    def test_browser_rules(self):
        self.fake("firefox.instance5", title="Some video", artist=["Channel"], album="")
        w = self.widget()
        time.sleep(0.6)
        self.assertEqual(w.msgs[-1][1]["id"], "")
        w.close()
        self.widget("vlc, firefox").tick(title="Some video")

    def test_browser_integration_wins_over_its_browser(self):
        self.fake("brave.instance4242", title="Tab")
        self.fake("plasma-browser-integration", title="Tab", pid=4242, url="https://music.youtube.com/watch?v=abc")
        w = self.widget()
        time.sleep(0.6)
        self.assertEqual(w.msgs[-1][1]["player"], "org.mpris.MediaPlayer2.plasma-browser-integration")

    def test_hanging_player_does_not_block(self):
        self.fake("dead", quirk="dead")
        self.fake("spotty", title="Fine")
        self.widget().tick(title="Fine", timeout=1.0)

    def test_clock_of_player_with_coarse_position(self):
        self.fake("stepper", step_ms=1000, position_ms=10000)
        start = time.monotonic()
        w = self.widget()
        w.tick(status="Playing")
        time.sleep(2.0)
        for _ in range(6):
            time.sleep(0.5)
            truth = 10000 + (time.monotonic() - start) * 1000
            # The fake started a moment before `start`; what matters is that we never lag by a step.
            self.assertLess(abs(w.position_ms() - truth), 250)
        # ... and that a steady clock is not re-sent over and over.
        self.assertLess(len(w.msgs), 12)

    def test_player_quits_while_being_told_to_play(self):
        f = self.fake("odd", quirk="ignore-play", status="Paused")
        w = self.widget()
        w.tick(status="Paused")
        w.send(cmd="play", player=f.name, seq="5")
        time.sleep(0.2)
        f.quit()
        self.assertFalse(w.wait(lambda m: m["type"] == "cmd_result", timeout=1)["ok"])
        w.wait(lambda m: m["type"] == "tick" and m["id"] == "")

    def test_seek(self):
        f = self.fake("stepper", step_ms=1000, position_ms=100000)
        w = self.widget()
        w.tick(status="Playing")
        time.sleep(1.8)
        for target in (20000, 150000):
            self.command("seek", f, seq=str(target), posMs=target)
            at = time.monotonic()
            for _ in range(8):
                time.sleep(0.25)
                self.assertLess(abs(w.position_ms() - target - (time.monotonic() - at) * 1000), 250)

    def test_exits_with_the_widget(self):
        w = self.widget()
        w.sock.shutdown(socket.SHUT_RDWR)
        w.proc.wait(3)


@unittest.skipIf(missing(), missing())
@unittest.skipIf(os.environ.get(PRIVATE), "already inside")
class PrivateBus(unittest.TestCase):
    def test_bridge(self):
        r = subprocess.run(["dbus-run-session", "--", sys.executable, __file__, "BridgeTests"],
                           env=dict(os.environ, **{PRIVATE: "1"}), capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
