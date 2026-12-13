#!/usr/bin/env python3
"""Persistent local lyric store for Spicy Lyrics (stdlib only).

Layout inside the store directory:
    <Artist> - <Title>.lrc        human-readable (Enhanced) LRC
    .sync/<hash>.json             exact word-sync JSON {meta..., lines: [{time, line, words}]}
    .sync/index.json              aliases: "spotify:<id>" and "artist|title" -> <hash>

Used as a module by lyricsFetch.py and spotifyDirect.py, and as a CLI by the widget:
    lyricsStore.py lookup --dir D --artist A --title T [--artists JSON] [--spotify-id ID] [--duration-ms N] [--url U]
    lyricsStore.py stats --dir D
    lyricsStore.py offset-get --artist A --title T
    lyricsStore.py offset-set --artist A --title T --ms N      (N=0 forgets the song)
    lyricsStore.py offset-clear

Per-song lyric timing offsets live in OFFSETS_FILE (independent of the lyric folder, so they
work even when saving lyrics is off): {"version": 1, "offsets": {"artist|title": {"ms": N, ...}}}
"""
import argparse
import fcntl
import hashlib
import json
import os
import re
import sys
import time
import unicodedata
from contextlib import contextmanager
from pathlib import Path

STORE_VERSION = 1
DEFAULT_DIR = "~/.local/share/plasma-spicy-lyrics/lyrics"
OFFSETS_FILE = "~/.local/share/plasma-spicy-lyrics/offsets.json"
OFFSET_LIMIT_MS = 30000


# ---- Title / artist normalisation --------------------------------------------

_PAREN_NOISE_RE = re.compile(
    r"\s*[\(\[]\s*(?:feat\.?|ft\.?|featuring|with|from|prod\.?|"
    r"[^\)\]]*\bremaster(?:ed)?\b|[^\)\]]*\bversion\b|[^\)\]]*\bedit\b|[^\)\]]*\bmono\b|[^\)\]]*\bstereo\b|"
    r"[^\)\]]*\bsoundtrack\b|[^\)\]]*\bdeluxe\b|[^\)\]]*\bbonus track\b)[^\)\]]*[\)\]]",
    re.IGNORECASE,
)
_DASH_NOISE_RE = re.compile(
    r"\s+[-–—]\s+(?:from\b.*|.*\bremaster(?:ed)?\b.*|.*\bversion\b.*|.*\bedit\b.*|.*\bmono\b.*|"
    r".*\bstereo\b.*|.*\bsoundtrack\b.*|.*\bdeluxe\b.*|.*\bbonus track\b.*|feat\.?\s.*|ft\.?\s.*)$",
    re.IGNORECASE,
)
_ARTIST_SPLIT_RE = re.compile(r"\s*(?:,|;|&|/|\s+feat\.?\s+|\s+ft\.?\s+|\s+featuring\s+|\s+with\s+)\s*", re.IGNORECASE)


def clean_title(title: str) -> str:
    t = (title or "").strip()
    prev = None
    while prev != t:
        prev = t
        t = _PAREN_NOISE_RE.sub("", t).strip()
        t = _DASH_NOISE_RE.sub("", t).strip()
    return t or (title or "").strip()


def primary_artist(artist: str) -> str:
    a = (artist or "").strip()
    parts = [p for p in _ARTIST_SPLIT_RE.split(a) if p.strip()]
    return parts[0].strip() if parts else a


