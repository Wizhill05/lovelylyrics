#!/usr/bin/env python3
"""Unit tests for helper/lovelylyrics/media_macos.py (run on Linux).

Run:  python3 -m unittest tests/test_media_macos.py -v
      (also: python3 -m unittest tests/test_media_windows.py tests/test_media_macos.py)

The osascript runner is faked; AppleScript itself never runs here.
"""
import asyncio
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "helper"))

from lovelylyrics import media_macos as mm  # noqa: E402

US, RS = mm.US, mm.RS
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 32
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def record(app, state, title, artist, album, duration, position, artwork=""):
    return US.join([app, state, title, artist, album, str(duration), str(position), artwork])


def query_text(*records):
    return RS.join(records)


class FakeRunner:
    """Stand-in for MacMediaSource._run_osascript, dispatched by script content."""

    def __init__(self):
        self.calls = []
        self.query = ("", 0, "")          # (stdout, rc, stderr) for QUERY_SCRIPT
        self.command_rc = 0
        self.artwork_bytes = JPG
        self.artwork_rc = 0
        self.on_command = None            # optional hook(script) -> maybe mutates query

    async def __call__(self, script, timeout=None):
        self.calls.append(script)
        if script == mm.QUERY_SCRIPT:
            out, rc, err = self.query
            return rc, out, err
        if "raw data of artwork" in script:
            if self.artwork_rc == 0:
                m = re.search(r'POSIX file "((?:[^"\\]|\\.)*)"', script)
                self.assert_path = m.group(1).replace('\\"', '"').replace("\\\\", "\\")
                Path(self.assert_path).write_bytes(self.artwork_bytes)
            return self.artwork_rc, "", "" if self.artwork_rc == 0 else "execution error (-50)"
        if self.on_command:
            self.on_command(script)
        return self.command_rc, "", "" if self.command_rc == 0 else "execution error (-1700)"


def make_source(msgs, runner, players="", **kw):
    kw.setdefault("confirm_timeout", 0.4)
    kw.setdefault("confirm_interval", 0.02)
    src = mm.MacMediaSource(msgs.append, players, **kw)
    src._run_osascript = runner
    return src


