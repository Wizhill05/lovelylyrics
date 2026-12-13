"""The per-song timing: a stored value read after a page changed the timing must not win."""
import asyncio
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "helper"))
from lovelylyrics import server  # noqa: E402


class OffsetRaceTests(unittest.TestCase):
    def make(self, tmp):
        s = server.Settings(lyrics_dir=f"{tmp}/lyrics", offsets_file=f"{tmp}/offsets.json")
        h = server.Helper(s)
        sent = []
        h.broadcast = lambda text: sent.append(json.loads(text))
        h.tick = {"id": "t1", "info": {"title": "Made Up", "artist": "Nobody Real"}}
        h.recent["t1"] = ("Nobody Real", "Made Up")
        return h, sent

    def test_slow_stored_read_does_not_undo_a_change(self):
        async def run(tmp):
            h, sent = self.make(tmp)
            h.loop = asyncio.get_running_loop()
            h.lyrics.get_offset = lambda artist, title: (time.sleep(0.3), 777)[1]  # slow disk, old value
            h.lyrics.set_offset = lambda artist, title, ms: None
            h.load_offset()
            await asyncio.sleep(0.05)
            h.set_offset("t1", 250)              # the user, while the read is still going
            await asyncio.sleep(0.5)
            self.assertEqual(h.offset["ms"], 250)
            self.assertEqual(sent[-1]["ms"], 250)
            # Lyrics arriving later with the stored offset do not undo it either.
            h.lyric_token, h.lyric_view = 1, {"type": "lyrics", "trackId": "t1", "status": "getting", "lines": [],
                                               "origin": "", "provider": "", "final": False}
            h.on_lyrics(1, "t1", {"status": "found", "lines": [], "provider": "x", "final": True, "offsetMs": 777})
            self.assertEqual(h.offset["ms"], 250)

        with tempfile.TemporaryDirectory() as tmp:
            asyncio.run(run(tmp))

    def test_stored_value_applies_when_nobody_changed_it(self):
        async def run(tmp):
            h, sent = self.make(tmp)
            h.loop = asyncio.get_running_loop()
            h.lyrics.get_offset = lambda artist, title: 120
            h.load_offset()
            await asyncio.sleep(0.2)
            self.assertEqual(h.offset["ms"], 120)

        with tempfile.TemporaryDirectory() as tmp:
            asyncio.run(run(tmp))


if __name__ == "__main__":
    unittest.main()
