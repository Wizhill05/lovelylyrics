"""Android port of the helper (docs/ANDROID.md): the in-process media source
fed by Kotlin (media_android.push / MediaBridge commands) and the per-launch
token that replaces the same-user check where /proc/net/tcp is unreadable.

Run:  cd tests && PYTHONPATH=../helper python3 -m unittest test_android -v
"""
import asyncio
import json
import os
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "helper"))
from lovelylyrics import media, media_android, server  # noqa: E402


def sample_tick(**info_over):
    info = {
        "status": "Playing", "position": 1_000_000_000, "length": 200_000_000_000,
        "title": "Song <b>One</b>", "artist": "The Artist", "artists": ["The Artist"],
        "album": "The Album", "cover": "", "url": "",
    }
    info.update(info_over)
    return {"type": "tick", "id": "and-0123456789abcdef",
            "player": "android:com.example.player", "info": info}


class AndroidStateTestCase(unittest.TestCase):
    """Keep the module-level push target and java hook pristine between tests."""

    def setUp(self):
        self._saved_java_command = media_android._java_command
        media_android._current_source = None

    def tearDown(self):
        media_android._java_command = self._saved_java_command
        media_android._current_source = None


class PlatformKeyTests(AndroidStateTestCase):
    def test_getandroidapilevel_means_android(self):
        with mock.patch.object(sys, "getandroidapilevel", lambda: 33, create=True):
            self.assertEqual(media._platform_key(), "android")
            self.assertEqual(media.media_source_name(), "android")

    def test_sys_platform_android_means_android(self):
        with mock.patch.object(sys, "platform", "android"):
            self.assertEqual(media._platform_key(), "android")

    def test_explicit_android_argument(self):
        self.assertEqual(media._platform_key("android"), "android")

    def test_explicit_platform_wins_over_the_fake(self):
        with mock.patch.object(sys, "getandroidapilevel", lambda: 33, create=True):
            self.assertEqual(media._platform_key("linux"), "linux")
            self.assertEqual(media._platform_key("win32"), "win32")
            self.assertEqual(media._platform_key("darwin"), "darwin")

    def test_desktop_keys_unchanged(self):
        self.assertEqual(media._platform_key("win32"), "win32")
        self.assertEqual(media._platform_key("win"), "win32")
        self.assertEqual(media._platform_key("darwin"), "darwin")
        self.assertEqual(media._platform_key("linux"), "linux")
        self.assertEqual(media.media_source_name("linux"), "linux bridge")

    def test_pick_source_builds_the_android_source(self):
        with mock.patch.object(sys, "getandroidapilevel", lambda: 33, create=True):
            src = media.pick_source("", lambda msg: None)
        self.assertIsInstance(src, media_android.AndroidMediaSource)
        self.assertEqual(src.name, "android")


