"""
dispatch/gates.py -- Choix et réservation des portes (stands).

* `choose_gate` : règle déterministe, la porte libre la plus proche de la porte d'origine
  (moins de roulage, moins de marche pour les passagers en correspondance).
* `GateBoard` : MONITEUR de réservation utilisé par le nœud D, dont plusieurs threads traitent
  des demandes de porte en parallèle (TU701 et TU702 qui perdent leur porte au même instant).
    - un Semaphore compte les portes réservables : un thread sans permis sait tout de suite
      qu'il n'y a plus rien et n'entre pas dans la section critique ;
    - un Lock protège la table « porte -> rotation » : lecture, décision et écriture
      (check-then-act) sont atomiques, deux threads ne peuvent donc jamais obtenir la même porte.
  C'est exactement le scénario G12/G15/G18 du sujet (milestone 4), sur la vraie architecture.
"""
from __future__ import annotations

import math
import threading
import time
from typing import Dict, Iterable, List, Optional, Tuple

Point = Tuple[float, float]


def choose_gate(candidates: Iterable[str], origin: Point, stands: Dict[str, Point]) -> Optional[str]:
    cands = list(candidates)
    if not cands:
        return None
    ox, oy = origin
    return min(cands, key=lambda s: (math.hypot(stands[s][0] - ox, stands[s][1] - oy), s))


class GateBoard:
    """Réservations de portes côté décision (D). Une réservation expire si E ne la confirme pas."""

    def __init__(self, stands: Dict[str, Point], hold_s: float = 2.0) -> None:
        self.stands = dict(stands)
        self.hold_s = hold_s
        self._lock = threading.Lock()
        self._reserved: Dict[str, Tuple[str, float]] = {}       # stand -> (rotation, expiration)
        self._sem = threading.Semaphore(len(stands))
        self.conflicts_avoided = 0                             # candidat déjà pris par un autre thread

    def _expire(self, now: float) -> None:
        for s, (_, until) in list(self._reserved.items()):
            if until <= now:
                del self._reserved[s]
                self._sem.release()

    def reserve(self, rotation: str, origin: str, candidates: List[str],
                work_s: float = 0.0) -> Optional[str]:
        """Réserve atomiquement la meilleure porte parmi `candidates` (libres selon E).
        `work_s` simule le temps de recherche (élargit la fenêtre de concurrence pour la démo)."""
        with self._lock:
            self._expire(time.monotonic())
        if not self._sem.acquire(blocking=False):
            return None
        if work_s:
            time.sleep(work_s)                                # « recherche » hors section critique
        with self._lock:                                      # section critique : check-then-act
            free = [c for c in candidates if c not in self._reserved and c in self.stands]
            taken = [c for c in candidates if c in self._reserved]
            if taken:
                self.conflicts_avoided += 1
            gate = choose_gate(free, self.stands.get(origin, (0.0, 0.0)), self.stands)
            if gate is None:
                self._sem.release()
                return None
            self._reserved[gate] = (rotation, time.monotonic() + self.hold_s)
            return gate

    def owner(self, stand: str) -> Optional[str]:
        with self._lock:
            r = self._reserved.get(stand)
            return r[0] if r else None

    def reset(self) -> None:
        with self._lock:
            for _ in self._reserved:
                self._sem.release()
            self._reserved.clear()