def norm_text(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.lower().replace("&", " and ")
    s = re.sub(r"[^\w]+", " ", s, flags=re.UNICODE)
    return re.sub(r"\s+", " ", s).strip()


_VERSION_RES = {name: re.compile(rx, re.IGNORECASE) for name, rx in {
    "live": r"\blive\b|\bunplugged\b|\bin concert\b",
    "remix": r"\bremix(?:ed)?\b|\bmashup\b|\bbootleg\b|\bvip mix\b|\bclub mix\b",
    "acoustic": r"\bacoustic\b|\bstripped\b|\bpiano version\b",
    "instrumental": r"\binstrumental\b|\bkaraoke\b|\bbacking track\b",
    "speed": r"\bsped[ -]?up\b|\bspeed up\b|\bslowed\b|\bnightcore\b|\breverb\b|\b8d\b|\blo-?fi\b",
    "cover": r"\bcover\b|\btribute\b|\bmade famous\b",
    "demo": r"\bdemo\b",
    "rerecorded": r"\b\w+['’]s version\b|\bre-?recorded\b",
}.items()}


def version_tags(title: str) -> set:
    """Which version of a song this is. Such words only count outside the actual name ("Live
    Forever" is not a live version)."""
    extra = " ".join(re.findall(r"[(\[（]([^)\]）]*)[)\]）]", title or ""))
    extra += " " + " ".join(re.split(r"\s+[-–—|]\s+", title or "")[1:])
    return {name for name, rx in _VERSION_RES.items() if rx.search(extra)}


def track_key(artist: str, title: str) -> str:
    clean = clean_title(title)
    # clean_title() drops "(Acoustic Version)" and the like; that is a different recording, which
    # must not share its lyrics and timing with the original.
    lost = version_tags(title) - version_tags(clean)
    return norm_text(primary_artist(artist)) + "|" + norm_text(clean) + "".join("#" + t for t in sorted(lost))


def spotify_id_from(value: str) -> str:
    """Accepts 'spotify:track:<id>', an open.spotify.com URL, 'spotify-direct-<id>' or a bare id."""
    v = (value or "").strip()
    if not v:
        return ""
    m = re.search(r"(?:spotify:track:|open\.spotify\.com/track/|spotify-direct-)([A-Za-z0-9]{22})", v)
    if m:
        return m.group(1)
    if re.fullmatch(r"[A-Za-z0-9]{22}", v):
        return v
    return ""


# ---- Paths / locking -----------------------------------------------------------

def resolve_dir(path: str) -> Path:
    p = (path or "").strip() or DEFAULT_DIR
    if p.startswith("file://"):
        p = p[7:]
    return Path(os.path.expandvars(os.path.expanduser(p)))


def _sync_dir(base: Path) -> Path:
    return base / ".sync"


def _key_hash(key: str) -> str:
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:20]


def safe_filename(name: str, limit: int = 180) -> str:
    n = re.sub(r"[\x00-\x1f/\\]", "_", name or "").strip().strip(".")
    n = re.sub(r"\s+", " ", n)
    if not n:
        n = "Unknown"
    while len(n.encode("utf-8")) > limit:
        n = n[:-1]
    return n