class PushTests(AndroidStateTestCase):
    def run_source(self, scenario):
        """Run an AndroidMediaSource to registration, run scenario(src, emitted), cancel."""
        emitted = []
        calls = []
        media_android._java_command = lambda msg: calls.append(dict(msg))

        async def main():
            src = media_android.AndroidMediaSource(emitted.append)
            task = asyncio.create_task(src.run())
            await asyncio.sleep(0.05)  # let run() register and send its sync
            try:
                await scenario(src)
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            return src

        src = asyncio.run(main())
        return src, emitted, calls

    def test_run_sends_one_sync_and_unregisters_on_cancel(self):
        emitted = []
        calls = []
        media_android._java_command = lambda msg: calls.append(dict(msg))

        async def go():
            src = media_android.AndroidMediaSource(emitted.append)
            task = asyncio.create_task(src.run())
            await asyncio.sleep(0.05)
            self.assertIs(media_android._current_source, src)
            self.assertEqual(calls, [{"cmd": "sync"}])
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            self.assertIsNone(media_android._current_source)
            return src

        asyncio.run(go())

    def test_push_routes_a_tick_to_the_running_source(self):
        async def scenario(src):
            media_android.push(json.dumps(sample_tick()))

        _, emitted, _ = self.run_source(scenario)
        self.assertEqual(len(emitted), 1)
        self.assertEqual(emitted[0]["type"], "tick")
        self.assertEqual(emitted[0]["id"], "and-0123456789abcdef")
        self.assertEqual(emitted[0]["player"], "android:com.example.player")
        # Page-facing data stays text, exactly as pushed (never HTML-escaped).
        self.assertEqual(emitted[0]["info"]["title"], "Song <b>One</b>")

    def test_push_from_another_thread(self):
        async def scenario(src):
            thread = threading.Thread(
                target=lambda: media_android.push(json.dumps(sample_tick())))
            thread.start()
            thread.join(5)
            await asyncio.sleep(0.1)

        _, emitted, _ = self.run_source(scenario)
        self.assertEqual(len(emitted), 1)

    def test_duplicate_ticks_are_deduplicated(self):
        async def scenario(src):
            media_android.push(json.dumps(sample_tick()))
            media_android.push(json.dumps(sample_tick()))
            media_android.push(json.dumps(sample_tick(position=1_100_000_000)))
            media_android.push(json.dumps(sample_tick(title="Song <b>Two</b>")))

        _, emitted, _ = self.run_source(scenario)
        self.assertEqual(len(emitted), 2)
        self.assertEqual(emitted[1]["info"]["title"], "Song <b>Two</b>")

    def test_nothing_playing_tick_dedupes_and_transitions(self):
        async def scenario(src):
            media_android.push(json.dumps({"type": "tick", "id": ""}))
            media_android.push(json.dumps({"type": "tick", "id": ""}))
            media_android.push(json.dumps(sample_tick()))
            media_android.push(json.dumps({"type": "tick", "id": ""}))
            media_android.push(json.dumps({"type": "tick", "id": ""}))

        _, emitted, _ = self.run_source(scenario)
        self.assertEqual([m["id"] for m in emitted], ["", "and-0123456789abcdef", ""])

    def test_cmd_result_always_passes_through(self):
        answer = {"type": "cmd_result", "ok": True, "action": "pause", "seq": "3", "error": ""}

        async def scenario(src):
            media_android.push(json.dumps(answer))
            media_android.push(json.dumps(answer))

        _, emitted, _ = self.run_source(scenario)
        self.assertEqual(emitted, [answer, answer])

    def test_bad_json_is_ignored_never_raised(self):
        async def scenario(src):
            for bad in ("not json", "", "[]", "42", '"tick"', "{", None, 42):
                media_android.push(bad)  # must not raise
            media_android.push(json.dumps(sample_tick()))

        _, emitted, _ = self.run_source(scenario)
        self.assertEqual(len(emitted), 1)

    def test_push_with_no_source_running_is_dropped(self):
        media_android.push(json.dumps(sample_tick()))  # no source: dropped, no raise
        media_android._java_command = lambda msg: None
        emitted = []

        async def go():
            src = media_android.AndroidMediaSource(emitted.append)
            task = asyncio.create_task(src.run())
            await asyncio.sleep(0.05)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

        asyncio.run(go())
        self.assertEqual(emitted, [])

    def test_tick_fields_are_validated_lightly(self):
        bad = sample_tick(title=42, artist=None, artists="not-a-list",
                          position="soon", length=-5, status=" buffering ")
        bad["id"] = 1234  # a non-string id drops the tick outright

        async def scenario(src):
            media_android.push(json.dumps(bad))
            media_android.push(json.dumps(sample_tick(
                title=42, artist=None, artists="not-a-list", position="soon",
                length=-5, status="buffering", cover=7)))

        _, emitted, _ = self.run_source(scenario)
        self.assertEqual(len(emitted), 1)
        info = emitted[0]["info"]
        self.assertEqual(info["title"], "")
        self.assertEqual(info["artist"], "")
        self.assertEqual(info["artists"], [])
        self.assertEqual(info["position"], 0)
        self.assertEqual(info["length"], 0)
        self.assertEqual(info["status"], "Stopped")
        self.assertEqual(info["cover"], "")
        for value in (info["title"], info["artist"], info["album"], info["cover"]):
            self.assertIsInstance(value, str)
        for value in (info["position"], info["length"]):
            self.assertIs(type(value), int)


class CommandTests(AndroidStateTestCase):
    CMD = {"cmd": "pause", "player": "android:com.example.player", "posMs": 0, "seq": "7"}

    def test_command_calls_the_injected_java_function(self):
        calls = []
        media_android._java_command = lambda msg: calls.append(msg)
        emitted = []
        src = media_android.AndroidMediaSource(emitted.append)
        src.command(dict(self.CMD))
        self.assertEqual(calls, [self.CMD])
        self.assertEqual(emitted, [])  # Kotlin answers with its own cmd_result push

    def test_default_java_command_sends_json_to_the_bridge_class(self):
        sent = {}

        class FakeBridge:
            @staticmethod
            def command(text):
                sent["json"] = text

        def fake_jclass(name):
            sent["class"] = name
            return FakeBridge

        fake_java = types.ModuleType("java")
        fake_java.jclass = fake_jclass
        src = media_android.AndroidMediaSource(lambda msg: None)
        with mock.patch.dict(sys.modules, {"java": fake_java}):
            media_android._java_command = self._saved_java_command
            src.command(dict(self.CMD))
        self.assertEqual(sent["class"], "io.github.wizhill05.lovelylyrics.MediaBridge")
        self.assertEqual(json.loads(sent["json"]), self.CMD)

    def test_command_failure_emits_cmd_result_not_ok(self):
        def boom(msg):
            raise RuntimeError("no java here")

        media_android._java_command = boom
        emitted = []
        src = media_android.AndroidMediaSource(emitted.append)
        src.command(dict(self.CMD))
        self.assertEqual(len(emitted), 1)
        (result,) = emitted
        self.assertEqual(result["type"], "cmd_result")
        self.assertFalse(result["ok"])
        self.assertEqual(result["action"], "pause")
        self.assertEqual(result["seq"], "7")
        self.assertIn("RuntimeError", result["error"])
        self.assertIn("no java here", result["error"])

    def test_sync_failure_emits_nothing(self):
        def boom(msg):
            raise ImportError("No module named 'java'")

        media_android._java_command = boom
        emitted = []
        src = media_android.AndroidMediaSource(emitted.append)
        src.command({"cmd": "sync"})
        self.assertEqual(emitted, [])

    def test_command_ignores_non_dicts(self):
        calls = []
        media_android._java_command = lambda msg: calls.append(msg)
        src = media_android.AndroidMediaSource(lambda msg: None)
        src.command("pause")
        src.command(None)
        self.assertEqual(calls, [])


