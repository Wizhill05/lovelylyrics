#!/usr/bin/env python3
"""Finds the right synced lyrics for a song by asking several providers at once (stdlib only).

Every answer is checked before it is trusted:
  * title, artist, version ("live", "remix", "sped up"...) and length must fit the song,
  * answers are compared with each other: lyrics whose words or timing no other provider backs up
    lose against ones that agree.
The first trustworthy answer is reported right away, usually within a second; word-by-word lyrics
that arrive a little later replace it. A provider that keeps timing out is skipped for a while.

Used as a module by spotifyDirect.py (get_lyrics) and started by LyricBackend.qml as
    lyricsFetch.py get --ws URL --track-id ID --title T --artist A [--artists JSON] [--album AL]
                       [--duration-ms N] [--url U] [--text LRC] [--dir D] [--force] [--skip a,b]
which answers over the widget's WebSocket with one or more {"type": "lyrics", ...} messages.
"""
import argparse
import base64
import difflib
import gzip
import json
import os
import queue
import re
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lyricsStore as store  # noqa: E402

USER_AGENT = "plasma-spicy-lyrics/2.0"
HTTP_TIMEOUT_S = 6.0
BUDGET_S = 8.0

MS = 1_000_000
SEC = 1_000_000_000


# ---- What we look for, what we get back ------------------------------------------

@dataclass
class Song:
    title: str
    artists: list
    album: str = ""
    dur_ms: int = 0
    url: str = ""
    search_as: str = ""  # artist to search for, if not the first one

    @property
    def artist(self) -> str:
        return self.artists[0] if self.artists else ""


@dataclass
class Candidate:
    source: str
    lines: list
    title: str = ""
    artist: str = ""
    dur_ms: float = 0
    match: float = 0.0        # 0..1, how well the metadata fits
    verified: bool = False    # title, artist and length all confirmed by the provider's metadata
    score: float = 0.0
    trusted: bool = False
    stranger: bool = False    # filed under an artist we do not know; needs another source to agree
    words: Counter = field(default_factory=Counter)
    quality: dict = field(default_factory=dict)


# ---- Parsers: all return [{"time": ns, "line": str, "words"?: [{"start", "end", "word"}]}] ------

def parse_ts_ns(s: str) -> int:
    s = (s or "").strip()
    if not s:
        return 0
    try:
        if s.endswith("ms"):
            return int(float(s[:-2]) * MS)
        if s.endswith("s") and ":" not in s:
            return int(float(s[:-1]) * SEC)
        parts = s.split(":")
        if len(parts) == 3:
            return int((int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])) * SEC)
        if len(parts) == 2:
            return int((int(parts[0]) * 60 + float(parts[1])) * SEC)
        return int(float(s) * SEC)
    except ValueError:
        return 0


def _finish(lines):
    out = [{"time": 0, "line": ""}]
    out.extend(sorted(lines, key=lambda x: x["time"]))
    return out


def _is_tag(el, name: str) -> bool:
    return isinstance(el.tag, str) and (el.tag == name or el.tag.endswith("}" + name))


def parse_ttml(xml_text: str):
    if not xml_text or "<tt" not in xml_text:
        return []
    root = ET.fromstring(xml_text)
    lines = []
    for p in root.iter():
        if not _is_tag(p, "p"):
            continue
        p_begin = parse_ts_ns(p.attrib.get("begin", ""))
        words = []
        spans = [c for c in p if _is_tag(c, "span")]
        if spans:
            for sp in spans:
                role = next((v for k, v in sp.attrib.items() if k.endswith("role")), "")
                if role in ("x-bg", "x-translation", "x-roman"):
                    continue
                wtxt = "".join(sp.itertext())
                if not wtxt.strip():
                    continue
                sb = parse_ts_ns(sp.attrib.get("begin", "")) or p_begin
                se = parse_ts_ns(sp.attrib.get("end", ""))
                # Syllables of one word follow each other directly; words are separated by a space.
                if (sp.tail or "")[:1].isspace() and not wtxt.endswith(" "):
                    wtxt += " "
                words.append({"start": sb, "end": se if se > sb else 0, "word": wtxt})
            text = "".join(w["word"] for w in words).strip()
        else:
            text = "".join(p.itertext()).strip()
        if text:
            entry = {"time": p_begin or (words[0]["start"] if words else 0), "line": re.sub(r"\s+", " ", text)}
            if words and any(w["start"] > 0 for w in words):
                entry["words"] = words
            lines.append(entry)
    return _finish(lines)


def ttml_duration_ms(xml_text: str) -> float:
    m = re.search(r"<body[^>]*\bdur=\"([^\"]+)\"", xml_text or "")
    return parse_ts_ns(m.group(1)) / MS if m else 0


def parse_lrc(text: str):
    lines, _meta = store.parse_lrc(text)
    return lines


def _yaml_scalar(s: str) -> str:
    s = s.strip(" ") if not s.strip().startswith(("'", '"')) else s.strip()
    if len(s) >= 2 and s[0] == "'" and s[-1] == "'":
        return s[1:-1].replace("''", "'")
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        try:
            return json.loads(s)
        except ValueError:
            return s[1:-1]
    return s


