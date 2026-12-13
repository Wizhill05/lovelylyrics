# lovelylyrics

Live, word-by-word lyrics in your browser for whatever is playing on your computer.

A web version of [ilovelyrics](https://github.com/Wizhill05/ilovelyrics), the KDE Plasma widget. A
small helper runs on your computer, watches your music players (MPRIS: Spotify, VLC, Elisa,
browsers, mpv with mpris…), finds the lyrics, and serves the page at `http://127.0.0.1:47523/`.

Linux only for now.

## Install

You need Python 3.8+, gcc, pkg-config and the sd-bus headers:

| Distribution | Command |
| --- | --- |
| Debian, Ubuntu | `sudo apt install python3 gcc pkg-config libsystemd-dev` |
| Fedora | `sudo dnf install python3 gcc pkgconf systemd-devel` |
| Arch, Manjaro | `sudo pacman -S --needed python gcc pkgconf systemd-libs` |

Then:

```sh
git clone https://github.com/Wizhill05/lovelylyrics.git
cd lovelylyrics
./install.sh
```

This builds the player bridge, copies everything to `~/.local/lib/lovelylyrics`, and starts the
`lovelylyrics` systemd **user** service, which then starts with your session. Open
<http://127.0.0.1:47523/> and play a song.

- Upgrade: `git pull && ./install.sh`
- Remove: `./install.sh --uninstall`
- Logs: `journalctl --user -u lovelylyrics -f`
- Without installing: `gcc -O2 bridge/lyric-bridge.c -o build/lyricBridge $(pkg-config --cflags --libs libsystemd)`
  then `helper/lovelylyrics-helper -v`

## Using it

Move the mouse to show the controls; they fade out when it rests.

| Key | Does |
| --- | --- |
| Space | play / pause |
| ← → | seek 5 s back / forward |
| N, P | next / previous song |
| O | timing panel |
| T | tap the moment a line starts: lines the lyrics up (taps are combined) |
| ↑ ↓ (Shift: ×10), mouse wheel | nudge the timing by 10 ms (wheel: 50 ms, Shift 10, Ctrl 250) |
| Backspace | reset this song's timing (timing panel open) |
| R | wrong lyrics? try another source |
| 1–5 | themes |
| F | full screen |
| S | settings |

### Themes

1. **Brat**: the word being sung, big, on lime green.
2. **Lyric sheet**: the whole song, the sung line lighting up letter by letter; click a line to jump there.
3. **Chalk**: hand-drawn words and doodles on a blackboard (WebGL2; plain 2D without it).
4. **Classic**: the lyric sheet with the cover blurred into slowly turning glows, and its own controls.
5. **Word**: the song typed into an old word processor on a CRT monitor, typos and proofreading
   included (WebGL2). It is the heaviest theme; if it stutters, turn on *Word theme: lower
   resolution* in Settings.

Timing fixes are saved per song by the helper and come back the next time that song plays.
Page settings (theme, frame cap, rude-word filter, a default timing for all songs) are kept in the
browser.

## Configuration

Optional: `~/.config/lovelylyrics/config.json`

```json
{
  "port": 47523,
  "players": "spotify,vlc",
  "save_lyrics": true,
  "lyrics_dir": "~/.local/share/lovelylyrics/lyrics",
  "allowed_origins": []
}
```

- `players`: preferred players, in order, used when several are playing.
- `save_lyrics`: keep found lyrics as `.lrc` files for offline use. When off, they go to a cache.
- `allowed_origins`: other web sites that may use the helper, e.g. a copy of the web app hosted
  on HTTPS. Empty by default: only the page the helper serves itself can use it. See SECURITY.md.

Restart after changes: `systemctl --user restart lovelylyrics`.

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
- **The helper serves the page itself** on `http://127.0.0.1:<port>/`. That works in every
  browser, needs no hosting, and the page and the helper always match. A hosted HTTPS copy can
  connect too (it shows a "Connect" button, because Chrome asks the user before a public page may
  reach this computer), but only if you add its origin to `allowed_origins`. Firefox and Safari
  behaviour for that case has **not been tested**.
- **One port, one process.** The bridge talks to the helper over the same loopback port on a
  path with a random key; other users' connections are refused (see SECURITY.md).
- **No build step for the web app**: ES modules served as they are. Themes load on first use.
- **Song and controls bar**: ilovelyrics' Brat theme has only Previous/Next. Here a shared bar
  with the song, play/pause and a seek bar appears while the mouse moves, so every theme shows
  where the song is. It can be turned off in Settings. Classic and Word have controls of their own,
  so they hide it (except on narrow screens for Classic).

## Development

```sh
tests/run_all.sh          # everything below
python3 -m unittest discover -s tests/ref   # ilovelyrics' own tests for the vendored code (bridge under dbus-run-session)
python3 -m unittest tests/test_helper.py    # helper: security rules and a fake player end to end
(cd tests/browser && npm install) && tests/browser/run.sh brat sheet chalk classic word
```

The browser checks run a pretend MPRIS player (`tests/ref/fake_player.py`) in a private D-Bus
session, the real helper and bridge, and headless Chrome. They use made-up lyrics only.

## Credits and licence

GPL-3.0, like ilovelyrics. See [CREDITS.md](CREDITS.md).
