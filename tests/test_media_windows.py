#!/usr/bin/env python3
"""Unit tests for helper/lovelylyrics/media_windows.py (run on Linux).

Run:  python3 -m unittest tests/test_media_windows.py -v
      (also: python3 -m unittest tests/test_media_windows.py tests/test_media_macos.py)

The winrt objects are faked with the same attribute/method names the real
pywinrt objects have (see the module docstring). No Windows needed.
"""
import asyncio
import os
import re
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "helper"))

from lovelylyrics import media_windows as mw  # noqa: E402

NOW = datetime.now(timezone.utc)


def now():
    """The time of the call (NOW is import time, which is stale in a long test run)."""
    return datetime.now(timezone.utc)
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 32
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


class FakeBuffer(bytes):
    def __new__(cls, data):
        obj = super().__new__(cls, data)
        obj.length = len(data)
        obj.capacity = max(len(data), 1)
        return obj


class FakeStream:
    def __init__(self, data):
        self._data = data
        self.size = len(data)

    async def read_async(self, buffer, count, options=0):
        n = min(count, len(self._data))
        memoryview(buffer)[:n] = self._data[:n]
        buffer.length = n
        return n

    def seek(self, position):
        pass

    def close(self):
        pass


class FakeMutableBuffer(bytearray):
    def __new__(cls, capacity):
        obj = super().__new__(cls, capacity)
        obj.capacity = capacity
        obj.length = capacity
        return obj


class FakeThumbnail:
    def __init__(self, data):
        self.data = data
        self.opens = 0

    async def open_read_async(self):
        self.opens += 1
        return FakeStream(self.data)


class FakeDataReader:
    def __init__(self, stream):
        self._stream = stream

    async def load_async(self, count):
        return min(count, self._stream.size)

    def read_buffer(self, length):
        return FakeBuffer(self._stream._data[:length])

    def close(self):
        pass


FAKE_STREAMS = SimpleNamespace(DataReader=FakeDataReader, Buffer=FakeBuffer,
                               InputStreamOptions=SimpleNamespace(READ_AHEAD=2))


def timeline(position_s=10.0, length_s=200.0, start_s=0.0, updated=None):
    return SimpleNamespace(
        start_time=timedelta(seconds=start_s),
        end_time=timedelta(seconds=start_s + length_s),
        position=timedelta(seconds=position_s),
        last_updated_time=updated if updated is not None else now(),
        min_seek_time=timedelta(0), max_seek_time=timedelta(seconds=length_s))


class FakePlayingEnum:
    """A status object with .name, like the real IntEnum."""
    def __init__(self, name):
        self.name = name


class FakeSession:
    def __init__(self, app_id="Spotify.exe", title="Song", artist="The Band",
                 album="The Album", status=4, tl=None, thumbnail=None,
                 seek_result=True):
        self.source_app_user_model_id = app_id
        self._props = SimpleNamespace(
            title=title, artist=artist, album_title=album, thumbnail=thumbnail)
        self.status = status
        self._tl = tl if tl is not None else timeline()
        self.handlers = {}
        self.calls = []
        self.seek_args = []
        self.seek_result = seek_result
        self.play_result = True
        self.pause_result = True

    # readings
    def get_playback_info(self):
        return SimpleNamespace(playback_status=self.status)

    def get_timeline_properties(self):
        return self._tl

    async def try_get_media_properties_async(self):
        return self._props

    # events (real ones return a token)
    def _add(self, name, handler):
        self.handlers.setdefault(name, []).append(handler)
        return object()

    def add_media_properties_changed(self, handler):
        return self._add("media_properties_changed", handler)

    def add_playback_info_changed(self, handler):
        return self._add("playback_info_changed", handler)

    def add_timeline_properties_changed(self, handler):
        return self._add("timeline_properties_changed", handler)

    def fire(self, name="playback_info_changed"):
        for handler in self.handlers.get(name, []):
            handler(self, None)

    # commands
    async def try_play_async(self):
        self.calls.append("play")
        if self.play_result:
            self.status = 4
        return self.play_result

    async def try_pause_async(self):
        self.calls.append("pause")
        if self.pause_result:
            self.status = 5
        return self.pause_result

    async def try_skip_next_async(self):
        self.calls.append("next")
        return True

    async def try_skip_previous_async(self):
        self.calls.append("previous")
        return True

    async def try_change_playback_position_async(self, arg):
        self.calls.append("seek")
        self.seek_args.append(arg)
        return self.seek_result


