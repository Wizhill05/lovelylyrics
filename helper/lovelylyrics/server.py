"""lovelylyrics helper: tells a web page what this computer is playing, with the lyrics.

One loopback port serves three things:
  /             the web app (static files from web/)
  /ws           WebSocket for pages, only from one of this helper's own two origins
  /bridge/KEY   WebSocket for the lyricBridge child (ilovelyrics' MPRIS bridge, Linux only),
                KEY is secret; returns 404 where a media source runs in-process
  /cover/TOKEN/N  the cover of the current song when the player gave a local file

Sharing on the local network (off unless the user turns it on in the page's settings): a second
listener on 0.0.0.0:<port+1> serves the same page to other devices on the same Wi-Fi. See
"Sharing on the local network" in SECURITY.md: only non-public peers, a Host that is a non-public
IPv4 literal (no names, so no DNS rebinding), and a secret key, handed over as a link
(/join/KEY sets a cookie), that every request on that port must carry.

Security model (see SECURITY.md): any web site the user visits can try to reach this port, so
  * we listen on the loopback addresses only (127.0.0.1 and ::1, so another local account
    cannot take ::1 and serve a page at the trusted localhost origin),
  * every request must name us in Host (stops DNS rebinding),
  * /ws needs an Origin of exactly http://127.0.0.1:<port> or http://localhost:<port>;
    nothing is sent before that check,
  * page messages are parsed as JSON, checked field by field, and only a fixed command word and a
    clamped integer ever reach the bridge; the player name comes from the bridge itself,
  * file paths (lyrics folder, covers, .lrc files) come from the helper's settings and the MPRIS
    metadata, never from a page.
"""
import argparse
import asyncio
import errno
import hmac
import ipaddress
import json
import logging
import mimetypes
import os
import re
import secrets
import shutil
import signal
import socket
import struct
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

try:  # Unix only; Windows raises its own limits another way
    import resource
except ImportError:  # pragma: no cover - Windows
    resource = None

from . import paths
from . import ws as wsproto
from .lyrics import DEFAULT_LYRICS_DIR, DEFAULT_OFFSETS_FILE, OFFSET_LIMIT_MS, Lyrics
from .media import MediaSource, pick_source  # noqa: F401  (MediaSource re-exported for sources/tests)

log = logging.getLogger("lovelylyrics")

VERSION = paths.app_version()
DEFAULT_PORT = 47523
PROTOCOL = 1
MAX_PAGES = 16
PAGE_MAX_MESSAGE = 16 * 1024
BRIDGE_MAX_MESSAGE = 8 * 1024 * 1024
MAX_HEAD = 8 * 1024
MAX_PENDING = 64            # connections still sending their request head
HEAD_TIMEOUT = 5            # whole request head, seconds
# Windows reads these from the registry, where they can be missing or wrong.
for _ext, _type in ((".mp4", "video/mp4"), (".woff2", "font/woff2"), (".json", "application/json"),
                    (".png", "image/png"), (".js", "text/javascript")):
    mimetypes.add_type(_type, _ext)
STATIC_RESCAN_INTERVAL = 5  # seconds between rescans after a 404
PAGE_PING_INTERVAL = 60     # seconds between WebSocket pings to a page
ACCEPT_LOG_INTERVAL = 10    # seconds between accept-error log lines
COVER_MAX_BYTES = 15 * 1024 * 1024
COVER_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp",
               ".gif": "image/gif", ".bmp": "image/bmp", ".avif": "image/avif"}
PAGE_COMMANDS = {"play", "pause", "next", "previous", "seek"}
PLAYER_NAME_RE = re.compile(
    r"^(org\.mpris\.MediaPlayer2\.[A-Za-z0-9_.\-]{1,200}|win:[A-Za-z0-9_.!\-]{1,200}|mac:(spotify|music)"
    r"|android:[A-Za-z0-9_.\-]{1,200})$")
PLAYERS_PREF_RE = re.compile(r"^[A-Za-z0-9_.\-, ]{0,500}$")
SEQ_RE = re.compile(r"^[A-Za-z0-9_\-]{1,24}$")
LAN_KEY_ALPHABET = "abcdefghijkmnpqrstuvwxyz23456789"   # no l, o, 0, 1: easy to type from a screen
LAN_KEY_LEN = 10                                         # 50 bits, with at most LAN_MAX_FAILS guesses a minute
LAN_KEY_RE = re.compile(r"^[a-z2-9]{%d}$" % LAN_KEY_LEN)
LAN_COOKIE = "lyl_lan"
LAN_MAX_FAILS = 10          # wrong keys per peer address per LAN_FAIL_WINDOW
LAN_FAIL_WINDOW = 60
REPO_ROOT = Path(__file__).resolve().parents[2]


# ---- Settings -------------------------------------------------------------------------------

class Settings:
    def __init__(self, port=DEFAULT_PORT, players="", save_lyrics=True, lyrics_dir="",
                 offsets_file="", bridge="", web_dir="", lan_port=None, lan_file=""):
        self.port = int(port)
        if not 1 <= self.port <= 65535:
            raise ValueError("port must be 1..65535")
        self.lan_port = int(lan_port) if lan_port else (self.port + 1 if self.port < 65535 else self.port - 1)
        if not 1 <= self.lan_port <= 65535 or self.lan_port == self.port:
            raise ValueError("lan_port must be 1..65535 and not the same as port")
        self.lan_file = lan_file or str(paths.data_dir() / "lan.json")
        if not PLAYERS_PREF_RE.match(players or ""):
            raise ValueError("players: only letters, digits, '.', '_', '-', ',' and spaces")
        self.players = players or ""
        self.save_lyrics = bool(save_lyrics)
        self.lyrics_dir = lyrics_dir or str(paths.data_dir() / "lyrics")
        self.offsets_file = offsets_file or str(paths.data_dir() / "offsets.json")
        self.bridge = bridge or find_bridge()
        self.web_dir = Path(web_dir or find_web_dir()).resolve()

    @property
    def hosts(self):
        return {f"127.0.0.1:{self.port}", f"localhost:{self.port}"}

    @property
    def origins(self):
        # The page is only ever served by this helper, from one of these two addresses.
        return {f"http://127.0.0.1:{self.port}", f"http://localhost:{self.port}"}


def find_bridge() -> str:
    here = Path(__file__).resolve()
    for p in (REPO_ROOT / "bin" / "lyricBridge", paths.app_dir() / "bin" / "lyricBridge",
              here.parent.parent / "lyricBridge", REPO_ROOT / "build" / "lyricBridge"):
        if p.is_file() and os.access(p, os.X_OK):
            return str(p)
    return shutil.which("lovelylyrics-bridge") or str(REPO_ROOT / "build" / "lyricBridge")


def find_web_dir() -> str:
    for p in (REPO_ROOT / "web", Path(__file__).resolve().parent.parent / "web", paths.app_dir() / "web"):
        if (p / "index.html").is_file():
            return str(p)
    return str(REPO_ROOT / "web")


def load_settings(argv=None) -> Settings:
    ap = argparse.ArgumentParser(prog="lovelylyrics-helper", description="Live lyrics for the web, from MPRIS.")
    ap.add_argument("--config", default=str(paths.config_dir() / "config.json"))
    ap.add_argument("--port", type=int)
    ap.add_argument("--players", help="preferred players, in order, e.g. 'spotify,vlc'")
    ap.add_argument("--no-save", action="store_true", help="do not keep lyrics on disk")
    ap.add_argument("--lyrics-dir")
    ap.add_argument("--offsets-file")
    ap.add_argument("--bridge", help="path of the lyricBridge program")
    ap.add_argument("--web-dir")
    ap.add_argument("--lan-port", type=int, help="port for sharing on the local network (default: port + 1)")
    ap.add_argument("--lan-file", help="where the local-network sharing switch and key are kept")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO, format="%(levelname)s %(message)s")

    cfg = {}
    try:
        cfg = json.loads(Path(a.config).read_text(encoding="utf-8"))
        if not isinstance(cfg, dict):
            raise ValueError("the config must be a JSON object")
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as exc:
        ap.error(f"{a.config}: {exc}")

    def pick(cli, key, default):
        return cli if cli is not None else cfg.get(key, default)

    try:
        return Settings(
            port=pick(a.port, "port", DEFAULT_PORT),
            players=pick(a.players, "players", ""),
            save_lyrics=False if a.no_save else cfg.get("save_lyrics", True),
            lyrics_dir=pick(a.lyrics_dir, "lyrics_dir", ""),
            offsets_file=pick(a.offsets_file, "offsets_file", ""),
            bridge=pick(a.bridge, "bridge", ""),
            web_dir=pick(a.web_dir, "web_dir", ""),
            lan_port=pick(a.lan_port, "lan_port", None),
            lan_file=pick(a.lan_file, "lan_file", ""),
        )
    except (ValueError, TypeError) as exc:
        ap.error(str(exc))


