"""lovelylyrics.android_main: the Android app's entry point (docs/ANDROID.md)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "helper"))

from lovelylyrics import android_main, server  # noqa: E402


class AndroidMainTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"LYL_CACHE_DIR": self.tmp.name})
        self.env.start()
        import logging
        self._before = list(logging.getLogger().handlers)
        android_main._set("idle")
        android_main._logging_ready = False

    def tearDown(self):
        import logging
        root = logging.getLogger()
        for h in list(root.handlers):
            if isinstance(h, (logging.FileHandler, logging.StreamHandler, android_main._Running)) and h not in self._before:
                root.removeHandler(h)
                h.close()
        self.env.stop()
        self.tmp.cleanup()

    def test_web_dir_reaches_main_as_a_plain_list_of_strings(self):
        # The first APK passed a java.util.List, which argparse could not iterate: run() takes a
        # plain string and builds the argv itself.
        with mock.patch.object(server, "main", return_value=0) as main:
            android_main.run("/data/web")
        main.assert_called_once_with(["--web-dir", "/data/web"])
        self.assertEqual(android_main.state()[0], "stopped")

    def test_crash_is_reported_with_traceback(self):
        with mock.patch.object(server, "main", side_effect=TypeError("boom")):
            android_main.run("/data/web")
        phase, detail = android_main.state()
        self.assertEqual(phase, "failed")
        self.assertIn("TypeError: boom", detail)

    def test_systemexit_and_exit_codes_are_failures(self):
        with mock.patch.object(server, "main", side_effect=SystemExit(2)):
            android_main.run("/data/web")
        self.assertEqual(android_main.state()[0], "failed")
        with mock.patch.object(server, "main", return_value=1):
            android_main.run("/data/web")
        self.assertEqual(android_main.state()[0], "failed")

    def test_running_when_the_helper_says_it_listens(self):
        def fake_main(argv):
            import logging
            logging.getLogger("lovelylyrics").info("lovelylyrics v0.1.0 on http://127.0.0.1:47523/")
            self.seen = android_main.state()[0]
            return 0
        with mock.patch.object(server, "main", side_effect=fake_main):
            android_main.run("/data/web")
        self.assertEqual(self.seen, "running")
        self.assertIn("on http://127.0.0.1:47523/", android_main.log_tail())


if __name__ == "__main__":
    unittest.main()
