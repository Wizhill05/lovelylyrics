"""The `lyly` CLI (helper/lovelylyrics/cli.py): arguments, open, status, service
control per OS (mocked), logs, update, uninstall.

Run:  python3 -m unittest tests/test_cli.py -v
"""
import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "helper"))
from lovelylyrics import cli, paths  # noqa: E402


def run_cli(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            rc = cli.main(argv)
        except SystemExit as exc:  # argparse --help / bad usage
            rc = exc.code if isinstance(exc.code, int) else 2
    return rc, out.getvalue(), err.getvalue()


def fake_result(returncode=0, stdout="", stderr=""):
    return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)


class OpenTests(unittest.TestCase):
    def test_no_args_opens_when_running(self):
        with mock.patch.object(cli, "configured_port", return_value=47523), \
                mock.patch.object(cli, "probe_helper", return_value="1.0.0"), \
                mock.patch.object(cli, "_open_browser", return_value=True) as opener, \
                mock.patch.object(cli, "service_start") as start:
            rc, out, _ = run_cli([])
        self.assertEqual(rc, 0)
        self.assertIn("http://127.0.0.1:47523/", out)
        opener.assert_called_once_with("http://127.0.0.1:47523/")
        start.assert_not_called()

    def test_open_starts_service_when_not_running(self):
        probes = [None, "1.0.0"]
        with mock.patch.object(cli, "configured_port", return_value=47523), \
                mock.patch.object(cli, "probe_helper",
                                  side_effect=lambda port=None, **kw: probes.pop(0)), \
                mock.patch.object(cli, "service_start", return_value=True) as start, \
                mock.patch.object(cli, "_open_browser", return_value=True) as opener:
            rc, out, _ = run_cli(["open"])
        self.assertEqual(rc, 0)
        start.assert_called_once()
        opener.assert_called_once()
        self.assertIn("not running", out)

    def test_open_fails_friendly_when_helper_never_starts(self):
        with mock.patch.object(cli, "configured_port", return_value=47523), \
                mock.patch.object(cli, "probe_helper", return_value=None), \
                mock.patch.object(cli, "service_start", return_value=True), \
                mock.patch.object(cli, "wait_for_helper", return_value=None), \
                mock.patch.object(cli, "_open_browser") as opener:
            rc, out, err = run_cli([])
        self.assertEqual(rc, 1)
        self.assertIn("did not start", out)
        self.assertIn("lyly logs", out)
        self.assertNotIn("Traceback", out + err)
        opener.assert_not_called()

    def test_open_browser_failure_still_prints_url(self):
        with mock.patch.object(cli, "configured_port", return_value=47523), \
                mock.patch.object(cli, "probe_helper", return_value="1.0.0"), \
                mock.patch.object(cli, "_open_browser", return_value=False):
            rc, out, _ = run_cli([])
        self.assertEqual(rc, 0)
        self.assertIn("Open this address yourself", out)


class ArgTests(unittest.TestCase):
    def test_help_command_and_flag(self):
        rc, out, _ = run_cli(["help"])
        self.assertEqual(rc, 0)
        self.assertIn("status", out)
        rc, out, _ = run_cli(["--help"])
        self.assertEqual(rc, 0)
        self.assertIn("uninstall", out)

    def test_unknown_command_is_an_error_without_traceback(self):
        rc, out, err = run_cli(["bogus"])
        self.assertNotEqual(rc, 0)
        self.assertNotIn("Traceback", out + err)

    def test_version_command_and_flag(self):
        with mock.patch.object(paths, "app_version", return_value="3.2.1"):
            rc, out, _ = run_cli(["version"])
            self.assertEqual((rc, out.strip()), (0, "3.2.1"))
            rc, out, _ = run_cli(["--version"])
            self.assertEqual((rc, out.strip()), (0, "3.2.1"))