# ---- Who is on the other end -----------------------------------------------------------------

def raise_nofile_limit():
    """Raise the soft RLIMIT_NOFILE to the hard limit (capped), so a flood of silent
    connections cannot exhaust the usual systemd-user soft limit of 1024 quite so fast."""
    if resource is None:
        return
    try:
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        want = 65536 if hard == resource.RLIM_INFINITY else min(hard, 65536)
        if soft < want:
            resource.setrlimit(resource.RLIMIT_NOFILE, (want, hard))
    except (OSError, ValueError):
        pass


def _tcp6_addr(addr: str) -> str:
    """An IPv6 address as /proc/net/tcp6 writes it: four little-endian 32-bit words."""
    raw = socket.inet_pton(socket.AF_INET6, addr)
    return "".join(raw[i:i + 4][::-1].hex() for i in (0, 4, 8, 12)).upper()


def peer_uid(peer_port: int, our_port: int, peer_ip: str = "127.0.0.1"):
    """Unix user owning the loopback TCP socket peer_ip:peer_port -> peer_ip:our_port, from
    /proc/net/tcp or /proc/net/tcp6; None when it cannot be told. Other users on this computer
    may not use the helper: they could read the bridge's key from its command line, or see
    what is playing."""
    if peer_ip == "127.0.0.1":
        path = "/proc/net/tcp"
        local, remote = "0100007F", "0100007F"
    elif peer_ip == "::1":
        path = "/proc/net/tcp6"
        local = remote = _tcp6_addr("::1")
    else:
        return None
    want_local = f"{local}:{peer_port:04X}"
    want_remote = f"{remote}:{our_port:04X}"
    try:
        with open(path, encoding="ascii") as f:
            next(f)
            for row in f:
                cols = row.split()
                if len(cols) > 7 and cols[1] == want_local and cols[2] == want_remote:
                    return int(cols[7])
    except (OSError, ValueError, StopIteration):
        pass
    return None


def parse_lsof_uids(output: str):
    """The uids in `lsof -F u` output (lines like "u501"). Pure parsing, for tests."""
    uids = []
    for line in (output or "").splitlines():
        line = line.strip()
        if line.startswith("u") and line[1:].isdigit():
            uids.append(int(line[1:]))
    return uids


def _lsof_target(peer_ip: str, peer_port: int) -> str:
    if ":" in peer_ip and not peer_ip.startswith("["):
        return f"TCP@[{peer_ip}]:{peer_port}"
    return f"TCP@{peer_ip}:{peer_port}"


def _macos_same_user(peer_ip: str, peer_port: int, our_port: int) -> bool:
    """macOS: ask lsof who owns the client end of this socket. Without root lsof
    only sees our own processes, so "not found" means refuse. Nothing is cached."""
    getuid = getattr(os, "getuid", None)
    if getuid is None:
        return False
    try:
        proc = subprocess.run(
            ["lsof", "-nP", "-a", f"-i{_lsof_target(peer_ip, peer_port)}",
             "-sTCP:ESTABLISHED", "-F", "u"],
            capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return False
    return getuid() in parse_lsof_uids(proc.stdout or "")


def _tcp_port_from_row(raw4: bytes) -> int:
    """A port as the Windows TCP tables store it: network order in the first two bytes."""
    return int.from_bytes(raw4[:2], "big")


def parse_tcp_table(buf: bytes, ipv6=False):
    """Decode a MIB_TCPTABLE_OWNER_PID / MIB_TCP6TABLE_OWNER_PID buffer (pure parsing).

    Returns [{"local_ip", "local_port", "remote_ip", "remote_port", "pid", "state"}].
    """
    rows = []
    if len(buf) < 4:
        return rows
    (count,) = struct.unpack_from("<I", buf, 0)
    if not ipv6:
        # MIB_TCPROW_OWNER_PID: state, localAddr, localPort, remoteAddr, remotePort, pid (all DWORDs)
        size = 24
        for i in range(count):
            off = 4 + i * size
            if off + size > len(buf):
                break
            state, local_ip, local_port, remote_ip, remote_port, pid = struct.unpack_from("<IIIIII", buf, off)
            rows.append({
                "state": state,
                "local_ip": str(ipaddress.IPv4Address(struct.pack("<I", local_ip))),
                "local_port": _tcp_port_from_row(struct.pack("<I", local_port)),
                "remote_ip": str(ipaddress.IPv4Address(struct.pack("<I", remote_ip))),
                "remote_port": _tcp_port_from_row(struct.pack("<I", remote_port)),
                "pid": pid,
            })
    else:
        # MIB_TCP6ROW_OWNER_PID: localAddr[16], dwLocalScopeId, dwLocalPort,
        # remoteAddr[16], dwRemoteScopeId, dwRemotePort, dwState, dwOwningPid
        size = 56
        for i in range(count):
            off = 4 + i * size
            if off + size > len(buf):
                break
            local_ip = str(ipaddress.IPv6Address(buf[off:off + 16]))
            local_port = _tcp_port_from_row(buf[off + 20:off + 24])
            remote_ip = str(ipaddress.IPv6Address(buf[off + 24:off + 40]))
            remote_port = _tcp_port_from_row(buf[off + 44:off + 48])
            state, pid = struct.unpack_from("<II", buf, off + 48)
            rows.append({
                "state": state,
                "local_ip": local_ip,
                "local_port": local_port,
                "remote_ip": remote_ip,
                "remote_port": remote_port,
                "pid": pid,
            })
    return rows


def find_tcp_owner_pid(rows, peer_ip: str, peer_port: int, our_port: int):
    """PID owning the client end (peer_ip:peer_port -> server:our_port), or None."""
    server_ip = peer_ip
    for row in rows:
        if row.get("local_ip") == peer_ip and row.get("local_port") == peer_port \
                and row.get("remote_ip") == server_ip and row.get("remote_port") == our_port:
            return row.get("pid")
    return None


def _windows_same_user(peer_ip: str, peer_port: int, our_port: int) -> bool:
    """Windows: IP Helper's TCP tables name the PID owning the client end of this
    socket; compare that process's token user SID with ours. Any failure refuses.
    ctypes.wintypes is imported only here, so this module imports fine elsewhere."""
    try:
        import ctypes
        from ctypes import wintypes

        ipv6 = ":" in peer_ip
        iphlpapi = ctypes.windll.iphlpapi
        kernel32 = ctypes.windll.kernel32
        advapi32 = ctypes.windll.advapi32
        AF_INET, AF_INET6 = 2, 23
        TCP_TABLE_OWNER_PID_CONNECTIONS = 4  # TCP_TABLE_CLASS: 3 would be listeners only
        ERROR_INSUFFICIENT_BUFFER = 122

        def tcp_table():
            size = wintypes.DWORD(0)
            fn = iphlpapi.GetExtendedTcpTable
            fn.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD), wintypes.BOOL,
                           ctypes.c_int, ctypes.c_int]
            fn.restype = wintypes.DWORD
            af = AF_INET6 if ipv6 else AF_INET
            err = fn(None, ctypes.byref(size), False, af, TCP_TABLE_OWNER_PID_CONNECTIONS)
            if err != ERROR_INSUFFICIENT_BUFFER:
                return None
            buf = ctypes.create_string_buffer(size.value)
            err = fn(ctypes.cast(buf, ctypes.c_void_p), ctypes.byref(size), False, af,
                     TCP_TABLE_OWNER_PID_CONNECTIONS)
            if err != 0:
                return None
            return buf.raw[:size.value]

        data = tcp_table()
        if data is None:
            return False
        pid = find_tcp_owner_pid(parse_tcp_table(data, ipv6=ipv6), peer_ip, peer_port, our_port)
        if pid is None:
            return False

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        TOKEN_QUERY = 0x0008
        TokenUser = 1

        class SID_AND_ATTRIBUTES(ctypes.Structure):
            _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wintypes.DWORD)]

        class TOKEN_USER(ctypes.Structure):
            _fields_ = [("User", SID_AND_ATTRIBUTES)]

        def sid_bytes(sid_ptr):
            advapi32.GetLengthSid.argtypes = [ctypes.c_void_p]
            advapi32.GetLengthSid.restype = wintypes.DWORD
            n = advapi32.GetLengthSid(sid_ptr)
            if not n:
                return None
            return ctypes.string_at(sid_ptr, n)

        def token_sid(token):
            needed = wintypes.DWORD(0)
            advapi32.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int,
                                                     ctypes.c_void_p, wintypes.DWORD,
                                                     ctypes.POINTER(wintypes.DWORD)]
            advapi32.GetTokenInformation.restype = wintypes.BOOL
            if advapi32.GetTokenInformation(token, TokenUser, None, 0, ctypes.byref(needed)) \
                    or not needed.value:
                return None
            buf = ctypes.create_string_buffer(needed.value)
            if not advapi32.GetTokenInformation(token, TokenUser, ctypes.cast(buf, ctypes.c_void_p),
                                                needed.value, ctypes.byref(needed)):
                return None
            user = ctypes.cast(buf, ctypes.POINTER(TOKEN_USER)).contents.User
            if not user.Sid:
                return None
            return sid_bytes(user.Sid)

        def process_sid(pid_value):
            kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            kernel32.OpenProcess.restype = wintypes.HANDLE
            # OpenProcessToken, GetLengthSid and GetTokenInformation live in advapi32.
            advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                                  ctypes.POINTER(wintypes.HANDLE)]
            advapi32.OpenProcessToken.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            proc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid_value)
            if not proc:
                return None
            try:
                token = wintypes.HANDLE(0)
                if not advapi32.OpenProcessToken(proc, TOKEN_QUERY, ctypes.byref(token)):
                    return None
                try:
                    return token_sid(token)
                finally:
                    kernel32.CloseHandle(token)
            finally:
                kernel32.CloseHandle(proc)

        ours = process_sid(os.getpid())
        theirs = process_sid(pid)
        if not ours or not theirs:
            return False
        return ours == theirs  # a SID's bytes identify the account exactly
    except Exception as exc:
        log.warning("same-user check failed on Windows (%s: %s); refusing", type(exc).__name__, exc)
        return False


