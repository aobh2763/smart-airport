"""
net/bus.py -- Bus de messages TCP : un JSON par ligne, enveloppe du SPEC.

Enveloppe (contrat figé) :  {"id":int, "type":str, "src":"A|B|C|D|E", "ts":float, "data":{...}}
Ports : A 9001, B 9002, C 9003, D 9004, E 9005.

Choix d'implémentation (le SPEC ne les fixe pas) :
  * ts = horloge murale réelle (time.time(), secondes epoch), pas le temps de simulation ;
    le temps sim éventuel voyage dans data["sim_t"].
  * id = 1_000_000 * rang_du_nœud + compteur local -> uniques entre processus (A=1, B=2...).
  * Un thread d'écoute par nœud + un thread lecteur par connexion entrante ; les handlers
    sont appelés dans le thread lecteur (ils doivent être courts ou déléguer à une file).
  * Envoi : une connexion sortante persistante par destinataire ; si elle est coupée ou
    refusée, reconnexion avec attente croissante puis renvoi (livraison « au moins une
    fois » : un message peut être dupliqué, jamais réordonné sur une même connexion).
  * Journal optionnel (JSONL) de chaque envoi/réception pour reconstituer la chronologie.
"""
from __future__ import annotations

import itertools
import json
import os
import socket
import threading
import time
from typing import Callable, Dict, Iterable, Optional

HOST = "127.0.0.1"
PORTS: Dict[str, int] = {"A": 9001, "B": 9002, "C": 9003, "D": 9004, "E": 9005}
NODES = tuple(PORTS)

TYPES = (
    "FLIGHT_DELAY", "MAINTENANCE_ALERT", "STAND_UNAVAILABLE", "VEHICLE_BREAKDOWN",
    "JOB_STARTED", "JOB_COMPLETED", "JOB_LATE", "SAFETY_ALERT", "PREDICT_REQUEST",
    "RISK_UPDATED", "RESOURCE_REQUEST", "RESOURCE_GRANTED", "DISPATCH_ORDER",
    "DISPATCH_DECISION", "FLIGHT_DEPARTED", "FLIGHT_MISSED",
)

_counters: Dict[str, "itertools.count"] = {}
_counter_lock = threading.Lock()


def _next_id(src: str) -> int:
    with _counter_lock:
        c = _counters.setdefault(src, itertools.count(1))
        return (ord(src) - ord("A") + 1) * 1_000_000 + next(c)


def make_msg(type: str, src: str, data: Optional[dict] = None,
             ts: Optional[float] = None, id: Optional[int] = None) -> dict:
    """Construit une enveloppe valide."""
    msg = {"id": _next_id(src) if id is None else id, "type": type, "src": src,
           "ts": time.time() if ts is None else ts, "data": data if data is not None else {}}
    validate(msg)
    return msg


def validate(msg: dict) -> None:
    """Lève ValueError si l'enveloppe ne respecte pas le SPEC."""
    if not isinstance(msg, dict):
        raise ValueError("enveloppe : objet JSON attendu")
    for k, t in (("id", int), ("type", str), ("src", str), ("ts", (int, float)), ("data", dict)):
        if k not in msg or not isinstance(msg[k], t) or isinstance(msg[k], bool):
            raise ValueError(f"enveloppe : champ '{k}' absent ou de mauvais type")
    if msg["type"] not in TYPES:
        raise ValueError(f"type inconnu : {msg['type']}")
    if msg["src"] not in NODES:
        raise ValueError(f"src inconnue : {msg['src']}")


def origin_of(msg: dict) -> dict:
    """Événement d'origine d'une chaîne de messages : si le message en porte déjà un
    (data["origin"]), on le propage ; sinon le message lui-même est l'origine.
    Sert à mesurer « événement -> décision » de bout en bout."""
    o = msg["data"].get("origin")
    return o if o else {"id": msg["id"], "type": msg["type"], "ts": msg["ts"]}


def encode(msg: dict) -> bytes:
    return (json.dumps(msg, separators=(",", ":")) + "\n").encode("utf-8")


def decode(line: bytes) -> dict:
    msg = json.loads(line.decode("utf-8"))
    validate(msg)
    return msg


