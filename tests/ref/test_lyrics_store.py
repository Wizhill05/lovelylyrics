#!/usr/bin/env python3
"""Offline unit tests for contents/ui/tools/lyricsStore.py (no network needed).

Run:  python3 -m unittest discover -s tests -v
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[2] / "helper" / "lovelylyrics" / "vendor"
sys.path.insert(0, str(TOOLS))
import lyricsStore as store  # noqa: E402

NS = 1_000_000


def word_line(t_ms, words):
    """words: list of (start_ms, end_ms, text)"""
    out = []
    for i, (s, e, w) in enumerate(words):
        out.append({"start": s * NS, "end": e * NS, "word": w})
        if i + 1 < len(words):
            out.append({"start": -1, "end": -1, "word": " "})
    return {"time": t_ms * NS, "line": " ".join(w for _, _, w in words), "words": out}


def full_lyrics(n=30, dur_ms=150000, words=True):
    lines = [{"time": 0, "line": ""}]
    step = int(dur_ms * 0.9 / n)
    for i in range(n):
        t = 5000 + i * step
        if words:
            lines.append(word_line(t, [(t, t + 400, f"word{i}a"), (t + 400, t + 900, f"word{i}b")]))
        else:
            lines.append({"time": t * NS, "line": f"line number {i}"})
    return lines


class CleanTitleTests(unittest.TestCase):
    def test_clean(self):
        cases = {
            'City Of Stars - From "La La Land" Soundtrack': "City Of Stars",
            "Bohemian Rhapsody - Remastered 2011": "Bohemian Rhapsody",
            "Mr. Brightside - 2023 Remaster": "Mr. Brightside",
            "Peaches (feat. Daniel Caesar & Giveon)": "Peaches",
            "Love Story (Taylor's Version)": "Love Story",
            "Song [feat. Someone] - Radio Edit": "Song",
            "Plain Title": "Plain Title",
            "Haaye Re": "Haaye Re",
        }
        for raw, want in cases.items():
            self.assertEqual(store.clean_title(raw), want, raw)

    def test_primary_artist_and_key(self):
        self.assertEqual(store.primary_artist("Ryan Gosling, Emma Stone"), "Ryan Gosling")
        self.assertEqual(store.primary_artist("Calvin Harris feat. Rihanna"), "Calvin Harris")
        self.assertEqual(
            store.track_key("Ryan Gosling", 'City Of Stars - From "La La Land" Soundtrack'),
            store.track_key("ryan gosling", "City of Stars"),
        )
        self.assertEqual(store.track_key("Beyoncé", "Halo"), store.track_key("Beyonce", "Halo"))

    def test_spotify_id(self):
        sid = "0IUeRID8XNK5eq5cb4mi45"
        for v in (f"spotify:track:{sid}", f"https://open.spotify.com/track/{sid}?si=x", f"spotify-direct-{sid}", sid):
            self.assertEqual(store.spotify_id_from(v), sid)
        self.assertEqual(store.spotify_id_from("Spotifast-abc-Title"), "")


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = os.path.join(self.tmp.name, "lyrics")

    def tearDown(self):
        self.tmp.cleanup()

    def test_save_writes_lrc_and_sync(self):
        lines = full_lyrics()
        res = store.save(self.dir, lines, title='City Of Stars - From "La La Land" Soundtrack', artist="Ryan Gosling",
                         artists=["Ryan Gosling", "Emma Stone"], album="La La Land", duration_ms=149706,
                         spotify_id="spotify:track:1lbgzcPf6wgB4Z5Iz2qE8x", source="test")
        self.assertTrue(res["saved"], res)
        lrc = Path(self.dir) / 'Ryan Gosling, Emma Stone - City Of Stars - From "La La Land" Soundtrack.lrc'
        self.assertTrue(lrc.exists())
        text = lrc.read_text(encoding="utf-8")
        self.assertIn("[ti:City Of Stars", text)
        self.assertIn("[ar:Ryan Gosling, Emma Stone]", text)
        self.assertRegex(text, r"\[00:05\.00\]<00:05\.00>word0a <00:05\.40>word0b <00:05\.90>")
        sync_files = [p for p in (Path(self.dir) / ".sync").glob("*.json") if p.name != "index.json"]
        self.assertEqual(len(sync_files), 1)
        data = json.loads(sync_files[0].read_text(encoding="utf-8"))
        self.assertEqual(data["lines"], lines)  # exact word sync preserved
        index = json.loads((Path(self.dir) / ".sync" / "index.json").read_text(encoding="utf-8"))
        self.assertIn("spotify:1lbgzcPf6wgB4Z5Iz2qE8x", index)
        self.assertIn("ryan gosling|city of stars", index)

    def test_lookup_spotify_direct_and_mpris_metadata(self):
        lines = full_lyrics()
        store.save(self.dir, lines, title='City Of Stars - From "La La Land" Soundtrack', artist="Ryan Gosling",
                   artists=["Ryan Gosling", "Emma Stone"], duration_ms=149706, spotify_id="1lbgzcPf6wgB4Z5Iz2qE8x")
        # Spotify Direct: by track id only (title spelled differently)
        hit = store.lookup(self.dir, "whatever", "nobody", [], "1lbgzcPf6wgB4Z5Iz2qE8x", 149706)
        self.assertIsNotNone(hit)
        self.assertEqual(hit["lines"], lines)
        # MPRIS (e.g. VLC/Brave): artist + cleaned title, no id
        hit = store.lookup(self.dir, "City of Stars", "Ryan Gosling", ["Ryan Gosling"], "", 149000)
        self.assertIsNotNone(hit)
        hit = store.lookup(self.dir, 'City Of Stars - From "La La Land" Soundtrack', "Emma Stone",
                           ["Emma Stone", "Ryan Gosling"], "spotify:track:zzzzzzzzzzzzzzzzzzzzzz", 0)
        self.assertIsNotNone(hit)  # matched through the second artist
        # MPRIS url carries the spotify id (spotifast: xesam:url spotify:track:<id>)
        hit = store.lookup(self.dir, "x", "y", [], "spotify:track:1lbgzcPf6wgB4Z5Iz2qE8x", 0)
        self.assertIsNotNone(hit)
        # Very different duration -> a different recording, not a match
        self.assertIsNone(store.lookup(self.dir, "City of Stars", "Ryan Gosling", [], "", 400000))
        self.assertIsNone(store.lookup(self.dir, "Another Song", "Ryan Gosling", [], "", 0))

    def test_lookup_needs_no_network(self):
        store.save(self.dir, full_lyrics(), title="Offline Song", artist="Artist", duration_ms=150000)
        real = socket.socket

        def no_net(*a, **k):
            raise AssertionError("lookup must not touch the network")

        socket.socket = no_net
        try:
            hit = store.lookup(self.dir, "Offline Song", "Artist", [], "", 150000)
        finally:
            socket.socket = real
        self.assertIsNotNone(hit)

    def test_quality_guard_and_force(self):
        good = full_lyrics(30, words=True)
        partial = full_lyrics(30, words=False)[:8]  # 7 lines that stop early
        store.save(self.dir, good, title="Song", artist="Artist", duration_ms=150000)
        res = store.save(self.dir, partial, title="Song", artist="Artist", duration_ms=150000, source="lrclib")
        self.assertFalse(res["saved"])
        self.assertEqual(store.lookup(self.dir, "Song", "Artist")["lines"], good)
        # Retry Sync forces the overwrite
        res = store.save(self.dir, partial, title="Song", artist="Artist", duration_ms=150000, force=True)
        self.assertTrue(res["saved"])
        self.assertEqual(store.lookup(self.dir, "Song", "Artist")["lines"], partial)

    def test_lrc_roundtrip_and_dropped_in_file(self):
        lines = full_lyrics(12)
        lrc = store.to_lrc(lines, {"title": "T", "artist": "A"})
        parsed, meta = store.parse_lrc(lrc)
        self.assertEqual(meta.get("ti"), "T")
        self.assertEqual([l["time"] for l in parsed], [l["time"] for l in lines])
        self.assertEqual([l["line"] for l in parsed[1:]], [l["line"] for l in lines[1:]])
        first = [w for w in parsed[1]["words"] if w["start"] >= 0]
        self.assertEqual(first[0]["start"], lines[1]["words"][0]["start"])
        self.assertEqual(first[-1]["end"], lines[1]["words"][-1]["end"])
        # A user-provided plain LRC file is found by its "<Artist> - <Title>.lrc" name
        os.makedirs(self.dir, exist_ok=True)
        Path(self.dir, "Some Band - Hand Made.lrc").write_text("[00:01.00]hello\n[00:03.50]world\n", encoding="utf-8")
        hit = store.lookup(self.dir, "Hand Made", "Some Band")
        self.assertIsNotNone(hit)
        self.assertEqual(hit["source"], "lrc-file")
        self.assertEqual([l["line"] for l in hit["lines"]], ["", "hello", "world"])

    def test_is_complete_rejects_partial(self):
        # The City Of Stars failure: 10 lines ending at 42s of a 150s song
        partial = [{"time": 0, "line": ""}] + [{"time": (5 + i * 4) * 1_000_000_000, "line": f"l{i}"} for i in range(10)]
        self.assertFalse(store.is_complete(partial, 149706))
        self.assertTrue(store.is_complete(full_lyrics(), 149706))

    def test_cli_lookup_and_stats(self):
        store.save(self.dir, full_lyrics(), title="Local Song", artist="Local Artist", duration_ms=150000)
        script = str(TOOLS / "lyricsStore.py")
        out = subprocess.run([sys.executable, script, "lookup", "--dir", self.dir, "--title", "Local Song",
                              "--artist", "Local Artist", "--artists", '["Local Artist"]', "--duration-ms", "150000"],
                             capture_output=True, text=True, timeout=20)
        res = json.loads(out.stdout)
        self.assertTrue(res["found"])
        self.assertEqual(len(res["lines"]), 31)
        out = subprocess.run([sys.executable, script, "stats", "--dir", self.dir], capture_output=True, text=True, timeout=20)
        self.assertEqual(json.loads(out.stdout)["count"], 1)

    def test_versions_of_a_song_are_kept_apart(self):
        for title, n in (("Song", 30), ("Song (Acoustic Version)", 20), ("Song (Taylor's Version)", 25), ("Song - Live", 15)):
            store.save(self.dir, full_lyrics(n), title=title, artist="Artist", duration_ms=150000)
        for title, n in (("Song", 30), ("Song (Acoustic Version)", 20), ("Song (Taylor's Version)", 25), ("Song - Live", 15)):
            self.assertEqual(len(store.lookup(self.dir, title, "Artist")["lines"]), n + 1, title)

    def test_edited_file_wins_and_is_never_lost(self):
        store.save(self.dir, full_lyrics(), title="Song", artist="Artist", duration_ms=150000)
        lrc = Path(self.dir, "Artist - Song.lrc")
        lrc.write_text("[00:01.00]my own words\n", encoding="utf-8")
        os.utime(lrc, (time.time() + 60, time.time() + 60))
        hit = store.lookup(self.dir, "Song", "Artist")
        self.assertEqual((hit["source"], hit["lines"][-1]["line"]), ("lrc-file", "my own words"))
        store.save(self.dir, full_lyrics(), title="Song", artist="Artist", duration_ms=150000, force=True)
        self.assertIn("my own words", Path(self.dir, "Artist - Song.lrc.bak").read_text(encoding="utf-8"))
        store.save(self.dir, full_lyrics(20), title="Song", artist="Artist", duration_ms=150000, force=True)
        self.assertIn("my own words", Path(self.dir, "Artist - Song.lrc.bak").read_text(encoding="utf-8"))


class OffsetTests(unittest.TestCase):
    def test_offset_roundtrip_shared_key_and_forget(self):
        with tempfile.TemporaryDirectory() as td:
            f = os.path.join(td, "offsets.json")
            self.assertEqual(store.get_offset("ABBA", "Angeleyes", f)["ms"], 0)
            store.set_offset("ABBA", "Angeleyes", 340, f)
            # feat./remaster variants and artist lists share the song's offset
            self.assertEqual(store.get_offset("ABBA, Someone", "Angeleyes - Remastered 2001", f)["ms"], 340)
            store.set_offset("ABBA", "Angeleyes", -120, f)
            self.assertEqual(store.get_offset("ABBA", "Angeleyes", f)["ms"], -120)
            self.assertEqual(store.count_offsets(f), 1)
            store.set_offset("ABBA", "Angeleyes", 0, f)
            self.assertFalse(store.get_offset("ABBA", "Angeleyes", f)["found"])
            self.assertEqual(store.get_offset("", "", f)["key"], "")

    def test_offset_cli(self):
        with tempfile.TemporaryDirectory() as td:
            f = os.path.join(td, "sub", "offsets.json")
            script = str(TOOLS / "lyricsStore.py")
            run = lambda *a: json.loads(subprocess.run([sys.executable, script, *a], capture_output=True, text=True).stdout)
            self.assertTrue(run("offset-set", "--artist", "Coldplay", "--title", "Yellow", "--ms", "250", "--file", f)["saved"])
            self.assertEqual(run("offset-get", "--artist", "Coldplay", "--title", "Yellow", "--file", f)["ms"], 250)
            self.assertEqual(run("offset-clear", "--file", f)["cleared"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