def peer_is_same_user(peer_ip: str, peer_port: int, our_port: int) -> bool:
    """True only when the socket's other end belongs to our user (per OS; any
    failure to tell means False)."""
    plat = sys.platform
    if plat.startswith("win"):
        return _windows_same_user(peer_ip, peer_port, our_port)
    if plat == "darwin":
        return _macos_same_user(peer_ip, peer_port, our_port)
    getuid = getattr(os, "getuid", None)
    if getuid is None:
        return False
    return peer_uid(peer_port, our_port, peer_ip) == getuid()


# ---- HTTP -----------------------------------------------------------------------------------

class Request:
    def __init__(self, method, target, headers):
        self.method = method
        self.target = target
        self.path = urllib.parse.urlsplit(target).path
        self.headers = headers  # lower-case name -> value; names given twice are refused earlier

    def header(self, name, default=""):
        return self.headers.get(name, default)


async def read_request(reader):
    # One wait for the whole head: a client dripping one byte at a time still gets
    # only HEAD_TIMEOUT seconds in total, not per byte.
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), HEAD_TIMEOUT)
    except (asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError):
        return None
    if len(head) > MAX_HEAD:
        return None
    try:
        text = head.decode("latin-1")
    except UnicodeDecodeError:
        return None
    lines = text.split("\r\n")
    parts = lines[0].split(" ")
    if len(parts) != 3 or not parts[2].startswith("HTTP/1."):
        return None
    headers = {}
    for line in lines[1:]:
        if not line:
            continue
        name, sep, value = line.partition(":")
        name = name.strip().lower()
        if not sep or not name or " " in name:
            return None
        if name in headers:
            if name in ("host", "origin", "upgrade", "sec-websocket-key", "content-length"):
                return None  # ambiguous: refuse rather than guess which one counts
            headers[name] += ", " + value.strip()
        else:
            headers[name] = value.strip()
    return Request(parts[0], parts[1], headers)


STATUS_TEXT = {200: "OK", 206: "Partial Content", 303: "See Other", 304: "Not Modified", 400: "Bad Request", 403: "Forbidden", 404: "Not Found",
               405: "Method Not Allowed", 416: "Range Not Satisfiable", 426: "Upgrade Required", 503: "Service Unavailable"}


def byte_range(header, size):
    """One `bytes=a-b` range (videos seek with these; Safari needs them): (first, last), None for
    the whole file, or "bad" when it cannot be served."""
    if not header:
        return None
    unit, _, spec = header.partition("=")
    if unit.strip().lower() != "bytes" or "," in spec:
        return None  # not a single byte range: send the whole file
    first, sep, last = spec.strip().partition("-")
    if not sep:
        return None
    try:
        if first == "":
            n = int(last)
            if n <= 0:
                return "bad"
            return (max(0, size - n), size - 1) if size else "bad"
        a = int(first)
        b = int(last) if last else size - 1
    except ValueError:
        return None
    if a < 0 or a >= size or b < a:
        return "bad"
    return (a, min(b, size - 1))


def response(status, body=b"", ctype="text/plain; charset=utf-8", extra=None):
    hdrs = {
        "Content-Type": ctype,
        "Content-Length": str(len(body)),
        "Cache-Control": "no-cache",
        "X-Lovelylyrics": VERSION,
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "Cross-Origin-Resource-Policy": "same-origin",
        "Connection": "close",
    }
    hdrs.update(extra or {})
    head = f"HTTP/1.1 {status} {STATUS_TEXT.get(status, 'Error')}\r\n" + "".join(f"{k}: {v}\r\n" for k, v in hdrs.items())
    return head.encode("latin-1") + b"\r\n" + body


# ---- Sharing on the local network ------------------------------------------------------------

def new_lan_key() -> str:
    return "".join(secrets.choice(LAN_KEY_ALPHABET) for _ in range(LAN_KEY_LEN))


def _non_public_ipv4(text):
    try:
        ip = ipaddress.IPv4Address(text)
    except ValueError:
        return None
    if ip.is_global or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
        return None
    return ip


def lan_peer_ok(addr) -> bool:
    """Someone on this network (private, link-local, CGNAT/Tailscale, loopback), not the internet."""
    return _non_public_ipv4(str(addr)) is not None


def lan_host_ok(host: str, port: int) -> bool:
    """Host must be a non-public IPv4 literal with our LAN port: a name could be rebound."""
    name, sep, p = host.rpartition(":")
    return bool(sep) and p == str(port) and _non_public_ipv4(name) is not None


def lan_address() -> str:
    """This device's address on the local network, or "" when it has none (no Wi-Fi).
    Connecting a UDP socket sends nothing; it only asks the OS which address it would use."""
    for probe in ("192.168.0.1", "10.0.0.1", "8.8.8.8"):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect((probe, 9))
            ip = s.getsockname()[0]
        except OSError:
            continue
        finally:
            s.close()
        parsed = _non_public_ipv4(ip)
        if parsed is not None and not parsed.is_loopback:
            return ip
    return ""


def lan_firewall_note(port) -> str:
    """What may still stand between another device and the LAN port on this system."""
    if hasattr(sys, "getandroidapilevel") or os.environ.get("LYL_ANDROID_TOKEN"):
        return ""
    if sys.platform == "win32":
        return "If Windows Firewall asks, allow lovelylyrics on private networks."
    if sys.platform == "darwin":
        return "If macOS asks whether to accept incoming connections, choose Allow."
    return f"If the other device cannot connect, allow TCP port {port} in this computer's firewall."