class BusNode:
    """Un nœud du bus : serveur d'écoute + clients sortants avec reconnexion."""

    def __init__(self, name: str, host: str = HOST, ports: Optional[Dict[str, int]] = None,
                 log_dir: Optional[str] = None):
        self.name = name
        self.host = host
        self.ports = dict(ports or PORTS)
        self.handlers: Dict[str, Callable[[dict], None]] = {}
        self._srv: Optional[socket.socket] = None
        self._out: Dict[str, socket.socket] = {}
        self._out_locks: Dict[str, threading.Lock] = {n: threading.Lock() for n in self.ports}
        self._readers = []
        self._running = threading.Event()
        self._conns = []
        self._log_f = None
        self._log_lock = threading.Lock()
        if log_dir:
            os.makedirs(log_dir, exist_ok=True)
            self._log_f = open(os.path.join(log_dir, f"node_{name}.jsonl"), "w",
                               buffering=1, encoding="utf-8")
        # compteurs
        self.sent = self.received = self.bad_lines = self.reconnects = self.send_failures = 0

    # -- journal ------------------------------------------------------------
    def log(self, kind: str, **fields) -> None:
        if self._log_f is None:
            return
        rec = {"ts": time.time(), "node": self.name, "kind": kind, **fields}
        with self._log_lock:
            self._log_f.write(json.dumps(rec, separators=(",", ":")) + "\n")

    # -- réception ----------------------------------------------------------
    def on(self, type: str, fn: Callable[[dict], None]) -> None:
        """Enregistre un handler pour un type ; '*' = tous les types sans handler dédié."""
        self.handlers[type] = fn

    def start(self) -> "BusNode":
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((self.host, self.ports[self.name]))
        s.listen(16)
        self._srv = s
        self._running.set()
        threading.Thread(target=self._accept_loop, name=f"{self.name}-accept", daemon=True).start()
        return self

    def _accept_loop(self) -> None:
        while self._running.is_set():
            try:
                conn, _ = self._srv.accept()
            except OSError:
                return
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self._conns.append(conn)
            threading.Thread(target=self._reader, args=(conn,), daemon=True,
                             name=f"{self.name}-reader").start()

    def _reader(self, conn: socket.socket) -> None:
        f = conn.makefile("rb")
        try:
            for line in f:                       # une ligne = un message (framing)
                if not line.strip():
                    continue
                try:
                    msg = decode(line)
                except (ValueError, UnicodeDecodeError):
                    self.bad_lines += 1          # ligne invalide : ignorée, la connexion continue
                    continue
                self.received += 1
                self.log("recv", id=msg["id"], type=msg["type"], peer=msg["src"])
                h = self.handlers.get(msg["type"]) or self.handlers.get("*")
                if h:
                    try:
                        h(msg)
                    except Exception as e:       # un handler fautif ne tue pas le lecteur
                        self.log("handler_error", type=msg["type"], error=repr(e))
        except OSError:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    # -- émission -----------------------------------------------------------
    def send(self, dst: str, msg: dict, retries: int = 20, backoff: float = 0.05) -> bool:
        """Envoie msg à dst. Reconnexion automatique (attente 50 ms x1.5, plafond 0.5 s)."""
        payload = encode(msg)
        with self._out_locks[dst]:
            for attempt in range(retries + 1):
                sock = self._out.get(dst)
                try:
                    if sock is None:
                        sock = socket.create_connection((self.host, self.ports[dst]), timeout=1.0)
                        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                        sock.settimeout(None)
                        self._out[dst] = sock
                        if attempt:
                            self.reconnects += 1
                    sock.sendall(payload)
                    self.sent += 1
                    self.log("send", id=msg["id"], type=msg["type"], dst=dst,
                             data=msg["data"] if len(payload) < 400 else None)
                    return True
                except OSError:
                    self._out.pop(dst, None)
                    if sock is not None:
                        try:
                            sock.close()
                        except OSError:
                            pass
                    time.sleep(min(backoff * (1.5 ** attempt), 0.5))
            self.send_failures += 1
            return False

    def emit(self, type: str, dsts: Iterable[str], data: Optional[dict] = None) -> dict:
        """Crée un message (src = ce nœud) et l'envoie à chaque destinataire."""
        msg = make_msg(type, self.name, data)
        for d in dsts:
            self.send(d, msg)
        return msg

    def wait_ready(self, peers: Iterable[str], timeout: float = 10.0) -> bool:
        """Attend que tous les pairs acceptent les connexions."""
        deadline = time.time() + timeout
        for p in peers:
            while True:
                try:
                    socket.create_connection((self.host, self.ports[p]), timeout=0.5).close()
                    break
                except OSError:
                    if time.time() > deadline:
                        return False
                    time.sleep(0.05)
        return True

    def stop(self) -> None:
        self._running.clear()
        for s in [self._srv, *self._out.values(), *self._conns]:
            if not s:
                continue
            try:
                # shutdown() réveille l'accept()/recv() bloqué ; un simple close() ne libère
                # pas le port tant qu'un autre thread est bloqué dessus (Linux).
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                s.close()
            except OSError:
                pass
        self._out.clear()
        if self._log_f:
            self._log_f.close()
            self._log_f = None


# --------------------------------------------------------------------------- #
#  Aide pour les nœuds : arguments communs, planning d'actions, boucle principale
# --------------------------------------------------------------------------- #
def node_args(argv=None):
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--t0", type=float, default=None, help="instant epoch de départ du scénario")
    ap.add_argument("--duration", type=float, default=6.0, help="durée du scénario (s) depuis t0")
    ap.add_argument("--log-dir", default=None)
    ap.add_argument("--seed", type=int, default=1)
    return ap.parse_args(argv)


def run_node(node: BusNode, args, schedule=()):
    """Démarre le nœud, exécute les actions (offset_s, fn) à t0+offset, quitte à t0+duration."""
    t0 = args.t0 if args.t0 is not None else time.time() + 0.5
    node.start()
    node.log("ready", t0=t0)
    for off, fn in sorted(schedule, key=lambda x: x[0]):
        delay = t0 + off - time.time()
        if delay > 0:
            time.sleep(delay)
        fn()
    end = t0 + args.duration
    while time.time() < end:
        time.sleep(0.02)
    node.log("stopped", sent=node.sent, received=node.received, bad=node.bad_lines,
             reconnects=node.reconnects, failures=node.send_failures)
    node.stop()
