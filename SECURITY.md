# Security notes

The helper listens on a TCP port on your computer, and any web site you visit can try to reach it:
browsers let pages open connections to `127.0.0.1`. These are the rules it follows.

## Listening

- It binds to the loopback addresses only: `127.0.0.1` and `[::1]` on the same port, never to
  `0.0.0.0`, `::`, or a network interface. Other computers cannot reach it. Binding `[::1]` too
  matters because browsers resolve `localhost` to `::1` first: without it, another local account
  could listen on `[::1]` and serve its own page at the trusted `http://localhost:<port>` origin.
  If `[::1]` is already taken the helper refuses to start; if the machine has no IPv6 loopback
  at all it carries on with IPv4 only (then nobody else can take `::1` either).
- Connections to `/ws` (and `/bridge/…` on Linux) must come from your own user account, so other
  accounts on a shared computer are refused. How the helper tells: on Linux it reads the owner of
  the other end from `/proc/net/tcp` (or `/proc/net/tcp6` for connections that arrive over `::1`);
  on macOS it asks `lsof` for the uid owning the client end of the socket; on Windows it finds
  that process in IP Helper's TCP tables and compares its token user SID with the helper's own.
  If it cannot tell, it refuses.
- A flood of half-open requests cannot lock everyone else out: at most 64 connections may still
  be sending their request head at once (a new one past 64 closes the oldest pending one), the
  whole head has a 5 second deadline, and the helper raises its file-descriptor limit at startup.

## Which pages may talk to it

- **Host check (stops DNS rebinding).** Every request must say `Host: 127.0.0.1:<port>` or
  `localhost:<port>`. A page on `evil.example` that points its DNS at 127.0.0.1 still sends
  `Host: evil.example` and gets 403.
- **Origin allow list.** There is no hosted copy of the page: it is only ever served by the
  helper itself. The page WebSocket (`/ws`) therefore needs an `Origin` header of exactly
  `http://127.0.0.1:<port>` or `http://localhost:<port>` — the helper's own two addresses, nothing
  configurable. A missing Origin, `null`, or any other site gets 403 before the helper sends
  anything, so a page that is not allowed learns nothing about what is playing and cannot press
  any button.
- **No CORS on anything that matters.** Only cover images answer with
  `Access-Control-Allow-Origin`, only to those two origins, and only at an unguessable per-run
  address (`/cover/<random token>/…`) that pages learn over the checked WebSocket.
- **The bridge endpoint** (`/bridge/<key>`, Linux only) needs a 32-character random key that
  changes every run. It refuses any request carrying an `Origin` header (browsers always send one
  there), and it compares the key in constant time. On Windows and macOS the music source runs
  inside the helper process, so there is no bridge endpoint at all (`/bridge/…` answers 404).

## What a page can make the helper do

Page messages are JSON, size-limited (16 KiB) and rate-limited (15 a second, bursts of 30). Each
field is checked:

| Command | Accepted | What reaches the player bridge or the disk |
| --- | --- | --- |
| `play`, `pause`, `next`, `previous` | that exact word | the word, and the player name **from the music source's own last report** (never from the page) |
| `seek` | a number | an integer clamped to `0 … song length` |
| `offset` | an integer and a track id | clamped to ±30 s, saved under that track's artist and title as the player reported them. Any of the last 32 track ids the helper has seen is accepted — deliberately: a timing fix made just as the song changes is saved (under the song it was made for) instead of being lost |
| `retry` | nothing else | a new lyric search for the current song |
| `sync` | nothing else | the current state is sent again |

The JSON sent to the music source is built by the helper from these checked values. On Linux the
bridge's own small JSON reader never sees text that came from a page.

**No page input becomes a file path or a process argument.** The lyrics folder, the timing file
and the bridge program come from the helper's command line or config file. `.lrc` files next to
the music and local cover images come from the player's metadata. On Linux the helper starts
exactly one child process (the bridge) with fixed arguments and no shell; on Windows and macOS
the music source runs inside the helper process and starts no child of its own from page input.

## What the helper sends to pages

Song title, artists, album, length, position, play state, the lyrics, and a cover address. It
leaves out the local file URL of the song and its embedded tags. Local covers are served through
the token address above rather than as `file://` paths.

## In the page

- Song titles, artist names and lyrics come from outside (players, lyric sites). The page puts
  them on screen as text nodes or canvas text, never as HTML.
- The helper serves the page with a strict Content-Security-Policy (`script-src 'self'`, no
  inline script, `connect-src` limited to the helper, `frame-ancestors 'none'`), `nosniff`, and
  `X-Frame-Options: DENY`.

## Lyrics and privacy

Lyrics are fetched by the helper on your computer, from the same sources ilovelyrics uses
(LyricsPlus, Better Lyrics, LRCLIB, NetEase, Kugou, SimpMusic). Those services see your IP address
and the song you are looking up. Nothing is sent anywhere else, and there is no lovelylyrics server.

## Not covered

- Programs running as **your own user** can do anything you can: read the key, talk to the helper,
  or control your players directly. The helper does not try to defend against them.
- There is no hosted copy to open: only the page the helper itself serves, at its own loopback
  address, can ever talk to it.
