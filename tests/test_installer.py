"""Installer checks (Part C): shell syntax, a local-mode install into a
throwaway HOME, and the release archive contents.

Everything here runs against a temporary HOME - it never touches the real
~/.local/lib/lovelylyrics or any running service.

Run:  python3 -m unittest tests/test_installer.py
"""
import io
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REAL_HOME = Path.home()


def run(cmd, env=None, cwd=None, timeout=300):
    return subprocess.run(cmd, env=env, cwd=str(cwd or ROOT),
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, timeout=timeout)


class ShellSyntaxTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux checks")
    def test_install_sh_parses(self):
        bash = shutil.which("bash")
        if not bash:
            self.skipTest("bash not available")
        result = run([bash, "-n", str(ROOT / "install.sh")])
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_install_ps1_parses_when_pwsh_available(self):
        pwsh = shutil.which("pwsh") or shutil.which("powershell")
        if not pwsh:
            self.skipTest("pwsh/powershell not available")
        script = ROOT / "install.ps1"
        command = (
            "$tokens = $null; $errors = $null; "
            "[void][System.Management.Automation.Language.Parser]::ParseFile("
            "'%s', [ref]$tokens, [ref]$errors); "
            "if ($errors -and $errors.Count -gt 0) { "
            "$errors | ForEach-Object { $_.Message }; exit 1 }"
            % str(script).replace("'", "''"))
        result = run([pwsh, "-NoProfile", "-Command", command])
        self.assertEqual(result.returncode, 0, result.stdout)


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux installer")
class LocalInstallTests(unittest.TestCase):
    def _install_env(self, home):
        env = dict(os.environ)
        env["HOME"] = str(home)
        for key in list(env):
            if key.startswith("XDG_") or key in (
                    "LYL_DOWNLOAD", "LYL_SOURCE", "LYL_VERSION",
                    "LYL_APP_DIR", "LYL_DATA_DIR", "LYL_CACHE_DIR",
                    "LYL_CONFIG_DIR"):
                del env[key]
        env["LYL_NO_SERVICE"] = "1"
        return env

    def test_local_install_layout_and_upgrade_keeps_data(self):
        if not (shutil.which("bash") and shutil.which("tar")):
            self.skipTest("bash/tar not available")
        with tempfile.TemporaryDirectory(prefix="lyly-install-test-") as tmp:
            home = Path(tmp) / "home"
            home.mkdir()
            env = self._install_env(home)
            app = home / ".local" / "lib" / "lovelylyrics"
            data_keep = (home / ".local" / "share" / "lovelylyrics" /
                         "keep-me.txt")

            result = run(["bash", str(ROOT / "install.sh")], env=env)
            self.assertEqual(result.returncode, 0, result.stdout)

            self.assertTrue((app / "helper" / "lovelylyrics" / "server.py").is_file())
            self.assertTrue((app / "web" / "index.html").is_file())
            self.assertTrue((app / "packaging" / "lyly.cmd").is_file())
            self.assertTrue((app / "VERSION").is_file())
            self.assertNotEqual((app / "VERSION").read_text().strip(), "")
            self.assertTrue((app / "bin" / "lyricBridge").is_file())
            self.assertTrue(os.access(app / "bin" / "lyricBridge", os.X_OK))
            self.assertTrue(os.path.islink(app / "python")
                            or os.access(app / "python", os.X_OK))
            # The old flat layout must not be recreated.
            self.assertFalse((app / "lovelylyrics-helper").exists())

            lyly = home / ".local" / "bin" / "lyly"
            self.assertTrue(lyly.is_file())
            self.assertTrue(os.access(lyly, os.X_OK))
            lyl_text = lyly.read_text()
            self.assertIn("-m lovelylyrics.cli", lyl_text)
            self.assertIn(str(app), lyl_text)
            self.assertTrue((home / ".local" / "bin" / "LYLY").is_symlink())

            # LYL_NO_SERVICE=1 installs no service for this fake HOME.
            self.assertFalse(
                (home / ".config" / "systemd" / "user" /
                 "lovelylyrics.service").exists())

            # The real install on this machine (if any) was not touched:
            # everything above happened under the temporary HOME.
            self.assertFalse(str(REAL_HOME) == str(home))

            # Re-running upgrades in place and keeps the data folder.
            data_keep.parent.mkdir(parents=True, exist_ok=True)
            data_keep.write_text("saved lyrics live here\n")
            result2 = run(["bash", str(ROOT / "install.sh")], env=env)
            self.assertEqual(result2.returncode, 0, result2.stdout)
            self.assertEqual(data_keep.read_text(), "saved lyrics live here\n")
            self.assertTrue((app / "helper" / "lovelylyrics" / "server.py").is_file())


class ArchiveTests(unittest.TestCase):
    def test_make_archive_contents(self):
        with tempfile.TemporaryDirectory(prefix="lyly-archive-test-") as tmp:
            out_dir = Path(tmp) / "dist"
            result = run([sys.executable, str(ROOT / "tools" / "make_archive.py"),
                          "--version", "9.9.9-test", "--out-dir", str(out_dir)])
            self.assertEqual(result.returncode, 0, result.stdout)
            tar_path = out_dir / "lovelylyrics.tar.gz"
            zip_path = out_dir / "lovelylyrics.zip"
            self.assertTrue(tar_path.is_file())
            self.assertTrue(zip_path.is_file())

            expected_bits = [
                "lovelylyrics/helper/lovelylyrics/server.py",
                "lovelylyrics/web/index.html",
                "lovelylyrics/bridge/lyric-bridge.c",
                "lovelylyrics/packaging/lyly",
                "lovelylyrics/packaging/lyly.cmd",
                "lovelylyrics/packaging/lovelylyrics.service",
                "lovelylyrics/install.sh",
                "lovelylyrics/install.ps1",
                "lovelylyrics/LICENSE",
                "lovelylyrics/README.md",
                "lovelylyrics/CREDITS.md",
                "lovelylyrics/SECURITY.md",
                "lovelylyrics/VERSION",
            ]

            with tarfile.open(tar_path, "r:gz") as tar:
                tar_names = [n.rstrip("/") for n in tar.getnames()]
                version_member = tar.extractfile("lovelylyrics/VERSION")
                self.assertIsNotNone(version_member)
                self.assertEqual(version_member.read().decode().strip(),
                                 "9.9.9-test")
            with zipfile.ZipFile(zip_path) as zf:
                zip_names = zf.namelist()
                self.assertEqual(zf.read("lovelylyrics/VERSION")
                                 .decode().strip(), "9.9.9-test")

            for names, label in ((tar_names, "tar"), (zip_names, "zip")):
                for bit in expected_bits:
                    self.assertIn(bit, names, "%s archive missing %s" % (label, bit))
                for name in names:
                    self.assertTrue(name == "lovelylyrics"
                                    or name.startswith("lovelylyrics/"),
                                    "%s has path outside top folder: %s" % (label, name))
                    self.assertNotIn("tests/", name)
                    self.assertNotIn("__pycache__", name)
                    self.assertNotIn(".git/", name)
                    self.assertNotIn("node_modules", name)

            # Prebuilt bridges in build/ (present in release builds) ship in bin/.
            build_dir = ROOT / "build"
            if build_dir.is_dir():
                for bridge in sorted(build_dir.glob("lyricBridge-linux-*")):
                    if bridge.is_file():
                        self.assertIn("lovelylyrics/bin/" + bridge.name, tar_names)
                        self.assertIn("lovelylyrics/bin/" + bridge.name, zip_names)


if __name__ == "__main__":
    unittest.main()