class FakeManager:
    def __init__(self, sessions, current=None):
        self._sessions = list(sessions)
        self._current = current if current is not None else (sessions[0] if sessions else None)
        self.handlers = []

    def get_sessions(self):
        return list(self._sessions)

    def get_current_session(self):
        return self._current

    def add_current_session_changed(self, handler):
        self.handlers.append(handler)
        return object()

    def add_sessions_changed(self, handler):
        self.handlers.append(handler)
        return object()


def make_source(emit, players="", **kw):
    kw.setdefault("confirm_timeout", 0.4)
    kw.setdefault("confirm_interval", 0.02)
    src = mw.WindowsMediaSource(emit, players, **kw)
    src._streams = FAKE_STREAMS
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
    def test_sanitize_player_name(self):
        self.assertEqual(mw.sanitize_player_name(r"C:\Program Files\Spotify.exe"),
                         "win:C__Program_Files_Spotify.exe")
        self.assertEqual(mw.sanitize_player_name("My App!"), "win:My_App!")
        self.assertEqual(mw.sanitize_player_name(""), "win:unknown")
        long = mw.sanitize_player_name("x" * 300)
        self.assertEqual(len(long), len("win:") + 200)
        self.assertRegex(long, r"^win:[A-Za-z0-9_.!\-]{1,200}$")

    def test_split_artists(self):
        self.assertEqual(mw.split_artists("A, B"), ["A", "B"])
        self.assertEqual(mw.split_artists("A & B"), ["A", "B"])
        self.assertEqual(mw.split_artists("A, B & C"), ["A", "B", "C"])
        self.assertEqual(mw.split_artists("A feat. B"), ["A feat. B"])
        self.assertEqual(mw.split_artists("A,B"), ["A,B"])
        self.assertEqual(mw.split_artists(""), [])
        self.assertEqual(mw.split_artists("  A  "), ["A"])

    def test_track_id_stable_and_formatted(self):
        a = mw.make_track_id("win:Spotify.exe", "T", "Artist", "Alb")
        b = mw.make_track_id("win:Spotify.exe", "T", "Artist", "Alb")
        c = mw.make_track_id("win:Spotify.exe", "Other", "Artist", "Alb")
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)
        self.assertRegex(a, r"^win-[0-9a-f]{16}$")

    def test_status_mapping(self):
        self.assertEqual(mw.mapped_status(4), "Playing")
        self.assertEqual(mw.mapped_status(5), "Paused")
        self.assertEqual(mw.mapped_status(3), "Stopped")
        self.assertEqual(mw.mapped_status(2), "Paused")   # CHANGING
        self.assertEqual(mw.mapped_status(1), "Paused")   # OPENED
        self.assertEqual(mw.mapped_status(0), "Stopped")  # CLOSED
        self.assertEqual(mw.mapped_status(FakePlayingEnum("PLAYING")), "Playing")
        self.assertEqual(mw.mapped_status("Paused"), "Paused")

    def test_timedelta_conversions(self):
        self.assertEqual(mw.timedelta_to_ns(timedelta(seconds=1, microseconds=1)),
                         1_000_001_000)
        self.assertEqual(mw.timedelta_to_ns(10_000_000), 1_000_000_000)  # 100-ns ticks
        self.assertEqual(mw.timedelta_to_ns(SimpleNamespace(duration=10_000_000)),
                         1_000_000_000)
        self.assertEqual(mw.timedelta_to_ns(None), 0)

    def test_extrapolation(self):
        length = 200 * 1_000_000_000
        pos = timedelta(seconds=10)
        # playing, updated 5 s ago -> +5 s
        out = mw.extrapolated_position_ns(pos, NOW - timedelta(seconds=5), "Playing", length, now=NOW)
        self.assertEqual(out, 15 * 1_000_000_000)
        # paused: no extrapolation
        out = mw.extrapolated_position_ns(pos, NOW - timedelta(seconds=5), "Paused", length, now=NOW)
        self.assertEqual(out, 10 * 1_000_000_000)
        # last_updated in the future -> ignored
        out = mw.extrapolated_position_ns(pos, NOW + timedelta(seconds=30), "Playing", length, now=NOW)
        self.assertEqual(out, 10 * 1_000_000_000)
        # decades-old timestamp -> ignored
        out = mw.extrapolated_position_ns(pos, datetime(1, 1, 1, tzinfo=timezone.utc),
                                          "Playing", length, now=NOW)
        self.assertEqual(out, 10 * 1_000_000_000)
        # clamp at length
        out = mw.extrapolated_position_ns(pos, NOW - timedelta(seconds=500), "Playing",
                                          length, now=NOW)
        self.assertEqual(out, length)

    def test_tick_due(self):
        base = mw.make_tick("win:app", "Playing", 10_000_000_000, 200_000_000_000,
                            "T", "A", ["A"], "Alb", "")
        self.assertTrue(mw.tick_due(None, 0.0, base, 0.0))
        # 1 s later, position advanced 1 s: extrapolated, not due.
        nxt = mw.make_tick("win:app", "Playing", 11_000_000_000, 200_000_000_000,
                           "T", "A", ["A"], "Alb", "")
        self.assertFalse(mw.tick_due(base, 100.0, nxt, 101.0))
        # seek: +30 s jump -> due
        seek = mw.make_tick("win:app", "Playing", 41_000_000_000, 200_000_000_000,
                            "T", "A", ["A"], "Alb", "")
        self.assertTrue(mw.tick_due(base, 100.0, seek, 101.0))
        # status change -> due
        paused = mw.make_tick("win:app", "Paused", 11_000_000_000, 200_000_000_000,
                              "T", "A", ["A"], "Alb", "")
        self.assertTrue(mw.tick_due(base, 100.0, paused, 101.0))
        # empty -> empty is not due
        self.assertFalse(mw.tick_due({"type": "tick", "id": ""}, 0.0, {"type": "tick", "id": ""}, 5.0))


class RefreshTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.msgs = []

    def source(self, players="", **kw):
        kw.setdefault("cache_dir", self.tmp.name)
        return make_source(self.msgs.append, players, **kw)

    async def test_tick_building(self):
        thumb = FakeThumbnail(JPG)
        sess = FakeSession(tl=timeline(position_s=10, length_s=200,
                                       updated=now() - timedelta(seconds=5)),
                           thumbnail=thumb)
        src = self.source()
        src._manager = FakeManager([sess])
        await src._refresh()
        ticks = ticks_of(self.msgs)
        self.assertEqual(len(ticks), 1)
        tick = ticks[0]
        self.assertEqual(set(tick.keys()), {"type", "id", "player", "info"})
        self.assertRegex(tick["id"], r"^win-[0-9a-f]{16}$")
        self.assertEqual(tick["player"], "win:Spotify.exe")
        info = tick["info"]
        self.assertEqual(set(info.keys()),
                         {"status", "position", "length", "title", "artist",
                          "artists", "album", "cover", "url"})
        self.assertEqual(info["status"], "Playing")
        # 10 s position + ~5 s since last_updated (NOW is import-time, so allow slack)
        self.assertTrue(14_000_000_000 <= info["position"] <= 16_000_000_000, info["position"])
        self.assertEqual(info["length"], 200 * 1_000_000_000)
        self.assertEqual(info["title"], "Song")
        self.assertEqual(info["artist"], "The Band")
        self.assertEqual(info["artists"], ["The Band"])
        self.assertEqual(info["album"], "The Album")
        self.assertEqual(info["url"], "")
        self.assertTrue(info["cover"].startswith("file:///"), info["cover"])
        cover_path = file_path(info["cover"])
        self.assertTrue(cover_path.is_file(), cover_path)
        self.assertEqual(cover_path.read_bytes(), JPG)
        self.assertRegex(cover_path.name, r"^cover-[0-9a-f]{16}\.jpg$")

    async def test_no_tick_when_nothing_changed_then_tick_on_seek_and_track(self):
        sess = FakeSession(tl=timeline(position_s=10, updated=now()))
        src = self.source()
        src._manager = FakeManager([sess])
        await src._refresh()
        await src._refresh()
        self.assertEqual(len(ticks_of(self.msgs)), 1)
        # seek while paused: +30 s
        sess.status = 5
        sess._tl = timeline(position_s=40, updated=now())
        await src._refresh()
        self.assertEqual(len(ticks_of(self.msgs)), 2)
        self.assertEqual(ticks_of(self.msgs)[-1]["info"]["status"], "Paused")
        self.assertEqual(ticks_of(self.msgs)[-1]["info"]["position"], 40 * 1_000_000_000)
        # track change
        sess._props = SimpleNamespace(title="Next Song", artist="The Band",
                                      album_title="The Album", thumbnail=None)
        sess._tl = timeline(position_s=0, updated=now())
        await src._refresh()
        self.assertEqual(len(ticks_of(self.msgs)), 3)
        self.assertEqual(ticks_of(self.msgs)[-1]["info"]["title"], "Next Song")
        self.assertNotEqual(ticks_of(self.msgs)[-1]["id"], ticks_of(self.msgs)[0]["id"])

    async def test_nothing_playing_emits_empty_once(self):
        sess = FakeSession(title="", tl=timeline())
        src = self.source()
        src._manager = FakeManager([sess])
        await src._refresh()
        await src._refresh()
        self.assertEqual(ticks_of(self.msgs), [{"type": "tick", "id": ""}])

    async def test_stopped_session_is_not_shown(self):
        sess = FakeSession(status=3)  # STOPPED with a title
        src = self.source()
        src._manager = FakeManager([sess])
        await src._refresh()
        self.assertEqual(ticks_of(self.msgs), [{"type": "tick", "id": ""}])

    async def test_playing_beats_paused_and_preference(self):
        paused_chrome = FakeSession(app_id="chrome.exe", title="Video", status=5)
        playing_spotify = FakeSession(app_id="Spotify.exe", title="Song", status=4)
        src = self.source(players="chrome")
        src._manager = FakeManager([paused_chrome, playing_spotify],
                                   current=paused_chrome)
        await src._refresh()
        self.assertEqual(ticks_of(self.msgs)[-1]["player"], "win:Spotify.exe")
        # both paused + preference: chrome wins
        playing_spotify.status = 5
        await src._refresh()
        self.assertEqual(ticks_of(self.msgs)[-1]["player"], "win:chrome.exe")

    async def test_cover_via_read_async_fallback(self):
        # streams module without DataReader: the Buffer/read_async path is used.
        sess = FakeSession(thumbnail=FakeThumbnail(PNG))
        src = self.source()
        src._streams = SimpleNamespace(
            Buffer=FakeMutableBuffer,
            InputStreamOptions=SimpleNamespace(READ_AHEAD=2))
        src._manager = FakeManager([sess])
        await src._refresh()
        cover = ticks_of(self.msgs)[-1]["info"]["cover"]
        self.assertTrue(cover.endswith(".png"), cover)
        self.assertEqual(file_path(cover).read_bytes(), PNG)

    async def test_cover_png_and_failure(self):
        sess = FakeSession(thumbnail=FakeThumbnail(PNG))
        src = self.source()
        src._manager = FakeManager([sess])
        await src._refresh()
        self.assertTrue(ticks_of(self.msgs)[-1]["info"]["cover"].endswith(".png"))
        # unsupported image bytes -> cover ""
        sess2 = FakeSession(title="Weird", thumbnail=FakeThumbnail(b"GIF89a...."))
        src._manager = FakeManager([sess2])
        await src._refresh()
        self.assertEqual(ticks_of(self.msgs)[-1]["info"]["cover"], "")
        # no thumbnail -> ""
        sess3 = FakeSession(title="NoThumb", thumbnail=None)
        src._manager = FakeManager([sess3])
        await src._refresh()
        self.assertEqual(ticks_of(self.msgs)[-1]["info"]["cover"], "")

    async def test_cover_cache_reused_and_pruned_to_eight(self):
        covers = Path(self.tmp.name) / "covers"
        covers.mkdir(parents=True)
        for i in range(9):
            p = covers / f"cover-old{i:015d}.jpg"[:28]
            p = covers / f"cover-{i:016d}.jpg"
            p.write_bytes(JPG)
            old = time.time() - (1000 - i * 100)
            os.utime(p, (old, old))
        thumb = FakeThumbnail(JPG)
        sess = FakeSession(thumbnail=thumb)
        src = self.source()
        src._manager = FakeManager([sess])
        await src._refresh()
        await src._refresh()  # same track: thumbnail not re-opened
        self.assertEqual(thumb.opens, 1)
        remaining = list(covers.glob("cover-*"))
        self.assertLessEqual(len(remaining), 8)

    async def test_artists_split_in_tick(self):
        sess = FakeSession(artist="A, B & C", tl=timeline(updated=now()))
        src = self.source()
        src._manager = FakeManager([sess])
        await src._refresh()
        info = ticks_of(self.msgs)[-1]["info"]
        self.assertEqual(info["artist"], "A, B & C")
        self.assertEqual(info["artists"], ["A", "B", "C"])


class CommandTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.msgs = []

    def source(self, sess, **kw):
        kw.setdefault("cache_dir", self.tmp.name)
        src = make_source(self.msgs.append, **kw)
        src._manager = FakeManager([sess])
        return src

    async def test_play_pause_next_seek_dispatch(self):
        sess = FakeSession(status=5, tl=timeline(start_s=5, updated=now()))  # paused
        src = self.source(sess)
        await src._refresh()
        player = ticks_of(self.msgs)[-1]["player"]
        src.command({"cmd": "play", "player": player, "posMs": 0, "seq": "1"})
        self.assertTrue(await wait_for(lambda: len(results_of(self.msgs)) >= 1))
        self.assertEqual(sess.calls, ["play"])
        self.assertEqual(results_of(self.msgs)[-1],
                         {"type": "cmd_result", "ok": True, "action": "play",
                          "seq": "1", "error": ""})
        src.command({"cmd": "pause", "player": player, "posMs": 0, "seq": "2"})
        self.assertTrue(await wait_for(lambda: len(results_of(self.msgs)) >= 2))
        self.assertEqual(sess.calls[-1], "pause")
        self.assertTrue(results_of(self.msgs)[-1]["ok"])
        src.command({"cmd": "next", "player": player, "posMs": 0, "seq": "3"})
        self.assertTrue(await wait_for(lambda: len(results_of(self.msgs)) >= 3))
        self.assertEqual(sess.calls[-1], "next")
        self.assertTrue(results_of(self.msgs)[-1]["ok"])
        src.command({"cmd": "previous", "player": player, "posMs": 0, "seq": "4"})
        self.assertTrue(await wait_for(lambda: len(results_of(self.msgs)) >= 4))
        self.assertEqual(sess.calls[-1], "previous")
        # seek: posMs 12000 with start_time 5 s -> 50_000_000 + 120_000_000 ticks
        src.command({"cmd": "seek", "player": player, "posMs": 12000, "seq": "5"})
        self.assertTrue(await wait_for(lambda: len(results_of(self.msgs)) >= 5))
        self.assertEqual(sess.seek_args[-1], 170_000_000)
        self.assertTrue(results_of(self.msgs)[-1]["ok"])

    async def test_player_mismatch_is_gone(self):
        sess = FakeSession(status=4, tl=timeline(updated=now()))
        src = self.source(sess)
        await src._refresh()
        src.command({"cmd": "next", "player": "win:someoneelse.exe", "posMs": 0, "seq": "9"})
        self.assertTrue(await wait_for(lambda: len(results_of(self.msgs)) >= 1))
        result = results_of(self.msgs)[-1]
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "the player is gone")
        self.assertEqual(sess.calls, [])

    async def test_pause_confirmation_timeout(self):
        sess = FakeSession(status=4, tl=timeline(updated=now()))
        src = self.source(sess)
        await src._refresh()
        player = ticks_of(self.msgs)[-1]["player"]
        sess.pause_result = True       # call succeeds...
        orig = sess.try_pause_async

        async def stubborn_pause():
            sess.calls.append("pause")
            return True                # ...but the status never changes
        sess.try_pause_async = stubborn_pause
        src.command({"cmd": "pause", "player": player, "posMs": 0, "seq": "7"})
        self.assertTrue(await wait_for(lambda: len(results_of(self.msgs)) >= 1))
        result = results_of(self.msgs)[-1]
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "the player did not respond")
        self.assertEqual(result["action"], "pause")

    async def test_seek_timedelta_fallback(self):
        sess = FakeSession(status=4, tl=timeline(start_s=5, updated=now()))

        async def picky_seek(arg):
            if isinstance(arg, int):
                raise TypeError("want a timedelta")
            sess.calls.append("seek")
            sess.seek_args.append(arg)
            return True
        sess.try_change_playback_position_async = picky_seek
        src = self.source(sess)
        await src._refresh()
        player = ticks_of(self.msgs)[-1]["player"]
        src.command({"cmd": "seek", "player": player, "posMs": 12000, "seq": "6"})
        self.assertTrue(await wait_for(lambda: len(results_of(self.msgs)) >= 1))
        self.assertTrue(results_of(self.msgs)[-1]["ok"])
        self.assertEqual(sess.seek_args[-1], timedelta(seconds=17))

    async def test_sync_reemits_tick_without_result(self):
        sess = FakeSession(status=4, tl=timeline(updated=now()))
        src = self.source(sess)
        await src._refresh()
        self.assertEqual(len(ticks_of(self.msgs)), 1)
        src.command({"cmd": "sync", "player": ticks_of(self.msgs)[-1]["player"],
                     "posMs": 0, "seq": "3"})
        self.assertTrue(await wait_for(lambda: len(ticks_of(self.msgs)) >= 2))
        self.assertEqual(results_of(self.msgs), [])