def parse_lyricsfile(text: str):
    """LRCLIB's "lyricsfile" (a small, regular YAML document): lines with optional words."""
    lines = []
    line = word = None
    in_lines = in_words = False
    cont = None  # (dict, key) of a scalar that may continue on the next, deeper indented row

    for raw in (text or "").splitlines():
        if not raw.strip():
            continue
        if not raw[0].isspace() and not raw.startswith("- "):
            in_lines = raw.startswith("lines:")
            continue
        if not in_lines:
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        s = raw.strip()
        if raw.startswith("- "):
            line, word, in_words = {"time": 0, "line": "", "end": 0, "words": []}, None, False
            lines.append(line)
            s, indent = s[2:], 2
        elif line is None:
            continue
        elif s.startswith("- ") and in_words:
            word = {"start": 0, "end": 0, "word": ""}
            line["words"].append(word)
            s, indent = s[2:], 4
        m = re.match(r"(text|start_ms|end_ms|words):(?:\s(.*))?$", s)
        if not m:
            if cont:
                target, key, acc = cont
                acc += " " + s
                target[key] = _yaml_scalar(acc)
                cont = (target, key, acc)
            continue
        cont = None
        key, val = m.group(1), m.group(2) or ""
        if key == "words":
            in_words = True
            continue
        target = word if (word is not None and indent >= 4) else line
        if key == "text":
            k = "word" if target is word and word is not None else "line"
            target[k] = _yaml_scalar(val)
            cont = (target, k, val)
        else:
            try:
                ns = int(float(_yaml_scalar(val)) * MS)
            except ValueError:
                continue
            if key == "start_ms":
                target["start" if target is word and word is not None else "time"] = ns
            else:
                target["end"] = ns

    out = []
    for l in lines:
        entry = {"time": l["time"], "line": l["line"].strip()}
        ws = [w for w in l["words"] if w["word"].strip()]
        if ws:
            for a, b in zip(ws, ws[1:]):
                if a["end"] <= a["start"]:
                    a["end"] = b["start"]
            if ws[-1]["end"] <= ws[-1]["start"] and l["end"] > ws[-1]["start"]:
                ws[-1]["end"] = l["end"]
            entry["words"] = ws
            if not entry["line"]:
                entry["line"] = "".join(w["word"] for w in ws).strip()
        out.append(entry)
    return _finish(out)


def parse_kpoe(data: dict):
    """LyricsPlus JSON (v2)."""
    out = []
    for l in data.get("lyrics") or []:
        words = []
        for w in l.get("syllabus") or []:
            t = str(w.get("text") or "")
            if w.get("isBackground") or not t.strip():
                continue
            st = int(float(w.get("time") or 0) * MS)
            words.append({"start": st, "end": st + int(float(w.get("duration") or 0) * MS), "word": t})
        text = ("".join(w["word"] for w in words) if words else str(l.get("text") or "")).strip()
        if not text:
            continue
        entry = {"time": int(float(l.get("time") or 0) * MS), "line": re.sub(r"\s+", " ", text)}
        if words and data.get("type") != "Line":
            entry["words"] = words
        out.append(entry)
    return _finish(out)


_YRC_LINE_RE = re.compile(r"^\[(\d+),(\d+)\](.*)$")
_YRC_WORD_RE = re.compile(r"\((\d+),(\d+),\d+\)([^(]*(?:\((?!\d+,\d+,\d+\))[^(]*)*)")
_KRC_WORD_RE = re.compile(r"<(\d+),(\d+),\d+>([^<]*)")


def _parse_timed_rows(text: str, word_re, relative: bool):
    out = []
    for raw in (text or "").splitlines():
        m = _YRC_LINE_RE.match(raw.strip("\r\n"))
        if not m:
            continue
        base = int(m.group(1))
        words = []
        for wm in word_re.finditer(m.group(3)):
            if not wm.group(3).strip():
                if words and not words[-1]["word"].endswith(" "):
                    words[-1]["word"] += " "
                continue
            st = (base if relative else 0) + int(wm.group(1))
            words.append({"start": st * MS, "end": (st + int(wm.group(2))) * MS, "word": wm.group(3)})
        text_ = "".join(w["word"] for w in words).strip()
        if text_:
            out.append({"time": base * MS, "line": text_, "words": words})
    return _finish(out)


def parse_yrc(text: str):
    return _parse_timed_rows(text, _YRC_WORD_RE, False)


def parse_krc(text: str):
    return _parse_timed_rows(text, _KRC_WORD_RE, True)


def decode_krc(b64: str) -> str:
    raw = base64.b64decode(b64)
    if raw[:4] != b"krc1":
        return ""
    key = (64, 71, 97, 119, 94, 50, 116, 71, 81, 54, 49, 45, 206, 210, 110, 105)
    return zlib.decompress(bytes(b ^ key[i & 15] for i, b in enumerate(raw[4:]))).decode("utf-8", "replace")


