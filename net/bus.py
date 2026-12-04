"""
net/bus.py -- Bus de messages TCP : un JSON par ligne, enveloppe commune (common/messages.py).

Enveloppe :  {"id":int, "type":str, "src":"A|B|C|D|E|G", "ts":float, "data":{...}}
Ports et types : data/system.json et common/messages.py (une seule définition pour tout le projet).

Choix d'implémentation :
  * ts = horloge murale réelle (time.time(), secondes epoch), pas le temps de simulation ;
    le temps sim éventuel voyage dans data["sim_t"].
  * id = 1_000_000 * rang_du_nœud + compteur local -> uniques entre processus (A=1, B=2...).
  * Un thread d'écoute par nœud + un thread lecteur par connexion entrante ; les handlers
    sont appelés dans le thread lecteur (ils doivent être courts ou déléguer à une file).
  * Envoi : une connexion sortante persistante par destinataire ; si elle est coupée ou
    refusée, reconnexion avec attente croissante puis renvoi (livraison « au moins une
    fois » : un message peut être dupliqué, jamais réordonné sur une même connexion).
    `send` est bloquant (renvoie True/False) ; `post` dépose dans une file par destinataire
    vidée par un thread dédié : une tâche temps réel n'attend jamais le réseau.
  * Miroir vers la gateway G (optionnel) : une copie de chaque message envoyé part vers G par une
    file BORNÉE qui jette les plus anciens et n'attend jamais : la visualisation ne peut pas
    ralentir le système temps réel.
  * Journal optionnel (JSONL) de chaque envoi/réception pour reconstituer la chronologie.
"""
from __future__ import annotations

import itertools
import json
import os
import queue
import socket
import threading
import time
from collections import deque
from typing import Callable, Dict, Iterable, Optional

from common import messages as _messages
from common.config import CONFIG, system_settings

HOST = CONFIG.host
PORTS: Dict[str, int] = {**CONFIG.ports, "G": CONFIG.gateway_port}
NODES = tuple(PORTS)
TYPES = _messages.MESSAGE_TYPES
_NET = system_settings()["network"]
SEND_RETRIES = int(_NET["send_retries"])
MIRROR_QUEUE = int(_NET["mirror_queue"])
NO_MIRROR = ("STATE_SNAPSHOT",)          # trop volumineux et sans intérêt pour la vue réseau

_counters: Dict[str, "itertools.count"] = {}
_counter_lock = threading.Lock()


def _next_id(src: str) -> int:
    with _counter_lock:
        c = _counters.setdefault(src, itertools.count(1))
        return (NODES.index(src) + 1) * 1_000_000 + next(c)


def make_msg(type: str, src: str, data: Optional[dict] = None,
             ts: Optional[float] = None, id: Optional[int] = None) -> dict:
    """Construit une enveloppe valide."""
    msg = {"id": _next_id(src) if id is None else id, "type": type, "src": src,
           "ts": time.time() if ts is None else ts, "data": data if data is not None else {}}
    validate(msg)
    return msg


