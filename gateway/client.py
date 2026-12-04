"""
gateway/client.py -- Client WebSocket minimal (bibliothèque standard) pour les tests et le débogage.

    python -m gateway.client                 # affiche les messages reçus pendant 5 s
    python -m gateway.client --send '{"kind":"set_policy","policy":"AI"}'
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import socket
import struct
import time
from typing import Optional


class WSClient:
    def __init__(self, host: str = "127.0.0.1", port: int = 8765, timeout: float = 5.0) -> None:
        self.sock = socket.create_connection((host, port), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f"GET / HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\n"
                           f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                           "Sec-WebSocket-Version: 13\r\n\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.sock.recv(1)
            if not chunk:
                raise ConnectionError("poignée de main refusée")
            head += chunk
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise ConnectionError(head.decode(errors="replace"))
        self._buf = b""

    def _read(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("connexion fermée")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def recv(self) -> Optional[dict]:
        b1, b2 = self._read(2)
        n = b2 & 0x7F
        if n == 126:
            (n,) = struct.unpack("!H", self._read(2))
        elif n == 127:
            (n,) = struct.unpack("!Q", self._read(8))
        payload = self._read(n)
        if b1 & 0x0F == 0x8:
            raise ConnectionError("fermé par le serveur")
        return json.loads(payload.decode("utf-8"))

    def send(self, obj: dict) -> None:
        payload = json.dumps(obj).encode()
        mask = os.urandom(4)
        n = len(payload)
        head = struct.pack("!B", 0x81)
        if n < 126:
            head += struct.pack("!B", 0x80 | n)
        elif n < 1 << 16:
            head += struct.pack("!BH", 0x80 | 126, n)
        else:
            head += struct.pack("!BQ", 0x80 | 127, n)
        self.sock.sendall(head + mask + bytes(c ^ mask[i % 4] for i, c in enumerate(payload)))

    def close(self) -> None:
        try:
            self.sock.sendall(b"\x88\x80" + os.urandom(4))
        except OSError:
            pass
        self.sock.close()


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--seconds", type=float, default=5.0)
    ap.add_argument("--send", default=None, help="commande JSON à envoyer")
    args = ap.parse_args(argv)
    c = WSClient(port=args.port)
    if args.send:
        c.send({**json.loads(args.send), "req": 1})
    end = time.time() + args.seconds
    counts = {}
    while time.time() < end:
        m = c.recv()
        counts[m["kind"]] = counts.get(m["kind"], 0) + 1
        if m["kind"] != "snapshot":
            print(json.dumps(m, ensure_ascii=False)[:200])
    print("reçu :", counts)
    c.close()


if __name__ == "__main__":
    main()
