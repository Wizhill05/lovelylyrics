# Handoff brief

## Goal

Bring [ilovelyrics](https://github.com/Wizhill05/ilovelyrics) (a KDE Plasma 6 widget showing live,
word-by-word lyrics) to the web: someone opens a website and it shows lyrics, in time, for the song
playing on their own computer. Everything the widget does should come across **except the taskbar part**.

A website cannot see what the computer is playing, so a small **desktop helper** runs locally and
tells the page. Decided by the owner:

- The helper comes first, **Linux only** for now. No browser extension, Windows or macOS work yet.
- This repo stays **private**. Do not deploy the site or publish packages without asking the owner.
- ilovelyrics is the reference, and is not to be changed. Port from commit `ca7535b`.

## Pieces

1. **Helper** (Linux): follows MPRIS players, finds and stores lyrics, passes play/pause/next/previous/
   seek to the player, and serves all this to the page on a loopback WebSocket.
2. **Web app** (static): connects to the helper and draws the themes.

## What to port, and from where

All paths are in ilovelyrics; UI files are in `package/contents/ui/`.

| Source | Notes |
| --- | --- |
| `src/lyric-bridge.c` | MPRIS watching, player choice, commands with checks. It is a WebSocket *client* of the widget, so the helper needs a server side. |
| `tools/lyricsFetch.py` | Asks many sources at once, compares and ranks them. Reads as plain Python 3. |
| `tools/lyricsStore.py` | Saved `.lrc` files and per-song timing fixes. |
| `LyricBackend.qml` | Playback state, message handling and the lyric clock (`stepClock`, `expectedPosNs`). The sync quality is here; port it carefully. |
| `SpicyWordLine.qml`, `FullRepresentation.qml`, `SyncPanel.qml` | Word sweep and glow, lyric sheet and controls, timing panel. |
| `CinemaWindow.qml` | Shortcuts and theme list. |
| `MinimalCinemaTheme.qml` (Brat), `ClassicCinemaTheme.qml`, `ChalkCinemaTheme.qml`, `WordCinemaTheme.qml` | The four themes. QML, so the screens are rewritten. |
| `ChalkEngine.js`, `ChalkDoodles.js`, `WordEngine.js`, `WordGrammar.js`, `WordFont.js`, `WordList.js` | Plain JavaScript apart from `.pragma` and `.import` lines, so mostly reusable. |
| `shaders/*.frag` | Four Vulkan-style GLSL shaders, to convert to WebGL2 (GLSL ES 3.00). |
| `tests/` | `fake_player.py` is a pretend MPRIS player. The Python tests describe expected behaviour. |

Not in scope: `CompactRepresentation.qml` (taskbar), and Spotify Direct (`tools/spotifyDirect.py`).
Spotify limits personal apps to the owner plus five users, and its policy bars combining its content
with lyrics from elsewhere. MPRIS already covers the Spotify desktop app.

## Suggested approach

Defaults, not orders. If you choose differently, write down why in the README.

- Reuse the C bridge and the Python lyric code for the first version instead of rewriting them.
  They are tested and handle many odd cases.
- Let the helper fetch lyrics, not the page. With `Origin: https://example.com`, LyricsPlus
  (`lyricsplus.binimum.org`) and LRCLIB answered `Access-Control-Allow-Origin: *`; Better Lyrics and
  Kugou did not allow other sites. NetEase timed out and SimpMusic gave 403, so those are unknown.
  It also means no lyrics server to run.
- Have the helper serve the web app itself on `http://127.0.0.1:<port>` too. That works in every
  browser, and gives a fallback where a public HTTPS page cannot reach the helper.
- Chrome asks for permission before a public page may reach loopback addresses, and expects the
  request to follow a click with an explanation
  ([guide](https://developer.chrome.com/docs/modern-web-guidance/guides/security/local-network-access)).
  Firefox and Safari behaviour from an HTTPS page is **not confirmed**; test it or say it is unknown.

## Security: do not skip

Any website the user visits can try to connect to a loopback port. The helper must:

- listen on loopback only;
- check `Origin` against an allow list, and check `Host` (DNS rebinding);
- keep a page that is not allowed from reading what is playing or controlling the player;
- treat all messages from the page as untrusted, above all anything that becomes a file path or a
  process argument.

Song titles and lyrics come from outside too: never insert them as HTML.

## Milestones

1. **Helper and sync**: helper runs, the page shows song, position and Brat theme in time, and the
   controls work. Include tests and a systemd *user* service with an install script.
2. **Chalk**, then the lyric sheet, timing fixer, retry button and settings.
3. **Classic**.
4. **Word**, with the CRT effect. It is the heaviest; offer a reduced-resolution mode.

Keep the widget's performance habits: frame cap (60 by default), no drawing while hidden or paused,
Chalk redrawn only when its pose changes (12 steps a second).

## Testing

A server has no music player and no desktop session. Use `dbus-run-session` with `fake_player.py`,
and a headless browser for the page. Headless rendering is usually done in software, so it says
nothing about real frame rates. Final checks of sync by ear, GPU performance and real players
(Spotify, VLC, browsers) need the owner's own Linux machine: list them clearly, never report them as done.

## Other notes

- ilovelyrics is GPL-3.0 with contributions from Rishi-Bhati, so ported code keeps that licence and
  the credits. Keep the notices for the Liberation glyphs (OFL) and the SCOWL word list.
- Lyrics are copyrighted and most sources are unofficial. Keep fetching on the user's machine and
  store nothing on a server. Do not commit lyrics to the repo as test data; write made-up ones.
