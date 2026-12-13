"""Lyrics for the song that is playing, on top of ilovelyrics' fetcher and store (vendor/).

Runs a lookup in a worker thread and reports each answer through a callback. All input comes from
the MPRIS metadata the bridge reported and from the helper's own settings, never from a web page.
"""
import os
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "vendor"))
import lyricsStore as store  # noqa: E402
import lyricsFetch as fetch  # noqa: E402

fetch.USER_AGENT = "lovelylyrics/0.1 (+https://github.com/Wizhill05/ilovelyrics)"
OFFSET_LIMIT_MS = store.OFFSET_LIMIT_MS


def data_home() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "lovelylyrics"


def cache_home() -> Path:
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "lovelylyrics"


DEFAULT_LYRICS_DIR = str(data_home() / "lyrics")
DEFAULT_OFFSETS_FILE = str(data_home() / "offsets.json")

# The store keeps its defaults in module constants; point them at lovelylyrics' own folders.
store.DEFAULT_DIR = DEFAULT_LYRICS_DIR
store.OFFSETS_FILE = DEFAULT_OFFSETS_FILE
fetch.cache_store_dir = lambda: str(cache_home() / "lyrics")


class Lyrics:
    def __init__(self, save_dir: str, offsets_file: str):
        """save_dir "" means: do not keep lyrics (a cache folder is used instead)."""
        self.save_dir = save_dir
        self.offsets_file = offsets_file or DEFAULT_OFFSETS_FILE
        # Our own folders hold the user's lyrics and timings: private from the start.
        for d in (data_home(), cache_home(), cache_home() / "lyrics",
                  Path(save_dir) if save_dir else None, Path(self.offsets_file).parent):
            if d is None:
                continue
            try:
                d.mkdir(parents=True, exist_ok=True, mode=0o700)
            except OSError:
                pass
        self.health = fetch.Health(cache_home() / "providers.json")
        self._job = None

    @staticmethod
    def song(info: dict) -> "fetch.Song":
        artists = [str(a) for a in info.get("artists") or [] if a] or ([info["artist"]] if info.get("artist") else [])
        return fetch.Song(str(info.get("title") or ""), artists, str(info.get("album") or ""),
                          max(0, int(info.get("length") or 0) // 1_000_000), str(info.get("url") or ""))

    def cancel(self):
        if self._job:
            self._job.set()
            self._job = None

    def start(self, info: dict, emit, force: bool = False, skip=()):
        """Looks up the lyrics of `info` (a tick's info) in a thread. emit(dict) is called from that
        thread with the fetcher's answers; nothing is called after cancel()."""
        self.cancel()
        stop = threading.Event()
        self._job = stop
        song = self.song(info)
        embedded = str(info.get("text") or "")

        def run():
            def guarded(msg):
                if not stop.is_set():
                    emit(msg)
            try:
                fetch.get_lyrics(song, guarded, self.save_dir, force, list(skip), embedded, stop.is_set,
                                 self.offsets_file, health=self.health)
            except Exception as exc:  # a bad answer must not take the helper down
                guarded({"status": "missing", "final": True, "error": str(exc)[:200]})

        threading.Thread(target=run, name="lyrics", daemon=True).start()

    def get_offset(self, artist: str, title: str) -> int:
        return int(store.get_offset(artist, title, self.offsets_file)["ms"])

    def set_offset(self, artist: str, title: str, ms: int) -> int:
        return int(store.set_offset(artist, title, ms, self.offsets_file)["ms"])