class StatusAndServiceCmdTests(unittest.TestCase):
    def test_status_running_exit_0(self):
        with mock.patch.object(cli, "configured_port", return_value=47523), \
                mock.patch.object(cli, "probe_helper", return_value="2.0.0"), \
                mock.patch.object(cli, "service_status", return_value="running"):
            rc, out, _ = run_cli(["status"])
        self.assertEqual(rc, 0)
        self.assertIn("is running", out)
        self.assertIn("Version: 2.0.0", out)
        self.assertIn("Music source:", out)
        self.assertIn("Service: running", out)

    def test_status_not_running_exit_3(self):
        with mock.patch.object(cli, "configured_port", return_value=47523), \
                mock.patch.object(cli, "probe_helper", return_value=None), \
                mock.patch.object(cli, "service_status", return_value="not installed"):
            rc, out, _ = run_cli(["status"])
        self.assertEqual(rc, 3)
        self.assertIn("is not running", out)

    def test_start_stop_restart(self):
        for cmd, word in (("start", "started"), ("stop", "stopped"), ("restart", "restarted")):
            with self.subTest(cmd=cmd), \
                    mock.patch.object(cli, f"service_{cmd}", return_value=True), \
                    mock.patch.object(cli, "wait_for_helper", return_value="1.0"):
                rc, out, _ = run_cli([cmd])
                self.assertEqual(rc, 0)
                self.assertIn(word, out)

    def test_start_waits_until_the_helper_answers(self):
        with mock.patch.object(cli, "service_start", return_value=True), \
                mock.patch.object(cli, "wait_for_helper", return_value=None) as wait:
            rc, out, _ = run_cli(["start"])
        wait.assert_called_once()
        self.assertEqual(rc, 1)
        self.assertIn("not answering yet", out)

    def test_start_failure_is_friendly(self):
        with mock.patch.object(cli, "service_start", return_value=False):
            rc, out, err = run_cli(["start"])
        self.assertEqual(rc, 1)
        self.assertIn("lyly logs", out)
        self.assertNotIn("Traceback", out + err)


class LogsTests(unittest.TestCase):
    def test_last_100_lines_of_log_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp, "helper.log")
            log.write_text("".join(f"line-{i}\n" for i in range(150)), encoding="utf-8")
            with mock.patch.object(sys, "platform", "linux"), \
                    mock.patch.object(cli, "_systemd_unit", return_value=Path(tmp, "no-unit")), \
                    mock.patch.object(paths, "log_file", return_value=log):
                rc, out, _ = run_cli(["logs"])
            lines = out.strip().splitlines()
            self.assertEqual(rc, 0)
            self.assertEqual(len(lines), 100)
            self.assertEqual(lines[0], "line-50")
            self.assertEqual(lines[-1], "line-149")

    def test_journalctl_when_systemd_unit_installed(self):
        with tempfile.TemporaryDirectory() as tmp:
            unit = Path(tmp, "lovelylyrics.service")
            unit.write_text("[Unit]\n", encoding="utf-8")
            calls = []

            def fake_run(args, timeout=30):
                calls.append(list(args))
                return fake_result(0, "journal line\n")

            with mock.patch.object(sys, "platform", "linux"), \
                    mock.patch.object(cli, "_systemd_unit", return_value=unit), \
                    mock.patch.object(cli.shutil, "which", return_value="/bin/journalctl"), \
                    mock.patch.object(cli, "_run_cmd", side_effect=fake_run):
                rc, out, _ = run_cli(["logs"])
            self.assertEqual(rc, 0)
            self.assertIn("journal line", out)
            self.assertEqual(calls[0][:3], ["journalctl", "--user", "-u"])


