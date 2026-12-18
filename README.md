<h1 align="center">lovelylyrics</h1>

<p align="center">
  Live, word-by-word lyrics in your browser, for whatever is playing on your computer.<br>
  Linux, macOS and Windows. One line to install, no account, no admin password.
</p>

<p align="center">
  <a href="https://github.com/Wizhill05/lovelylyrics/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/Wizhill05/lovelylyrics?color=8ace00&label=release"></a>
  <a href="https://github.com/Wizhill05/lovelylyrics/actions/workflows/test.yml"><img alt="Tests" src="https://github.com/Wizhill05/lovelylyrics/actions/workflows/test.yml/badge.svg?branch=main"></a>
  <a href="LICENSE"><img alt="Licence: GPL-3.0" src="https://img.shields.io/github/license/Wizhill05/lovelylyrics?color=8ace00"></a>
</p>

![The Tunnel theme playing Discipline: a night drive through a road tunnel, with the words hanging in white from the ceiling as they are sung and glowing tail lights ahead](docs/tunnel.webp)

Play a song and the words light up as they are sung. There is nothing to set up per song. Open the
page full screen and pick a theme that does something more fun than scrolling.

## Install

Copy one line, wait for "Done!", then play a song.

**Linux and macOS**, in a terminal:

```sh
curl -fsSL https://lyly.aryansingh.space | bash
```

**Windows 10 and 11**, in PowerShell:

```powershell
irm https://lyly.aryansingh.space | iex
```

Then type `lyly` to open the lyrics page (in a **new** window, if it is not found). The helper stays
in the background and starts again when you sign in.

To get the newest version later:

```sh
lyly update
```

To try a change before it is released, install its branch (and `lyly update` goes back to the
newest release):

```sh
lyly update --branch darker-tunnel
```

<details>
<summary>What the installer does, and what Linux may ask for</summary>

<br>

- `lyly.aryansingh.space` hands curl `install.sh` and PowerShell `install.ps1`, straight from this
  repository (see `site/`). The long form works too:
  `irm https://raw.githubusercontent.com/Wizhill05/lovelylyrics/main/install.ps1 | iex`.
