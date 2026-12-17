# lovelylyrics

Live, word-by-word lyrics in your browser for whatever is playing on your computer.

A web version of [ilovelyrics](https://github.com/Wizhill05/ilovelyrics), the KDE Plasma widget. A
small helper runs on your computer, watches your music players (MPRIS: Spotify, VLC, Elisa,
browsers, mpv with mpris…), finds the lyrics, and serves the page at `http://127.0.0.1:47523/`.

Works on Linux, macOS and Windows (10/11). No admin password is needed.

## Install

Copy-paste one line, wait for "Done!", then play a song.

**Windows** — open PowerShell and paste:

```powershell
irm https://lyly.aryansingh.space | iex
```

**macOS** — open Terminal and paste:

```sh
curl -fsSL https://lyly.aryansingh.space | bash
```

**Linux** — open a terminal and paste the same line as macOS:

```sh
curl -fsSL https://lyly.aryansingh.space | bash
```

`lyly.aryansingh.space` hands PowerShell `install.ps1` and curl `install.sh`, straight from this
repository (see `site/`). The long form works too:
`irm https://raw.githubusercontent.com/Wizhill05/lovelylyrics/main/install.ps1 | iex`.

The first install also sets up a small, private copy of Python just for lovelylyrics (about
30 MB, one time). On Linux your existing Python 3.8+ is used when there is one. When it finishes,
open a **new** terminal/PowerShell window if `lyly` is not found, and type:

```sh
lyly
```

That opens the lyrics page in your browser. The helper keeps running in the background and starts
again when you sign in. On Linux it needs the small program that talks to your music players: the
installer uses a ready-made copy when one works on your computer, builds it when the developer
pieces are already installed, and otherwise stops with the exact package command to run
(`sudo apt install gcc pkg-config libsystemd-dev` on Debian/Ubuntu, `sudo dnf install gcc pkgconf
systemd-devel` on Fedora, `sudo pacman -S --needed gcc pkgconf systemd-libs` on Arch, and
`sudo zypper install gcc pkgconf systemd-devel` on openSUSE). Run the install line again after that.

### The `lyly` command

| Command | Does |
| --- | --- |
| `lyly` or `lyly open` | Open the lyrics page (starts the helper first if needed) |
| `lyly status` | Is it running? Which version and port? |
| `lyly start` / `lyly stop` / `lyly restart` | Start, stop or restart the background helper |
| `lyly logs` | Show the last log lines (`lyly logs -f` to follow) |
| `lyly update` | Download and install the newest version |
| `lyly version` | Print the installed version |
| `lyly help` | Show all commands |

### Remove it

```sh
lyly uninstall
```

Your saved lyrics and timing fixes are kept. Add `--purge` (`lyly uninstall --purge`) to delete
those too. If the `lyly` command itself is already gone, run `./install.sh --uninstall` (Linux/macOS)
or `.\install.ps1 -Uninstall` (Windows) from a checkout.

For developers: `git clone https://github.com/Wizhill05/lovelylyrics.git && cd lovelylyrics &&
./install.sh` installs from the checkout (on Windows: `.\install.ps1`); re-running either upgrades
in place and keeps your data.

## Android (preview)

`android/` is the same app for Android phones: the `web/` lyrics page in a full-screen WebView and
the Python helper running inside the app (Chaquopy), reading what's playing from Android's media
sessions. It asks for notification access once, so it can see the player. Build it with
`cd android && ./gradlew assembleDebug`; see [docs/ANDROID.md](docs/ANDROID.md).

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
| 1–6 | themes |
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
6. **Tunnel**: a dark night drive through a road tunnel, filmed from the dashboard; the lyrics hang
   in white from the ceiling ahead, tilted towards the car, each word as it is sung (WebGL2). Green
   signs come up only for messages, such as "fetching lyrics". The song and its controls are on the
   phone on the dashboard. The drive is a pre-rendered 64-second loop (`tools/tunnel/build_scene.py`,
   Blender); everything else is drawn live, so a new song never changes the video.

Timing fixes are saved per song by the helper and come back the next time that song plays.
Page settings (theme, frame cap, rude-word filter, a default timing for all songs) are kept in the
browser.

### On another screen

Settings → *Show on another screen* → *Share on this Wi-Fi* lets a phone, tablet, TV or another
computer on the same network show the lyrics while this device plays: open the link it shows
(`http://<this device's address>:47524/join/<key>`) in that device's browser. It is off until you
turn it on, works on the local network only, and *New link* locks out everyone using the old link.
Your firewall may ask once. Details: [SECURITY.md](SECURITY.md#sharing-on-the-local-network).

## Configuration

Optional: `~/.config/lovelylyrics/config.json`

```json
{
  "port": 47523,
  "players": "spotify,vlc",
  "save_lyrics": true,
  "lyrics_dir": "~/.local/share/lovelylyrics/lyrics"
}
```

- `lan_port`: the port for *Show on another screen* (default: `port` + 1).
- `players`: preferred players, in order, used when several are playing.
- `save_lyrics`: keep found lyrics as `.lrc` files for offline use. When off, they go to a cache.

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
- **The helper serves the page itself** on `http://127.0.0.1:<port>/`, and there is no hosted
  copy: that works in every browser, needs no hosting, and the page and the helper always match.
  Only the page the helper serves itself can use it (see SECURITY.md).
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
(cd tests/browser && npm install) && tests/browser/run.sh brat sheet chalk classic word tunnel
```

The browser checks run a pretend MPRIS player (`tests/ref/fake_player.py`) in a private D-Bus
session, the real helper and bridge, and headless Chrome. They use made-up lyrics only.

## Credits and licence

GPL-3.0, like ilovelyrics. See [CREDITS.md](CREDITS.md).
