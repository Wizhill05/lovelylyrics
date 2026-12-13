# Credits

lovelylyrics is a port of [ilovelyrics](https://github.com/Wizhill05/ilovelyrics) (commit `ca7535b`)
by Wizhill05, with contributions from Rishi-Bhati. It is licensed under the GPL-3.0, like the original.

Copied unchanged from ilovelyrics (see each file's history there):

- `bridge/lyric-bridge.c` (`src/lyric-bridge.c`)
- `helper/lovelylyrics/vendor/lyricsFetch.py`, `lyricsStore.py` (`package/contents/ui/tools/`)
- `tests/ref/fake_player.py` and the reference tests in `tests/ref/` (paths adjusted, Spotify Direct tests removed)

Ported to the web from ilovelyrics' QML and JavaScript: the lyric clock (`LyricBackend.qml`), the word
sweep (`SpicyWordLine.qml`), the lyric sheet (`FullRepresentation.qml`), the timing panel
(`SyncPanel.qml`) and the themes (`MinimalCinemaTheme.qml`, `ChalkCinemaTheme.qml`,
`ClassicCinemaTheme.qml`, `WordCinemaTheme.qml`).

Used nearly as they are (only the QML `.pragma`/`.import` lines became ES module imports and exports):
`web/js/engines/chalkEngine.js`, `chalkDoodles.js`, `wordEngine.js`, `wordGrammar.js`, `wordFont.js`,
`wordList.js`, and `web/img/word-icons.png`. The shaders `chalk.frag`, `crt.frag` and `glow.frag` were
converted to GLSL ES 3.00 (`tools/convert_word_shaders.py` does it for the Word ones).

Third-party material carried over with the Word theme keeps its notices: the Liberation glyphs
(SIL Open Font License 1.1) and the SCOWL word list. See `web/vendor/NOTICES.md`.
