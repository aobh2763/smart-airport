"""
sim/sync.py  [Claude 1]

Verrou lecteurs/écrivains (Lock + Condition), préférence aux écrivains.

Ordre d'acquisition des verrous du moteur (à respecter partout, évite l'interblocage) :
    1. RWLock de la table des rotations (read/write)
    2. Lock du stand
    3. Lock du pool de véhicules
    4. Lock du véhicule
Un verrou n'est jamais acquis si un verrou de rang supérieur (numéro plus grand) est déjà détenu.
"""
from __future__ import annotations

import threading
from contextlib import contextmanager


class RWLock:
    def __init__(self) -> None:
        self._cond = threading.Condition(threading.Lock())
        self._readers = 0
        self._writer = False
        self._waiting_writers = 0

    @contextmanager
    def read(self):
        with self._cond:
            while self._writer or self._waiting_writers:
                self._cond.wait()
            self._readers += 1
        try:
            yield
        finally:
            with self._cond:
                self._readers -= 1
                if self._readers == 0:
                    self._cond.notify_all()

    @contextmanager
    def write(self):
        with self._cond:
            self._waiting_writers += 1
            while self._writer or self._readers:
                self._cond.wait()
            self._waiting_writers -= 1
            self._writer = True
        try:
            yield
        finally:
            with self._cond:
                self._writer = False
                self._cond.notify_all()
