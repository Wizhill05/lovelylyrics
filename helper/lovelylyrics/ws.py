"""Minimal RFC 6455 WebSocket server side on asyncio streams (stdlib only).

Only what the helper needs: text messages, ping/pong, close, fragmented messages, size limits.
Client frames must be masked (RFC 6455 5.1); unmasked ones end the connection.
"""
import asyncio
import time
import base64
import hashlib
import struct

GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class WSClosed(Exception):
    pass


def accept_key(key: str) -> str:
    return base64.b64encode(hashlib.sha1(key.encode("ascii") + GUID).digest()).decode("ascii")


def valid_client_key(key: str) -> bool:
    try:
        return len(base64.b64decode(key, validate=True)) == 16
    except Exception:
        return False


def frame(opcode: int, payload: bytes) -> bytes:
    n = len(payload)
    if n < 126:
        hdr = struct.pack("!BB", 0x80 | opcode, n)
    elif n <= 0xFFFF:
        hdr = struct.pack("!BBH", 0x80 | opcode, 126, n)
    else:
        hdr = struct.pack("!BBQ", 0x80 | opcode, 127, n)
    return hdr + payload


def _unmask(data: bytes, mask: bytes) -> bytes:
    n = len(data)
    if not n:
        return b""
    key = (mask * (n // 4 + 1))[:n]
    return (int.from_bytes(data, "big") ^ int.from_bytes(key, "big")).to_bytes(n, "big")


class WebSocket:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, max_message: int,
                 idle_timeout: float = 120.0):
        self.reader = reader
        self.writer = writer
        self.max_message = max_message
        self.idle_timeout = idle_timeout
        self.closed = False
        self._send_lock = asyncio.Lock()

    async def _exact(self, n: int) -> bytes:
        try:
            return await self.reader.readexactly(n)
        except (asyncio.IncompleteReadError, ConnectionError) as exc:
            raise WSClosed() from exc

    async def recv(self) -> str:
        """The next text message. Raises WSClosed when the connection is over."""
        parts, size, kind = [], 0, None
        frames = 0        # data frames in the message being assembled
        controls, window = 0, time.monotonic()  # ping/pong frames in the last 10 s
        while True:
            try:
                hdr = await asyncio.wait_for(self._exact(2), self.idle_timeout)
            except asyncio.TimeoutError as exc:
                raise WSClosed() from exc
            fin, opcode = hdr[0] & 0x80, hdr[0] & 0x0F
            if hdr[0] & 0x70:
                await self.close(1002)
                raise WSClosed()
            if not hdr[1] & 0x80:
                await self.close(1002)  # clients must mask
                raise WSClosed()
            n = hdr[1] & 0x7F
            if n == 126:
                n = struct.unpack("!H", await self._exact(2))[0]
            elif n == 127:
                n = struct.unpack("!Q", await self._exact(8))[0]
            if opcode >= 0x8 and (n > 125 or not fin):
                await self.close(1002)
                raise WSClosed()
            if opcode < 0x8 and size + n > self.max_message:
                await self.close(1009)
                raise WSClosed()
            mask = await self._exact(4)
            data = _unmask(await self._exact(n), mask) if n else b""
            if opcode == 0x8:
                await self.close(1000)
                raise WSClosed()
            if opcode == 0x9:
                if time.monotonic() - window > 10:
                    controls, window = 0, time.monotonic()
                controls += 1
                if controls > 64:  # a flood; the pongs to our minute pings are far below this
                    await self.close(1008)
                    raise WSClosed()
                await self._send(0xA, data)
                continue
            if opcode == 0xA:
                if time.monotonic() - window > 10:
                    controls, window = 0, time.monotonic()
                controls += 1
                if controls > 64:  # a flood; the pongs to our minute pings are far below this
                    await self.close(1008)
                    raise WSClosed()
                continue
            if opcode in (0x1, 0x2):
                if kind is not None:
                    await self.close(1002)
                    raise WSClosed()
                kind = opcode
            elif opcode != 0x0 or kind is None:
                await self.close(1002)
                raise WSClosed()
            frames += 1
            if frames > 1024:  # many empty continuations must not grow parts forever
                await self.close(1009)
                raise WSClosed()
            parts.append(data)
            size += n
            if fin:
                if kind != 0x1:
                    parts, size, kind = [], 0, None  # binary messages are ignored
                    continue
                try:
                    return b"".join(parts).decode("utf-8")
                except UnicodeDecodeError as exc:
                    await self.close(1007)
                    raise WSClosed() from exc

    async def _send(self, opcode: int, payload: bytes):
        if self.closed and opcode != 0x8:
            raise WSClosed()
        async with self._send_lock:
            try:
                self.writer.write(frame(opcode, payload))
                await asyncio.wait_for(self.writer.drain(), 10)
            except (ConnectionError, asyncio.TimeoutError, RuntimeError) as exc:
                self.closed = True
                raise WSClosed() from exc

    async def send(self, text: str):
        await self._send(0x1, text.encode("utf-8"))

    async def ping(self, payload: bytes = b""):
        await self._send(0x9, payload)

    async def close(self, code: int = 1000):
        if self.closed:
            return
        try:
            await self._send(0x8, struct.pack("!H", code))
        except WSClosed:
            pass
        self.closed = True
        try:
            self.writer.close()
        except Exception:
            pass
