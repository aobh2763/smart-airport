"""
rt/runtime.py -- Mini-exécutif « temps réel » en threads Python (pas de garanties strictes : voir
docs/limites_gil.md). Mesure pour chaque activation (job) :

  release : date d'arrivée NOMINALE (période exacte, ou date d'arrivée sporadique planifiée)
  start   : début réel de l'exécution
  end     : fin réelle
  cpu     : temps CPU du thread (time.thread_time) = C mesuré, hors attentes du GIL
  réponse = end - release  (inclut retard de réveil, attente du GIL, préemption)
  deadline manquée = end > release + D

Périodique : releases à t_start + k*T (horloge absolue, pas de dérive cumulée).
Sporadique : arrivées planifiées (graine fixe, écart >= T), une file par tâche.
Apériodique : arrivées irrégulières, pas d'échéance.
"""
from __future__ import annotations

import heapq
import queue
import random
import threading
import time
from dataclasses import dataclass
from typing import Dict, List, Optional

from rt.tasks import SharedState, TaskSpec

now = time.perf_counter


@dataclass
class JobRecord:
    task: str
    k: int
    release: float
    start: float
    end: float
    cpu: float
    deadline: Optional[float]          # échéance absolue (s), None si apériodique

    @property
    def response(self) -> float:
        return self.end - self.release

    @property
    def missed(self) -> bool:
        return self.deadline is not None and self.end > self.deadline


def _run_job(spec: TaskSpec, state: SharedState, k: int, release: float) -> JobRecord:
    start = now()
    cpu0 = time.thread_time()
    spec.work(state)
    cpu1 = time.thread_time()
    end = now()
    dl = None if spec.D_ms is None else release + spec.D_ms / 1e3
    return JobRecord(spec.name, k, release, start, end, cpu1 - cpu0, dl)


class Runtime:
    def __init__(self, specs: List[TaskSpec], seed: int = 1):
        self.specs = specs
        self.seed = seed
        self.records: Dict[str, List[JobRecord]] = {s.name: [] for s in specs}
        self._stop = threading.Event()

    # -- arrivées sporadiques/apériodiques planifiées à l'avance (déterministes) ---------
    def _plan_arrivals(self, spec: TaskSpec, t_start: float, horizon_s: float) -> List[float]:
        rng = random.Random(f"{self.seed}-{spec.name}")
        gap_min = (spec.T_ms if spec.kind == "sporadic" else spec.min_gap_ms) / 1e3
        extra = spec.mean_extra_ms / 1e3
        t, out = rng.uniform(0.0, gap_min + extra), []
        while t < horizon_s:
            out.append(t_start + t)
            t += gap_min + (rng.expovariate(1.0 / extra) if extra > 0 else 0.0)
        return out

    def run(self, duration_s: float, warmup_s: float = 0.5) -> Dict[str, List[JobRecord]]:
        state = SharedState(self.seed)
        t_start = now() + 0.2                      # tous les threads partent du même t_start
        t_end = t_start + duration_s
        threads: List[threading.Thread] = []
        queues: Dict[str, "queue.Queue"] = {}

        def periodic(spec: TaskSpec):
            T = spec.T_ms / 1e3
            k = 0
            while True:
                release = t_start + k * T
                if release >= t_end or self._stop.is_set():
                    return
                d = release - now()
                if d > 0:
                    time.sleep(d)
                self.records[spec.name].append(_run_job(spec, state, k, release))
                k += 1

        def worker(spec: TaskSpec, q: "queue.Queue"):
            while True:
                item = q.get()
                if item is None:
                    return
                k, release = item
                self.records[spec.name].append(_run_job(spec, state, k, release))

        for spec in self.specs:
            if spec.kind == "periodic":
                threads.append(threading.Thread(target=periodic, args=(spec,), name=spec.name))
            else:
                q = queue.Queue()
                queues[spec.name] = q
                threads.append(threading.Thread(target=worker, args=(spec, q), name=spec.name))

        # générateur d'arrivées : un thread, un tas d'arrivées triées
        heap = []
        for spec in self.specs:
            if spec.kind != "periodic":
                for k, t in enumerate(self._plan_arrivals(spec, t_start, duration_s)):
                    heap.append((t, spec.name, k))
        heapq.heapify(heap)

        def generator():
            while heap and not self._stop.is_set():
                t, name, k = heap[0]
                d = t - now()
                if d > 0:
                    time.sleep(min(d, 0.05))
                    continue
                heapq.heappop(heap)
                queues[name].put((k, t))           # release nominale = date planifiée

        threads.append(threading.Thread(target=generator, name="generator"))
        for th in threads:
            th.daemon = True
            th.start()
        # attendre la fin de la fenêtre + laisser finir les jobs en cours
        time.sleep(max(0.0, t_end - now()))
        for q in queues.values():
            q.put(None)                            # sentinelle : le worker finit sa file
        for th in threads:
            th.join(timeout=10.0)
        self._stop.set()
        # on retire l'échauffement
        cut = t_start + warmup_s
        for name in self.records:
            self.records[name] = [r for r in self.records[name] if r.release >= cut]
        self.t_start = t_start
        return self.records
