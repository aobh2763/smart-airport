"""
gateway/ws.py -- HTTP/1.1 minimal + WebSocket (RFC 6455) côté serveur, bibliothèque standard seule.

Pourquoi pas une dépendance (websockets, aiohttp) : le projet doit tourner sur une machine de
salle sans installation ; le sous-ensemble utile tient en ~150 lignes :
  * requête HTTP : ligne de requête + en-têtes (pas de corps chunked) ;
  * poignée de main WebSocket : Sec-WebSocket-Accept = base64(SHA1(clé + GUID)) ;
  * trames : texte, continuation, ping/pong, close ; masque client obligatoire ; 1 Mo maximum.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import struct
from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple
from urllib.parse import parse_qs, urlsplit

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_PAYLOAD = 1 << 20


@dataclass
class Request:
    method: str
    path: str
    query: Dict[str, str]
    headers: Dict[str, str]
    body: bytes = b""

    @property
    def is_websocket(self) -> bool:
        return (self.headers.get("upgrade", "").lower() == "websocket"
                and "sec-websocket-key" in self.headers)


async def read_request(reader: asyncio.StreamReader) -> Optional[Request]:
    try:
        head = await reader.readuntil(b"\r\n\r\n")
    except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError):
        return None
    lines = head.decode("latin-1").split("\r\n")
    try:
        method, target, _ = lines[0].split(" ", 2)
    except ValueError:
        return None
    headers = {}
    for ln in lines[1:]:
        if ":" in ln:
            k, v = ln.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    parts = urlsplit(target)
    query = {k: v[-1] for k, v in parse_qs(parts.query).items()}
    body = b""
    n = int(headers.get("content-length", "0") or 0)
    if 0 < n <= MAX_PAYLOAD:
        body = await reader.readexactly(n)
    return Request(method.upper(), parts.path, query, headers, body)


def http_response(status: int, payload, content_type: str = "application/json; charset=utf-8") -> bytes:
    reason = {200: "OK", 204: "No Content", 400: "Bad Request", 404: "Not Found",
              405: "Method Not Allowed", 503: "Service Unavailable"}.get(status, "OK")
    if isinstance(payload, (dict, list)):
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    elif isinstance(payload, str):
        body = payload.encode("utf-8")
    else:
        body = payload or b""
    head = (f"HTTP/1.1 {status} {reason}\r\nContent-Type: {content_type}\r\n"
            f"Content-Length: {len(body)}\r\nAccess-Control-Allow-Origin: *\r\n"
            "Access-Control-Allow-Methods: GET, POST, OPTIONS\r\n"
            "Access-Control-Allow-Headers: Content-Type\r\nCache-Control: no-store\r\n"
            "Connection: close\r\n\r\n")
    return head.encode("latin-1") + body


def handshake(req: Request) -> bytes:
    accept = base64.b64encode(hashlib.sha1((req.headers["sec-websocket-key"] + GUID).encode()).digest()).decode()
    return ("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept}\r\n\r\n").encode("latin-1")


def frame(payload: bytes, opcode: int = 0x1) -> bytes:
    """Trame serveur -> client (jamais masquée)."""
    n = len(payload)
    if n < 126:
        head = struct.pack("!BB", 0x80 | opcode, n)
    elif n < 1 << 16:
        head = struct.pack("!BBH", 0x80 | opcode, 126, n)
    else:
        head = struct.pack("!BBQ", 0x80 | opcode, 127, n)
    return head + payload


async def read_frame(reader: asyncio.StreamReader) -> Tuple[int, bytes]:
    """Lit un MESSAGE complet (réassemble les fragments). Renvoie (opcode, données)."""
    data, first_op = b"", None
    while True:
        b1, b2 = await reader.readexactly(2)
        fin, opcode = b1 & 0x80, b1 & 0x0F
        masked, n = b2 & 0x80, b2 & 0x7F
        if n == 126:
            (n,) = struct.unpack("!H", await reader.readexactly(2))
        elif n == 127:
            (n,) = struct.unpack("!Q", await reader.readexactly(8))
        if n > MAX_PAYLOAD:
            raise ValueError("trame trop grande")
        mask = await reader.readexactly(4) if masked else b"\0\0\0\0"
        raw = await reader.readexactly(n)
        chunk = bytes(c ^ mask[i % 4] for i, c in enumerate(raw)) if masked else raw
        if opcode >= 0x8:                          # trame de contrôle : jamais fragmentée
            return opcode, chunk
        if first_op is None:
            first_op = opcode
        data += chunk
        if fin:
            return first_op, data