_CREDIT_RE = re.compile(
    r"^\s*(?:作词|作詞|作曲|编曲|編曲|词|曲|制作人|製作人|混音|母带|录音|监制|吉他|贝斯|鼓|和声|出品|发行|OP|SP|"
    r"lyrics?(?: by)?|written by|composed by|composer|producers?|produced by|arranged by|mix(?:ed|ing)?(?: by| engineer)?|"
    r"master(?:ed|ing)?(?: by| engineer)?)\s*[:：]", re.IGNORECASE)


def drop_credits(lines, song: Song):
    """Chinese services put credits ("Written by: ...", "Artist - Title") on timed lines at the top."""
    out = []
    head = {store.norm_text(f"{a} - {t}") for a in song.artists for t in (song.title, store.clean_title(song.title))}
    for i, l in enumerate(lines):
        txt = l.get("line", "")
        if _CREDIT_RE.match(txt) or (i < 4 and txt and store.norm_text(txt) in head):
            continue
        out.append(l)
    return out


# ---- Does this answer belong to this song? ---------------------------------------

def str_sim(a: str, b: str) -> float:
    a, b = store.norm_text(a), store.norm_text(b)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    r = difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()
    ta, tb = set(a.split()), set(b.split())
    if min(len(ta), len(tb)) >= 2 and (ta <= tb or tb <= ta):
        r = max(r, 0.85)
    return r


def title_variants(title: str):
    out = []
    for t in (title, store.clean_title(title), re.split(r"\s+[|｜]\s+", title or "")[0],
              re.sub(r"\s*[(\[（].*?[)\]）]", "", title or "")):
        t = (t or "").strip()
        if t and t not in out:
            out.append(t)
    return out


def title_sim(want: str, got: str) -> float:
    return max((str_sim(a, b) for a in title_variants(want) for b in title_variants(got)), default=0.0)


def split_artists(value: str):
    return [p.strip() for p in store._ARTIST_SPLIT_RE.split(value or "") if p.strip()]


def artist_sim(wanted, got: str) -> float:
    want = [w for a in wanted for w in (split_artists(a) or [a])]
    have = split_artists(got) + [got]
    return max((str_sim(a, b) for a in want for b in have if a and b), default=0.0)


def match_metadata(song: Song, title: str, artist: str, dur_ms: float):
    """(match 0..1, verified) for a provider answer, or None when it is a different song/version."""
    t = title_sim(song.title, title)
    a = artist_sim(song.artists, artist) if song.artists and artist else 0.5
    known = song.dur_ms > 0 and dur_ms > 0
    diff = abs(song.dur_ms - dur_ms) if known else 0
    if t < 0.6 or (known and diff > 12000):
        return None
    if a < 0.5 and not (t >= 0.95 and known and diff <= 2500):
        return None
    odd = store.version_tags(song.title) ^ store.version_tags(title)
    if odd & {"instrumental", "speed", "remix", "cover", "rerecorded"} and not (known and diff <= 1000 and a >= 0.8):
        return None
    if odd and (not known or diff > 2500):
        return None
    # Some players report a length that is a few seconds short (crossfade), so be lenient up close.
    d = max(0.0, 1.0 - max(0.0, diff - 1500) / 8000) if known else 0.5
    score = 0.4 * t + 0.3 * a + 0.3 * d - (0.15 if odd else 0.0)
    return score, (t >= 0.8 and a >= 0.6 and diff <= 3500 and not odd)


def usable(lines, dur_ms: int) -> bool:
    """Synced, complete and inside the song."""
    real = [l for l in lines or [] if l.get("line", "").strip()]
    if not store.is_complete(lines, dur_ms):
        return False
    times = [l["time"] for l in real]
    if len(set(times)) < 0.6 * len(times):
        return False
    return not (dur_ms > 0 and times[-1] / MS > dur_ms + 3000)


# ---- Comparing answers -------------------------------------------------------------

def _word_bag(lines) -> Counter:
    return Counter(w for l in lines for w in store.norm_text(l.get("line", "")).split())


def _script(bag: Counter) -> str:
    text = "".join(w for w in list(bag)[:60] if not w.isdigit())
    latin = sum(1 for ch in text if "LATIN" in unicodedata.name(ch, ""))
    return "latin" if latin * 2 >= len(text) else "other"


def text_agreement(a: Candidate, b: Candidate):
    """0..1, or None when the two cannot be compared (one romanised, one in the original script)."""
    na, nb = sum(a.words.values()), sum(b.words.values())
    if not na or not nb:
        return None
    if _script(a.words) != _script(b.words):
        return None
    return sum((a.words & b.words).values()) / min(na, nb)


