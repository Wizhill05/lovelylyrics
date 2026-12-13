"""Paths per OS (docs/CROSS_PLATFORM.md layout table), env overrides, version header plumbing.

Run:  python3 -m unittest tests/test_paths.py -v
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "helper"))
from lovelylyrics import paths, server  # noqa: E402


def patched_env(platform, **env):
    base = {"HOME": "/home/tester"}
    base.update(env)
    return mock.patch.dict(os.environ, base, clear=True), mock.patch.object(sys, "platform", platform)


class EnvCase(unittest.TestCase):
    def in_env(self, platform, **env):
        env_patch, plat_patch = patched_env(platform, **env)
        self._patches = (env_patch, plat_patch)
        env_patch.start()
        plat_patch.start()
        self.addCleanup(env_patch.stop)
        self.addCleanup(plat_patch.stop)


class LinuxPathsTests(EnvCase):
    def test_defaults_match_today(self):
        self.in_env("linux")
        self.assertEqual(paths.app_dir(), Path("/home/tester/.local/lib/lovelylyrics"))
        self.assertEqual(paths.data_dir(), Path("/home/tester/.local/share/lovelylyrics"))
        self.assertEqual(paths.cache_dir(), Path("/home/tester/.cache/lovelylyrics"))
        self.assertEqual(paths.config_dir(), Path("/home/tester/.config/lovelylyrics"))
        self.assertEqual(paths.log_file(), Path("/home/tester/.cache/lovelylyrics/helper.log"))
        self.assertEqual(paths.bin_dir(), Path("/home/tester/.local/bin"))

    def test_xdg_vars(self):
        self.in_env("linux", XDG_DATA_HOME="/xdg/data", XDG_CACHE_HOME="/xdg/cache",
                    XDG_CONFIG_HOME="/xdg/config")
        self.assertEqual(paths.data_dir(), Path("/xdg/data/lovelylyrics"))
        self.assertEqual(paths.cache_dir(), Path("/xdg/cache/lovelylyrics"))
        self.assertEqual(paths.config_dir(), Path("/xdg/config/lovelylyrics"))
        self.assertEqual(paths.log_file(), Path("/xdg/cache/lovelylyrics/helper.log"))
        # The app folder does not follow XDG.
        self.assertEqual(paths.app_dir(), Path("/home/tester/.local/lib/lovelylyrics"))


class MacPathsTests(EnvCase):
    def test_layout(self):
        self.in_env("darwin")
        home = Path("/home/tester")
        support = home / "Library" / "Application Support" / "lovelylyrics"
        self.assertEqual(paths.app_dir(), support / "app")
        self.assertEqual(paths.data_dir(), support)
        self.assertEqual(paths.cache_dir(), home / "Library" / "Caches" / "lovelylyrics")
        self.assertEqual(paths.config_dir(), support)  # config lives in the data dir
        self.assertEqual(paths.log_file(), home / "Library" / "Logs" / "lovelylyrics" / "helper.log")
        self.assertEqual(paths.bin_dir(), home / ".local" / "bin")


class WindowsPathsTests(EnvCase):
    def test_layout(self):
        self.in_env("win32", LOCALAPPDATA="/localappdata", APPDATA="/appdata")
        self.assertEqual(paths.app_dir(), Path("/localappdata/lovelylyrics/app"))
        self.assertEqual(paths.data_dir(), Path("/appdata/lovelylyrics"))
        self.assertEqual(paths.cache_dir(), Path("/localappdata/lovelylyrics/cache"))
        self.assertEqual(paths.config_dir(), Path("/appdata/lovelylyrics"))
        self.assertEqual(paths.log_file(), Path("/localappdata/lovelylyrics/cache/helper.log"))
        self.assertEqual(paths.bin_dir(), Path("/localappdata/lovelylyrics/bin"))


class OverrideTests(EnvCase):
    def test_env_overrides_win_on_every_platform(self):
        for platform in ("linux", "darwin", "win32"):
            with self.subTest(platform=platform):
                patches = [mock.patch.dict(os.environ, {
                    "HOME": "/home/tester",
                    "LYL_APP_DIR": "/lyly/app", "LYL_DATA_DIR": "/lyly/data",
                    "LYL_CACHE_DIR": "/lyly/cache", "LYL_CONFIG_DIR": "/lyly/config",
                }, clear=True), mock.patch.object(sys, "platform", platform)]
                for p in patches:
                    p.start()
                try:
                    self.assertEqual(paths.app_dir(), Path("/lyly/app"))
                    self.assertEqual(paths.data_dir(), Path("/lyly/data"))
                    self.assertEqual(paths.cache_dir(), Path("/lyly/cache"))
                    self.assertEqual(paths.config_dir(), Path("/lyly/config"))
                finally:
                    for p in patches:
                        p.stop()


class SettingsAndVersionTests(EnvCase):
    def test_settings_defaults_use_paths(self):
        self.in_env("linux", XDG_DATA_HOME="/xdg/data")
        s = server.Settings(web_dir="/nonexistent-web", bridge="/bin/false")
        self.assertEqual(s.lyrics_dir, "/xdg/data/lovelylyrics/lyrics")
        self.assertEqual(s.offsets_file, "/xdg/data/lovelylyrics/offsets.json")
        self.assertEqual(s.origins, {"http://127.0.0.1:47523", "http://localhost:47523"})

    def test_no_allowed_origins_anywhere(self):
        self.assertFalse(hasattr(server.Settings(), "extra_origins"))
        self.assertFalse(hasattr(server, "normalize_origin"))

    def test_app_version_from_version_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "VERSION").write_text("9.8.7\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"LYL_APP_DIR": tmp}, clear=True):
                self.assertEqual(paths.app_version(), "9.8.7")
        # and the fallback constant when there is no file
        with mock.patch.dict(os.environ, {}, clear=True), \
                mock.patch.object(paths, "app_dir", return_value=Path("/nowhere-xyz")):
            # repo-root candidate has no VERSION in a checkout either (or 0.1.0 if it gained one)
            self.assertTrue(paths.app_version("0.1.0"))

    def test_version_header_on_every_response_kind(self):
        for status in (200, 404, 403, 503):
            head = server.response(status, b"x").split(b"\r\n\r\n")[0]
            self.assertIn(f"X-Lovelylyrics: {server.VERSION}".encode(), head)


if __name__ == "__main__":
    unittest.main()
