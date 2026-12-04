"""
sim/runner.py -- Fait tourner le moteur en TEMPS RÉEL (tâche périodique).

Utilisé par le nœud E (jumeau numérique sur le bus) et par la gateway en mode --standalone.

    runner = EngineRunner(scenario="tu701", dispatch_mode="remote", on_tick=publish)
    runner.start()                      # thread périodique : step(période × time_scale) toutes les `period_s`
    runner.command({"kind": "pause"})   # pause / resume / set_speed / set_policy / inject / reset

Tâche périodique : période = engine_period_ms (data/system.json, 100 ms). Le réveil est calé sur
une horloge absolue (prochaine échéance = précédente + période) : pas de dérive cumulée. Le retard
de chaque réveil (gigue) et les dépassements de période sont mesurés et publiés.
"""
from __future__ import annotations

import statistics
import threading
import time
from collections import deque
from typing import Callable, Dict, List, Optional, Tuple

from common.config import Config, POLICIES, default_config
from common.messages import INJECTABLE
from sim.engine import Airport

TickFn = Callable[["EngineRunner", List[dict]], None]


class EngineRunner:
    def __init__(self, seed: int = 1, scenario: str = "tu701", policy: Optional[str] = None,
                 dispatch_mode: str = "local", scripted_events: bool = True,
                 config: Optional[Config] = None, on_tick: Optional[TickFn] = None,
                 on_reset: Optional[Callable[["EngineRunner"], None]] = None,
                 time_scale: Optional[float] = None) -> None:
        self.cfg = config or default_config()
        self.period_s = float(self.cfg.realtime["engine_period_ms"]) / 1000.0
        self.time_scale = float(time_scale or self.cfg.time_scale)
        self.dispatch_mode = dispatch_mode
        self.scripted_events = scripted_events
        self.on_tick = on_tick
        self.on_reset = on_reset
        self.paused = False
        self._lock = threading.RLock()          # protège self.ap pendant un reset
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.lateness_ms: deque = deque(maxlen=2000)
        self.exec_ms: deque = deque(maxlen=2000)
        self.overruns = 0
        self.ticks = 0
        self._build(seed, scenario, policy)

    # ------------------------------------------------------------------ #
    def _build(self, seed: int, scenario: str, policy: Optional[str]) -> None:
        ap = Airport(seed=seed, policy=policy or self.cfg.default_policy, scenario=scenario,
                     config=self.cfg, dispatch_mode=self.dispatch_mode,
                     scripted_events=self.scripted_events)
        ap.cfg.time_scale = self.time_scale
        warm = ap.plan.warmup_to_s
        if warm is not None:
            # Préchauffage hors temps réel : en remote, le moteur décide seul (MARGIN) le temps
            # d'atteindre l'heure de début de la démonstration ; les événements sont ignorés.
            mode = ap.dispatch_mode
            ap.dispatch_mode = "local"
            while ap.t < warm:
                ap.step(min(10.0, warm - ap.t))
            ap.dispatch_mode = mode
        with self._lock:
            self.ap = ap

    @property
    def t(self) -> float:
        return self.ap.t

    # ------------------------------------------------------------------ #
    def start(self) -> "EngineRunner":
        self._thread = threading.Thread(target=self._loop, name="engine-periodic", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2.0)

    def _loop(self) -> None:
        next_at = time.perf_counter()
        while not self._stop.is_set():
            next_at += self.period_s
            t0 = time.perf_counter()
            events: List[dict] = []
            with self._lock:
                ap = self.ap
                if not self.paused:
                    events = ap.step(self.period_s * self.time_scale)
            if self.on_tick:
                try:
                    self.on_tick(self, events)
                except Exception as exc:                       # un abonné fautif ne tue pas la boucle
                    print(f"[runner] on_tick : {exc!r}")
            self.ticks += 1
            run_ms = (time.perf_counter() - t0) * 1e3
            self.exec_ms.append(run_ms)
            delay = next_at - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
            else:
                self.overruns += 1                            # période dépassée
                if -delay > self.period_s * 5:
                    next_at = time.perf_counter()             # on ne rattrape pas un gros retard
            self.lateness_ms.append(max(0.0, (time.perf_counter() - next_at) * 1e3))

    # ------------------------------------------------------------------ #
    def command(self, cmd: dict) -> Tuple[bool, Optional[str]]:
        """Commande du front (même format que le protocole WebSocket, frontend/design.md §4.2)."""
        kind = cmd.get("kind")
        try:
            if kind == "pause":
                self.paused = True
            elif kind == "resume":
                self.paused = False
            elif kind == "set_speed":
                ts = float(cmd["time_scale"])
                if not 0.5 <= ts <= 1200:
                    return False, "time_scale hors de [0.5, 1200]"
                self.time_scale = ts
                self.ap.cfg.time_scale = ts
            elif kind == "set_policy":
                if cmd.get("policy") not in POLICIES:
                    return False, f"politique inconnue : {cmd.get('policy')!r}"
                self.ap.set_policy(cmd["policy"])
            elif kind == "inject":
                if cmd.get("name") not in INJECTABLE:
                    return False, f"événement non injectable : {cmd.get('name')!r}"
                self.ap.inject(cmd["name"], dict(cmd.get("data") or {}))
            elif kind == "reset":
                with self._lock:
                    self._build(int(cmd.get("seed", self.ap.seed)), cmd.get("scenario", self.ap.scenario),
                                self.ap.policy)
                if self.on_reset:
                    self.on_reset(self)
            else:
                return False, f"commande inconnue : {kind!r}"
        except (KeyError, ValueError, TypeError) as exc:
            return False, f"{type(exc).__name__}: {exc}"
        return True, None

    # ------------------------------------------------------------------ #
    def timing(self) -> Dict[str, float]:
        lat = sorted(self.lateness_ms) or [0.0]
        ex = sorted(self.exec_ms) or [0.0]
        p95 = lambda v: v[min(len(v) - 1, int(0.95 * len(v)))]
        return {"period_ms": self.period_s * 1e3, "ticks": self.ticks, "overruns": self.overruns,
                "jitter_mean_ms": round(statistics.fmean(lat), 3), "jitter_p95_ms": round(p95(lat), 3),
                "jitter_max_ms": round(lat[-1], 3), "exec_mean_ms": round(statistics.fmean(ex), 3),
                "exec_p95_ms": round(p95(ex), 3), "exec_max_ms": round(ex[-1], 3)}

    def hello(self, mode: str) -> dict:
        meta = self.ap.meta()
        return {"kind": "hello", "mode": mode, "layout": meta["layout"],
                "aircraft_models": meta["aircraft_models"], "labels": meta["labels"],
                "flights": meta["flights"], "scenario": meta["scenario"],
                "description": meta["description"], "policies": meta["policies"],
                "nodes": list(self.cfg.ports) + ["G"], "time_scale": self.time_scale,
                "clock_origin_s": meta["clock_origin_s"]}

    def snapshot(self) -> dict:
        snap = self.ap.snapshot()
        snap.pop("layout", None)
        snap.update(kind="snapshot", speed=self.time_scale, paused=self.paused, wall_ts=time.time(),
                    engine=self.timing())
        return snap
