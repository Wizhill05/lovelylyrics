# How lovelylyrics works

Back to the [README](../README.md). The rules that keep other sites out are in [SECURITY.md](../SECURITY.md).

## How it fits together

```
 music players ──D-Bus/MPRIS──▶ lyricBridge (C, from ilovelyrics)
                                    │ ws://127.0.0.1:PORT/bridge/<secret key>
                                    ▼
 lyric sites ◀──HTTPS── helper (Python, stdlib only) ──serves──▶ web app (static, no build step)
                         lyricsFetch / lyricsStore         ws://127.0.0.1:PORT/ws  (Origin + Host checked)
```

- `bridge/lyric-bridge.c`: ilovelyrics' MPRIS bridge, unchanged. It is a WebSocket client, so the
  helper gives it a private, keyed endpoint and starts it as a child process.
- `helper/lovelylyrics/`: the loopback server (`server.py`), its WebSocket framing (`ws.py`), and
  the lyric lookup (`lyrics.py`) on top of ilovelyrics' `lyricsFetch.py` and `lyricsStore.py`
  (`vendor/`, unchanged).
- `web/`: the page. `js/backend.js` is a port of `LyricBackend.qml` (the lyric clock), `js/main.js`
  of `CinemaWindow.qml`, `js/themes/` the themes.

### Choices, and why

- **Reused the C bridge and the Python lyric code as they are**, as the brief suggested: they are
  tested and handle many odd players and lyric sources. The helper is plain Python 3 with no
  packages to install, like the fetcher.
- **The helper fetches lyrics, not the page.** Several sources do not allow other sites (CORS),
  and it keeps the lyric store and timing fixes on disk where ilovelyrics keeps them.
- **The helper serves the page itself** on `http://127.0.0.1:<port>/`, and there is no hosted
  copy: that works in every browser, needs no hosting, and the page and the helper always match.
  Only the page the helper serves itself can use it (see SECURITY.md).
- **One port, one process.** The bridge talks to the helper over the same loopback port on a
  path with a random key; other users' connections are refused (see SECURITY.md).
- **No build step for the web app**: ES modules served as they are. Themes load on first use.
- **Song and controls bar**: ilovelyrics' Brat theme has only Previous/Next. Here a shared bar
  with the song, play/pause and a seek bar appears while the mouse moves, so every theme shows
  where the song is. It can be turned off in Settings. Word and Tunnel have controls of their
  own, so they hide it (except on narrow screens).
