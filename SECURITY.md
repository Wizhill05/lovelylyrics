# Security notes

The helper listens on a TCP port on your computer, and any web site you visit can try to reach it:
browsers let pages open connections to `127.0.0.1`. These are the rules it follows.

## Listening

- It binds to `127.0.0.1` only, never to `0.0.0.0` or a network interface. Other computers cannot reach it.
- Connections to `/ws` and `/bridge/…` must come from your own Unix user. The helper reads the owner
  of the other end from `/proc/net/tcp`, so other accounts on a shared computer are refused.

## Which pages may talk to it

- **Host check (stops DNS rebinding).** Every request must say `Host: 127.0.0.1:<port>` or
  `localhost:<port>`. A page on `evil.example` that points its DNS at 127.0.0.1 still sends
  `Host: evil.example` and gets 403.
- **Origin allow list.** The page WebSocket (`/ws`) needs an `Origin` header from the list:
  `http://127.0.0.1:<port>`, `http://localhost:<port>`, plus whatever you add to `allowed_origins`
  in `~/.config/lovelylyrics/config.json`. A missing Origin, `null`, or any other site gets 403
  before the helper sends anything, so a page that is not allowed learns nothing about what is
  playing and cannot press any button.
- **No CORS on anything that matters.** Only cover images answer with
  `Access-Control-Allow-Origin`, only to allowed origins, and only at an unguessable per-run
  address (`/cover/<random token>/…`) that pages learn over the checked WebSocket.
- **The bridge endpoint** (`/bridge/<key>`) needs a 32-character random key that changes every
  run. It refuses any request carrying an `Origin` header (browsers always send one there), and
  it compares the key in constant time.

## What a page can make the helper do

Page messages are JSON, size-limited (16 KiB) and rate-limited (15 a second, bursts of 30). Each
field is checked:

| Command | Accepted | What reaches the player bridge or the disk |
| --- | --- | --- |
| `play`, `pause`, `next`, `previous` | that exact word | the word, and the player name **from the bridge's own last report** (never from the page) |
| `seek` | a number | an integer clamped to `0 … song length` |
| `offset` | an integer and the current track id | clamped to ±30 s, saved under the current song's artist and title as the player reported them |
| `retry` | nothing else | a new lyric search for the current song |
| `sync` | nothing else | the current state is sent again |

The JSON sent to the bridge is built by the helper from these checked values. The bridge's own
small JSON reader never sees text that came from a page.

**No page input becomes a file path or a process argument.** The lyrics folder, the timing file,
the bridge program and the allowed origins come from the helper's command line or config file.
`.lrc` files next to the music and local cover images come from the player's MPRIS metadata. The
helper starts exactly one child process (the bridge) with fixed arguments and no shell.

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
  or control your players over D-Bus directly. The helper does not try to defend against them.
- If you add a public HTTPS site to `allowed_origins`, that site can see what you play while you
  have it open. Only add sites you trust.