- It downloads the newest release (about 60 MB, nearly all of it the Tunnel theme's video) and, once,
  a small private copy of Python (about 30 MB). On Linux your own Python 3.8+ is used when there is one.
- Everything is installed for your user only.
- On Linux a small program talks to your music players. The installer uses a ready-made copy when it
  works on your computer, and otherwise builds it. If the pieces for that are missing, it stops and
  shows the command to run:

  | | |
  | --- | --- |
  | Debian, Ubuntu | `sudo apt install gcc pkg-config libsystemd-dev` |
  | Fedora | `sudo dnf install gcc pkgconf systemd-devel` |
  | Arch | `sudo pacman -S --needed gcc pkgconf systemd-libs` |
  | openSUSE | `sudo zypper install gcc pkgconf systemd-devel` |

- A branch has no ready-made music-player program, so on Linux it is always built (the pieces above).
  A `lyly` from before branches can't do `--branch` yet; the branch's own installer can:
  `curl -fsSL https://raw.githubusercontent.com/Wizhill05/lovelylyrics/darker-tunnel/install.sh | bash -s -- --branch darker-tunnel`
  (Windows: `$env:LYL_BRANCH = "darker-tunnel"; irm https://raw.githubusercontent.com/Wizhill05/lovelylyrics/darker-tunnel/install.ps1 | iex`).

</details>

## Themes

| Word | Chalk |
| :---: | :---: |
| ![Word theme playing Code Monkey: the song is typed into an old word processor on a CRT monitor](docs/word.webp) | ![Chalk theme playing Re: Your Brains: hand-drawn words appear one by one, with a little eye next to "see"](docs/chalk.webp) |
| *Code Monkey* by Jonathan Coulton | *Re: Your Brains* by Jonathan Coulton |

| Lyric sheet | Brat |
| :---: | :---: |
| ![Lyric sheet playing Code Monkey: the cover next to the song, the sung line lighting up letter by letter](docs/sheet.webp) | ![Brat theme playing Echoplex: one lowercase word at a time on lime green](docs/brat.webp) |
| *Code Monkey* by Jonathan Coulton | *Echoplex* by Nine Inch Nails |

The clip at the top is Tunnel playing *Discipline* by Nine Inch Nails.

- **Tunnel**: a night drive through a road tunnel, seen from the driver's seat. The lyrics hang from the
  ceiling ahead, each word as it is sung. The phone on the dashboard shows the song, and its buttons
  and seek bar work.
- **Word**: the song is typed into an old word processor on a CRT monitor, with typos, red squiggles
  and a grammar checker that judges the lyrics.
- **Chalk**: hand-drawn words that act out what they mean, some with a little doodle.
- **Lyric sheet**: the cover and the whole song, the sung line lighting up letter by letter. Click a line to jump there.
- **Brat**: one lowercase word on lime green. That's it.

Move the mouse to show the theme menu, or press `1` to `5`. Tunnel, Word and Chalk use WebGL2. Word is the
heaviest: if it stutters, turn on *Word theme: lower resolution* in the settings.

## Features

- **Many lyric sources at once**: LyricsPlus, Better Lyrics, LRCLIB, NetEase, Kugou and others. They are
  compared with each other, so a wrong version is voted out.
- **Works with your players**: on Linux any MPRIS player (Spotify, VLC, Elisa, browsers, mpv with its MPRIS
  plugin), on Windows the apps that show up in the system's media controls, on macOS Spotify and Apple Music.
- **Offline lyrics**: every song you play is saved as a readable `.lrc` file and works without internet
  next time. You can edit them or drop in your own.
- **Timing fixer** for songs whose lyrics are early or late. The fix is remembered for that song.
- **On another screen**: show the lyrics on a phone, tablet or TV on the same Wi-Fi.
- **Easy on the battery**: animation is capped at 60 fps, which you can change in the settings.
- **Private**: the page is served by your own computer and only works there. See [SECURITY.md](SECURITY.md).
- **Rude-word filter**, if you want one.

## Shortcuts

Move the mouse to show the controls. They fade out when it rests.

| Key | Action |
| --- | --- |
| `Space` | Play or pause |
| `←` / `→` | Back or forward 5 seconds |
| `P` / `N` | Previous or next song |
| `1` to `5` | Brat, Lyric sheet, Chalk, Word, Tunnel |
| `F` | Full screen |
| `S` | Settings |
| `R` | Wrong lyrics? Try another source |
| `O` | Open the timing panel |
| `T` | Tap when you hear a line start, to set the timing (taps are combined) |
| `↑` / `↓` | Nudge the timing by 10 ms (`Shift`: 100 ms) |
| Mouse wheel | Nudge the timing by 50 ms (`Shift`: 10 ms, `Ctrl`: 250 ms) |
| `Backspace` | Reset the song's timing (with the timing panel open) |

## The `lyly` command

| Command | What it does |
| --- | --- |
| `lyly` | Open the lyrics page, and start the helper first if needed |
| `lyly update` | Download and install the newest version |
| `lyly update --branch NAME` | Install a branch instead, to try a change before it is released |
| `lyly status` | Is it running? Which version and port? |
| `lyly start`, `stop`, `restart` | Control the background helper |
| `lyly logs` | Show the last log lines (`-f` to follow) |
| `lyly version` | Print the installed version |
| `lyly uninstall` | Remove it. Your lyrics and timing fixes stay, unless you add `--purge` |

If the `lyly` command itself is gone, run `./install.sh --uninstall` (Linux, macOS) or
`.\install.ps1 -Uninstall` (Windows) from a checkout.

## On another screen

Settings → *Show on another screen* → *Share on this Wi-Fi* gives you a link to open on a phone, tablet, TV
or another computer on the same network. It is off until you turn it on and works on the local network only.
*New link* locks out everyone who has the old one. Your firewall may ask once.
Details: [SECURITY.md](SECURITY.md#sharing-on-the-local-network).

**Android (preview)**: `android/` is the same app for phones, reading what is playing from Android itself.
You build it yourself for now; see [docs/ANDROID.md](docs/ANDROID.md).

## Your files

| | Lyrics and timing fixes |
| --- | --- |
| Linux | `~/.local/share/lovelylyrics/` |
| macOS | `~/Library/Application Support/lovelylyrics/` |
| Windows | `%APPDATA%\lovelylyrics\` |

`lyrics/` holds the saved songs as `Artist - Title.lrc`, and `offsets.json` the timing fix for each song.

<details>
<summary>Configuration (optional)</summary>

<br>

`~/.config/lovelylyrics/config.json` on Linux, and `config.json` in the folder above on macOS and Windows:

```json
{
  "port": 47523,
  "players": "spotify,vlc",
  "save_lyrics": true,
  "lyrics_dir": "~/.local/share/lovelylyrics/lyrics"
}
```

- `players`: preferred players, in order, used when several are playing.
- `save_lyrics`: keep found lyrics as `.lrc` files for offline use. When off, they go to a cache.
- `lan_port`: the port for *Show on another screen* (default: `port` + 1).

Run `lyly restart` after a change. Page settings (theme, frame cap, rude-word filter, a default timing for
all songs) are kept in the browser.

</details>

## Development

```sh
git clone https://github.com/Wizhill05/lovelylyrics.git
cd lovelylyrics
./install.sh        # installs from the checkout (Windows: .\install.ps1); run it again to upgrade
tests/run_all.sh    # all tests
```

| Folder | What it is |
| --- | --- |
| `web/` | The page: plain ES modules, no build step. Themes are in `js/themes/` |
| `helper/` | The background helper: Python 3, standard library only (Windows adds `winrt`) |
| `bridge/` | The small C program that follows your players on Linux |
| `tools/tunnel/` | The Blender scene behind the Tunnel theme ([README](tools/tunnel/README.md)) |

The browser checks need `npm install` once in `tests/browser`, then run by theme:
`tests/browser/run.sh brat sheet chalk word tunnel`. They use a pretend player and made-up lyrics only.

How the pieces fit together, and why: [docs/HOW-IT-WORKS.md](docs/HOW-IT-WORKS.md).

**Releases**: push a tag such as `v0.2.0`. The release workflow builds the archives, and from then on
`lyly update` and the install line fetch them.

## Licence and credits

[GPL-3.0](LICENSE). Made by [Wizhill05](https://github.com/Wizhill05). lovelylyrics is the web version of
[ilovelyrics](https://github.com/Wizhill05/ilovelyrics), the KDE Plasma widget.

The songs in the clips were released by their artists under Creative Commons licences:
*Code Monkey* and *Re: Your Brains* by [Jonathan Coulton](https://www.jonathancoulton.com)
([CC BY-NC](https://creativecommons.org/licenses/by-nc/3.0/)), and *Discipline* and *Echoplex* from *The Slip*
by [Nine Inch Nails](https://www.nin.com) ([CC BY-NC-SA](https://creativecommons.org/licenses/by-nc-sa/3.0/us/)).
The car models, fonts and everything else used here: [CREDITS.md](CREDITS.md).
