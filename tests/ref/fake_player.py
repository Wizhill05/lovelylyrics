"""A pretend MPRIS player for the bridge tests (needs python-dbus and python-gobject).

    fake_player.py NAME JSON
JSON: {"title", "artist": [..], "album", "url", "art", "length_ms", "status", "position_ms",
       "step_ms": refresh Position only this often, "quirk": "ignore-play" | "stuck" | "silent" | "dead"}
Commands on stdin, one JSON object per line: {"set": {...}} or {"quit": true}. Every method call it
receives is printed as a line.
"""
import json
import sys
import threading
import time

import dbus
import dbus.mainloop.glib
import dbus.service
from gi.repository import GLib

PLAYER = "org.mpris.MediaPlayer2.Player"


class Fake(dbus.service.Object):
    def __init__(self, bus, cfg):
        super().__init__(bus, "/org/mpris/MediaPlayer2")
        self.c = dict({"status": "Playing", "position_ms": 0, "length_ms": 200000, "step_ms": 0, "quirk": ""}, **cfg)
        self.t0 = time.monotonic()
        self.base = self.c["position_ms"]

    def pos(self):
        if self.c["status"] != "Playing":
            return self.base
        p = self.base + (time.monotonic() - self.t0) * 1000
        step = self.c["step_ms"]
        return self.base + (p - self.base) // step * step if step else p

    def set_status(self, st):
        self.base, self.t0 = self.pos(), time.monotonic()
        self.c["status"] = st
        self.changed()

    def changed(self):
        if self.c["quirk"] != "silent":
            self.PropertiesChanged(PLAYER, {"PlaybackStatus": self.c["status"]}, [])

    def props(self):
        m = {"mpris:trackid": dbus.ObjectPath("/t/1"), "mpris:length": dbus.Int64(self.c["length_ms"] * 1000),
             "xesam:title": self.c.get("title", ""), "xesam:album": self.c.get("album", ""),
             "xesam:artist": dbus.Array(self.c.get("artist", []), signature="s"), "xesam:url": self.c.get("url", ""), "mpris:artUrl": self.c.get("art", "")}
        if self.c.get("pid"):
            m["kde:pid"] = dbus.Int32(self.c["pid"])
        return {"PlaybackStatus": self.c["status"], "Position": dbus.Int64(self.pos() * 1000), "CanSeek": True,
                "Metadata": dbus.Dictionary(m, signature="sv"), "Volume": 1.0}

    @dbus.service.method("org.freedesktop.DBus.Properties", in_signature="s", out_signature="a{sv}")
    def GetAll(self, _iface):
        if self.c["quirk"] == "dead":
            time.sleep(30)
        return self.props()

    @dbus.service.method("org.freedesktop.DBus.Properties", in_signature="ss", out_signature="v")
    def Get(self, _iface, name):
        return self.props()[name]

    @dbus.service.signal("org.freedesktop.DBus.Properties", signature="sa{sv}as")
    def PropertiesChanged(self, iface, changed, invalidated):
        pass

    @dbus.service.signal(PLAYER, signature="x")
    def Seeked(self, pos):
        pass

    def log(self, what):
        print(what, flush=True)

    @dbus.service.method(PLAYER)
    def Play(self):
        self.log("Play")
        if self.c["quirk"] not in ("ignore-play", "stuck"):
            self.set_status("Playing")

    @dbus.service.method(PLAYER)
    def Pause(self):
        self.log("Pause")
        if self.c["quirk"] != "stuck":
            self.set_status("Paused")

    @dbus.service.method(PLAYER)
    def PlayPause(self):
        self.log("PlayPause")
        if self.c["quirk"] != "stuck":
            self.set_status("Paused" if self.c["status"] == "Playing" else "Playing")

    @dbus.service.method(PLAYER)
    def Next(self):
        self.log("Next")

    @dbus.service.method(PLAYER, in_signature="ox")
    def SetPosition(self, _track, pos):
        self.log(f"SetPosition {int(pos) // 1000}")
        self.base, self.t0 = int(pos) / 1000, time.monotonic()
        self.Seeked(dbus.Int64(pos))


def main():
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    bus = dbus.SessionBus()
    fake = Fake(bus, json.loads(sys.argv[2]))
    name = dbus.service.BusName("org.mpris.MediaPlayer2." + sys.argv[1], bus)  # noqa: F841 (keeps the name)
    loop = GLib.MainLoop()

    def apply(d):
        if d.get("quit"):
            loop.quit()
            return False
        new = d.get("set", {})
        if "position_ms" in new or "title" in new:
            fake.base, fake.t0 = new.get("position_ms", 0), time.monotonic()
        status = new.pop("status", None)
        fake.c.update(new)
        fake.set_status(status) if status else fake.changed()
        return False

    def stdin():
        for line in sys.stdin:
            GLib.idle_add(apply, json.loads(line))
        GLib.idle_add(apply, {"quit": True})
    threading.Thread(target=stdin, daemon=True).start()
    print("ready", flush=True)
    loop.run()


if __name__ == "__main__":
    main()
