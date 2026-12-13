"""The real Windows media source inside the real helper, with WinRT replaced by the fakes of
test_media_windows: a page connects over a real socket, sees the song and pauses it."""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "helper"))
import test_helper  # noqa: E402
import test_media_windows as fakes  # noqa: E402
from test_media import running_helper  # noqa: E402
from lovelylyrics import media_windows as mw  # noqa: E402


class WindowsSourceInHelperTests(unittest.TestCase):
    def test_page_sees_the_song_and_pauses_it(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        session = fakes.FakeSession(app_id="Spotify.exe", title="Made Up Win Song", artist="Nobody Real",
                                    status=4, tl=fakes.timeline(position_s=10, updated=fakes.now()))
        manager = fakes.FakeManager([session])

        class Manager:
            @staticmethod
            async def request_async():
                return manager

        control = SimpleNamespace(GlobalSystemMediaTransportControlsSessionManager=Manager)
        source = mw.WindowsMediaSource(lambda m: None, "", cache_dir=tmp.name, poll_interval=0.1,
                                       modules=(control, fakes.FAKE_STREAMS))
        with running_helper(source) as box:
            port = box["port"]
            client = test_helper.WSClient(port, origin=f"http://127.0.0.1:{port}")
            try:
                tick = client.wait(lambda m: m.get("type") == "tick" and m.get("id"))
                self.assertEqual(tick["player"], "win:Spotify.exe")
                self.assertEqual(tick["info"]["title"], "Made Up Win Song")
                self.assertEqual(tick["info"]["status"], "Playing")
                status = client.wait(lambda m: m.get("type") == "status" and m.get("bridge") == "ok")
                self.assertEqual(status["bridge"], "ok")
                since = client.mark()
                client.send_json({"cmd": "pause", "seq": "w1"})
                result = client.wait(lambda m: m.get("type") == "cmd_result", since=since)
                self.assertTrue(result["ok"], result)
                client.wait(lambda m: m.get("type") == "tick" and (m.get("info") or {}).get("status") == "Paused",
                            since=since)
                self.assertIn("pause", session.calls)
            finally:
                client.close()


if __name__ == "__main__":
    unittest.main()
