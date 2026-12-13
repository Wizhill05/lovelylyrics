#!/usr/bin/env python3
"""Sharing on the local network (server.py, "Sharing on the local network" in SECURITY.md).

Run:  python3 -m unittest tests/test_lan.py -v

The helper runs as a subprocess (as in test_helper.SecurityTests) with --lan-port set to a free
port. A page on the helper's own port switches sharing on and off; "another device" is played by
connections to the LAN port, over 127.0.0.1 and, when this machine has one, its LAN address.
"""
import json
import socket
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "helper"))

from test_helper import HelperProcess, WSClient, build_request, free_port, raw_request  # noqa: E402
from lovelylyrics import server  # noqa: E402


def lan_get(port, path="/", host=None, cookie=None, address="127.0.0.1", method="GET"):
    headers = [("Cookie", f"lyl_lan={cookie}")] if cookie else []
    status, headers, body, _ = raw_request(
        port, build_request(port, path, host=host or f"{address}:{port}", headers=headers, method=method),
        address=address)
    return status, headers, body


class LanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.lan_port = free_port()
        self.lan_file = Path(self.tmp.name) / "lan.json"
        self.start_helper()

    def start_helper(self):
        self.helper = HelperProcess(self.tmp.name, bridge="/bin/false",
                                    extra_args=["--lan-port", str(self.lan_port),
                                                "--lan-file", str(self.lan_file)])
        self.addCleanup(self.helper.stop)
        self.page = self.helper.connect_page()
        self.addCleanup(self.page.close)

    def lan_status(self, pred=lambda lan: True, since=0):
        msg = self.page.wait(lambda m: m.get("type") == "status" and "lan" in m and pred(m["lan"]), since=since)
        return msg["lan"]

    def switch(self, on):
        since = self.page.mark()
        self.page.send_json({"cmd": "lan", "on": on})
        lan = self.lan_status(lambda lan: lan["on"] is on, since=since)
        if on:
            self.wait_listening()
        return lan

    def key(self):
        return json.loads(self.lan_file.read_text())["key"]

    def wait_listening(self):
        end = time.monotonic() + 5
        while time.monotonic() < end:
            try:
                socket.create_connection(("127.0.0.1", self.lan_port), timeout=1).close()
                return
            except OSError:
                time.sleep(0.05)
        self.fail("the LAN port never opened")

    def assert_closed(self):
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", self.lan_port), timeout=1).close()

    # ------------------------------------------------------------------

    def test_off_by_default(self):
        lan = self.lan_status()
        self.assertFalse(lan["on"])
        self.assertEqual(lan["url"], "")
        self.assert_closed()

    def test_join_cookie_page_and_websocket(self):
        lan = self.switch(True)
        key = self.key()
        self.assertRegex(key, r"^[a-z2-9]{10}$")
        if lan["url"]:
            self.assertRegex(lan["url"], rf"^http://[0-9.]+:{self.lan_port}/join/{key}$")

        # Without the key: the explanation page, never the app.
        status, _, body = lan_get(self.lan_port)
        self.assertEqual(status, 403)
        self.assertIn(b"/join/", body)
        self.assertEqual(lan_get(self.lan_port, "/join/wrongwrong")[0], 403)

        # The link sets the cookie and sends the browser to the app.
        status, headers, _ = lan_get(self.lan_port, f"/join/{key}")
        self.assertEqual(status, 303)
        self.assertEqual(headers["location"], "/")
        self.assertIn(f"lyl_lan={key}", headers["set-cookie"])
        self.assertIn("HttpOnly", headers["set-cookie"])

        status, headers, body = lan_get(self.lan_port, cookie=key)
        self.assertEqual(status, 200)
        self.assertIn(b"test index page", body)
        self.assertIn(f"ws://127.0.0.1:{self.lan_port}", headers["content-security-policy"])

        # Names are refused (DNS rebinding), as are public addresses in Host.
        for host in (f"localhost:{self.lan_port}", f"evil.example:{self.lan_port}",
                     f"8.8.8.8:{self.lan_port}", f"127.0.0.1:{self.helper.port}"):
            self.assertEqual(lan_get(self.lan_port, host=host, cookie=key)[0], 403, host)
        # No bridge endpoint on the LAN port.
        self.assertEqual(lan_get(self.lan_port, f"/bridge/{key}", cookie=key)[0], 404)

        # The page's WebSocket: needs the cookie and its own origin.
        origin = f"http://127.0.0.1:{self.lan_port}"
        bad = WSClient(self.lan_port, origin=origin)
        bad.close()
        self.assertEqual(bad.status, 403)
        bad = WSClient(self.lan_port, origin=f"http://127.0.0.1:{self.helper.port}",
                       extra=[("Cookie", f"lyl_lan={key}")])
        bad.close()
        self.assertEqual(bad.status, 403)
        viewer = WSClient(self.lan_port, origin=origin, extra=[("Cookie", f"lyl_lan={key}")])
        self.addCleanup(viewer.close)
        self.assertEqual(viewer.status, 101)
        status = viewer.wait(lambda m: m.get("type") == "status")
        self.assertNotIn("lan", status)   # the key stays on the playing device
        viewer.wait(lambda m: m.get("type") == "tick")
        self.lan_status(lambda lan: lan["viewers"] == 1)

        # A viewer cannot switch sharing off.
        viewer.send_json({"cmd": "lan", "on": False})
        time.sleep(0.3)
        socket.create_connection(("127.0.0.1", self.lan_port), timeout=1).close()

        # Switching off closes the port and drops the viewer.
        self.switch(False)
        viewer.wait_for_close()
        self.assert_closed()
        self.assertFalse(json.loads(self.lan_file.read_text())["on"])

    def test_real_lan_address(self):
        ip = server.lan_address()
        if not ip:
            self.skipTest("this machine has no local network address")
        self.switch(True)
        key = self.key()
        status, _, body = lan_get(self.lan_port, f"/join/{key}", address=ip)
        self.assertEqual(status, 303)
        status, _, body = lan_get(self.lan_port, cookie=key, address=ip)
        self.assertEqual(status, 200)
        # The helper's own port stays loopback-only.
        with self.assertRaises(OSError):
            socket.create_connection((ip, self.helper.port), timeout=1).close()

    def test_new_key_locks_out_the_old_link(self):
        self.switch(True)
        old = self.key()
        viewer = WSClient(self.lan_port, origin=f"http://127.0.0.1:{self.lan_port}",
                          extra=[("Cookie", f"lyl_lan={old}")])
        self.addCleanup(viewer.close)
        self.assertEqual(viewer.status, 101)
        since = self.page.mark()
        self.page.send_json({"cmd": "lan", "newKey": True})
        self.lan_status(lambda lan: lan["on"] and old not in lan["url"], since=since)
        new = self.key()
        self.assertNotEqual(old, new)
        viewer.wait_for_close()
        self.assertEqual(lan_get(self.lan_port, cookie=old)[0], 403)
        self.assertEqual(lan_get(self.lan_port, cookie=new)[0], 200)

    def test_guessing_is_limited(self):
        self.switch(True)
        key = self.key()
        for _ in range(server.LAN_MAX_FAILS):
            self.assertEqual(lan_get(self.lan_port, "/join/aaaaaaaaaa")[0], 403)
        # Locked out for a while, even with the right key, from that address.
        self.assertEqual(lan_get(self.lan_port, f"/join/{key}")[0], 403)

    def test_setting_survives_a_restart(self):
        self.switch(True)
        key = self.key()
        self.helper.stop()
        self.start_helper()
        lan = self.lan_status(lambda lan: lan["on"])
        self.assertTrue(lan["on"])
        self.wait_listening()
        self.assertEqual(self.key(), key)
        self.assertEqual(lan_get(self.lan_port, cookie=key)[0], 200)


