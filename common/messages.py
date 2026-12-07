"""
common/messages.py  [propriétaire : Claude 1]

Enveloppe unique pour les événements du moteur ET les messages réseau :

    {"id": int, "type": str, "src": "A|B|C|D|E", "ts": float, "data": {...}}

* id   : entier incrémental, unique dans le processus, thread-safe.
* ts   : - événements émis par le moteur  -> ts = temps SIM (s)
         - messages réseau (net/)         -> ts = horloge murale time.time() (pour mesurer la
           latence) ; le temps sim éventuel va dans data["sim_t"].
         `make_message(..., ts=None)` utilise time.time() ; le moteur passe ts=t_sim.
* Transport TCP : un JSON par ligne -> encode()/decode().
"""
from __future__ import annotations

import json
import threading
import time
from typing import Any, Dict, Optional

from common.config import ALL_NODES

NODES = ALL_NODES            # A..E + G (gateway)

# Types autorisés : UNE seule liste, partagée par le moteur (sim/) et le bus TCP (net/).
MESSAGE_TYPES = (
    "FLIGHT_DELAY", "MAINTENANCE_ALERT", "STAND_UNAVAILABLE", "VEHICLE_BREAKDOWN",
    "SECURITY_QUEUE", "FLIGHT_ADDED",
    "JOB_STARTED", "JOB_COMPLETED", "JOB_LATE", "SAFETY_ALERT",
    "PREDICT_REQUEST", "RISK_UPDATED", "RESOURCE_REQUEST", "RESOURCE_GRANTED",
    "DISPATCH_ORDER", "DISPATCH_DECISION", "FLIGHT_DEPARTED", "FLIGHT_MISSED",
    "STATE_SNAPSHOT",        # E -> G (état complet, 10 Hz) et E -> B (table de suivi, 2 Hz)
    "CONTROL",               # commandes : G -> A/D/E (front), E -> A (horloge)
)

# Événements qu'on peut injecter depuis l'extérieur (Airport.inject)
INJECTABLE = ("FLIGHT_DELAY", "VEHICLE_BREAKDOWN", "STAND_UNAVAILABLE",
              "SAFETY_ALERT", "MAINTENANCE_ALERT", "SECURITY_QUEUE",
              "FLIGHT_ADDED")

ENVELOPE_KEYS = ("id", "type", "src", "ts", "data")


class MessageFactory:
    """Compteur d'id thread-safe. Une instance par processus suffit (voir `make_message`)."""

    def __init__(self, start: int = 1) -> None:
        self._next = start
        self._lock = threading.Lock()

    def next_id(self) -> int:
        with self._lock:
            i = self._next
            self._next += 1
            return i

    def make(self, type: str, src: str, data: Optional[Dict[str, Any]] = None,
             ts: Optional[float] = None) -> Dict[str, Any]:
        if type not in MESSAGE_TYPES:
            raise ValueError(f"type de message inconnu : {type!r}")
        if src not in NODES:
            raise ValueError(f"src inconnue : {src!r} (attendu : {NODES})")
        return {
            "id": self.next_id(),
            "type": type,
            "src": src,
            "ts": time.time() if ts is None else float(ts),
            "data": {} if data is None else data,
        }


_DEFAULT = MessageFactory()


def make_message(type: str, src: str, data: Optional[Dict[str, Any]] = None,
                 ts: Optional[float] = None) -> Dict[str, Any]:
    """Fabrique d'enveloppe globale au processus."""
    return _DEFAULT.make(type, src, data, ts)


def reset_ids(start: int = 1) -> None:
    """Remet le compteur global à `start` (tests / runs reproductibles)."""
    global _DEFAULT
    _DEFAULT = MessageFactory(start)


def validate(msg: Dict[str, Any]) -> Dict[str, Any]:
    """Lève ValueError si l'enveloppe est invalide ; renvoie msg sinon."""
    if not isinstance(msg, dict):
        raise ValueError("message : un objet JSON est attendu")
    missing = [k for k in ENVELOPE_KEYS if k not in msg]
    if missing:
        raise ValueError(f"message : clés manquantes {missing}")
    if msg["type"] not in MESSAGE_TYPES:
        raise ValueError(f"message : type inconnu {msg['type']!r}")
    if msg["src"] not in NODES:
        raise ValueError(f"message : src inconnue {msg['src']!r}")
    if not isinstance(msg["id"], int) or isinstance(msg["id"], bool):
        raise ValueError("message : id doit être un entier")
    if not isinstance(msg["ts"], (int, float)):
        raise ValueError("message : ts doit être un nombre")
    if not isinstance(msg["data"], dict):
        raise ValueError("message : data doit être un objet")
    return msg


def encode(msg: Dict[str, Any]) -> bytes:
    """Message -> une ligne JSON terminée par \\n (prête pour socket.sendall)."""
    return (json.dumps(msg, separators=(",", ":")) + "\n").encode("utf-8")


def decode(line: bytes | str) -> Dict[str, Any]:
    """Une ligne JSON -> message validé."""
    if isinstance(line, bytes):
        line = line.decode("utf-8")
    return validate(json.loads(line))
