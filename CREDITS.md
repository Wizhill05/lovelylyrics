# Credits

lovelylyrics is a port of [ilovelyrics](https://github.com/Wizhill05/ilovelyrics) (commit `ca7535b`)
by Wizhill05, with contributions from Rishi-Bhati. It is licensed under the GPL-3.0, like the original.

Copied unchanged from ilovelyrics (see each file's history there):

- `bridge/lyric-bridge.c` (`src/lyric-bridge.c`)
- `helper/lovelylyrics/vendor/lyricsFetch.py`, `lyricsStore.py` (`package/contents/ui/tools/`)
- `tests/ref/fake_player.py` and the reference tests in `tests/ref/` (paths adjusted, Spotify Direct tests removed)

Ported to the web from ilovelyrics' QML and JavaScript: the lyric clock (`LyricBackend.qml`), the word
sweep (`SpicyWordLine.qml`), the themes and their engines, and the shaders.

Third-party material carried over with the Word theme keeps its notices: the Liberation glyph outlines
(SIL Open Font License 1.1) and the SCOWL word list (see `web/vendor/NOTICES.md` once that theme lands).