def validate(msg: dict) -> None:
    """Lève ValueError si l'enveloppe est invalide (même règle que common.messages.validate)."""
    _messages.validate(msg)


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
                 log_dir: Optional[str] = None, mirror: Optional[str] = None):
        self.name = name
        self.mirror = mirror if mirror and mirror != name else None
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
        # envoi asynchrone (post) et miroir vers la gateway
        self._post_q: Dict[str, "queue.Queue"] = {}
        self._post_lock = threading.Lock()
        self._mirror_q: deque = deque(maxlen=MIRROR_QUEUE)
        self._mirror_evt = threading.Event()
        self._mirror_sock: Optional[socket.socket] = None
        self._mirror_retry_at = 0.0
        # compteurs
        self.sent = self.received = self.bad_lines = self.reconnects = self.send_failures = 0
        self.mirror_dropped = 0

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
        if self.mirror:
            threading.Thread(target=self._mirror_loop, name=f"{self.name}-mirror", daemon=True).start()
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
    def send(self, dst: str, msg: dict, retries: int = SEND_RETRIES, backoff: float = 0.05) -> bool:
        """Envoie msg à dst. Reconnexion automatique (attente 50 ms x1.5, plafond 0.5 s)."""
        if dst == self.mirror:
            self.to_gateway(msg)
            return True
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
                    if self.mirror and msg["type"] not in NO_MIRROR:
                        self.to_gateway({**msg, "dst": dst})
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
        """Crée un message (src = ce nœud) et l'envoie à chaque destinataire (bloquant)."""
        msg = make_msg(type, self.name, data)
        for d in dsts:
            self.send(d, msg)
        return msg

    # -- envoi asynchrone ------------------------------------------------------
    def post(self, dst: str, msg: dict) -> None:
        """Dépose msg pour dst sans attendre (un thread d'envoi par destinataire, ordre FIFO)."""
        if dst == self.mirror:
            self.to_gateway(msg)
            return
        with self._post_lock:
            q = self._post_q.get(dst)
            if q is None:
                q = self._post_q[dst] = queue.Queue()
                threading.Thread(target=self._post_loop, args=(dst, q), daemon=True,
                                 name=f"{self.name}-post-{dst}").start()
        q.put(msg)

    def post_emit(self, type: str, dsts: Iterable[str], data: Optional[dict] = None) -> dict:
        msg = make_msg(type, self.name, data)
        for d in dsts:
            self.post(d, msg)
        return msg

    def _post_loop(self, dst: str, q: "queue.Queue") -> None:
        while True:
            msg = q.get()
            if msg is None:
                return
            self.send(dst, msg)

    # -- miroir vers la gateway (best effort, jamais bloquant) ---------------
    def to_gateway(self, msg: dict) -> None:
        if not self.mirror:
            return
        if len(self._mirror_q) == self._mirror_q.maxlen:
            self.mirror_dropped += 1
        self._mirror_q.append(msg)
        self._mirror_evt.set()

    def _mirror_loop(self) -> None:
        while self._running.is_set():
            self._mirror_evt.wait(0.2)
            self._mirror_evt.clear()
            while self._mirror_q:
                if self._mirror_sock is None:
                    if time.time() < self._mirror_retry_at:
                        self.mirror_dropped += len(self._mirror_q)
                        self._mirror_q.clear()                  # G absente : on jette, on n'attend pas
                        break
                    try:
                        s = socket.create_connection((self.host, self.ports[self.mirror]), timeout=0.2)
                        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                        s.settimeout(1.0)
                        self._mirror_sock = s
                    except OSError:
                        self._mirror_retry_at = time.time() + 1.0
                        continue
                try:
                    msg = self._mirror_q.popleft()
                except IndexError:
                    break
                try:
                    self._mirror_sock.sendall(encode(msg))
                except OSError:
                    try:
                        self._mirror_sock.close()
                    except OSError:
                        pass
                    self._mirror_sock = None
                    self._mirror_retry_at = time.time() + 1.0
                    self.mirror_dropped += 1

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
        for q in list(self._post_q.values()):
            q.put(None)
        for s in [self._srv, *self._out.values(), *self._conns, self._mirror_sock]:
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
    ap.add_argument("--duration", type=float, default=0.0,
                    help="durée (s réelles) depuis t0 ; 0 = jusqu'à l'arrêt (Ctrl+C)")
    ap.add_argument("--log-dir", default=None)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--scenario", default="tu701", help="scénario de data/scenarios.json")
    ap.add_argument("--policy", default=None, help="politique initiale du dispatcher (FCFS/MARGIN/AI)")
    ap.add_argument("--speed", type=float, default=None, help="time_scale (s sim par s réelle)")
    ap.add_argument("--load", type=int, default=1, help="facteur de charge (A multiplie ses événements)")
    ap.add_argument("--no-mirror", action="store_true", help="ne pas copier les messages vers la gateway G")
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
    end = t0 + args.duration if args.duration > 0 else float("inf")
    try:
        while time.time() < end and not getattr(node, "stop_requested", False):
            time.sleep(0.02)
    except KeyboardInterrupt:
        pass
    node.log("stopped", sent=node.sent, received=node.received, bad=node.bad_lines,
             reconnects=node.reconnects, failures=node.send_failures)
    node.stop()