class RunLoopTest(unittest.IsolatedAsyncioTestCase):
    async def test_run_polls_and_reacts_to_events(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        msgs = []
        sess = FakeSession(status=4, tl=timeline(position_s=10, updated=now()))
        manager = FakeManager([sess])

        class FakeMgrCls:
            @staticmethod
            async def request_async():
                return manager

        control = SimpleNamespace(
            GlobalSystemMediaTransportControlsSessionManager=FakeMgrCls)
        src = mw.WindowsMediaSource(msgs.append, "", cache_dir=tmp.name,
                                    poll_interval=0.05, confirm_timeout=0.4,
                                    confirm_interval=0.02, modules=(control, FAKE_STREAMS))
        task = asyncio.ensure_future(src.run())
        try:
            self.assertTrue(await wait_for(lambda: len(ticks_of(msgs)) >= 1))
            self.assertEqual(ticks_of(msgs)[-1]["info"]["status"], "Playing")
            # session events were registered on the session and the manager
            self.assertIn("playback_info_changed", sess.handlers)
            self.assertTrue(manager.handlers)
            sess.status = 5
            sess.fire("playback_info_changed")
            self.assertTrue(await wait_for(
                lambda: ticks_of(msgs) and ticks_of(msgs)[-1]["info"]["status"] == "Paused"))
        finally:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass


if __name__ == "__main__":
    unittest.main()