@contextmanager
def _locked(base: Path):
    sd = _sync_dir(base)
    sd.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(sd / ".lock"), os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _atomic_write(path: Path, text: str):
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def _read_index(base: Path) -> dict:
    try:
        data = json.loads((_sync_dir(base) / "index.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


# ---- Quality metrics -------------------------------------------------------------

def _real_lines(lines):
    return [l for l in (lines or []) if str(l.get("line", "")).strip()]


def word_sync_ratio(lines) -> float:
    real = _real_lines(lines)
    if not real:
        return 0.0
    return sum(1 for l in real if any(int(w.get("start", -1)) >= 0 for w in (l.get("words") or []))) / len(real)


def quality(lines, dur_ms: int = 0) -> dict:
    real = _real_lines(lines)
    last_ms = (max(int(l.get("time", 0)) for l in real) / 1_000_000.0) if real else 0.0
    coverage = (last_ms / dur_ms) if dur_ms > 0 else (1.0 if real else 0.0)
    return {
        "lines": len(real),
        "lastMs": int(last_ms),
        "coverage": round(coverage, 3),
        "wordSync": round(word_sync_ratio(lines), 3),
    }


def quality_rank(q: dict) -> float:
    return min(q.get("coverage", 0) / 0.75, 1.0) * 2.0 + q.get("wordSync", 0) * 1.0 + min(q.get("lines", 0), 25) / 25.0 * 0.5


def is_complete(lines, dur_ms: int = 0) -> bool:
    q = quality(lines, dur_ms)
    if q["lines"] < 3:
        return False
    if dur_ms >= 60000 and q["coverage"] < 0.45:
        return False
    if dur_ms > 0 and q["lastMs"] > dur_ms + 15000:
        return False
    return True


# ---- LRC ------------------------------------------------------------------------

def _fmt_ts(ns: int) -> str:
    cs = max(0, int(round(ns / 10_000_000)))
    m, rem = divmod(cs, 6000)
    s, c = divmod(rem, 100)
    return f"{m:02d}:{s:02d}.{c:02d}"


def to_lrc(lines, meta: dict) -> str:
    out = []
    if meta.get("title"):
        out.append(f"[ti:{meta['title']}]")
    if meta.get("artist"):
        out.append(f"[ar:{meta['artist']}]")
    if meta.get("album"):
        out.append(f"[al:{meta['album']}]")
    if meta.get("durationMs"):
        d = int(meta["durationMs"]) // 1000
        out.append(f"[length:{d // 60:02d}:{d % 60:02d}]")
    out.append("[by:plasma-spicy-lyrics]")
    out.append("")
    for l in lines or []:
        t = int(l.get("time", 0))
        text = str(l.get("line", "")).strip()
        if t == 0 and not text:
            continue
        words = l.get("words") or []
        real = [w for w in words if int(w.get("start", -1)) >= 0 and str(w.get("word", "")).strip()]
        if real:
            parts = []
            last_end = 0
            for i, w in enumerate(words):
                ws = int(w.get("start", -1))
                wt = str(w.get("word", ""))
                if ws < 0:
                    if parts and not parts[-1].endswith(" "):
                        parts[-1] += " "
                    continue
                if not wt.strip():
                    continue
                parts.append(f"<{_fmt_ts(ws)}>{wt.rstrip()}" + (" " if wt.endswith(" ") else ""))
                last_end = max(last_end, int(w.get("end", 0) or 0))
            line_txt = "".join(parts).rstrip()
            if last_end > 0:
                line_txt += f" <{_fmt_ts(last_end)}>"
            out.append(f"[{_fmt_ts(t)}]{line_txt}")
        else:
            out.append(f"[{_fmt_ts(t)}]{text}")
    return "\n".join(out) + "\n"


_LRC_TAG_RE = re.compile(r"\[(\d+):(\d+(?:\.\d+)?)\]")
_ENH_WORD_RE = re.compile(r"<(\d+):(\d+(?:\.\d+)?)>([^<]*)")
_META_RE = re.compile(r"^\[(ti|ar|al|length|by|offset):(.*)\]\s*$", re.IGNORECASE)


def parse_lrc(text: str):
    lines = [{"time": 0, "line": ""}]
    meta = {}
    for raw in (text or "").splitlines():
        mm = _META_RE.match(raw.strip())
        if mm:
            meta[mm.group(1).lower()] = mm.group(2).strip()
            continue
        tags = list(_LRC_TAG_RE.finditer(raw))
        if not tags:
            continue
        content = _LRC_TAG_RE.sub("", raw).strip()
        for m in tags:
            ts = int((int(m.group(1)) * 60 + float(m.group(2))) * 1_000_000_000)
            ewords = list(_ENH_WORD_RE.finditer(content))
            if ewords:
                words = []
                plain = []
                for wi, wm in enumerate(ewords):
                    wt = wm.group(3)
                    wstart = int((int(wm.group(1)) * 60 + float(wm.group(2))) * 1_000_000_000)
                    if not wt.strip():
                        # trailing end tag: use as the previous word's end time
                        for prev in reversed(words):
                            if int(prev.get("start", -1)) >= 0:
                                prev["end"] = wstart
                                break
                        continue
                    if words and int(words[-1].get("start", -1)) >= 0 and not words[-1]["word"].endswith(" ") and wt.startswith(" "):
                        words.append({"start": -1, "end": -1, "word": " "})
                    wt = wt.lstrip(" ")
                    words.append({"start": wstart, "end": 0, "word": wt})
                    plain.append(wt.strip())
                # fill word ends from the next word start
                real_idx = [i for i, w in enumerate(words) if w["start"] >= 0]
                for a, b in zip(real_idx, real_idx[1:]):
                    if not words[a]["end"]:
                        words[a]["end"] = words[b]["start"]
                lines.append({"time": ts, "line": " ".join(p for p in plain if p), "words": words})
            else:
                lines.append({"time": ts, "line": content})
    try:
        shift = int(float(meta.get("offset") or 0) * 1_000_000)  # [offset:+500] = half a second earlier
    except ValueError:
        shift = 0
    if shift:
        for l in lines[1:]:
            l["time"] = max(0, l["time"] - shift)
            for w in l.get("words") or []:
                for k in ("start", "end"):
                    if w[k] > 0:
                        w[k] = max(0, w[k] - shift)
    lines.sort(key=lambda x: x["time"])
    return lines, meta


# ---- Save / lookup --------------------------------------------------------------

def _load_sync(base: Path, h: str):
    try:
        data = json.loads((_sync_dir(base) / f"{h}.json").read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("lines"), list) and data["lines"]:
            return data
    except Exception:
        pass
    return None


def _keep_own_file(path: Path, existing):
    """Lyrics the user wrote or edited are moved aside before they are replaced."""
    try:
        ours = existing and path.name == existing.get("lrcFile") \
            and path.read_text(encoding="utf-8", errors="replace") == to_lrc(existing["lines"], existing)
        if path.exists() and not ours:
            os.replace(path, path.with_name(path.name + ".bak"))
    except (OSError, KeyError, ValueError):
        pass


def save(store_dir, lines, title: str, artist: str, artists=None, album: str = "", duration_ms: int = 0,
         spotify_id: str = "", source: str = "", force: bool = False, trusted: bool = False,
         fetcher: int = 0) -> dict:
    """Persist lyrics. Returns {"saved": bool, "reason"?, "lrc"?, "sync"?}.

    Without force, an existing copy is only replaced when the new lyrics are at least as good
    (coverage / word sync / line count), so a weaker provider never clobbers a better copy.
    """
    if not lines or not _real_lines(lines) or not (title or "").strip():
        return {"saved": False, "reason": "empty"}
    base = resolve_dir(store_dir)
    artists = [a for a in (artists or []) if a] or ([artist] if artist else [])
    display_artist = ", ".join(artists) if artists else (artist or "Unknown Artist")
    key = track_key(artists[0] if artists else artist, title)
    h = _key_hash(key)
    sid = spotify_id_from(spotify_id)
    q = quality(lines, duration_ms)

    with _locked(base):
        index = _read_index(base)
        existing = _load_sync(base, h)
        if existing is None and sid and index.get(f"spotify:{sid}"):
            existing = _load_sync(base, index[f"spotify:{sid}"])
        if existing is not None and not force:
            old_q = existing.get("quality") or quality(existing.get("lines"), int(existing.get("durationMs") or duration_ms))
            if quality_rank(old_q) > quality_rank(q) + 1e-6:
                # Keep the better copy but remember the new alias.
                changed = False
                if sid and index.get(f"spotify:{sid}") != existing.get("hash", h):
                    index[f"spotify:{sid}"] = existing.get("hash", h)
                    changed = True
                if changed:
                    _atomic_write(_sync_dir(base) / "index.json", json.dumps(index, ensure_ascii=False, indent=1))
                return {"saved": False, "reason": "existing-better", "sync": str(_sync_dir(base) / f"{existing.get('hash', h)}.json")}

        lrc_name = safe_filename(f"{display_artist} - {title}") + ".lrc"
        meta = {
            "version": STORE_VERSION,
            "hash": h,
            "key": key,
            "title": title,
            "artist": display_artist,
            "artists": artists,
            "album": album or "",
            "durationMs": int(duration_ms or 0),
            "spotifyId": sid or (existing or {}).get("spotifyId", ""),
            "source": source,
            "savedAt": int(time.time()),
            "checkedAt": int(time.time()) if fetcher else 0,
            "trusted": bool(trusted),
            "fetcher": int(fetcher),
            "lrcFile": lrc_name,
            "quality": q,
        }
        base.mkdir(parents=True, exist_ok=True)
        old_lrc = (existing or {}).get("lrcFile")
        if old_lrc and old_lrc != lrc_name:
            try:
                (base / old_lrc).unlink()
            except Exception:
                pass
        _keep_own_file(base / lrc_name, existing)
        _atomic_write(base / lrc_name, to_lrc(lines, {"title": title, "artist": display_artist, "album": album, "durationMs": duration_ms}))
        _atomic_write(_sync_dir(base) / f"{h}.json", json.dumps(dict(meta, lines=lines), ensure_ascii=False, separators=(",", ":")))

        index[key] = h
        raw_key = norm_text(primary_artist(artists[0] if artists else artist)) + "|" + norm_text(title)
        index[raw_key] = h
        if sid:
            index[f"spotify:{sid}"] = h
        _atomic_write(_sync_dir(base) / "index.json", json.dumps(index, ensure_ascii=False, indent=1))
    return {"saved": True, "lrc": str(base / lrc_name), "sync": str(_sync_dir(base) / f"{h}.json"), "quality": q}


def mark_checked(store_dir, h: str, trusted: bool):
    """Remember that a saved copy was compared with what is online now."""
    base = resolve_dir(store_dir)
    if not h:
        return
    with _locked(base):
        data = _load_sync(base, h)
        if data:
            data.update(checkedAt=int(time.time()), trusted=bool(trusted))
            _atomic_write(_sync_dir(base) / f"{h}.json", json.dumps(data, ensure_ascii=False, separators=(",", ":")))


def _duration_ok(entry_ms: int, want_ms: int) -> bool:
    return entry_ms <= 0 or want_ms <= 0 or abs(entry_ms - want_ms) <= 5000


def _stored(base: Path, h: str, data: dict) -> dict:
    """A saved song. If its .lrc was edited after we wrote it, the user's edit is what counts."""
    lrc = base / str(data.get("lrcFile") or "")
    try:
        if data.get("lrcFile") and lrc.stat().st_mtime > float(data.get("savedAt") or 0) + 5:
            text = lrc.read_text(encoding="utf-8", errors="replace")
            if text != to_lrc(data["lines"], data):
                lines, _m = parse_lrc(text)
                if _real_lines(lines):
                    return {"lines": lines, "file": str(lrc), "source": "lrc-file", "meta": _meta(data)}
    except OSError:
        pass
    return {"lines": data["lines"], "file": str(_sync_dir(base) / f"{h}.json"), "source": "store",
            "meta": dict(_meta(data), hash=h)}


def _lookup_lrc_files(base: Path, keys, duration_ms: int):
    """Find a plain .lrc file (e.g. one the user dropped in) by '<Artist> - <Title>.lrc' name."""
    try:
        files = list(base.glob("*.lrc"))
    except Exception:
        return None
    want = set(keys)
    for f in files:
        stem = f.stem
        cands = []
        parts = stem.split(" - ")
        for i in range(1, len(parts)):
            cands.append(track_key(" - ".join(parts[:i]), " - ".join(parts[i:])))
        if not want.intersection(cands):
            continue
        try:
            lines, meta = parse_lrc(f.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            continue
        if len(_real_lines(lines)) < 1:
            continue
        m = re.match(r"^\s*(\d+):(\d{1,2})(?:\.\d+)?\s*$", meta.get("length", ""))
        if m and not _duration_ok((int(m.group(1)) * 60 + int(m.group(2))) * 1000, int(duration_ms or 0)):
            continue
        return {"lines": lines, "file": str(f), "source": "lrc-file", "meta": meta}
    return None


def lookup(store_dir, title: str, artist: str, artists=None, spotify_id: str = "", duration_ms: int = 0):
    """Returns {"lines", "file", "source", "meta"} or None. Never touches the network."""
    base = resolve_dir(store_dir)
    if not base.is_dir() or not (title or "").strip():
        return None
    sid = spotify_id_from(spotify_id)
    index = _read_index(base)

    if sid:
        h = index.get(f"spotify:{sid}")
        if h:
            data = _load_sync(base, h)
            if data:
                return _stored(base, h, data)

    artist_cands = []
    for a in list(artists or []) + [artist]:
        if a and a not in artist_cands:
            artist_cands.append(a)
    keys = []
    for a in artist_cands:
        for t in (title, clean_title(title)):
            for k in (track_key(a, t), norm_text(primary_artist(a)) + "|" + norm_text(t)):
                if k not in keys:
                    keys.append(k)

    for k in keys:
        for h in (index.get(k), _key_hash(k)):
            if not h:
                continue
            data = _load_sync(base, h)
            if data and _duration_ok(int(data.get("durationMs") or 0), int(duration_ms or 0)):
                return _stored(base, h, data)

    return _lookup_lrc_files(base, keys, duration_ms)


def _meta(data: dict) -> dict:
    return {k: v for k, v in data.items() if k != "lines"}


def stats(store_dir) -> dict:
    base = resolve_dir(store_dir)
    base.mkdir(parents=True, exist_ok=True)
    _sync_dir(base).mkdir(parents=True, exist_ok=True)
    lrc = len(list(base.glob("*.lrc")))
    sync = len([p for p in _sync_dir(base).glob("*.json") if p.name != "index.json"])
    return {"dir": str(base), "lrc": lrc, "sync": sync, "count": max(lrc, sync)}


# ---- Per-song timing offsets ------------------------------------------------------------

def _offsets_path(path: str = "") -> Path:
    return resolve_dir(path or OFFSETS_FILE)


@contextmanager
def _offsets_locked(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path.with_name("." + path.name + ".lock")), os.O_CREAT | os.O_RDWR, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _read_offsets(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        offs = data.get("offsets") if isinstance(data, dict) else None
        return offs if isinstance(offs, dict) else {}
    except Exception:
        return {}


def offset_key(artist: str, title: str) -> str:
    """Same key as the lyric store, so remixes/"feat." variants share one offset."""
    if not norm_text(clean_title(title)):
        return ""
    return track_key(artist, title)


def get_offset(artist: str, title: str, path: str = "") -> dict:
    key = offset_key(artist, title)
    if not key:
        return {"key": "", "ms": 0, "found": False}
    entry = _read_offsets(_offsets_path(path)).get(key)
    try:
        ms = int(entry.get("ms", 0)) if isinstance(entry, dict) else 0
    except (TypeError, ValueError):
        ms = 0
    return {"key": key, "ms": ms, "found": isinstance(entry, dict)}


def set_offset(artist: str, title: str, ms: int, path: str = "") -> dict:
    key = offset_key(artist, title)
    if not key:
        return {"key": "", "ms": 0, "saved": False}
    ms = max(-OFFSET_LIMIT_MS, min(OFFSET_LIMIT_MS, int(ms)))
    p = _offsets_path(path)
    with _offsets_locked(p):
        offs = _read_offsets(p)
        if ms == 0:
            offs.pop(key, None)
        else:
            offs[key] = {"ms": ms, "artist": artist or "", "title": title or "", "updated": int(time.time())}
        _atomic_write(p, json.dumps({"version": 1, "offsets": offs}, ensure_ascii=False, indent=1, sort_keys=True))
    return {"key": key, "ms": ms, "saved": True}


def clear_offsets(path: str = "") -> dict:
    p = _offsets_path(path)
    with _offsets_locked(p):
        n = len(_read_offsets(p))
        _atomic_write(p, json.dumps({"version": 1, "offsets": {}}))
    return {"cleared": n}


def count_offsets(path: str = "") -> int:
    return len(_read_offsets(_offsets_path(path)))


# ---- CLI ----------------------------------------------------------------------------

def _cli(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="lyricsStore.py")
    sub = ap.add_subparsers(dest="cmd", required=True)

    lk = sub.add_parser("lookup")
    lk.add_argument("--dir", default=DEFAULT_DIR)
    lk.add_argument("--title", default="")
    lk.add_argument("--artist", default="")
    lk.add_argument("--artists", default="[]")
    lk.add_argument("--spotify-id", default="")
    lk.add_argument("--url", default="")
    lk.add_argument("--duration-ms", type=int, default=0)
    lk.add_argument("--tag", default="")

    st = sub.add_parser("stats")
    st.add_argument("--dir", default=DEFAULT_DIR)
    st.add_argument("--tag", default="")

    og = sub.add_parser("offset-get")
    og.add_argument("--artist", default="")
    og.add_argument("--title", default="")
    og.add_argument("--file", default="")
    og.add_argument("--tag", default="")

    os_ = sub.add_parser("offset-set")
    os_.add_argument("--artist", default="")
    os_.add_argument("--title", default="")
    os_.add_argument("--ms", type=int, required=True)
    os_.add_argument("--file", default="")
    os_.add_argument("--tag", default="")

    oc = sub.add_parser("offset-clear")
    oc.add_argument("--file", default="")
    oc.add_argument("--tag", default="")

    a = ap.parse_args(argv)
    out = {}
    try:
        if a.cmd == "lookup":
            try:
                artists = json.loads(a.artists)
                if not isinstance(artists, list):
                    artists = []
            except Exception:
                artists = []
            res = lookup(a.dir, a.title, a.artist, artists, a.spotify_id or a.url, a.duration_ms)
            out = {"found": bool(res)}
            if res:
                out.update({"lines": res["lines"], "file": res["file"], "source": res["source"]})
        elif a.cmd == "stats":
            out = stats(a.dir)
            out["offsets"] = count_offsets()
        elif a.cmd == "offset-get":
            out = get_offset(a.artist, a.title, a.file)
        elif a.cmd == "offset-set":
            out = set_offset(a.artist, a.title, a.ms, a.file)
        elif a.cmd == "offset-clear":
            out = clear_offsets(a.file)
    except Exception as exc:
        out = {"error": str(exc)}
    sys.stdout.write(json.dumps(out, ensure_ascii=False, separators=(",", ":")) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(_cli())