def time_shift_ms(a_lines, b_lines):
    """How much later (ms) the same lines are in b than in a, or None if they share too few.

    Every pair of lines that start with the same words votes for a shift; the true one collects
    votes from the whole song, while repeated choruses matched to each other scatter."""
    def keyed(lines):
        out = {}
        for l in lines:
            k = " ".join(store.norm_text(l.get("line", "")).split()[:3])
            if k:
                out.setdefault(k, []).append(l["time"] / MS)
        return out
    ka, kb = keyed(a_lines), keyed(b_lines)
    deltas = sorted(y - x for k, xs in ka.items() for x in xs for y in kb.get(k, ()))
    best = (0, 0, 0)
    lo = 0
    for hi, d in enumerate(deltas):
        while d - deltas[lo] > 500:
            lo += 1
        if hi - lo + 1 > best[0]:
            best = (hi - lo + 1, lo, hi)
    n, lo, hi = best
    size = min(sum(map(len, ka.values())), sum(map(len, kb.values())))
    return deltas[(lo + hi) // 2] if n >= max(3, size * 0.25) else None


# Decides between answers that are equally good otherwise: how carefully the service times words.
SOURCE_BONUS = {"lyricsplus": 0.25, "betterlyrics": 0.2, "lrclib": 0.12, "simpmusic": 0.05}


def rank(cands, song: Song):
    """Scores candidates (best first) and marks which ones can be trusted."""
    dur_ms = song.dur_ms
    latin_title = _script(Counter(store.norm_text(song.title).split())) == "latin"
    info = {}
    for i, a in enumerate(cands):
        if not a.words:
            a.words = _word_bag(a.lines)
            a.quality = store.quality(a.lines, dur_ms)
        for j in range(i):
            b = cands[j]
            agree = text_agreement(b, a)
            shift = time_shift_ms(b.lines, a.lines) if agree is not None and agree >= 0.55 else None
            info[i, j] = info[j, i] = (agree, None if shift is None else abs(shift))
    for i, a in enumerate(cands):
        # One vote per source: LRCLIB alone can hold ten uploads of the same file. Other uploads on
        # the same service say less than an independent service does.
        votes = {}
        for j, b in enumerate(cands):
            if i != j:
                w = (b.match if b.verified else 0.35) * (0.5 if a.source == b.source else 1.0)
                votes.setdefault(b.source, []).append((w, *info[i, j]))
        text = timing = 0.0
        for vs in votes.values():
            t = [w if ag >= 0.55 else (-w if ag < 0.35 else 0) for w, ag, _s in vs if ag is not None]
            s = [w if sh <= 700 else (-w if sh > 1200 else 0) for w, _a, sh in vs if sh is not None]
            text += sum(t) / len(t) if t else 0
            timing += sum(s) / len(s) if s else 0
        text, timing = max(-1.0, min(1.0, text)), max(-1.0, min(1.0, timing))
        q = a.quality
        a.score = (a.match * 1.6 + text * 0.8 + timing * 0.9 + q["wordSync"] * 0.8
                   + min(q["coverage"] / 0.75, 1.0) * 0.6 + min(q["lines"], 25) / 25 * 0.3
                   + SOURCE_BONUS.get(a.source, 0)
                   # Romanised lyrics for a song that also has a romanised title
                   + (0.4 if latin_title and _script(a.words) == "latin" else 0))
        a.trusted = (a.verified and text > -0.5 and timing > -0.5) or (text >= 0.6 and timing >= 0)
    return sorted(cands, key=lambda c: -c.score)


# ---- HTTP + provider health --------------------------------------------------------

class NetError(Exception):
    """No answer at all (timeout, DNS, refused...), as opposed to "not found"."""


def http_get(url: str, headers=None, timeout: float = HTTP_TIMEOUT_S) -> bytes:
    hdrs = {"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"}
    hdrs.update(headers or {})
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=hdrs), timeout=timeout) as r:
            body = r.read()
            return gzip.decompress(body) if r.headers.get("Content-Encoding") == "gzip" else body
    except urllib.error.HTTPError as e:
        if e.code >= 500 or e.code in (402, 403, 429):
            raise NetError(f"http {e.code}")
        if e.code == 404 and b"error code: 1" in (e.read(64) or b""):
            raise NetError("host gone")  # Cloudflare: the worker behind this name no longer exists
        return b""
    except (OSError, ValueError, EOFError) as e:
        raise NetError(str(e))


def get_json(url: str, headers=None, timeout: float = HTTP_TIMEOUT_S):
    body = http_get(url, headers, timeout)
    try:
        return json.loads(body) if body else None
    except ValueError:
        raise NetError("not json")