def cookie_value(req, name) -> str:
    for part in req.header("cookie").split(";"):
        k, sep, value = part.partition("=")
        if sep and k.strip() == name:
            return value.strip()
    return ""


LAN_REFUSED_HTML = b"""<!doctype html><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>lovelylyrics</title>
<body style="font:16px system-ui,sans-serif;background:#07090d;color:#fff;padding:24px;max-width:34em">
<h1 style="font-size:20px">Open the link from the other device</h1>
<p>This page needs the full link shown in lovelylyrics under Settings &rarr; Show on another screen
(it ends in <code>/join/</code> and a key). If you made a new link there, the old one stops working.</p>
"""


# ---- The helper -----------------------------------------------------------------------------

class Page:
    """One connected web page."""

    def __init__(self, sock, origin, local=True):
        self.sock = sock
        self.origin = origin
        self.local = local      # False: another device, through the local-network listener
        self.queue = asyncio.Queue(maxsize=64)
        self.tokens = 30.0
        self.stamp = time.monotonic()
        self.strikes = 0

    def allow(self) -> bool:
        now = time.monotonic()
        self.tokens = min(30.0, self.tokens + (now - self.stamp) * 15)
        self.stamp = now
        if self.tokens >= 1:
            self.tokens -= 1
            return True
        self.strikes += 1
        return False

    def push(self, text):
        try:
            self.queue.put_nowait(text)
        except asyncio.QueueFull:
            asyncio.ensure_future(self.sock.close())  # too slow to keep up: drop it

    async def writer(self):
        try:
            while not self.sock.closed:
                text = await self.queue.get()
                await self.sock.send(text)
        except wsproto.WSClosed:
            pass
        except Exception as exc:  # one bad message must not take down other pages
            log.warning("page writer failed (%s: %s); closing that page", type(exc).__name__, exc)
        finally:
            await self.sock.close()

    async def pinger(self):
        """Ping every PAGE_PING_INTERVAL; the browser's automatic pong counts as activity,
        so a page that only watches is not dropped by the idle timeout."""
        try:
            while not self.sock.closed:
                await asyncio.sleep(PAGE_PING_INTERVAL)
                await self.sock.ping()
        except wsproto.WSClosed:
            pass