class FakeWriter:
    def __init__(self, ip="127.0.0.1", port=54321):
        self._peer = (ip, port)

    def get_extra_info(self, name):
        return self._peer if name == "peername" else None


def make_helper(tmp, token=None):
    env = {} if token is None else {"LYL_ANDROID_TOKEN": token}
    with mock.patch.dict(os.environ, env, clear=False):
        if token is None:
            os.environ.pop("LYL_ANDROID_TOKEN", None)
        settings = server.Settings(lyrics_dir=f"{tmp}/lyrics",
                                   offsets_file=f"{tmp}/offsets.json")
        return server.Helper(settings)


def page_req(cookie=None):
    headers = {} if cookie is None else {"cookie": cookie}
    return server.Request("GET", "/ws", headers)


class CookieCheckTests(AndroidStateTestCase):
    def test_token_is_read_at_init_not_import(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"LYL_ANDROID_TOKEN": "init-token"}):
                settings = server.Settings(lyrics_dir=f"{tmp}/lyrics",
                                           offsets_file=f"{tmp}/offsets.json")
                helper = server.Helper(settings)
            self.assertEqual(helper.android_token, "init-token")
            # Changing the env afterwards does not rewire a live helper.
            with mock.patch.dict(os.environ, {"LYL_ANDROID_TOKEN": "other"}):
                self.assertEqual(helper.android_token, "init-token")

    def test_right_token_accepted_missing_and_wrong_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            helper = make_helper(tmp, token="s3cret-token")
            writer = FakeWriter()
            self.assertTrue(helper.same_user(writer, page_req("lyl_token=s3cret-token")))
            self.assertTrue(helper.same_user(
                writer, page_req("other=1; lyl_token=s3cret-token; theme=dark")))
            self.assertFalse(helper.same_user(writer, page_req("lyl_token=wrong")))
            self.assertFalse(helper.same_user(writer, page_req("lyl_token=")))
            self.assertFalse(helper.same_user(writer, page_req("theme=dark")))
            self.assertFalse(helper.same_user(writer, page_req()))
            self.assertFalse(helper.same_user(writer))  # no request at all

    def test_loopback_check_still_applies_with_a_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            helper = make_helper(tmp, token="s3cret-token")
            req = page_req("lyl_token=s3cret-token")
            self.assertTrue(helper.same_user(FakeWriter("127.0.0.1"), req))
            self.assertTrue(helper.same_user(FakeWriter("::1"), req))
            self.assertFalse(helper.same_user(FakeWriter("192.168.1.5"), req))

    def test_no_token_env_means_the_old_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {}, clear=True):
                os.environ.pop("LYL_ANDROID_TOKEN", None)
                settings = server.Settings(lyrics_dir=f"{tmp}/lyrics",
                                           offsets_file=f"{tmp}/offsets.json")
                helper = server.Helper(settings)
            self.assertEqual(helper.android_token, "")
            writer = FakeWriter()
            req = page_req("lyl_token=anything")
            with mock.patch.object(server, "peer_is_same_user", return_value=True) as check:
                self.assertTrue(helper.same_user(writer, req))
                self.assertTrue(helper.same_user(writer, page_req()))
                check.assert_called()
            with mock.patch.object(server, "peer_is_same_user", return_value=False):
                self.assertFalse(helper.same_user(writer, req))  # a cookie alone proves nothing

    def test_empty_token_env_means_the_old_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            helper = make_helper(tmp, token="")
            self.assertEqual(helper.android_token, "")
            with mock.patch.object(server, "peer_is_same_user", return_value=False):
                self.assertFalse(helper.same_user(FakeWriter(), page_req("lyl_token=")))


class PlayerNameTests(AndroidStateTestCase):
    def test_android_player_names_accepted(self):
        self.assertIsNotNone(server.PLAYER_NAME_RE.match("android:com.spotify.music"))
        self.assertIsNotNone(server.PLAYER_NAME_RE.match("android:org.videolan.vlc"))
        self.assertIsNone(server.PLAYER_NAME_RE.match('android:x"; rm -rf /'))
        self.assertIsNone(server.PLAYER_NAME_RE.match("android:"))


if __name__ == "__main__":
    unittest.main()