class Health:
    """Remembers providers that do not answer (blocked country, dead host) and skips them for a
    while: 1 h after two failures in a row, then 6 h, then a day."""
    WAITS = (0, 3600, 6 * 3600, 24 * 3600)

    def __init__(self, path=None):
        base = os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache")
        self.path = Path(path) if path else Path(base) / "plasma-spicy-lyrics" / "providers.json"
        self.lock = threading.Lock()

    def _read(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except Exception:
            return {}

    def skipped(self, name: str) -> bool:
        e = self._read().get(name)
        return isinstance(e, dict) and time.time() < float(e.get("until", 0))

    def record(self, results: dict):
        """results: {provider: True (answered) | False (no answer)}"""
        with self.lock:
            d = self._read()
            before = json.dumps(d, sort_keys=True)
            for name, ok in results.items():
                if ok:
                    d.pop(name, None)
                    continue
                e = d.get(name) if isinstance(d.get(name), dict) else {}
                fails = int(e.get("fails", 0)) + 1
                d[name] = {"fails": fails, "until": int(time.time()) + self.WAITS[min(fails - 1, 3)]}
            if json.dumps(d, sort_keys=True) != before:
                try:
                    self.path.parent.mkdir(parents=True, exist_ok=True)
                    store._atomic_write(self.path, json.dumps(d, indent=1))
                except OSError:
                    pass


# ---- Providers: each takes a Song and yields Candidates -------------------------------

def _q(**kw) -> str:
    return urllib.parse.urlencode({k: v for k, v in kw.items() if v not in ("", None, 0)})


def _candidate(song, source, lines, title, artist, dur_ms):
    m = match_metadata(song, title, artist, dur_ms)
    if not m or not usable(lines, song.dur_ms):
        return None
    stranger = bool(song.artists and artist) and artist_sim(song.artists, artist) < 0.5
    return Candidate(source, lines, title, artist, dur_ms, m[0], m[1], stranger=stranger)


def _search_terms(song: Song):
    variants = title_variants(song.title)
    title = variants[1] if len(variants) > 1 else variants[0]
    return title, store.primary_artist(song.search_as or song.artist)


def p_lyricsplus(host):
    def fetch(song: Song):
        title, artist = _search_terms(song)
        d = get_json(f"https://{host}/v2/lyrics/get?" + _q(
            title=title, artist=artist, album=song.album, duration=round(song.dur_ms / 1000)))
        if not isinstance(d, dict) or not d.get("lyrics"):
            return
        meta = d.get("metadata") or {}
        sel = (d.get("processingTime") or {}).get("selectedSongMetadata") or {}
        dur = float(sel.get("duration") or 0) * 1000 or parse_ts_ns(str(meta.get("totalDuration") or "")) / MS
        c = _candidate(song, "lyricsplus", parse_kpoe(d), meta.get("title") or sel.get("title") or "",
                       meta.get("artist") or sel.get("artist") or "", dur)
        if c:
            yield c
    return fetch


def p_betterlyrics(song: Song):
    title, artist = _search_terms(song)
    d = get_json("https://lyrics-api.boidu.dev/getLyrics?" + _q(
        song=title, artist=artist, album=song.album, duration=round(song.dur_ms / 1000)))
    ttml = (d or {}).get("ttml") or ""
    lines = parse_ttml(ttml) if ttml else []
    dur = ttml_duration_ms(ttml)
    # It does not say which song it found, so only the length can be checked here. Other providers
    # have to confirm the words before this one is trusted.
    if not usable(lines, song.dur_ms) or (song.dur_ms and dur and abs(dur - song.dur_ms) > 6000):
        return
    fit = max(0.0, 1.0 - abs(dur - song.dur_ms) / 6000) if song.dur_ms and dur else 0.3
    yield Candidate("betterlyrics", lines, dur_ms=dur, match=0.35 + 0.25 * fit)


def _lrclib_item(song: Song, it: dict):
    if it.get("instrumental") or not (it.get("syncedLyrics") or it.get("lyricsfile")):
        return None
    title, artist = it.get("trackName") or "", it.get("artistName") or ""
    dur = float(it.get("duration") or 0) * 1000
    if not match_metadata(song, title, artist, dur):
        return None
    lines = parse_lyricsfile(it["lyricsfile"]) if it.get("lyricsfile") else []
    if not usable(lines, song.dur_ms):
        lines = parse_lrc(it.get("syncedLyrics") or "")
    return _candidate(song, "lrclib", lines, title, artist, dur)


def p_lrclib_get(song: Song):
    title, artist = _search_terms(song)
    if not song.dur_ms:
        return
    d = get_json("https://lrclib.net/api/get?" + _q(
        track_name=title, artist_name=artist, duration=round(song.dur_ms / 1000)))
    c = _lrclib_item(song, d) if isinstance(d, dict) and d.get("id") else None
    if c:
        yield c


def _lrclib_best(song: Song, items, limit=4):
    scored = []
    for it in items or []:
        m = match_metadata(song, it.get("trackName") or "", it.get("artistName") or "",
                           float(it.get("duration") or 0) * 1000)
        if m:
            scored.append((m[0] + (0.05 if it.get("hasWordSync") else 0), it))
    scored.sort(key=lambda x: -x[0])
    for _s, it in scored[:limit]:
        c = _lrclib_item(song, it)
        if c:
            yield c


def p_lrclib_search(song: Song):
    title, artist = _search_terms(song)
    items = get_json("https://lrclib.net/api/search?" + _q(track_name=title, artist_name=artist))
    yield from _lrclib_best(song, items)


def p_lrclib_wide(song: Song):
    """Second try when nothing was found: title only, matched on length and any of the artists."""
    for t in title_variants(song.title)[:2]:
        yield from _lrclib_best(song, get_json("https://lrclib.net/api/search?" + _q(track_name=t)))


def p_netease(song: Song):
    title, artist = _search_terms(song)
    hdrs = {"Referer": "https://music.163.com"}
    d = get_json("https://music.163.com/api/search/get?" + _q(s=f"{title} {artist}", type=1, limit=8), hdrs, 4)
    found = []
    for s in ((d or {}).get("result") or {}).get("songs") or []:
        names = ", ".join(a.get("name") or "" for a in s.get("artists") or [])
        m = match_metadata(song, s.get("name") or "", names, float(s.get("duration") or 0))
        if m:
            found.append((m[0], s, names))
    found.sort(key=lambda x: -x[0])
    for _m, s, names in found[:2]:
        l = get_json(f"https://music.163.com/api/song/lyric/v1?id={int(s['id'])}"
                     "&cp=false&lv=0&tv=0&rv=0&kv=0&yv=0&ytv=0&yrv=0", hdrs, 4) or {}
        yrc, lrc = ((l.get(k) or {}).get("lyric") or "" for k in ("yrc", "lrc"))
        lines = drop_credits(parse_yrc(yrc) if yrc.strip() else parse_lrc(lrc), song)
        c = _candidate(song, "netease", lines, s.get("name") or "", names, float(s.get("duration") or 0))
        if c:
            yield c
            return


def p_kugou(song: Song):
    title, artist = _search_terms(song)
    d = get_json("https://krcs.kugou.com/search?" + _q(
        ver=1, man="yes", client="mobi", keyword=f"{artist} - {title}", duration=song.dur_ms or None))
    found = []
    for it in (d or {}).get("candidates") or []:
        m = match_metadata(song, it.get("song") or "", it.get("singer") or "", float(it.get("duration") or 0))
        if m:
            found.append((m[0], it))
    found.sort(key=lambda x: -x[0])
    for _m, it in found[:1]:
        r = get_json("https://lyrics.kugou.com/download?" + _q(
            ver=1, client="pc", id=it.get("id"), accesskey=it.get("accesskey"), fmt="krc", charset="utf8"))
        content = (r or {}).get("content") or ""
        lines = drop_credits(parse_krc(decode_krc(content)), song) if content else []
        c = _candidate(song, "kugou", lines, it.get("song") or "", it.get("singer") or "",
                       float(it.get("duration") or 0))
        if c:
            yield c


def p_simpmusic(song: Song):
    """YouTube (Music): looked up by the exact video."""
    m = re.search(r"(?:youtube\.com/.*[?&]v=|youtu\.be/)([\w-]{11})", song.url or "")
    if not m:
        return
    d = get_json(f"https://api-lyrics.simpmusic.org/v1/{m.group(1)}")
    for it in (d or {}).get("data") or []:
        lines = parse_lrc(it.get("richSyncLyrics") or it.get("syncedLyrics") or "")
        c = _candidate(song, "simpmusic", lines, it.get("songTitle") or "", it.get("artistName") or "",
                       float(it.get("durationSeconds") or 0) * 1000)
        if c:
            yield c


PROVIDERS = {
    "lyricsplus": p_lyricsplus("lyricsplus.binimum.org"),
    "lyricsplus-2": p_lyricsplus("lyricsplus.prjktla.my.id"),
    "betterlyrics": p_betterlyrics,
    "lrclib": p_lrclib_get,
    "lrclib-search": p_lrclib_search,
    "netease": p_netease,
    "kugou": p_kugou,
    "simpmusic": p_simpmusic,
}


# ---- The search ---------------------------------------------------------------------

@dataclass
class Result:
    lines: list = field(default_factory=list)
    source: str = ""
    trusted: bool = False
    offline: bool = False


def _plan(song: Song, providers: dict, health: Health):
    """(first, second) lists of (provider name, function, song as searched for).

    Film songs are credited to the composer first while lyrics are filed under the singer, so the
    other artists are tried too: the next one right away where that is cheap, the rest later."""
    def usable_now(n):
        if n == "simpmusic":
            return "youtu" in song.url
        return not (n == "lrclib" and not song.dur_ms)
    names = [n for n in providers if usable_now(n)]
    awake = [n for n in names if not health.skipped(n)] or names
    artists = []
    for a in (x for entry in song.artists for x in split_artists(entry)):
        if a not in artists:
            artists.append(a)
    others = [replace(song, search_as=a) for a in artists[1:4]]
    first = [(n, providers[n], song) for n in awake]
    second = []
    for i, alt in enumerate(others):
        for n in ("lyricsplus", "lrclib-search", "betterlyrics", "kugou"):
            if n in awake:
                (first if i == 0 and n in ("lyricsplus", "lrclib-search") else second).append((n, providers[n], alt))
    if "lrclib-search" in awake:
        second.append(("lrclib-search", p_lrclib_wide, song))
    return first, second


def find_lyrics(song: Song, on_result=None, skip=(), budget_s: float = BUDGET_S, health: Health = None,
                providers: dict = None, cancelled=lambda: False) -> Result:
    """Asks all providers at once. on_result(Result) is called as soon as there is something worth
    showing (and again if word-by-word lyrics follow); the final Result is returned. Its lines are
    empty when nothing fits."""
    health = health or Health()
    first, second = _plan(song, providers or PROVIDERS, health)
    out = queue.Queue()
    cands, answered, pending, shown = [], {}, Counter(), None
    start = time.monotonic()
    deadline = start + budget_s

    def work(name, fn, s):
        ok = True
        try:
            for c in fn(s):
                out.put((name, c))
        except NetError:
            ok = False
        except Exception:
            pass  # it answered, but with something we cannot read
        out.put((name, ok))

    def launch(tasks):
        for task in tasks:
            pending[task[0]] += 1
            # Daemon threads: a provider that hangs never holds up the answer or the process exit.
            threading.Thread(target=work, args=task, daemon=True).start()

    launch(first)
    while not cancelled():
        now = time.monotonic()
        busy = sum(pending.values())
        # Nothing to show yet: widen the search instead of waiting for stragglers.
        if second and shown is None and (not busy or now - start > 1.5):
            if answered and not any(answered.values()) and not busy:
                break  # offline
            if not any(c.trusted for c in cands):
                launch(second)
                second = None
                continue
        if not busy or now >= deadline:
            break
        try:
            name, item = out.get(timeout=min(deadline - now, 0.2))
        except queue.Empty:
            name = item = None
        if item is None:
            if shown is not None or not cands:
                continue  # otherwise see below: what we have may have waited long enough
        elif item is True or item is False:
            pending[name] -= 1
            answered[name] = answered.get(name, False) or item
            if shown is not None or not cands:
                continue
        elif item.source in skip:
            continue
        else:
            cands.append(item)
        best = rank(cands, song)[0]
        if not best.trusted:
            continue
        now = time.monotonic()
        synced = best.quality["wordSync"] >= 0.5
        if shown is None:
            # Line timing only: give word-by-word lyrics a moment before showing this.
            if synced or now - start > 0.9 or not sum(pending.values()):
                shown = best
                deadline = min(deadline, now + (0.35 if synced else 2.5))
                if on_result:
                    on_result(Result(best.lines, best.source, True))
        elif synced and shown.quality["wordSync"] < 0.5:
            shown = best
            deadline = min(deadline, now + 0.35)
            if on_result:
                on_result(Result(best.lines, best.source, True))

    # Whoever has not answered by now counts as dead only if it had a fair chance.
    if time.monotonic() - start > 3.5:
        for n, count in pending.items():
            if count > 0:
                answered.setdefault(n, False)
    online = any(answered.values())
    if online and not cancelled():
        health.record({n: ok for n, ok in answered.items()})
    ranked = [c for c in rank(cands, song) if c.trusted or not c.stranger] if cands else []
    if not ranked:
        return Result(offline=bool(answered) and not online)
    best = ranked[0]
    # Do not swap what is on screen for an answer that is merely as good.
    if shown is not None and shown.trusted and best.score - shown.score < 0.5:
        best = shown
    return Result(best.lines, best.source, best.trusted)


# ---- Saved copies -----------------------------------------------------------------------

FETCHER_VERSION = 3


def cache_store_dir() -> str:
    """Where lyrics are kept when the user turned off saving them."""
    base = os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache")
    return str(Path(base) / "plasma-spicy-lyrics" / "lyrics")


def needs_check(hit: dict) -> bool:
    """Saved copies from before answers were cross-checked (or that nothing backed up) are looked at
    again, once (or every few days). Files the user made or edited are never touched."""
    if hit["source"] != "store":
        return False
    meta = hit.get("meta") or {}
    if meta.get("trusted"):
        return False
    return time.time() - float(meta.get("checkedAt") or 0) > 3 * 86400


def compare_saved(old_lines, new: Result):
    """Is the fresh answer better than the saved copy? Returns (replace, shift_ms): shift_ms is how
    much later the new timing is, None when the saved copy had different words altogether."""
    if not new.lines or not new.trusted:
        return False, None
    a, b = Candidate("old", old_lines), Candidate("new", new.lines)
    a.words, b.words = _word_bag(a.lines), _word_bag(b.lines)
    agree = text_agreement(a, b)
    if agree is None:
        return False, None  # same song in another script: keep what the user is used to
    if agree < 0.35:
        return True, None
    shift = time_shift_ms(old_lines, new.lines)
    better_words = store.word_sync_ratio(new.lines) > store.word_sync_ratio(old_lines) + 0.3
    if better_words or (shift is not None and abs(shift) > 700):
        return True, shift or 0.0
    return False, None


def save_result(store_dir: str, song: Song, res: Result):
    return store.save(store_dir or cache_store_dir(), res.lines, title=song.title, artist=song.artist,
                      artists=song.artists, album=song.album, duration_ms=song.dur_ms, spotify_id=song.url,
                      source=res.source, force=True, trusted=res.trusted, fetcher=FETCHER_VERSION)


def local_file_lyrics(song: Song, embedded: str = ""):
    """Lyrics that came with the music: a .lrc next to the file, or synced lyrics in its tags."""
    if song.url.startswith("file://"):
        path = Path(urllib.parse.unquote(urllib.parse.urlparse(song.url).path))
        for p in (path.with_suffix(".lrc"), path.with_suffix(".LRC")):
            try:
                lines = parse_lrc(p.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                continue
            if len(store._real_lines(lines)) >= 1:
                return lines
    if embedded and store._LRC_TAG_RE.search(embedded):
        lines = parse_lrc(embedded)
        if len(store._real_lines(lines)) >= 3:
            return lines
    return None


def get_lyrics(song: Song, emit, store_dir: str = "", force: bool = False, skip=(), embedded: str = "",
               cancelled=lambda: False, offsets_file: str = "", **find_args):
    """The whole job for one song. emit(dict) is called with status "found" (one or more times, the
    last one with final=True), "missing" or "offline"."""
    def found(lines, origin, source, final, **extra):
        emit(dict({"status": "found", "lines": lines, "origin": origin, "provider": source, "final": final}, **extra))

    base = store_dir or cache_store_dir()
    hit = None
    if not force:
        own = local_file_lyrics(song, embedded)
        if own:
            return found(own, "file", "file", True)
        hit = store.lookup(base, song.title, song.artist, song.artists, song.url, song.dur_ms)
        if hit:
            meta = hit.get("meta") or {}
            check = needs_check(hit)
            origin = "file" if hit["source"] == "lrc-file" else "store"
            found(hit["lines"], origin, meta.get("source") or "", not check)
            if not check:
                return

    res = find_lyrics(song, None if hit else (lambda r: found(r.lines, "online", r.source, False)),
                      skip=skip, cancelled=cancelled, **find_args)
    if not res.lines and skip and not cancelled():
        res = find_lyrics(song, cancelled=cancelled, **find_args)  # every source was skipped: start over
    if cancelled():
        return

    if hit:
        meta = hit.get("meta") or {}
        if res.offline:
            return found(hit["lines"], "store", meta.get("source") or "", True)
        better, shift = compare_saved(hit["lines"], res)
        if not better:
            store.mark_checked(base, meta.get("hash") or "", trusted=res.trusted)
            return found(hit["lines"], "store", meta.get("source") or "", True)
        save_result(store_dir, song, res)
        extra = {}
        old = store.get_offset(song.artist, song.title, offsets_file)
        if old["found"]:
            # The user lined the old copy up by ear: keep that for the new timing. A fix made for
            # the wrong words means nothing for the right ones.
            ms = 0 if shift is None else round(old["ms"] + shift)
            ms = 0 if abs(ms) < 60 else ms
            extra["offsetMs"] = store.set_offset(song.artist, song.title, ms, offsets_file)["ms"]
        return found(res.lines, "online", res.source, True, **extra)

    if res.lines:
        save_result(store_dir, song, res)
        return found(res.lines, "online", res.source, True)
    emit({"status": "offline" if res.offline else "missing", "final": True})


# ---- CLI -----------------------------------------------------------------------------------

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="lyricsFetch.py")
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("get")
    g.add_argument("--ws", default="", help="send the answers to this WebSocket instead of stdout")
    for name in ("track-id", "title", "artist", "album", "url", "text", "dir", "skip", "token"):
        g.add_argument("--" + name, default="")
    g.add_argument("--artists", default="[]")
    g.add_argument("--duration-ms", type=int, default=0)
    g.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)

    try:
        artists = [str(x) for x in json.loads(a.artists) if x]
    except (ValueError, TypeError):
        artists = []
    song = Song(a.title, artists or ([a.artist] if a.artist else []), a.album, max(0, a.duration_ms), a.url)

    ws = None
    state = {"cancelled": False}
    if a.ws:
        from wsClient import SimpleWS
        ws = SimpleWS(a.ws)
        ws.send_text(json.dumps({"type": "fetch_hello", "trackId": a.track_id, "token": a.token,
                                 "key": ws.key}))

    def emit(msg):
        msg = dict(msg, type="lyrics", trackId=a.track_id, token=a.token)
        text = json.dumps(msg, ensure_ascii=False, separators=(",", ":"))
        if ws:
            ws.send_text(text)
        else:
            print(text, flush=True)

    def cancelled():
        if ws and not state["cancelled"]:
            try:
                state["cancelled"] = any('"cancel"' in m for m in ws.poll_messages(0))
            except (OSError, ConnectionError):
                state["cancelled"] = True
        return state["cancelled"]

    try:
        get_lyrics(song, emit, a.dir, a.force, [x for x in a.skip.split(",") if x], a.text, cancelled)
    except (BrokenPipeError, ConnectionError):
        pass
    except Exception as exc:
        emit({"status": "missing", "final": True, "error": str(exc)[:200]})
    if ws:
        ws.close()
    sys.stdout.flush()
    # Providers that still hang are daemon threads in C calls; do not wait for them.
    os._exit(0)


if __name__ == "__main__":
    sys.exit(main())
