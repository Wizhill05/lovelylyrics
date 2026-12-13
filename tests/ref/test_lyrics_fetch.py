#!/usr/bin/env python3
"""Offline unit tests for lyricsFetch.py (choosing between sources) (spotifyDirect tests dropped: out of scope for lovelylyrics).

Run:  python3 -m unittest discover -s tests -v
"""
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "helper" / "lovelylyrics" / "vendor")]
import lyricsFetch as fetch  # noqa: E402
import lyricsStore as store  # noqa: E402

NS = 1_000_000
DUR = 180000


def lyrics(words, shift_ms=0, synced=False, n=24):
    """n lines made of `words`, one every 7 s."""
    out = []
    for i in range(n):
        t = 3000 + i * 7000 + shift_ms
        text = " ".join(words[(i * 3 + k) % len(words)] for k in range(5))
        line = {"time": t * NS, "line": text}
        if synced:
            line["words"] = [{"start": (t + k * 400) * NS, "end": (t + k * 400 + 350) * NS, "word": w}
                             for k, w in enumerate(text.split())]
        out.append(line)
    return out


RIGHT = "midnight river running over stones while lanterns drift along the quiet harbor wall tonight".split()
WRONG = "summer engine shouting loud across an empty parking lot beneath electric yellow signs forever".split()


def provider(name, lines, title="Song", artist="Artist", dur=DUR, wait=0.0):
    def ask(song):
        time.sleep(wait)
        c = fetch._candidate(song, name, lines, title, artist, dur)
        return [c] if c else []
    return ask


def down(_song):
    raise fetch.NetError("no answer")


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name + "/lyrics"
        self.health = fetch.Health(tmp.name + "/providers.json")
        self.offsets = tmp.name + "/offsets.json"
        self.song = fetch.Song("Song", ["Artist"], "Album", DUR)

    def get(self, providers, song=None, **kw):
        got = []
        fetch.get_lyrics(song or self.song, got.append, self.dir, providers=providers, health=self.health,
                         offsets_file=self.offsets, **kw)
        self.assertEqual([m["final"] for m in got], [False] * (len(got) - 1) + [True])
        return got


class ChoosingTests(Base):
    def test_majority_beats_wrong_lyrics(self):
        got = self.get({"a": provider("a", lyrics(WRONG, synced=True)), "b": provider("b", lyrics(RIGHT)),
                        "c": provider("c", lyrics(RIGHT, 150))})
        self.assertEqual(got[-1]["lines"][0]["line"], lyrics(RIGHT)[0]["line"])

    def test_other_song_or_length_is_never_taken(self):
        for bad in (provider("a", lyrics(WRONG), title="Something Else"), provider("a", lyrics(WRONG), artist="Nobody"),
                    provider("a", lyrics(WRONG), dur=DUR + 60000)):
            self.assertEqual(self.get({"a": bad})[-1]["status"], "missing")

    def test_word_sync_replaces_line_sync(self):
        got = self.get({"a": provider("a", lyrics(RIGHT)), "b": provider("b", lyrics(RIGHT, synced=True), wait=0.5)})
        self.assertTrue(store.quality(got[-1]["lines"], DUR)["wordSync"] > 0.9)

    def test_fast_answer_does_not_wait_for_slow_sources(self):
        first = []
        t0 = time.monotonic()
        fetch.find_lyrics(self.song, lambda r: first.append(time.monotonic() - t0), health=self.health,
                          providers={"a": provider("a", lyrics(RIGHT)), "b": provider("b", lyrics(RIGHT)),
                                     "slow": provider("slow", lyrics(RIGHT), wait=3)})
        self.assertLess(first[0], 1.3)  # (line by line only: a moment is left for word sync)

    def test_offline_is_not_missing(self):
        self.assertEqual(self.get({"a": down, "b": down})[-1]["status"], "offline")
        self.assertEqual(self.get({"a": down, "b": lambda s: []})[-1]["status"], "missing")

    def test_dead_sources_are_skipped(self):
        for _ in range(2):
            self.get({"a": down, "b": lambda s: []})
        self.assertTrue(self.health.skipped("a"))
        self.assertFalse(self.health.skipped("b"))


class SavedTests(Base):
    def test_saved_and_found_again_without_network(self):
        self.get({"a": provider("a", lyrics(RIGHT)), "b": provider("b", lyrics(RIGHT))})
        got = self.get({"a": down})
        self.assertEqual((got[-1]["status"], got[-1]["origin"]), ("found", "store"))

    def test_retry_takes_another_source(self):
        ps = {"a": provider("a", lyrics(RIGHT, synced=True)), "b": provider("b", lyrics(RIGHT))}
        one = self.get(ps)[-1]["provider"]
        two = self.get(ps, force=True, skip=[one])[-1]["provider"]
        self.assertNotEqual(one, two)
        self.assertEqual(self.get(ps, force=True, skip=["a", "b"])[-1]["status"], "found")  # from the start again

    def test_wrong_saved_copy_is_replaced(self):
        # Saved by an older version, which did not compare sources
        store.save(self.dir, lyrics(WRONG), "Song", "Artist", duration_ms=DUR)
        got = self.get({"a": provider("a", lyrics(RIGHT)), "b": provider("b", lyrics(RIGHT))})
        self.assertEqual(got[0]["origin"], "store")  # shown at once
        self.assertEqual(got[-1]["lines"][0]["line"], lyrics(RIGHT)[0]["line"])

    def test_manual_timing_follows_replaced_lyrics(self):
        store.save(self.dir, lyrics(RIGHT, 4000), "Song", "Artist", duration_ms=DUR)
        store.set_offset("Artist", "Song", 4000, self.offsets)
        got = self.get({"a": provider("a", lyrics(RIGHT, synced=True)), "b": provider("b", lyrics(RIGHT))})
        self.assertEqual(got[-1]["origin"], "online")
        self.assertLess(abs(got[-1]["offsetMs"]), 150)

    def test_lrc_next_to_the_music(self):
        path = Path(self.dir).parent / "a track.flac"
        path.with_suffix(".lrc").write_text("[00:01.00]mine\n[00:03.00]own\n")
        song = fetch.Song("Song", ["Artist"], "", DUR, path.as_uri())
        self.assertEqual(self.get({"a": down}, song)[-1]["lines"][-1]["line"], "own")


if __name__ == "__main__":
    unittest.main(verbosity=2)