class LanHelperFunctionTests(unittest.TestCase):
    def test_host_and_peer_checks(self):
        self.assertTrue(server.lan_host_ok("192.168.1.20:47524", 47524))
        self.assertTrue(server.lan_host_ok("10.0.0.5:47524", 47524))
        self.assertTrue(server.lan_host_ok("100.101.102.103:47524", 47524))  # CGNAT / Tailscale
        self.assertFalse(server.lan_host_ok("192.168.1.20:47523", 47524))
        self.assertFalse(server.lan_host_ok("192.168.1.20", 47524))
        self.assertFalse(server.lan_host_ok("phone.local:47524", 47524))
        self.assertFalse(server.lan_host_ok("1.2.3.4:47524", 47524))
        self.assertFalse(server.lan_host_ok("0.0.0.0:47524", 47524))
        self.assertTrue(server.lan_peer_ok("192.168.1.30"))
        self.assertFalse(server.lan_peer_ok("8.8.8.8"))
        self.assertFalse(server.lan_peer_ok("not an address"))

    def test_settings_lan_port(self):
        s = server.Settings(port=47523, web_dir=".")
        self.assertEqual(s.lan_port, 47524)
        with self.assertRaises(ValueError):
            server.Settings(port=47523, lan_port=47523, web_dir=".")


if __name__ == "__main__":
    unittest.main()