class UpdateTests(unittest.TestCase):
    def test_update_runs_installer(self):
        with mock.patch.object(cli, "_run_update_installer", return_value=0):
            rc, out, _ = run_cli(["update"])
        self.assertEqual(rc, 0)
        with mock.patch.object(cli, "_run_update_installer", return_value=7):
            rc, out, _ = run_cli(["update"])
        self.assertEqual(rc, 1)
        self.assertIn("lyly update", out)

    def test_posix_installer_command(self):
        seen = {}

        def fake_run(args, **kw):
            seen["args"] = args
            seen["kw"] = kw
            return SimpleNamespace(returncode=0)

        with mock.patch.object(sys, "platform", "linux"), \
                mock.patch.object(cli.subprocess, "run", side_effect=fake_run):
            self.assertEqual(cli._run_update_installer(), 0)
        self.assertIn(cli.INSTALL_SH_URL, seen["args"])
        self.assertIn("| bash", seen["args"])
        self.assertTrue(seen["kw"].get("shell"))
        # Update must never prompt "open or reinstall?": the installer
        # child environment carries LYL_REINSTALL=1.
        self.assertEqual(seen["kw"].get("env", {}).get("LYL_REINSTALL"), "1")

    def test_windows_installer_command(self):
        seen = {}

        def fake_run(args, **kw):
            seen["args"] = args
            seen["kw"] = kw
            return SimpleNamespace(returncode=0)

        with mock.patch.object(sys, "platform", "win32"), \
                mock.patch.object(cli.shutil, "which", return_value="powershell"), \
                mock.patch.object(cli.subprocess, "run", side_effect=fake_run):
            self.assertEqual(cli._run_update_installer(), 0)
        joined = " ".join(seen["args"])
        self.assertIn(cli.INSTALL_PS1_URL, joined)
        self.assertIn("irm", joined)
        self.assertIn("iex", joined)
        self.assertEqual(seen["kw"].get("env", {}).get("LYL_REINSTALL"), "1")

    def test_update_child_env_forces_reinstall(self):
        seen = {}

        def fake_run(args, **kw):
            seen["kw"] = kw
            return SimpleNamespace(returncode=0)

        with mock.patch.object(cli.subprocess, "run", side_effect=fake_run), \
                mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("LYL_REINSTALL", None)
            self.assertEqual(cli._run_update_installer(), 0)
        env = seen["kw"].get("env") or {}
        self.assertEqual(env.get("LYL_REINSTALL"), "1")

    def test_branch_runs_that_branchs_installer(self):
        seen = {}

        def fake_run(args, **kw):
            seen["args"] = args
            seen["kw"] = kw
            return SimpleNamespace(returncode=0)

        with mock.patch.object(sys, "platform", "linux"), \
                mock.patch.object(cli.subprocess, "run", side_effect=fake_run):
            self.assertEqual(cli._run_update_installer("darker-tunnel"), 0)
        self.assertIn(cli.RAW_URL + "/darker-tunnel/install.sh", seen["args"])
        self.assertIn("bash -s -- --branch darker-tunnel", seen["args"])
        env = seen["kw"].get("env") or {}
        self.assertEqual(env.get("LYL_BRANCH"), "darker-tunnel")
        self.assertEqual(env.get("LYL_REINSTALL"), "1")

        with mock.patch.object(sys, "platform", "win32"), \
                mock.patch.object(cli.shutil, "which", return_value="powershell"), \
                mock.patch.object(cli.subprocess, "run", side_effect=fake_run):
            self.assertEqual(cli._run_update_installer("darker-tunnel"), 0)
        self.assertIn(cli.RAW_URL + "/darker-tunnel/install.ps1", " ".join(seen["args"]))
        self.assertEqual(seen["kw"]["env"].get("LYL_BRANCH"), "darker-tunnel")

    def test_plain_update_forgets_a_branch(self):
        seen = {}

        def fake_run(args, **kw):
            seen["kw"] = kw
            return SimpleNamespace(returncode=0)

        with mock.patch.object(cli.subprocess, "run", side_effect=fake_run), \
                mock.patch.dict(os.environ, {"LYL_BRANCH": "darker-tunnel"}):
            self.assertEqual(cli._run_update_installer(), 0)
        self.assertNotIn("LYL_BRANCH", seen["kw"].get("env") or {})

    def test_update_branch_checks_what_was_installed(self):
        with mock.patch.object(cli, "_run_update_installer", return_value=0) as run_it, \
                mock.patch.object(cli.paths, "app_version", return_value="darker-tunnel branch (1a2b3c4)"):
            rc, out, _ = run_cli(["update", "--branch", "darker-tunnel"])
        self.assertEqual(rc, 0, out)
        run_it.assert_called_once_with("darker-tunnel")
        self.assertIn("darker-tunnel branch", out)
        # No such branch: the installer could not be fetched, the old version is still there.
        with mock.patch.object(cli, "_run_update_installer", return_value=0), \
                mock.patch.object(cli.paths, "app_version", return_value="0.2.0"):
            rc, out, _ = run_cli(["update", "--branch", "no-such-branch"])
        self.assertEqual(rc, 1)
        self.assertIn("did not install", out)

    def test_update_refuses_bad_branch_names(self):
        for bad in ("../main", "a b", "x;rm -rf ~", "-x", "a..b"):
            with mock.patch.object(cli, "_run_update_installer") as run_it:
                rc, out, _ = run_cli(["update", "--branch=" + bad])
            self.assertEqual(rc, 2, bad)
            run_it.assert_not_called()