async def wait_for(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(0.01)
    return predicate()


def file_path(uri):
    return Path(unquote(urlsplit(uri).path))


def ticks_of(msgs):
    return [m for m in msgs if m.get("type") == "tick"]


def results_of(msgs):
    return [m for m in msgs if m.get("type") == "cmd_result"]


class PureHelpersTest(unittest.TestCase):
    def test_parse_commas_and_newlines_in_titles(self):
        text = query_text(
            record("spotify", "playing", "Hello, World\nSecond Line", "A, B", "Alb, X",
                   213000, "12.5", "https://i.scdn.co/img.jpg"),
            record("music", "paused", "Song, Live", "C & D", "Why", "180.25", "3"))
        recs = mm.parse_records(text)
        self.assertEqual(len(recs), 2)
        sp, mu = recs
        self.assertEqual(sp.player, "mac:spotify")
        self.assertEqual(sp.title, "Hello, World\nSecond Line")
        self.assertEqual(sp.artist, "A, B")
        self.assertEqual(sp.artists, ["A", "B"])
        self.assertEqual(sp.album, "Alb, X")
        self.assertEqual(sp.length_ns, 213000 * 1_000_000)       # Spotify ms -> ns
        self.assertEqual(sp.position_ns, 12_500_000_000)         # seconds -> ns
        self.assertEqual(sp.cover_url, "https://i.scdn.co/img.jpg")
        self.assertEqual(mu.player, "mac:music")
        self.assertEqual(mu.length_ns, 180_250_000_000)          # Music seconds -> ns
        self.assertEqual(mu.position_ns, 3 * 1_000_000_000)
        self.assertEqual(mu.artists, ["C", "D"])

    def test_parse_float_decimal_comma(self):
        self.assertEqual(mm.parse_float("12,5"), 12.5)
        self.assertEqual(mm.parse_float("1,234.5"), 1234.5)
        self.assertEqual(mm.parse_float(""), 0.0)
        self.assertEqual(mm.parse_float("junk"), 0.0)

    def test_parse_empty_and_garbage(self):
        self.assertEqual(mm.parse_records(""), [])
        self.assertEqual(mm.parse_records("no separators here"), [])
        self.assertEqual(mm.parse_records(query_text(record("vlc", "playing", "T", "A", "B", 1, 1))), [])

    def test_track_id_and_split(self):
        a = mm.make_track_id("mac:spotify", "T", "A", "Alb")
        self.assertEqual(a, mm.make_track_id("mac:spotify", "T", "A", "Alb"))
        self.assertRegex(a, r"^mac-[0-9a-f]{16}$")
        self.assertNotEqual(a, mm.make_track_id("mac:music", "T", "A", "Alb"))
        self.assertEqual(mm.split_artists("A feat. B"), ["A feat. B"])

    def test_scripts_contain_no_song_data(self):
        self.assertIn('application id "com.spotify.client" is running', mm.QUERY_SCRIPT)
        self.assertIn('application id "com.apple.Music" is running', mm.QUERY_SCRIPT)
        self.assertIn('tell application id "com.spotify.client" to play',
                      mm.command_script(mm.SPOTIFY_BUNDLE, "play"))
        self.assertIn("set player position to 90.500",
                      mm.seek_script(mm.MUSIC_BUNDLE, 90.5))
        self.assertIn("raw data of artwork 1 of current track", mm.ARTWORK_SCRIPT_TEMPLATE)


class PollTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.msgs = []
        self.runner = FakeRunner()

    def source(self, players="", **kw):
        kw.setdefault("cache_dir", self.tmp.name)
        return make_source(self.msgs, self.runner, players, **kw)

    async def test_spotify_tick_building(self):
        self.runner.query = (query_text(record(
            "spotify", "playing", "Song", "A, B", "Album", 200000, 10.0,
            "https://i.scdn.co/x.jpg")), 0, "")
        src = self.source()
        await src._poll_once()
        ticks = ticks_of(self.msgs)
        self.assertEqual(len(ticks), 1)
        tick = ticks[0]
        self.assertEqual(set(tick.keys()), {"type", "id", "player", "info"})
        self.assertRegex(tick["id"], r"^mac-[0-9a-f]{16}$")
        self.assertEqual(tick["player"], "mac:spotify")
        info = tick["info"]
        self.assertEqual(info["status"], "Playing")
        self.assertEqual(info["position"], 10 * 1_000_000_000)
        self.assertEqual(info["length"], 200 * 1_000_000_000)
        self.assertEqual(info["artists"], ["A", "B"])
        self.assertEqual(info["cover"], "https://i.scdn.co/x.jpg")
        self.assertEqual(info["url"], "")

    async def test_music_artwork_written_once_per_track(self):
        self.runner.query = (query_text(record(
            "music", "playing", "Tune", "Singer", "Record", 190, 5)), 0, "")
        src = self.source()
        await src._poll_once()
        cover = ticks_of(self.msgs)[-1]["info"]["cover"]
        self.assertTrue(cover.startswith("file:///"), cover)
        path = file_path(cover)
        self.assertTrue(path.is_file(), path)
        self.assertEqual(path.read_bytes(), JPG)
        self.assertRegex(path.name, r"^cover-[0-9a-f]{16}\.jpg$")
        artwork_calls = [c for c in self.runner.calls if "raw data of artwork" in c]
        self.assertEqual(len(artwork_calls), 1)
        await src._poll_once()
        artwork_calls = [c for c in self.runner.calls if "raw data of artwork" in c]
        self.assertEqual(len(artwork_calls), 1)  # cached for this track
        self.assertEqual(len(ticks_of(self.msgs)), 1)  # and no duplicate tick

    async def test_music_artwork_failure_means_empty_cover(self):
        self.runner.artwork_rc = 1
        self.runner.query = (query_text(record(
            "music", "playing", "Tune", "Singer", "Record", 190, 5)), 0, "")
        src = self.source()
        await src._poll_once()
        self.assertEqual(ticks_of(self.msgs)[-1]["info"]["cover"], "")

    async def test_choice_playing_then_last_playing(self):
        paused_both = query_text(
            record("spotify", "paused", "S Song", "A", "Alb", 200000, 10),
            record("music", "paused", "M Song", "B", "Alb", 180, 5))
        self.runner.query = (paused_both, 0, "")
        src = self.source()
        await src._poll_once()
        # Nothing was ever seen playing -> nothing reported (per the brief).
        self.assertEqual(ticks_of(self.msgs), [{"type": "tick", "id": ""}])
        # Spotify starts playing.
        self.runner.query = (query_text(
            record("spotify", "playing", "S Song", "A", "Alb", 200000, 11),
            record("music", "paused", "M Song", "B", "Alb", 180, 5)), 0, "")
        await src._poll_once()
        self.assertEqual(ticks_of(self.msgs)[-1]["player"], "mac:spotify")
        self.assertEqual(ticks_of(self.msgs)[-1]["info"]["status"], "Playing")
        # Both paused now: keep showing the last one seen playing.
        self.runner.query = (paused_both, 0, "")
        await src._poll_once()
        self.assertEqual(ticks_of(self.msgs)[-1]["player"], "mac:spotify")
        self.assertEqual(ticks_of(self.msgs)[-1]["info"]["status"], "Paused")

    async def test_no_tick_when_unchanged_tick_on_seek_and_track(self):
        def q(pos, title="Song"):
            return (query_text(record("music", "paused", title, "Singer", "Alb", 200, pos)), 0, "")
        # Prime "last playing" so paused Music is shown.
        self.runner.query = (query_text(record("music", "playing", "Song", "Singer", "Alb", 200, 1)), 0, "")
        src = self.source()
        await src._poll_once()
        self.runner.query = q(10)
        await src._poll_once()
        count = len(ticks_of(self.msgs))
        await src._poll_once()
        self.assertEqual(len(ticks_of(self.msgs)), count)
        self.runner.query = q(80)   # seek while paused
        await src._poll_once()
        self.assertEqual(len(ticks_of(self.msgs)), count + 1)
        self.assertEqual(ticks_of(self.msgs)[-1]["info"]["position"], 80 * 1_000_000_000)
        self.runner.query = q(0, title="Other Song")
        await src._poll_once()
        self.assertEqual(ticks_of(self.msgs)[-1]["info"]["title"], "Other Song")

    async def test_unauthorized_process_error_logged_once(self):
        self.runner.query = ("", 1, "execution error: Not authorized to send Apple events. (-1743)")
        src = self.source()
        with self.assertLogs("lovelylyrics.media_macos", level="WARNING") as captured:
            await src._poll_once()
            await src._poll_once()
        auth = [line for line in captured.output if "Automation" in line]
        self.assertEqual(len(auth), 1)
        self.assertEqual(ticks_of(self.msgs), [{"type": "tick", "id": ""}])

    async def test_unauthorized_record_logged_once_per_app(self):
        unauth = query_text(
            record("spotify", "unauthorized", "", "", "", "", ""),
            record("music", "playing", "Tune", "Singer", "Alb", 100, 2))
        self.runner.query = (unauth, 0, "")
        src = self.source()
        with self.assertLogs("lovelylyrics.media_macos", level="WARNING") as captured:
            await src._poll_once()
            await src._poll_once()
        auth = [line for line in captured.output if "control Spotify" in line]
        self.assertEqual(len(auth), 1)
        # Music still reports.
        self.assertEqual(ticks_of(self.msgs)[-1]["player"], "mac:music")

    async def test_run_loop_polls(self):
        self.runner.query = (query_text(record(
            "spotify", "playing", "Song", "A", "Alb", 100000, 1,
            "https://i.scdn.co/x.jpg")), 0, "")
        src = self.source(poll_interval=0.05)
        task = asyncio.ensure_future(src.run())
        try:
            self.assertTrue(await wait_for(lambda: len(ticks_of(self.msgs)) >= 1))
            self.assertEqual(ticks_of(self.msgs)[-1]["player"], "mac:spotify")
        finally:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass


class CommandTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.msgs = []
        self.runner = FakeRunner()
        self.runner.query = (query_text(record(
            "spotify", "playing", "Song, With Commas", "A", "Alb", 200000, 10,
            "https://i.scdn.co/x.jpg")), 0, "")

    def source(self, **kw):
        kw.setdefault("cache_dir", self.tmp.name)
        return make_source(self.msgs, self.runner, **kw)

    async def test_next_seek_dispatch_and_no_song_data_in_scripts(self):
        src = self.source()
        await src._poll_once()
        player = ticks_of(self.msgs)[-1]["player"]
        self.runner.calls.clear()
        src.command({"cmd": "next", "player": player, "posMs": 0, "seq": "1"})
        self.assertTrue(await wait_for(lambda: len(results_of(self.msgs)) >= 1))
        self.assertEqual(results_of(self.msgs)[-1],
                         {"type": "cmd_result", "ok": True, "action": "next",
                          "seq": "1", "error": ""})
        self.assertIn('tell application id "com.spotify.client" to next track',
                      self.runner.calls)
        src.command({"cmd": "seek", "player": player, "posMs": 90500, "seq": "2"})
        self.assertTrue(await wait_for(lambda: len(results_of(self.msgs)) >= 2))
        self.assertTrue(any("set player position to 90.500" in c for c in self.runner.calls))
        for script in self.runner.calls:
            self.assertNotIn("Song, With Commas", script)

    async def test_play_confirmed_and_pause_timeout(self):
        src = self.source()
        await src._poll_once()
        player = ticks_of(self.msgs)[-1]["player"]

        def on_command(script):
            if " to pause" in script:
                self.runner.query = (query_text(record(
                    "spotify", "paused", "Song, With Commas", "A", "Alb", 200000, 10)), 0, "")
            elif " to play" in script:
                self.runner.query = (query_text(record(
                    "spotify", "playing", "Song, With Commas", "A", "Alb", 200000, 10)), 0, "")
        self.runner.on_command = on_command
        src.command({"cmd": "pause", "player": player, "posMs": 0, "seq": "3"})
        self.assertTrue(await wait_for(lambda: len(results_of(self.msgs)) >= 1))
        self.assertTrue(results_of(self.msgs)[-1]["ok"])
        # Now the player stubbornly stays paused when asked to play.
        self.runner.on_command = lambda script: None
        src.command({"cmd": "play", "player": player, "posMs": 0, "seq": "4"})
        self.assertTrue(await wait_for(lambda: len(results_of(self.msgs)) >= 2))
        result = results_of(self.msgs)[-1]
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "the player did not respond")

    async def test_player_mismatch_is_gone(self):
        src = self.source()
        await src._poll_once()
        self.runner.calls.clear()
        src.command({"cmd": "next", "player": "mac:music", "posMs": 0, "seq": "9"})
        self.assertTrue(await wait_for(lambda: len(results_of(self.msgs)) >= 1))
        result = results_of(self.msgs)[-1]
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "the player is gone")
        self.assertEqual(self.runner.calls, [])

    async def test_sync_reemits_tick_without_result(self):
        src = self.source()
        await src._poll_once()
        before = len(ticks_of(self.msgs))
        src.command({"cmd": "sync", "player": "mac:spotify", "posMs": 0, "seq": "5"})
        self.assertTrue(await wait_for(lambda: len(ticks_of(self.msgs)) > before))
        self.assertEqual(results_of(self.msgs), [])


if __name__ == "__main__":
    unittest.main()
