"""
sim/resources.py  [Claude 1] : pools de véhicules protégés par Semaphore + Locks.

Invariant : permits du Semaphore == nombre de véhicules ni utilisés ni en panne.
 - try_acquire()  : Semaphore non bloquant + choix du véhicule libre le plus proche
 - release()      : rend le véhicule (et son permit)
 - break_vehicle(): panne ; un véhicule libre perd son permit, un véhicule utilisé ne le rend pas
 - repair()       : le permit revient
"""
from __future__ import annotations

import math
import threading
from typing import Dict, List, Optional

from common.models import Vehicle, VehicleState


class VehiclePool:
    def __init__(self, vtype: str, vehicles: List[Vehicle]) -> None:
        self.type = vtype
        self.vehicles: Dict[str, Vehicle] = {v.id: v for v in vehicles}
        self._sem = threading.Semaphore(len(vehicles))
        self._lock = threading.Lock()                                   # rang 3
        self._vlocks: Dict[str, threading.Lock] = {v.id: threading.Lock() for v in vehicles}  # rang 4
        self.in_use: set = set()

    @property
    def total(self) -> int:
        return len(self.vehicles)

    def free_count(self) -> int:
        with self._lock:
            return sum(1 for v in self.vehicles.values()
                       if v.id not in self.in_use and v.state != VehicleState.BROKEN)

    def permits(self) -> int:
        """Valeur courante du semaphore (diagnostic / tests uniquement)."""
        return self._sem._value  # noqa: SLF001

    def try_acquire(self, x: float, y: float) -> Optional[Vehicle]:
        if not self._sem.acquire(blocking=False):
            return None
        with self._lock:
            cands = [v for v in self.vehicles.values()
                     if v.id not in self.in_use and v.state != VehicleState.BROKEN]
            if not cands:                       # ne devrait pas arriver (invariant)
                self._sem.release()
                return None
            v = min(cands, key=lambda c: (math.hypot(c.x - x, c.y - y), c.id))
            with self._vlocks[v.id]:
                self.in_use.add(v.id)
            return v

    def release(self, vid: str) -> None:
        with self._lock:
            if vid in self.in_use:
                self.in_use.discard(vid)
                if self.vehicles[vid].state != VehicleState.BROKEN:
                    self._sem.release()

    def break_vehicle(self, vid: str) -> Optional[bool]:
        """Panne. Renvoie True si le véhicule était utilisé, False s'il était libre, None si déjà en panne."""
        with self._lock:
            v = self.vehicles[vid]
            if v.state == VehicleState.BROKEN:
                return None
            was_in_use = vid in self.in_use
            with self._vlocks[vid]:
                v.state = VehicleState.BROKEN
                v.target = None
                v.rotation = None
                if was_in_use:
                    self.in_use.discard(vid)    # le permit pris à l'acquisition reste consommé
                else:
                    self._sem.acquire(blocking=False)   # un véhicule libre en panne retire son permit
            return was_in_use

    def repair(self, vid: str) -> bool:
        with self._lock:
            v = self.vehicles[vid]
            if v.state != VehicleState.BROKEN:
                return False
            with self._vlocks[vid]:
                v.state = VehicleState.IDLE
            self._sem.release()
            return True