class ServiceControlTests(unittest.TestCase):
    """The per-OS commands, with _run_cmd faked (no real service manager touched)."""

    def test_linux_systemctl(self):
        with tempfile.TemporaryDirectory() as tmp:
            unit = Path(tmp, "lovelylyrics.service")
            unit.write_text("[Unit]\n", encoding="utf-8")
            calls = []

            def fake_run(args, timeout=30):
                calls.append(list(args))
                return fake_result(0, "active\n")

            with mock.patch.object(sys, "platform", "linux"), \
                    mock.patch.object(cli, "_systemd_unit", return_value=unit), \
                    mock.patch.object(cli.shutil, "which", return_value="/bin/systemctl"), \
                    mock.patch.object(cli, "_run_cmd", side_effect=fake_run), \
                    mock.patch.object(cli, "_start_detached", return_value=True):
                self.assertTrue(cli._linux_service_start())
                self.assertTrue(cli._linux_service_stop())
                self.assertTrue(cli._linux_service_restart())
                self.assertEqual(cli._linux_service_status(), "running")
            flat = [" ".join(c) for c in calls]
            self.assertTrue(any("start lovelylyrics.service" in c for c in flat))
            self.assertTrue(any("stop lovelylyrics.service" in c for c in flat))
            self.assertTrue(any("restart lovelylyrics.service" in c for c in flat))

    def test_linux_detached_fallback_without_unit(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(sys, "platform", "linux"), \
                mock.patch.object(cli, "_systemd_unit", return_value=Path(tmp, "no-unit")), \
                mock.patch.object(cli, "_autostart_file", return_value=Path(tmp, "no-desktop")), \
                mock.patch.object(cli, "_start_detached", return_value=True) as detached:
            self.assertTrue(cli._linux_service_start())
            detached.assert_called_once()
            self.assertEqual(cli._linux_service_status(), "not installed")

    def test_macos_launchctl(self):
        with tempfile.TemporaryDirectory() as tmp:
            plist = Path(tmp, f"{cli.MACOS_LABEL}.plist")
            plist.write_text("<plist/>\n", encoding="utf-8")
            calls = []

            def fake_run(args, timeout=30):
                calls.append(list(args))
                out = "state = running\n" if "print" in args else ""
                return fake_result(0, out)

            with mock.patch.object(sys, "platform", "darwin"), \
                    mock.patch.object(cli, "_launchagent_plist", return_value=plist), \
                    mock.patch.object(cli.shutil, "which", return_value="/bin/launchctl"), \
                    mock.patch.object(cli, "_run_cmd", side_effect=fake_run), \
                    mock.patch.object(cli, "_start_detached", return_value=True):
                self.assertTrue(cli._macos_service_start())
                self.assertTrue(cli._macos_service_stop())
                self.assertTrue(cli._macos_service_restart())
                self.assertEqual(cli._macos_service_status(), "running")
            flat = [" ".join(c) for c in calls]
            self.assertTrue(any(f"bootstrap gui/{os.getuid()} {plist}" in c for c in flat))
            self.assertTrue(any("bootout" in c and cli.MACOS_LABEL in c for c in flat))
            self.assertTrue(any("kickstart -k" in c for c in flat))

    def test_windows_schtasks(self):
        calls = []

        def fake_run(args, timeout=30):
            calls.append(list(args))
            if "/FO" in args:
                return fake_result(0, "HostName: PC\nStatus: Running\n")
            return fake_result(0, "")

        with mock.patch.object(sys, "platform", "win32"), \
                mock.patch.object(cli.shutil, "which", return_value="schtasks"), \
                mock.patch.object(cli, "_run_cmd", side_effect=fake_run), \
                mock.patch.object(cli, "_start_detached", return_value=True), \
                mock.patch.object(cli, "probe_helper", return_value=None):
            self.assertTrue(cli._windows_service_start())
            self.assertTrue(cli._windows_service_stop())
            self.assertTrue(cli._windows_service_restart())
            self.assertEqual(cli._windows_service_status(), "running")
        flat = [" ".join(c) for c in calls]
        self.assertTrue(any(f"/Run /TN {cli.WINDOWS_TASK}" in c for c in flat))
        self.assertTrue(any(f"/End /TN {cli.WINDOWS_TASK}" in c for c in flat))

    def test_windows_stop_kills_the_child_left_by_the_venv_launcher(self):
        # schtasks /End stops only the venv's pythonw launcher; the real helper keeps answering.
        answering = ["1.0"]
        killed = []

        def fake_run(args, timeout=30):
            if args[0] == "taskkill":
                killed.append(args)
                answering.clear()
            return fake_result(0, "")

        with mock.patch.object(sys, "platform", "win32"), \
                mock.patch.object(cli.shutil, "which", return_value="schtasks"), \
                mock.patch.object(cli, "_run_cmd", side_effect=fake_run), \
                mock.patch.object(cli, "_pid_on_port", return_value=4242), \
                mock.patch.object(cli, "probe_helper", side_effect=lambda *a: answering[0] if answering else None), \
                mock.patch.object(cli.time, "sleep"):
            self.assertTrue(cli._windows_service_stop())
        self.assertEqual(killed, [["taskkill", "/PID", "4242", "/T", "/F"]])


class UninstallTests(unittest.TestCase):
    def _setup(self, tmp):
        root = Path(tmp)
        dirs = {name: root / name for name in ("app", "data", "cache", "config", "bin")}
        for d in dirs.values():
            d.mkdir(parents=True)
            (d / "keep.txt").write_text("x\n", encoding="utf-8")
        (dirs["bin"] / "lyly").write_text("#!/bin/sh\n", encoding="utf-8")
        patches = [
            mock.patch.object(sys, "platform", "linux"),
            mock.patch.object(paths, "app_dir", return_value=dirs["app"]),
            mock.patch.object(paths, "data_dir", return_value=dirs["data"]),
            mock.patch.object(paths, "cache_dir", return_value=dirs["cache"]),
            mock.patch.object(paths, "config_dir", return_value=dirs["config"]),
            mock.patch.object(paths, "bin_dir", return_value=dirs["bin"]),
            mock.patch.object(cli, "service_stop", return_value=True),
            mock.patch.object(cli, "_remove_service", return_value=None),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        return dirs

    def test_windows_leaves_a_marker_when_the_app_folder_is_in_use(self):
        with tempfile.TemporaryDirectory() as tmp:
            dirs = self._setup(tmp)
            (dirs["bin"] / "lyly.cmd").write_text("@echo off\r\n", encoding="utf-8")
            with mock.patch.object(sys, "platform", "win32"), \
                    mock.patch.object(cli.shutil, "rmtree"):  # files in use: nothing goes
                rc, out, _ = run_cli(["uninstall", "--yes"])
            self.assertEqual(rc, 0, out)
            self.assertTrue((Path(tmp) / "uninstall-pending").is_file())
            # lyly.cmd is still being read by cmd.exe; it deletes itself after the marker.
            self.assertTrue((dirs["bin"] / "lyly.cmd").is_file())
            self.assertTrue(dirs["data"].exists())

    def test_windows_removes_the_app_folder_at_once_when_it_can(self):
        with tempfile.TemporaryDirectory() as tmp:
            dirs = self._setup(tmp)
            with mock.patch.object(sys, "platform", "win32"):
                rc, out, _ = run_cli(["uninstall", "--yes"])
            self.assertEqual(rc, 0, out)
            self.assertFalse(dirs["app"].exists())
            self.assertFalse((Path(tmp) / "uninstall-pending").exists())

    def test_declined_prompt_removes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            dirs = self._setup(tmp)
            asked = []

            def fake_input(prompt=""):
                asked.append(prompt)
                return "n"

            with mock.patch("builtins.input", side_effect=fake_input):
                rc, out, _ = run_cli(["uninstall"])
            self.assertEqual(rc, 0)
            self.assertEqual(asked, ["Remove lovelylyrics? [y/N] "])
            self.assertIn("Nothing removed", out)
            for d in dirs.values():
                self.assertTrue(d.exists(), d)

    def test_yes_removes_app_and_command_but_keeps_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            dirs = self._setup(tmp)
            with mock.patch("builtins.input", side_effect=["y", "n"]):
                rc, out, _ = run_cli(["uninstall"])
            self.assertEqual(rc, 0)
            self.assertFalse(dirs["app"].exists())
            self.assertFalse((dirs["bin"] / "lyly").exists())
            self.assertTrue(dirs["data"].exists(), "data must be kept without --purge")
            self.assertTrue(dirs["config"].exists())
            self.assertIn("kept in", out)

    def test_uninstall_asks_about_saved_lyrics_with_size_default_keep(self):
        with tempfile.TemporaryDirectory() as tmp:
            dirs = self._setup(tmp)
            (dirs["data"] / "lyrics.json").write_bytes(b"x" * (3 * 1024 * 1024))
            asked = []

            def fake_input(prompt=""):
                asked.append(prompt)
                return "y" if len(asked) == 1 else ""   # yes to removing, Enter (the default) to the data
            with mock.patch("builtins.input", side_effect=fake_input):
                rc, out, _ = run_cli(["uninstall"])
            self.assertEqual(rc, 0, out)
            self.assertEqual(len(asked), 2)
            self.assertIn("3.0 MB", asked[1])
            self.assertIn("[y/N]", asked[1])
            self.assertTrue(dirs["data"].exists())
            self.assertFalse(dirs["app"].exists())
            self.assertNotIn("--purge", out)

    def test_uninstall_deletes_saved_lyrics_when_asked(self):
        with tempfile.TemporaryDirectory() as tmp:
            dirs = self._setup(tmp)
            with mock.patch("builtins.input", side_effect=["y", "y"]):
                rc, out, _ = run_cli(["uninstall"])
            self.assertEqual(rc, 0, out)
            self.assertFalse(dirs["data"].exists())
            self.assertFalse(dirs["config"].exists())
            self.assertIn("removed too", out)

    def test_purge_removes_data_and_config_too(self):
        with tempfile.TemporaryDirectory() as tmp:
            dirs = self._setup(tmp)
            rc, out, _ = run_cli(["uninstall", "--yes", "--purge"])
            self.assertEqual(rc, 0)
            for name, d in dirs.items():
                if name == "bin":  # ~/.local/bin itself stays; only lyly/LYLY go
                    self.assertFalse((d / "lyly").exists())
                else:
                    self.assertFalse(d.exists(), d)


class BrowserOpenTests(unittest.TestCase):
    def test_linux_prefers_xdg_open_detached_and_silent(self):
        seen = {}

        def fake_popen(args, **kw):
            seen["args"] = args
            seen["kw"] = kw
            return SimpleNamespace(pid=123)

        with mock.patch.object(sys, "platform", "linux"), \
                mock.patch.object(cli.shutil, "which", return_value="/usr/bin/xdg-open"), \
                mock.patch.object(cli.subprocess, "Popen", side_effect=fake_popen):
            self.assertTrue(cli._open_browser("http://127.0.0.1:47523/"))
        self.assertEqual(seen["args"], ["/usr/bin/xdg-open", "http://127.0.0.1:47523/"])
        self.assertTrue(seen["kw"].get("start_new_session"))
        self.assertIs(seen["kw"].get("stdout"), cli.subprocess.DEVNULL)


if __name__ == "__main__":
    unittest.main()