class Helper:
    def __init__(self, settings: Settings, media_source="auto"):
        self.s = settings
        # "auto" picks the OS source in start(); None forces the C bridge;
        # an instance is used as-is (tests).
        self._media_source_arg = media_source
        self.media_source = media_source if media_source != "auto" else None
        self._media_decided = media_source != "auto"
        self._media_task = None
        self._media_failures = 0
        # Android (docs/ANDROID.md): /proc/net/tcp is unreadable there, so the
        # same-user check cannot tell users apart. LYL_ANDROID_TOKEN, set by
        # the app per launch, replaces it: see same_user(). Read once, here.
        self.android_token = os.environ.get("LYL_ANDROID_TOKEN") or ""
        self.key = secrets.token_urlsafe(24)
        self.cover_token = secrets.token_urlsafe(18)
        self.lyrics = Lyrics(settings.lyrics_dir if settings.save_lyrics else "", settings.offsets_file)
        self.pages = set()
        self.bridge_sock = None
        self.bridge_proc = None
        self.bridge_state = "starting"  # starting | ok | missing | failing
        self.bridge_failures = 0
        self.tick = {"type": "tick", "id": ""}   # last state from the bridge (raw, with url/text)
        self.tick_at = time.monotonic()          # when it arrived
        self.song_key = ""
        self.lyric_view = None                  # what the pages show for lyrics
        self.lyric_token = 0
        self.fetch_dur_ms = 0
        self.skip = []
        self.offline_retries = 0
        self.offset = {"trackId": "", "ms": 0}
        self.offset_by_user = ""                # track whose timing a page changed: stored values lose
        self.recent = {}                        # track id -> (artist, title), for late timing saves
        self.cover_serial = 0
        self.cover_file = ""
        self.seq = 0
        self.pending = {}                       # bridge seq -> (page, page seq, action)
        self.loop = None
        self.server = None
        self.servers = []
        self.static = {}
        self._static_at = 0.0
        self._pending = {}                     # connections still sending a request head
        self._accept_log_at = 0.0
        self._timers = {}
        self._stopping = False
        self.lan_server = None                  # the 0.0.0.0 listener while sharing is on
        self.lan_want = False
        self.lan_key = ""
        self.lan_error = ""
        self._lan_lock = None
        self._lan_fails = {}                    # peer address -> times of wrong keys

    # -- startup ----------------------------------------------------------------------------

    def scan_static(self):
        files = {}
        root = self.s.web_dir
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            for f in filenames:
                if f.startswith("."):
                    continue
                full = Path(dirpath, f).resolve()
                if root not in full.parents:
                    continue  # a symlink pointing out of the web folder
                url = "/" + full.relative_to(root).as_posix()
                files[url] = full
        if "/index.html" in files:
            files["/"] = files["/index.html"]
        self.static = files
        self._static_at = time.monotonic()

    def _on_loop_exception(self, loop, context):
        # Under a connection flood asyncio reports every failed accept through here;
        # one short line per ACCEPT_LOG_INTERVAL seconds is enough.
        exc = context.get("exception")
        if "accept" in str(context.get("message", "")).lower() or \
                (isinstance(exc, OSError) and exc.errno in (errno.EMFILE, errno.ENFILE,
                                                            errno.ENOBUFS, errno.ENOMEM)):
            now = time.monotonic()
            if now - self._accept_log_at >= ACCEPT_LOG_INTERVAL:
                self._accept_log_at = now
                log.warning("accept failed: %s", exc or context.get("message", ""))
            return
        loop.default_exception_handler(context)

    async def _start_ipv6(self):
        """Listen on [::1] too: browsers resolve localhost to ::1 first, so leaving it
        free would let another local account serve a page at our trusted origin.
        Returns None when this machine has no IPv6 loopback to take."""
        sock = None
        try:
            sock = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
            sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("::1", self.s.port))
        except OSError as exc:
            if sock is not None:
                sock.close()
            if exc.errno in (errno.EAFNOSUPPORT, errno.EADDRNOTAVAIL):
                log.info("IPv6 loopback unavailable (%s); listening on IPv4 only",
                         exc.strerror or exc)
                return None
            if exc.errno == errno.EADDRINUSE:
                raise OSError(errno.EADDRINUSE,
                              f"[::1]:{self.s.port} is already in use; refusing to start") from exc
            raise
        try:
            return await asyncio.start_server(self.handle, sock=sock, limit=MAX_HEAD * 2)
        except BaseException:
            sock.close()
            raise

    def _emit_from_source(self, msg):
        """A media source's emit(): callable from any thread; the message is
        delivered to the handlers on this helper's event loop."""
        if not isinstance(msg, dict):
            return
        loop = self.loop
        if loop is not None and loop.is_running():
            try:
                loop.call_soon_threadsafe(self._dispatch_media_message, msg)
                return
            except RuntimeError:
                pass
        self._dispatch_media_message(msg)

    def _dispatch_media_message(self, msg):
        if msg.get("type") == "tick":
            self.on_tick(msg)
        elif msg.get("type") == "cmd_result":
            self.on_cmd_result(msg)

    async def run_media_source(self):
        """Run the in-process media source, restarting it with backoff when it
        fails -- the in-process counterpart of run_bridge()."""
        source = self.media_source
        name = getattr(source, "name", "media source") if source is not None else "media source"
        while not self._stopping:
            started = time.monotonic()
            try:
                self.set_bridge_state("ok")
                await source.run()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if self._stopping:
                    return
                log.error("the %s media source failed (%s: %s); restarting it", name, type(exc).__name__, exc)
                self.set_bridge_state("failing")
                for seq in list(self.pending):
                    self.on_cmd_result({"seq": seq, "ok": False,
                                        "error": "the music source stopped"})
                if time.monotonic() - started > 30:
                    self._media_failures = 0
                self._media_failures += 1
                delay = min(30, 2 ** (self._media_failures - 1))
                log.warning("the %s media source restarts in %ds", name, delay)
                await asyncio.sleep(delay)
                continue
            if self._stopping:
                return
            if time.monotonic() - started > 30:
                self._media_failures = 0
            self._media_failures += 1
            delay = min(30, 2 ** (self._media_failures - 1))
            log.warning("the %s media source stopped; restarting in %ds", name, delay)
            self.set_bridge_state("failing")
            await asyncio.sleep(delay)

    async def start(self):
        self.loop = asyncio.get_running_loop()
        raise_nofile_limit()
        self.loop.set_exception_handler(self._on_loop_exception)
        if not self._media_decided:
            self.media_source = pick_source(self.s, self._emit_from_source)
            self._media_decided = True
        elif self.media_source is not None:
            try:
                self.media_source.emit = self._emit_from_source
            except Exception:
                pass
        self.scan_static()
        server6 = await self._start_ipv6()
        try:
            self.server = await asyncio.start_server(self.handle, "127.0.0.1", self.s.port,
                                                     limit=MAX_HEAD * 2, reuse_address=True)
        except BaseException:
            if server6:
                server6.close()
            raise
        self.servers = [s for s in (self.server, server6) if s]
        self._lan_lock = asyncio.Lock()
        if self._load_lan():
            await self.set_lan(True)
        if server6:
            log.info("lovelylyrics %s on http://127.0.0.1:%d/ and http://[::1]:%d/",
                     VERSION, self.s.port, self.s.port)
        else:
            log.info("lovelylyrics %s on http://127.0.0.1:%d/", VERSION, self.s.port)
        if self.media_source is not None:
            if getattr(self.media_source, "missing", False):
                log.error("no music source is available on this system; "
                          "the page will load but cannot see what is playing")
                self.set_bridge_state("missing")
            else:
                self._media_task = self.loop.create_task(self.run_media_source())
        else:
            self.loop.create_task(self.run_bridge())

    async def stop(self):
        self._stopping = True
        self.lyrics.cancel()
        if self._media_task is not None and not self._media_task.done():
            self._media_task.cancel()
            await asyncio.gather(self._media_task, return_exceptions=True)
        if self.bridge_proc and self.bridge_proc.returncode is None:
            self.bridge_proc.terminate()
            try:
                await asyncio.wait_for(self.bridge_proc.wait(), 3)
            except asyncio.TimeoutError:
                self.bridge_proc.kill()
        for p in list(self.pages):
            await p.sock.close()
        for w in list(self._pending.values()):
            try:
                w.close()
            except Exception:
                pass
        for srv in self.servers or ([self.server] if self.server else []):
            srv.close()
        if self.lan_server is not None:
            self.lan_server.close()
            self.lan_server = None

    # -- the bridge process -----------------------------------------------------------------

    def set_bridge_state(self, state):
        if state != self.bridge_state:
            self.bridge_state = state
            self.broadcast_status()

    # -- sharing on the local network ------------------------------------------------------

    def _load_lan(self) -> bool:
        """Reads the saved switch and key (making a key the first time); True when it was on."""
        try:
            data = json.loads(Path(self.s.lan_file).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        key = data.get("key")
        self.lan_key = key if isinstance(key, str) and LAN_KEY_RE.match(key) else new_lan_key()
        return data.get("on") is True

    def _save_lan(self):
        path = Path(self.s.lan_file)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"on": self.lan_want, "key": self.lan_key}, f)
            os.replace(tmp, path)
        except OSError as exc:
            log.warning("could not save the local-network setting: %s", exc)

    def _drop_lan_pages(self):
        for p in list(self.pages):
            if not p.local:
                asyncio.ensure_future(p.sock.close())

    async def set_lan(self, on, new_key=False):
        """Turn sharing on the local network on or off (and/or make a new key, which
        disconnects every other device). Saved, so it survives a restart."""
        if self._lan_lock is None:
            self._lan_lock = asyncio.Lock()
        async with self._lan_lock:
            if not self.lan_key:
                self._load_lan()
            if new_key:
                self.lan_key = new_lan_key()
                self._drop_lan_pages()
            self.lan_want = bool(on)
            self.lan_error = ""
            if on and self.lan_server is None:
                try:
                    self.lan_server = await asyncio.start_server(
                        lambda r, w: self.handle(r, w, lan=True), "0.0.0.0", self.s.lan_port,
                        limit=MAX_HEAD * 2, reuse_address=True)
                    log.info("sharing on the local network: port %d (%s)",
                             self.s.lan_port, lan_address() or "no network address yet")
                except OSError as exc:
                    self.lan_want = False
                    self.lan_error = f"Could not use port {self.s.lan_port}: {exc.strerror or exc}"
                    log.error("cannot share on the local network: %s", self.lan_error)
            elif not on and self.lan_server is not None:
                self.lan_server.close()
                self.lan_server = None
                self._drop_lan_pages()
                log.info("stopped sharing on the local network")
            self._save_lan()
        self.broadcast_status()

    def lan_status(self):
        on = self.lan_server is not None
        ip = lan_address() if on else ""
        error = self.lan_error
        if on and not ip:
            error = "This device has no local network address. Join a Wi-Fi network."
        return {"on": on, "port": self.s.lan_port, "error": error, "note": lan_firewall_note(self.s.lan_port),
                "url": f"http://{ip}:{self.s.lan_port}/join/{self.lan_key}" if ip else "",
                "viewers": sum(1 for p in self.pages if not p.local)}

    def _lan_key_ok(self, peer_ip, given) -> bool:
        """Checks a key from a link or cookie, allowing each address LAN_MAX_FAILS
        wrong ones per LAN_FAIL_WINDOW (an empty one is not a guess)."""
        if not given:
            return False
        now = time.monotonic()
        fails = [t for t in self._lan_fails.get(peer_ip, ()) if now - t < LAN_FAIL_WINDOW]
        if len(fails) >= LAN_MAX_FAILS:
            self._lan_fails[peer_ip] = fails
            return False
        if self.lan_key and hmac.compare_digest(given.encode("utf-8", "replace"), self.lan_key.encode()):
            return True
        fails.append(now)
        self._lan_fails[peer_ip] = fails
        if len(self._lan_fails) > 256:
            self._lan_fails.pop(next(iter(self._lan_fails)))
        return False

    async def run_bridge(self):
        while not self._stopping:
            if not (os.path.isfile(self.s.bridge) and os.access(self.s.bridge, os.X_OK)):
                log.error("lyricBridge not found at %s (run install.sh, or pass --bridge)", self.s.bridge)
                self.set_bridge_state("missing")
                await asyncio.sleep(10)
                continue
            url = f"ws://127.0.0.1:{self.s.port}/bridge/{self.key}"
            started = time.monotonic()
            try:
                self.bridge_proc = await asyncio.create_subprocess_exec(
                    self.s.bridge, url, self.s.players, stdin=asyncio.subprocess.DEVNULL)
                code = await self.bridge_proc.wait()
            except OSError as exc:
                code = f"could not start: {exc}"
            if self._stopping:
                return
            if time.monotonic() - started > 30:
                self.bridge_failures = 0
            self.bridge_failures += 1
            delay = min(30, 2 ** (self.bridge_failures - 1))
            log.warning("lyricBridge exited (%s); again in %ds", code, delay)
            if self.bridge_failures >= 3:
                self.set_bridge_state("failing")
            await asyncio.sleep(delay)

    async def serve_bridge(self, sock):
        try:
            first = json.loads(await asyncio.wait_for(sock.recv(), 5))
            if not isinstance(first, dict) or first.get("type") != "pid" or \
                    not hmac.compare_digest(str(first.get("key", "")).encode(), f"bridge/{self.key}".encode()):
                # (the bridge sends back the whole path of the URL it was started with)
                return
        except (asyncio.TimeoutError, wsproto.WSClosed, ValueError):
            return
        if self.bridge_sock:
            await self.bridge_sock.close()
        self.bridge_sock = sock
        self.set_bridge_state("ok")
        try:
            while True:
                try:
                    msg = json.loads(await sock.recv())
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue
                if msg.get("type") == "tick":
                    self.on_tick(msg)
                elif msg.get("type") == "cmd_result":
                    self.on_cmd_result(msg)
        except wsproto.WSClosed:
            pass
        finally:
            if self.bridge_sock is sock:
                self.bridge_sock = None
                if not self._stopping:
                    self.set_bridge_state("starting")
                    for seq in list(self.pending):
                        self.on_cmd_result({"seq": seq, "ok": False, "error": "the helper lost the player bridge"})

    def send_bridge(self, obj) -> bool:
        if self.media_source is not None:
            if getattr(self.media_source, "missing", False):
                return False
            try:
                self.media_source.command(obj)
            except Exception as exc:
                log.warning("sending %r to the media source failed (%s: %s)",
                            obj.get("cmd") if isinstance(obj, dict) else obj,
                            type(exc).__name__, exc)
                return False
            return True
        if not self.bridge_sock:
            return False
        self.loop.create_task(self._send_bridge(json.dumps(obj, separators=(",", ":"))))
        return True

    async def _send_bridge(self, text):
        try:
            if self.bridge_sock:
                await self.bridge_sock.send(text)
        except wsproto.WSClosed:
            pass

    # -- state from the bridge ---------------------------------------------------------------

    @staticmethod
    def info_of(tick):
        return tick.get("info") if isinstance(tick.get("info"), dict) else {}

    def key_of(self, tick):
        info = self.info_of(tick)
        artists = info.get("artists") if isinstance(info.get("artists"), list) else []
        return "|".join([str(tick.get("id", "")), str(info.get("title", ""))] + [str(a) for a in artists])

    def on_tick(self, msg):
        old_cover = str(self.info_of(self.tick).get("cover", ""))
        self.tick = msg
        self.tick_at = time.monotonic()
        info = self.info_of(msg)
        cover = str(info.get("cover", ""))
        if cover != old_cover:
            self.cover_serial += 1
            self.cover_file = self.local_cover(cover)
        if msg.get("id"):
            self.recent[str(msg["id"])] = self.song_names()
            while len(self.recent) > 32:
                self.recent.pop(next(iter(self.recent)))
        key = self.key_of(msg)
        if key != self.song_key:
            self.song_key = key
            self.skip = []
            self.offline_retries = 0
            self.lyric_token += 1
            self.lyrics.cancel()
            self.cancel_timer("offline")
            tid = str(msg.get("id", ""))
            self.lyric_view = {"type": "lyrics", "trackId": tid, "status": "getting" if tid else "",
                               "lines": [], "origin": "", "provider": "", "final": not tid}
            self.later("fetch", 0.12, self.start_fetch)
            self.load_offset()
            self.broadcast(self.page_tick())
            self.broadcast(self.lyric_msg())
            return
        dur = int(info.get("length") or 0) // 1_000_000
        if msg.get("id") and abs(dur - self.fetch_dur_ms) > 5000 and self.lyric_view and \
                self.lyric_view["status"] != "found":
            self.later("fetch", 0.12, self.start_fetch)  # some players learn the length a bit later
        self.broadcast(self.page_tick())

    @staticmethod
    def local_cover(cover):
        if not cover.startswith("file://"):
            return ""
        path = urllib.parse.unquote(urllib.parse.urlsplit(cover).path)
        return path if Path(path).suffix.lower() in COVER_TYPES else ""

    def page_tick(self):
        """What a page may know: no file paths, no URLs of local files, no embedded tags."""
        t = self.tick
        if not t.get("id"):
            return json.dumps({"type": "tick", "id": ""})
        info = self.info_of(t)
        cover = str(info.get("cover", ""))
        if self.cover_file:
            cover = f"/cover/{self.cover_token}/{self.cover_serial}"
        elif not re.match(r"^(https://|http://|data:image/)", cover):
            cover = ""
        artists = info.get("artists") if isinstance(info.get("artists"), list) else []
        # The bridge only reports changes, so a page that connects later must get the position of
        # now, not of the last report.
        position = int(info.get("position") or 0)
        length = int(info.get("length") or 0)
        if info.get("status") == "Playing":
            position += int((time.monotonic() - self.tick_at) * 1e9)
            if length > 0:
                position = min(position, length)
        out = {
            "type": "tick",
            "id": str(t.get("id", "")),
            "player": str(t.get("player", "")),
            "info": {
                "status": str(info.get("status", "Stopped")),
                "position": position,
                "length": length,
                "title": str(info.get("title", "")),
                "artist": str(info.get("artist", "")),
                "artists": [str(a) for a in artists],
                "album": str(info.get("album", "")),
                "cover": cover,
            },
        }
        # ensure_ascii=True: provider text may hold lone surrogates ("\ud800"), which
        # would raise UnicodeEncodeError when the page writer encodes this as UTF-8.
        return json.dumps(out, ensure_ascii=True, separators=(",", ":"))

    # -- lyrics -----------------------------------------------------------------------------

    def start_fetch(self, force=False):
        self.cancel_timer("offline")
        tick = self.tick
        info = self.info_of(tick)
        if not tick.get("id") or not info.get("title"):
            self.lyrics.cancel()
            return
        self.lyric_token += 1
        token = self.lyric_token
        tid = str(tick["id"])
        self.fetch_dur_ms = int(info.get("length") or 0) // 1_000_000
        if not self.lyric_view or not self.lyric_view["lines"]:
            self.lyric_view = dict(self.lyric_view or {}, type="lyrics", trackId=tid, status="getting", lines=[],
                                   final=False)
            self.broadcast(self.lyric_msg())

        def emit(msg):  # worker thread
            self.loop.call_soon_threadsafe(self.on_lyrics, token, tid, msg)

        self.lyrics.start(dict(info), emit, force=force, skip=self.skip)

    def on_lyrics(self, token, tid, msg):
        if token != self.lyric_token or tid != str(self.tick.get("id", "")):
            return
        view = self.lyric_view
        if msg.get("status") == "found" and isinstance(msg.get("lines"), list):
            view.update(status="found", lines=msg["lines"], origin=str(msg.get("origin", "")),
                        provider=str(msg.get("provider", "")))
            if msg.get("final") and view["provider"] in self.skip:
                self.skip = []  # been through all of them: start over next time
            if isinstance(msg.get("offsetMs"), int) and self.offset_by_user != tid:
                self.offset = {"trackId": tid, "ms": msg["offsetMs"]}
                self.broadcast(self.offset_msg())
        elif not view["lines"]:
            view["status"] = "offline" if msg.get("status") == "offline" else "missing"
        view["final"] = bool(msg.get("final"))
        if view["final"] and msg.get("status") == "offline":
            self.later("offline", min(60, 5 * 2 ** self.offline_retries), self.start_fetch)
            self.offline_retries += 1
        elif view["final"]:
            self.offline_retries = 0
        self.broadcast(self.lyric_msg())

    def lyric_msg(self):
        # ensure_ascii=True as in page_tick: lyrics may hold lone surrogates.
        return json.dumps(self.lyric_view or {"type": "lyrics", "trackId": "", "status": "", "lines": [],
                                              "final": True}, ensure_ascii=True, separators=(",", ":"))

    def retry(self):
        if not self.tick.get("id"):
            return
        view = self.lyric_view or {}
        if view.get("lines") and view.get("provider") and view["provider"] not in self.skip:
            self.skip.append(view["provider"])
        self.start_fetch(force=True)

    # -- per-song timing --------------------------------------------------------------------

    def offset_msg(self):
        return json.dumps(dict(self.offset, type="offset"))

    def song_names(self):
        info = self.info_of(self.tick)
        artist = str(info.get("artist") or ", ".join(str(a) for a in info.get("artists") or []))
        return artist, str(info.get("title", ""))

    def load_offset(self):
        tid = str(self.tick.get("id", ""))
        artist, title = self.song_names()
        self.offset = {"trackId": tid, "ms": 0}
        self.offset_by_user = ""
        if not tid or not title:
            self.broadcast(self.offset_msg())
            return

        async def run():
            try:
                ms = await self.loop.run_in_executor(None, self.lyrics.get_offset, artist, title)
            except Exception as exc:
                log.warning("could not read the saved timing: %s", exc)
                ms = 0
            # Not if a page changed the timing while this was being read.
            if str(self.tick.get("id", "")) == tid and self.offset["trackId"] == tid and self.offset_by_user != tid:
                self.offset = {"trackId": tid, "ms": ms}
                self.broadcast(self.offset_msg())
        self.loop.create_task(run())

    def set_offset(self, track_id, ms):
        # A page saves a little after the last change, so the song may have moved on by then:
        # the save still belongs to the song it was made for.
        names = self.recent.get(track_id)
        if not names or not names[1]:
            return
        artist, title = names
        ms = max(-OFFSET_LIMIT_MS, min(OFFSET_LIMIT_MS, ms))
        if track_id == str(self.tick.get("id", "")):
            self.offset_by_user = track_id
            self.offset = {"trackId": track_id, "ms": ms}
            self.broadcast(self.offset_msg())

        async def run():
            try:
                await self.loop.run_in_executor(None, self.lyrics.set_offset, artist, title, ms)
            except Exception as exc:
                log.warning("could not save the timing: %s", exc)
        self.loop.create_task(run())

    # -- commands from pages -----------------------------------------------------------------

    def on_page_message(self, page, text):
        try:
            msg = json.loads(text)
        except ValueError:
            return
        if not isinstance(msg, dict):
            return
        cmd = msg.get("cmd")
        if cmd in PAGE_COMMANDS:
            self.page_command(page, cmd, msg)
        elif cmd == "retry":
            self.retry()
        elif cmd == "offset":
            ms = msg.get("ms")
            if isinstance(ms, int) and not isinstance(ms, bool) and isinstance(msg.get("trackId"), str):
                self.set_offset(msg["trackId"], ms)
        elif cmd == "sync":
            self.send_state(page)
        elif cmd == "lan" and page.local:
            on = msg.get("on")
            if isinstance(on, bool) or msg.get("newKey") is True:
                self.loop.create_task(self.set_lan(self.lan_want if on is None else on,
                                                   new_key=msg.get("newKey") is True))
            else:
                page.push(self.status_msg(page))   # just asking: the address may have changed

    def page_command(self, page, cmd, msg):
        seq = msg.get("seq")
        seq = seq if isinstance(seq, str) and SEQ_RE.match(seq) else ""
        player = str(self.tick.get("player", ""))
        want = msg.get("player")
        if not self.tick.get("id") or not PLAYER_NAME_RE.match(player) or (want is not None and want != player):
            page.push(json.dumps({"type": "cmd_result", "action": cmd, "seq": seq, "ok": False,
                                  "error": "the player is gone"}))
            return
        pos = 0
        if cmd == "seek":
            raw = msg.get("posMs")
            if not isinstance(raw, (int, float)) or isinstance(raw, bool) or raw != raw:
                return
            length_ms = int(self.info_of(self.tick).get("length") or 0) // 1_000_000
            pos = int(max(0, min(raw, length_ms if length_ms > 0 else 24 * 3600 * 1000)))
        self.seq += 1
        bseq = str(self.seq)
        self.pending[bseq] = (page, seq, cmd)
        while len(self.pending) > 64:
            self.pending.pop(next(iter(self.pending)))
        # Built here from checked values only: the bridge's JSON reader is minimal.
        if not self.send_bridge({"cmd": cmd, "player": player, "posMs": pos, "seq": bseq}):
            self.on_cmd_result({"seq": bseq, "ok": False, "error": "the player bridge is not running"})

    def on_cmd_result(self, msg):
        entry = self.pending.pop(str(msg.get("seq", "")), None)
        if not entry:
            return
        page, seq, action = entry
        if page in self.pages:
            page.push(json.dumps({"type": "cmd_result", "action": action, "seq": seq, "ok": bool(msg.get("ok")),
                                  "error": str(msg.get("error", ""))[:200]}))

    # -- pages ------------------------------------------------------------------------------

    def status_msg(self, page=None):
        msg = {"type": "status", "bridge": self.bridge_state}
        if page is not None and page.local:
            msg["lan"] = self.lan_status()   # the link is the key: only for this device's own pages
        return json.dumps(msg)

    def broadcast_status(self):
        for p in list(self.pages):
            p.push(self.status_msg(p))

    def send_state(self, page):
        page.push(self.status_msg(page))
        page.push(self.page_tick())
        page.push(self.lyric_msg())
        page.push(self.offset_msg())

    def broadcast(self, text):
        for p in list(self.pages):
            p.push(text)

    async def serve_page(self, page):
        self.pages.add(page)
        writer = self.loop.create_task(page.writer())
        pinger = self.loop.create_task(page.pinger())
        page.push(json.dumps({"type": "hello", "app": "lovelylyrics", "version": VERSION, "protocol": PROTOCOL}))
        self.send_state(page)
        if not page.local:
            self.broadcast_status()   # the viewer count on this device's own pages
        try:
            while not page.sock.closed:
                text = await page.sock.recv()
                if page.allow():
                    self.on_page_message(page, text)
                elif page.strikes > 100:
                    break
        except wsproto.WSClosed:
            pass
        finally:
            self.pages.discard(page)
            await page.sock.close()
            writer.cancel()
            pinger.cancel()
            if not page.local and not self._stopping:
                self.broadcast_status()

    # -- timers -----------------------------------------------------------------------------

    def later(self, name, delay, fn):
        self.cancel_timer(name)
        self._timers[name] = self.loop.call_later(delay, fn)

    def cancel_timer(self, name):
        t = self._timers.pop(name, None)
        if t:
            t.cancel()

    # -- connections ------------------------------------------------------------------------

    async def handle(self, reader, writer, lan=False):
        # Cap connections that have not finished their request head: a new one
        # past the cap closes the oldest pending one (a silent flood then only
        # ever strands itself, never a real page).
        token = object()
        self._pending[token] = writer
        while len(self._pending) > MAX_PENDING:
            oldest = next(iter(self._pending))
            if oldest is token:
                break
            evicted = self._pending.pop(oldest, None)
            if evicted is not None and evicted is not writer:
                try:
                    evicted.close()
                except Exception:
                    pass
        try:
            if lan:
                await self._handle_lan(reader, writer, token)
            else:
                await self._handle(reader, writer, token)
        except Exception:
            log.exception("request failed")
        finally:
            self._pending.pop(token, None)
            try:
                writer.close()
            except Exception:
                pass

    async def _handle(self, reader, writer, token=None):
        req = await read_request(reader)
        self._pending.pop(token, None)  # the head is finished (or given up on) either way
        if not req:
            if not writer.is_closing():
                writer.write(response(400, b"bad request\n"))
            return
        # DNS rebinding: a page from evil.example resolved to 127.0.0.1 still says Host: evil.example.
        if req.header("host").lower() not in self.s.hosts:
            writer.write(response(403, b"wrong host\n"))
            return
        path = req.path
        if path == "/ws":
            await self.upgrade_page(req, reader, writer)
        elif path.startswith("/bridge/"):
            if self.media_source is not None:
                writer.write(response(404, b"not found\n"))  # in-process source: no bridge endpoint
            else:
                await self.upgrade_bridge(req, reader, writer)
        elif path.startswith("/cover/"):
            writer.write(self.cover_response(req))
        else:
            writer.write(self.static_response(req))
        try:
            await asyncio.wait_for(writer.drain(), 10)
        except (asyncio.TimeoutError, ConnectionError):
            pass

    async def _handle_lan(self, reader, writer, token=None):
        """A request on the local-network listener: another device on this Wi-Fi."""
        peer = writer.get_extra_info("peername")
        if self.lan_server is None or not peer or not lan_peer_ok(peer[0]):
            self._pending.pop(token, None)
            return  # sharing is off, or someone from outside the local network: just close
        req = await read_request(reader)
        self._pending.pop(token, None)
        if not req:
            if not writer.is_closing():
                writer.write(response(400, b"bad request\n"))
            return
        host = req.header("host").lower()
        if not lan_host_ok(host, self.s.lan_port):
            writer.write(response(403, b"wrong host: open the address shown in lovelylyrics\n"))
            return
        path = req.path
        if path.startswith("/join/"):
            if req.method not in ("GET", "HEAD"):
                writer.write(response(405, b"method not allowed\n", extra={"Allow": "GET, HEAD"}))
            elif self._lan_key_ok(peer[0], path[len("/join/"):]):
                writer.write(response(303, b"", extra={
                    "Location": "/", "Cache-Control": "no-store",
                    "Set-Cookie": f"{LAN_COOKIE}={self.lan_key}; Path=/; Max-Age=31536000; HttpOnly; SameSite=Lax"}))
            else:
                writer.write(response(403, LAN_REFUSED_HTML, "text/html; charset=utf-8"))
        elif not self._lan_key_ok(peer[0], cookie_value(req, LAN_COOKIE)):
            writer.write(response(403, LAN_REFUSED_HTML, "text/html; charset=utf-8"))
        elif path == "/ws":
            await self.upgrade_lan_page(req, reader, writer, host)
        elif path.startswith("/cover/"):
            writer.write(self.cover_response(req))
        elif path.startswith("/bridge/"):
            writer.write(response(404, b"not found\n"))
        else:
            writer.write(self.static_response(req, host))
        try:
            await asyncio.wait_for(writer.drain(), 10)
        except (asyncio.TimeoutError, ConnectionError):
            pass

    async def upgrade_lan_page(self, req, reader, writer, host):
        err = self.handshake_error(req)
        if err:
            writer.write(response(err, b"websocket only\n"))
            return
        origin = req.header("origin")
        if origin != f"http://{host}":
            log.warning("refused a local-network page from origin %r", origin[:100])
            writer.write(response(403, b"origin not allowed\n"))
            return
        if len(self.pages) >= MAX_PAGES:
            writer.write(response(503, b"too many pages\n"))
            return
        self.accept(req, writer)
        await writer.drain()
        await self.serve_page(Page(wsproto.WebSocket(reader, writer, PAGE_MAX_MESSAGE, idle_timeout=600),
                                   origin, local=False))

    def handshake_error(self, req):
        if req.method != "GET":
            return 405
        if req.header("upgrade").lower() != "websocket" or \
                "upgrade" not in [t.strip().lower() for t in req.header("connection").split(",")]:
            return 426
        if req.header("sec-websocket-version") != "13" or not wsproto.valid_client_key(req.header("sec-websocket-key")):
            return 400
        return 0

    def accept(self, req, writer):
        writer.write(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                      f"Sec-WebSocket-Accept: {wsproto.accept_key(req.header('sec-websocket-key'))}\r\n"
                      f"X-Lovelylyrics: {VERSION}\r\n\r\n")
                     .encode("ascii"))

    def same_user(self, writer, req=None) -> bool:
        peer = writer.get_extra_info("peername")
        if not peer or peer[0] not in ("127.0.0.1", "::1"):
            return False
        if self.android_token:
            # Android: no /proc/net/tcp to ask who owns the socket, so the
            # per-launch token the app plants as this WebView's cookie is the
            # proof instead (other apps cannot read those cookies). Without
            # LYL_ANDROID_TOKEN this branch never runs and the check below
            # is exactly the desktop one.
            if req is None:
                return False
            value = cookie_value(req, "lyl_token")
            return bool(value) and hmac.compare_digest(value.encode("utf-8", "replace"),
                                                       self.android_token.encode())
        return peer_is_same_user(peer[0], peer[1], self.s.port)

    async def upgrade_page(self, req, reader, writer):
        if not self.same_user(writer, req):
            writer.write(response(403, b"other user\n"))
            return
        err = self.handshake_error(req)
        if err:
            writer.write(response(err, b"websocket only\n"))
            return
        origin = req.header("origin")
        if origin not in self.s.origins:
            log.warning("refused a page from origin %r", origin[:100])
            writer.write(response(403, b"origin not allowed\n"))
            return
        if len(self.pages) >= MAX_PAGES:
            writer.write(response(503, b"too many pages\n"))
            return
        self.accept(req, writer)
        await writer.drain()
        await self.serve_page(Page(wsproto.WebSocket(reader, writer, PAGE_MAX_MESSAGE, idle_timeout=600), origin))

    async def upgrade_bridge(self, req, reader, writer):
        given = req.path[len("/bridge/"):]
        # The bridge is a program, not a browser: anything with an Origin is a web page trying.
        if req.header("origin") or not hmac.compare_digest(given.encode(), self.key.encode()) or \
                not self.same_user(writer, req):
            writer.write(response(403, b"forbidden\n"))
            return
        err = self.handshake_error(req)
        if err:
            writer.write(response(err, b"websocket only\n"))
            return
        self.accept(req, writer)
        await writer.drain()
        await self.serve_bridge(wsproto.WebSocket(reader, writer, BRIDGE_MAX_MESSAGE, idle_timeout=10 ** 9))

    def cover_response(self, req):
        parts = req.path.split("/")
        if req.method not in ("GET", "HEAD") or len(parts) != 4 or \
                not hmac.compare_digest(parts[2].encode(), self.cover_token.encode()) or not self.cover_file:
            return response(404, b"not found\n")
        path = Path(self.cover_file)
        try:
            st = path.stat()
            if not path.is_file() or st.st_size > COVER_MAX_BYTES:
                return response(404, b"not found\n")
            body = path.read_bytes()
        except OSError:
            return response(404, b"not found\n")
        extra = {"Cache-Control": "private, max-age=3600", "Cross-Origin-Resource-Policy": "cross-origin"}
        origin = req.header("origin")
        if origin in self.s.origins:
            extra.update({"Access-Control-Allow-Origin": origin, "Vary": "Origin"})
        return response(200, b"" if req.method == "HEAD" else body, COVER_TYPES[path.suffix.lower()], extra)

    def csp(self, lan_host=None):
        p = self.s.port
        connect = f"ws://{lan_host}" if lan_host else f"ws://127.0.0.1:{p} ws://localhost:{p}"
        return ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' https: http: data: blob:; "
                f"connect-src 'self' {connect}; font-src 'self'; object-src 'none'; "
                "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")

    def static_response(self, req, lan_host=None):
        if req.method not in ("GET", "HEAD"):
            return response(405, b"method not allowed\n", extra={"Allow": "GET, HEAD"})
        f = self.static.get(req.path)
        if f is None and time.monotonic() - self._static_at >= STATIC_RESCAN_INTERVAL:
            self.scan_static()  # files added while running (development); at most every few seconds
            f = self.static.get(req.path)
        if f is None:
            return response(404, b"not found\n")
        status, span = 200, None
        try:
            size = f.stat().st_size
            span = byte_range(req.header("range"), size)
            if span == "bad":
                return response(416, b"range not satisfiable\n", extra={"Content-Range": f"bytes */{size}"})
            with f.open("rb") as fh:
                if span:
                    fh.seek(span[0])
                    body = fh.read(span[1] - span[0] + 1)
                    status = 206
                else:
                    body = fh.read()
        except OSError:
            return response(404, b"not found\n")
        ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json", "image/svg+xml"):
            ctype += "; charset=utf-8"
        if f.suffix == ".js" or f.suffix == ".mjs":
            ctype = "text/javascript; charset=utf-8"
        extra = {"Content-Security-Policy": self.csp(lan_host), "X-Frame-Options": "DENY", "Accept-Ranges": "bytes"}
        if span:
            extra["Content-Range"] = f"bytes {span[0]}-{span[1]}/{size}"
        return response(status, b"" if req.method == "HEAD" else body, ctype, extra)


async def amain(settings):
    helper = Helper(settings)
    try:
        await helper.start()
    except OSError as exc:
        log.error("cannot listen on 127.0.0.1:%d / [::1]:%d: %s", settings.port, settings.port, exc)
        return 1
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError, ValueError):
            pass  # e.g. Windows: the service manager ends the process directly
    await stop.wait()
    await helper.stop()
    return 0


def main(argv=None):
    settings = load_settings(argv)
    return asyncio.run(amain(settings))


if __name__ == "__main__":
    sys.exit(main())
