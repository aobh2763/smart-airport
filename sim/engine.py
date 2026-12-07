"""
sim/engine.py

Moteur de simulation à pas de temps (jumeau numérique des opérations au sol). API :

    ap = Airport(seed=1, policy="FCFS", scenario="default")
    events = ap.step(dt)                 # avance de dt s SIM ; renvoie les événements (enveloppes)
    ap.inject("FLIGHT_DELAY", {...})     # événement externe (pris en compte tout de suite)
    ap.set_policy("MARGIN")
    ap.snapshot(); ap.metrics(); ap.is_finished()

Toutes les données (carte, flotte, jobs, vols, scénarios) viennent de `data/*.json` via
common.config et common.scenarios ; ce module ne contient que des règles.

Deux modes de dispatch :
  * "local"  (défaut) : le moteur ordonne lui-même chaque file de véhicules (dispatch/decide.py).
                       C'est le mode des études (cli.compare) : déterministe pour une graine.
  * "remote" (nœud E) : le moteur PUBLIE ses files en attente (`remote_requests()`), le nœud D
                       décide et renvoie un ordre (`apply_remote_order`). Si D ne répond pas dans
                       l'échéance, E déclenche `remote_fallback` : le moteur décide seul en MARGIN
                       (mode dégradé, journalisé). Idem pour la réaffectation des portes.

Thread-safety : un RWLock protège l'état (step/inject/ordres = écrivains, snapshot/metrics =
lecteurs). Ordre des verrous : RW -> stand -> pool -> véhicule (voir sim/sync.py).

Décisions de modélisation (pour le rapport) :
 - L'off-block est la deadline pour QUITTER le stand : une rotation est "à l'heure" si son job
   `pushback` se termine avant `offblock`. Un FLIGHT_DELAY décale l'arrivée, pas l'off-block.
 - Les durées réelles des jobs sont tirées à la création du scénario (seed) ; le dispatcher ne voit
   que les durées espérées.
 - Les véhicules roulent à vitesse constante (temps sim) par la route de service jusqu'à leur point
   de travail ; le travail ne progresse qu'une fois le véhicule arrivé.
 - SECURITY_QUEUE : une file de contrôle longue rallonge l'embarquement des rotations qui n'ont
   pas encore commencé à embarquer.
 - avg_response_ms = temps MURAL moyen d'une décision du dispatcher, pas un temps simulé.
"""
from __future__ import annotations

import math
import re
import random
import statistics
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

from common.config import Config, POLICIES, default_config
from common.messages import INJECTABLE, MessageFactory
from common.models import (Aircraft, Job, JobStatus, Rotation, RotationState, Stand,
                           Vehicle, VehicleState)
from common.scenarios import ScenarioPlan, resolve
from dispatch import decide, policies
from dispatch import risk as risk_mod
from dispatch.gates import choose_gate
from sim import jobs as J
from sim.movement import Path, heading_deg
from sim.resources import VehiclePool
from sim.sync import RWLock

ACTIVE = (RotationState.AT_STAND, RotationState.PUSHBACK)
SRC = {  # nœud émetteur logique de chaque type d'événement
    "FLIGHT_DELAY": "A", "STAND_UNAVAILABLE": "A", "SAFETY_ALERT": "A", "MAINTENANCE_ALERT": "A",
    "SECURITY_QUEUE": "A", "FLIGHT_ADDED": "A",
    "JOB_LATE": "B", "RESOURCE_REQUEST": "E", "FLIGHT_DEPARTED": "B", "FLIGHT_MISSED": "B",
    "RISK_UPDATED": "C",
    "RESOURCE_GRANTED": "D", "DISPATCH_DECISION": "D", "DISPATCH_ORDER": "D",
    "JOB_STARTED": "E", "JOB_COMPLETED": "E", "VEHICLE_BREAKDOWN": "E",
}
DISPATCH_MODES = ("local", "remote")


def _risk_bucket(r: float) -> int:
    return 0 if r < 0.33 else (1 if r < 0.66 else 2)


class Airport:
    # ------------------------------------------------------------------ #
    # construction
    # ------------------------------------------------------------------ #
    def __init__(self, seed: int = 1, policy: Optional[str] = None, scenario: str = "default",
                 config: Optional[Config] = None, dispatch_mode: str = "local",
                 scripted_events: bool = True) -> None:
        cfg = config or default_config()
        policy = policy or cfg.default_policy
        if policy not in POLICIES:
            raise ValueError(f"politique inconnue : {policy!r}")
        if dispatch_mode not in DISPATCH_MODES:
            raise ValueError(f"mode de dispatch inconnu : {dispatch_mode!r}")
        self.seed, self.scenario, self.policy = seed, scenario, policy
        self.dispatch_mode = dispatch_mode
        self.rng = random.Random(seed)
        self.plan: ScenarioPlan = resolve(cfg, scenario, self.rng)
        if self.plan.resources:
            cfg = cfg.copy_with(resources=dict(self.plan.resources))
        self.cfg = cfg
        self.t = self.plan.start_s
        self.step_size = cfg.default_step_s
        self.risk_fn: Callable[[dict], float] = risk_mod.risk
        self.labels = self.plan.labels(cfg)

        self._rw = RWLock()
        self._cond = threading.Condition()             # signalé à chaque JOB_COMPLETED
        self._factory = MessageFactory()               # ids déterministes par moteur
        self._outbox: List[dict] = []
        self.events: List[dict] = []                   # journal complet
        self.notes: List[Tuple[float, str]] = []       # journal lisible (arrivées, etc.)
        self._resp_ms: List[float] = []
        self._dispatch_stats = {"local": 0, "remote": 0, "degraded": 0}

        self.stands: Dict[str, Stand] = {sid: Stand(id=sid, x=x, y=y, heading=cfg.stand_heading)
                                         for sid, (x, y) in cfg.stands.items()}
        self._stand_locks = {sid: threading.Lock() for sid in self.stands}     # rang 2
        self._stand_back: Dict[str, float] = {}        # stand indisponible jusqu'à t
        self._hold: Dict[str, float] = {}              # arrêt sécurité jusqu'à t

        self.vehicles: Dict[str, Vehicle] = {}
        self.pools: Dict[str, VehiclePool] = {}
        self._home: Dict[str, Tuple[float, float]] = {}
        for i, (vid, vtype) in enumerate(cfg.vehicle_ids().items()):
            hx, hy = cfg.depot_slot(i)
            self._home[vid] = (hx, hy)
            self.vehicles[vid] = Vehicle(id=vid, type=vtype, x=hx, y=hy)
        for vtype in cfg.resources:
            self.pools[vtype] = VehiclePool(vtype, [v for v in self.vehicles.values() if v.type == vtype])
        self._veh_dest: Dict[str, Optional[Tuple[float, float]]] = {v: None for v in self.vehicles}
        self._veh_route: Dict[str, List[Tuple[float, float]]] = {v: [] for v in self.vehicles}
        self._veh_heading: Dict[str, float] = {v: 270.0 for v in self.vehicles}
        self._veh_job: Dict[str, Optional[Tuple[str, str]]] = {v: None for v in self.vehicles}
        self._repair_at: Dict[str, float] = {}

        self.aircraft: Dict[str, Aircraft] = {}
        self.rotations: Dict[str, Rotation] = {}
        self.flight_of: Dict[str, str] = {}
        self.flight_info: Dict[str, dict] = {}
        self._in_path: Dict[str, Path] = {}
        self._in_dist: Dict[str, float] = {}
        self._out_path: Dict[str, Path] = {}
        self._taxi_start: Dict[str, float] = {}
        self._takeoff_start: Dict[str, float] = {}
        self._alt: Dict[str, float] = {}
        self._risk_bucket: Dict[str, int] = {}
        self._queue_applied: Dict[str, float] = {}     # SECURITY_QUEUE : allongement déjà appliqué (s)
        self.security_queue = 0
        self._last_refresh = -1e9
        self._scheduled: List[Tuple[float, str, dict]] = []
        self._counters = {"on_time": 0, "missed": 0, "delay_s": 0.0}

        # mode remote : files publiées vers D, ordres reçus, replis forcés
        self._remote_pending: Dict[str, dict] = {}
        self._remote_orders: Dict[str, dict] = {}
        self._remote_fallback: set = set()
        self._gate_pending: Dict[str, dict] = {}
        self._gate_orders: Dict[str, str] = {}
        self._gate_fallback: set = set()

        self._build_scenario(scripted_events)

    # ------------------------------------------------------------------ #
    # scénarios
    # ------------------------------------------------------------------ #
    def _build_scenario(self, scripted_events: bool) -> None:
        cfg = self.cfg
        for f in self.plan.flights:
            jobs = J.draw_jobs(cfg, self.rng, f.model)
            st = self.stands[f.stand]
            self._in_path[f.rotation] = self._arrival_path(st)
            sx, sy = cfg.aircraft_spawn
            self.aircraft[f.aircraft] = Aircraft(id=f.aircraft, model=f.model, pax=f.pax, x=sx, y=sy,
                                                 heading=0.0)
            self.rotations[f.rotation] = Rotation(id=f.rotation, aircraft=f.aircraft, stand=f.stand,
                                                  offblock=f.offblock_s, jobs=jobs, arrival=f.arrival_s)
            self.flight_of[f.rotation] = f.flight
            self.flight_info[f.rotation] = {"flight": f.flight, "pax": f.pax, **f.extra}
        if scripted_events:
            self._scheduled = list(self.plan.events)
        self._scheduled.sort(key=lambda x: x[0])

    def _arrival_path(self, st: Stand) -> Path:
        lane = self.cfg.taxi_lane_y
        return Path([*self.cfg.arrival_route, (st.x, lane), (st.x, st.y)])

    # ------------------------------------------------------------------ #
    # API publique
    # ------------------------------------------------------------------ #
    def set_policy(self, name: str) -> None:
        if name not in POLICIES:
            raise ValueError(f"politique inconnue : {name!r}")
        with self._rw.write():
            self.policy = name

    def step(self, dt: Optional[float] = None) -> List[dict]:
        """Avance de dt secondes SIM (par sous-pas de `step_size`). Renvoie les événements émis."""
        dt = self.step_size if dt is None else float(dt)
        with self._rw.write():
            events, self._outbox = self._outbox, []
            remaining = dt
            while remaining > 1e-9:
                h = min(self.step_size, remaining)
                self._substep(h, events)
                remaining -= h
            return events

    def inject(self, name: str, data: Optional[dict] = None) -> None:
        if name not in INJECTABLE:
            raise ValueError(f"événement non injectable : {name!r} (attendu : {INJECTABLE})")
        with self._rw.write():
            self._apply_injection(name, dict(data or {}), self._outbox)

    def schedule_event(self, at_s: float, name: str, data: dict) -> None:
        """Programme un événement injectable à l'instant sim `at_s` (scripts du mode autonome)."""
        if name not in INJECTABLE:
            raise ValueError(f"événement non injectable : {name!r}")
        with self._rw.write():
            self._scheduled.append((float(at_s), name, dict(data)))
            self._scheduled.sort(key=lambda x: x[0])

    def is_finished(self) -> bool:
        with self._rw.read():
            return (not self._scheduled and
                    all(r.state == RotationState.DEPARTED for r in self.rotations.values()))

    def run(self, max_t: float = 6 * 3600.0, dt: Optional[float] = None) -> List[dict]:
        """Exécute jusqu'à la fin (ou max_t s sim). Renvoie tous les événements."""
        out: List[dict] = []
        dt = self.step_size if dt is None else dt
        while not self.is_finished() and self.t < max_t:
            out.extend(self.step(dt))
        return out

    def wait_job_done(self, rotation: str, job: str, timeout: Optional[float] = None) -> bool:
        """Bloque (Condition) jusqu'à ce que le job soit DONE. Utile pour des threads externes."""
        end = None if timeout is None else time.monotonic() + timeout
        while True:
            with self._rw.read():
                if self.rotations[rotation].job(job).done:
                    return True
            left = None if end is None else end - time.monotonic()
            if left is not None and left <= 0:
                return False
            # Never acquire the rotation lock while holding the condition: completion
            # notifies under the rotation write lock, so the opposite order deadlocks.
            with self._cond:
                self._cond.wait(timeout=0.05 if left is None else min(0.05, left))

    # --- mode remote (nœud E <-> nœud D) --------------------------------- #
    def remote_requests(self) -> Dict[str, Dict[str, dict]]:
        """Files en attente d'une décision de D : {"vehicles": {type: payload}, "gates": {rot: payload}}."""
        with self._rw.read():
            return {"vehicles": {k: dict(v) for k, v in self._remote_pending.items()},
                    "gates": {k: dict(v) for k, v in self._gate_pending.items()}}

    def apply_remote_order(self, kind: str, key: str, order: dict) -> None:
        """Ordre de D. kind="vehicles" : order={"order": [[rot, job], ...], "reason", "policy_used"} ;
        kind="gates" : order={"stand": "S6"}."""
        with self._rw.write():
            if kind == "vehicles":
                self._remote_orders[key] = order
            elif kind == "gates":
                self._gate_orders[key] = order["stand"]
            else:
                raise ValueError(kind)

    def remote_fallback(self, kind: str, key: str) -> None:
        """D n'a pas répondu dans l'échéance : la prochaine décision est prise localement (MARGIN)."""
        with self._rw.write():
            (self._remote_fallback if kind == "vehicles" else self._gate_fallback).add(key)

    # ------------------------------------------------------------------ #
    # lecture d'état
    # ------------------------------------------------------------------ #
    def snapshot(self) -> dict:
        with self._rw.read():
            return self._snapshot()

    def metrics(self) -> dict:
        with self._rw.read():
            return self._metrics()

    def meta(self) -> dict:
        """Données statiques pour le front (hello) : carte, libellés, modèles d'avions."""
        return {"layout": self.cfg.layout(), "labels": dict(self.labels),
                "aircraft_models": {a.id: a.model for a in self.aircraft.values()},
                "flights": dict(self.flight_info), "scenario": self.scenario,
                "description": self.plan.description, "seed": self.seed,
                "clock_origin_s": self.cfg.clock_origin_s, "policies": list(POLICIES),
                "start_s": self.plan.start_s, "warmup_to_s": self.plan.warmup_to_s}

    def _export_rotation(self, rot: Rotation) -> dict:
        d = rot.to_dict()
        for jd in d["jobs"]:
            if jd["late"] and jd["status"] != JobStatus.DONE:
                jd["status"] = JobStatus.LATE
        d["flight"] = self.flight_of.get(rot.id, rot.id)
        d["model"] = self.aircraft[rot.aircraft].model
        return d

    def _aircraft_view(self, rot: Rotation) -> Optional[dict]:
        a = self.aircraft[rot.aircraft]
        z = 0.0
        x, y, h = a.x, a.y, a.heading
        if rot.state == RotationState.DEPARTED:
            return None
        if rot.state == RotationState.ARRIVING and self._in_dist.get(rot.id, 0.0) <= 0.0:
            path = self._in_path[rot.id]
            s = (rot.arrival - path.length / self.cfg.aircraft_taxi_speed) - self.t   # avant le toucher
            if s > self.cfg.approach_s:
                return None                                         # pas encore visible
            s = max(0.0, s)
            x0, y0 = self.cfg.aircraft_spawn
            x, y, h = x0 - s * self.cfg.approach_speed, y0, 0.0
            z = s * self.cfg.approach_speed * self.cfg.glide_slope
        elif rot.state == RotationState.TAXI_OUT:
            z = self._alt.get(rot.id, 0.0)
        return {"id": a.id, "x": round(x, 2), "y": round(y, 2), "z": round(z, 2),
                "heading": round(h, 1), "state": rot.state, "model": a.model}

    def _snapshot(self) -> dict:
        ac = [v for v in (self._aircraft_view(r) for r in self.rotations.values()) if v]
        vehicles = []
        for v in self.vehicles.values():
            d = v.to_dict()
            d["heading"] = round(self._veh_heading[v.id], 1)
            ref = self._veh_job.get(v.id)
            d["job"] = ref[1] if ref else None
            vehicles.append(d)
        stands = []
        for s in self.stands.values():
            d = s.to_dict()
            d["hold_until"] = self._hold.get(s.id) if self._hold.get(s.id, -1e18) > self.t else None
            d["available_at"] = self._stand_back.get(s.id)
            d["gate"] = self.cfg.gate_labels.get(s.id, s.id)
            stands.append(d)
        return {
            "t": self.t, "policy": self.policy, "speed": self.cfg.time_scale,
            "scenario": self.scenario, "dispatch_mode": self.dispatch_mode,
            "security_queue": self.security_queue,
            "layout": self.cfg.layout(),
            "rotations": [self._export_rotation(r) for r in self.rotations.values()],
            "vehicles": vehicles,
            "aircraft": ac,
            "stands": stands,
            "metrics": self._metrics(),
        }

    def _metrics(self) -> dict:
        res = {}
        queue: Dict[str, int] = {t: 0 for t in self.pools}
        for rot in self.rotations.values():
            for j in rot.jobs:
                if j.status == JobStatus.WAITING_RESOURCE:
                    queue[j.resource] += 1
        for vtype, pool in self.pools.items():
            res[vtype] = {"free": pool.free_count(), "total": pool.total, "queue": queue[vtype]}
        return {
            "on_time": self._counters["on_time"], "missed": self._counters["missed"],
            "total_delay_min": round(self._counters["delay_s"] / 60.0, 2),
            "avg_response_ms": round(statistics.fmean(self._resp_ms), 4) if self._resp_ms else 0.0,
            "resources": res,
            "dispatch": dict(self._dispatch_stats),
        }

    def tracking_table(self) -> Dict[str, dict]:
        """Table de suivi pour le nœud B : variables du modèle IA + état, par rotation."""
        with self._rw.read():
            out = {}
            for rot in self.rotations.values():
                if rot.state in (RotationState.TAXI_OUT, RotationState.DEPARTED):
                    continue
                out[rot.id] = {"flight": self.flight_of.get(rot.id), "stand": rot.stand,
                               "state": rot.state, "offblock": rot.offblock,
                               "features": risk_mod.features_for(rot), "risk": round(rot.risk, 4)}
            return out

    def check_invariants(self) -> None:
        """Lève AssertionError si une invariante du moteur est violée (utilisé par les tests)."""
        with self._rw.read():
            used: Dict[str, Tuple[str, str]] = {}
            for rot in self.rotations.values():
                for j in rot.jobs:
                    if j.status in (JobStatus.RUNNING,) and j.resource:
                        assert j.vehicle, f"{rot.id}:{j.name} RUNNING sans véhicule"
                    if j.vehicle and j.status != JobStatus.DONE:     # un job DONE garde son véhicule (historique)
                        assert j.vehicle not in used, f"véhicule {j.vehicle} affecté deux fois"
                        used[j.vehicle] = (rot.id, j.name)
                        assert j.vehicle in self.pools[j.resource].in_use
                    if j.status in (JobStatus.RUNNING, JobStatus.DONE):
                        for p in j.prereqs:
                            assert rot.job(p).done, f"{rot.id}:{j.name} démarré avant {p}"
            occ = [s.occupied_by for s in self.stands.values() if s.occupied_by]
            assert len(occ) == len(set(occ)), "un avion occupe deux stands"
            for s in self.stands.values():
                if s.occupied_by:
                    assert self.rotations[s.occupied_by].stand == s.id
            for pool in self.pools.values():
                assert pool.permits() == pool.free_count(), f"permits != libres ({pool.type})"
                for vid in pool.in_use:
                    assert vid in used, f"{vid} utilisé sans job"

    # ------------------------------------------------------------------ #
    # un sous-pas
    # ------------------------------------------------------------------ #
    def _emit(self, events: List[dict], type_: str, data: dict, src: Optional[str] = None) -> None:
        msg = self._factory.make(type_, src or SRC[type_], data, ts=self.t)
        events.append(msg)
        self.events.append(msg)

    def _note(self, text: str) -> None:
        self.notes.append((self.t, text))

    def _substep(self, dt: float, events: List[dict]) -> None:
        self.t += dt
        self._gate_pending = {}
        while self._scheduled and self._scheduled[0][0] <= self.t:
            _, name, data = self._scheduled.pop(0)
            self._apply_injection(name, dict(data), events)
        self._repairs(events)
        self._stands_back()
        self._reassign_gates(events)
        self._arrivals(events)
        self._release_ready_jobs(events)
        self._dispatch(events)
        self._move_vehicles(dt, events)
        self._progress_jobs(dt, events)
        self._late_check(events)
        self._move_aircraft(dt)
        if self.t - self._last_refresh >= 30.0:
            self._refresh_all(events)

    # --- injections ----------------------------------------------------- #
    def _apply_injection(self, name: str, data: dict, events: List[dict]) -> None:
        cfg = self.cfg
        if name == "FLIGHT_DELAY":
            rot = self.rotations[data["rotation"]]
            minutes = float(data.get("minutes", data.get("delay_min", 0.0)))
            if rot.state == RotationState.ARRIVING:
                rot.arrival += minutes * 60.0
                rot.delay_min += minutes
                self._emit(events, name, {"rotation": rot.id, "minutes": minutes, "delay_min": minutes,
                                          "new_arrival": rot.arrival})
            else:
                self._note(f"FLIGHT_DELAY ignoré : {rot.id} est déjà arrivé")
        elif name == "VEHICLE_BREAKDOWN":
            vid = data["vehicle"]
            v = self.vehicles[vid]
            pool = self.pools[v.type]
            was_used = pool.break_vehicle(vid)
            if was_used is None:
                return
            self._repair_at[vid] = self.t + cfg.breakdown_repair_min * 60.0
            interrupted = None
            job_ref = self._veh_job.get(vid)
            if was_used and job_ref:
                rid, jname = job_ref
                job = self.rotations[rid].job(jname)
                job.vehicle, job.status, job.requested_at = None, JobStatus.WAITING_RESOURCE, self.t
                interrupted = f"{rid}:{jname}"
            self._veh_job[vid] = None
            self._veh_dest[vid] = None
            self._veh_route[vid] = []
            self._emit(events, name, {"vehicle": vid, "type": v.type, "interrupted_job": interrupted,
                                      "repair_at": self._repair_at[vid]})
        elif name == "STAND_UNAVAILABLE":
            sid = data["stand"]
            minutes = float(data.get("minutes", cfg.stand_unavailable_min))
            self._set_stand_unavailable(sid, self.t + minutes * 60.0)
            self._emit(events, name, {"stand": sid, "minutes": minutes, "until": self.t + minutes * 60.0})
            self._reassign_gates(events)
        elif name == "SAFETY_ALERT":
            sid = data["stand"]
            until = self.t + float(data.get("seconds", cfg.safety_hold_s))
            self._hold[sid] = max(self._hold.get(sid, -math.inf), until)
            self._emit(events, name, {"stand": sid, "hold_until": until})
        elif name == "MAINTENANCE_ALERT":
            rot = self.rotations[data["rotation"]]
            extra = float(data.get("extra_min", cfg.maintenance_extra_min)) * 60.0
            job = rot.job("check")
            if not job.done:
                job.duration_s += extra
            self._emit(events, name, {"rotation": rot.id, "extra_min": extra / 60.0})
        elif name == "SECURITY_QUEUE":
            persons = int(data.get("persons", 0))
            self.security_queue = persons
            extra = max(0.0, persons - cfg.security_nominal_persons) / cfg.security_throughput_per_min * 60.0
            affected = []
            for rot in self.rotations.values():
                if rot.state in (RotationState.TAXI_OUT, RotationState.DEPARTED):
                    continue
                job = rot.job("board")
                if job.status in (JobStatus.PENDING, JobStatus.WAITING_RESOURCE):
                    job.duration_s += extra - self._queue_applied.get(rot.id, 0.0)
                    self._queue_applied[rot.id] = extra
                    affected.append(rot.id)
            self._emit(events, name, {"persons": persons, "extra_min": round(extra / 60.0, 2),
                                      "affected": affected})
        elif name == "FLIGHT_ADDED":
            self._add_flight(data, events)
        else:
            raise ValueError(name)

    def _add_flight(self, data: dict, events: List[dict]) -> None:
        """Nouveau vol (outil « Avion » du front) : il arrive à la porte demandée dès qu'elle est
        libre, au plus tôt dans `in_min` minutes. Modèle tiré selon les poids si non précisé."""
        cfg = self.cfg
        sid = data.get("stand") or (self._free_stands() or list(self.stands))[0]
        if sid not in self.stands:
            raise ValueError(f"porte inconnue : {sid!r}")
        models = list(cfg.model_weights)
        model = data.get("model") or self.rng.choices(models, [cfg.model_weights[m] for m in models])[0]
        if model not in cfg.pax_range:
            raise ValueError(f"modèle inconnu : {model!r}")
        pax = int(data.get("pax") or self.rng.randint(*cfg.pax_range[model]))
        # la porte se libère après le dernier vol qui y est attendu ou présent (+5 min de battement)
        busy = [r.offblock for r in self.rotations.values()
                if r.stand == sid and r.state in (RotationState.ARRIVING, *ACTIVE)]
        arrival = max(self.t + float(data.get("in_min", 2.0)) * 60.0, max(busy, default=-math.inf) + 300.0)
        offblock = arrival + float(data.get("turnaround_min", cfg.turnaround_min)) * 60.0
        n = len(self.rotations) + 1
        while f"R{n}" in self.rotations or f"A{n}" in self.aircraft:
            n += 1
        rid, aid = f"R{n}", f"A{n}"
        nums = [int(re.sub(r"\D", "", f) or 0) for f in self.flight_of.values()]
        flight = data.get("flight") or f"{cfg.flight_prefix}{max(nums, default=cfg.first_flight_number - 1) + 1}"
        sx, sy = cfg.aircraft_spawn
        self.aircraft[aid] = Aircraft(id=aid, model=model, pax=pax, x=sx, y=sy, heading=0.0)
        self._in_path[rid] = self._arrival_path(self.stands[sid])
        self.rotations[rid] = Rotation(id=rid, aircraft=aid, stand=sid, offblock=offblock,
                                       jobs=J.draw_jobs(cfg, self.rng, model), arrival=arrival)
        self.flight_of[rid] = flight
        self.flight_info[rid] = {"flight": flight, "pax": pax, "added": True}
        self._emit(events, "FLIGHT_ADDED", {"rotation": rid, "flight": flight, "model": model, "pax": pax,
                                            "stand": sid, "arrival": arrival, "offblock": offblock})
        self._note(f"{rid} ({flight}, {model}) ajouté : arrivée prévue au stand {sid}")

    def _set_stand_unavailable(self, sid: str, until: float) -> None:
        with self._stand_locks[sid]:
            self.stands[sid].available = False
            self._stand_back[sid] = max(self._stand_back.get(sid, 0.0), until)

    def _taken_stands(self) -> set:
        return {r.stand for r in self.rotations.values()
                if r.state in (RotationState.ARRIVING, *ACTIVE)}

    def _free_stands(self) -> List[str]:
        taken = self._taken_stands()
        return [sid for sid, st in self.stands.items()
                if st.available and not st.occupied_by and sid not in taken]

    def _find_alt_stand(self, rot: Rotation) -> Optional[str]:
        st = self.stands[rot.stand]
        return choose_gate(self._free_stands(), (st.x, st.y), self.cfg.stands)

    def _choose_alt_stand(self, rot: Rotation) -> Tuple[Optional[str], str]:
        """Nouvelle porte pour `rot` : décision locale, ou ordre de D en mode remote.
        Renvoie (stand ou None, raison)."""
        if self.dispatch_mode == "local":
            return self._find_alt_stand(rot), "porte d'origine indisponible"
        if rot.id in self._gate_orders:
            s = self._gate_orders.pop(rot.id)
            if s in self._free_stands():
                self._dispatch_stats["remote"] += 1
                return s, "ordre de D (réservation protégée par sémaphore)"
            self._note(f"ordre de D refusé : {s} n'est plus libre pour {rot.id}")
        elif rot.id in self._gate_fallback:
            self._gate_fallback.discard(rot.id)
            alt = self._find_alt_stand(rot)
            if alt:
                self._dispatch_stats["degraded"] += 1
            return alt, "MODE DÉGRADÉ : D sans réponse, porte choisie par E"
        free = self._free_stands()
        if free:
            st = self.stands[rot.stand]
            self._gate_pending[rot.id] = {
                "rotation": rot.id, "from": rot.stand, "candidates": free,
                "origin_xy": [st.x, st.y], "offblock": rot.offblock, "arrival": rot.arrival,
                "sim_t": self.t}
        return None, ""

    def _move_stand(self, rot: Rotation, alt: str, events: List[dict], why: str) -> None:
        old = rot.stand
        rot.stand = alt
        self._in_path[rot.id] = self._arrival_path(self.stands[alt])
        # la nouvelle trajectoire partage le tronçon piste -> voie d'aire : on ne recule jamais au-delà
        prefix = Path(self.cfg.arrival_route).length
        self._in_dist[rot.id] = min(self._in_dist.get(rot.id, 0.0), prefix)
        self._note(f"{rot.id} réaffecté {old} -> {alt}")
        self._emit(events, "DISPATCH_DECISION", {"decision": "MOVE_STAND", "rotation": rot.id,
                                                 "from": old, "to": alt, "reason": why})

    def _reassign_gates(self, events: List[dict]) -> None:
        """Rotation en approche vers un stand indisponible : on cherche une autre porte."""
        for rot in self.rotations.values():
            if rot.state != RotationState.ARRIVING or self.stands[rot.stand].available:
                continue
            alt, why = self._choose_alt_stand(rot)
            if alt:
                self._move_stand(rot, alt, events, why)

    def _repairs(self, events: List[dict]) -> None:
        for vid, at in list(self._repair_at.items()):
            if self.t >= at:
                del self._repair_at[vid]
                v = self.vehicles[vid]
                if self.pools[v.type].repair(vid):
                    self._send_vehicle(v, self._home[vid])
                    v.state = VehicleState.MOVING
                    self._note(f"{vid} réparé")

    def _stands_back(self) -> None:
        for sid, until in list(self._stand_back.items()):
            if self.t >= until:
                del self._stand_back[sid]
                with self._stand_locks[sid]:
                    self.stands[sid].available = True
                self._note(f"stand {sid} de nouveau disponible")

    # --- arrivées ------------------------------------------------------- #
    def _arrivals(self, events: List[dict]) -> None:
        cfg = self.cfg
        for rot in self.rotations.values():
            if rot.state != RotationState.ARRIVING:
                continue
            ac = self.aircraft[rot.aircraft]
            path = self._in_path[rot.id]
            dist_left = max(0.0, rot.arrival - self.t) * cfg.aircraft_taxi_speed
            d = max(self._in_dist.get(rot.id, 0.0), path.length - dist_left)
            st = self.stands[rot.stand]
            if (not st.available or st.occupied_by) and d >= path.length - 120.0:
                d = min(d, max(0.0, path.length - 120.0))           # attend sur la voie d'aire
            self._in_dist[rot.id] = max(0.0, d)
            ac.x, ac.y, ac.heading = path.at(self._in_dist[rot.id])
            if self.t < rot.arrival or not st.available or st.occupied_by:
                continue
            with self._stand_locks[st.id]:
                st.occupied_by = rot.id
            late = (self.t - rot.arrival) / 60.0
            if late > 1e-6:
                rot.delay_min += late
                rot.arrival = self.t
            rot.state = RotationState.AT_STAND
            ac.x, ac.y, ac.heading = st.x, st.y, st.heading
            self._note(f"{rot.id} ({ac.model}, {ac.pax} pax) arrive au stand {st.id}")

    # --- jobs ----------------------------------------------------------- #
    def _release_ready_jobs(self, events: List[dict]) -> None:
        for rot in self.rotations.values():
            if rot.state not in ACTIVE:
                continue
            for job in rot.jobs:
                if job.status != JobStatus.PENDING or not all(rot.job(p).done for p in job.prereqs):
                    continue
                if job.resource is None:
                    job.status, job.started_at = JobStatus.RUNNING, self.t
                    self._emit(events, "JOB_STARTED", {"rotation": rot.id, "job": job.name, "vehicle": None})
                else:
                    job.status, job.requested_at = JobStatus.WAITING_RESOURCE, self.t
                    self._emit(events, "RESOURCE_REQUEST",
                               {"rotation": rot.id, "job": job.name, "resource": job.resource})

    def _busy_remaining(self, vtype: str) -> List[float]:
        out = []
        for vid in self.pools[vtype].in_use:
            ref = self._veh_job.get(vid)
            if not ref:
                continue
            rot = self.rotations[ref[0]]
            job = rot.job(ref[1])
            model = self.aircraft[rot.aircraft].model
            out.append(J.expected_duration_s(self.cfg, job.name, model) * (1.0 - job.progress))
        return out

    def _admission_vehicle_slots(self, vtype: str) -> List[Tuple[float, float, float]]:
        """Estimate each usable vehicle's next availability and position for admission."""
        pool = self.pools[vtype]
        slots = []
        for vehicle in pool.vehicles.values():
            if vehicle.state == VehicleState.BROKEN:
                continue
            if vehicle.id not in pool.in_use:
                slots.append((0.0, vehicle.x, vehicle.y))
                continue
            ref = self._veh_job.get(vehicle.id)
            if ref is None:
                slots.append((math.inf, vehicle.x, vehicle.y))
                continue
            rotation = self.rotations[ref[0]]
            job = rotation.job(ref[1])
            stand = self.stands[rotation.stand]
            remaining = job.duration_s * (1.0 - job.progress)
            eta = 0.0
            if vehicle.state == VehicleState.MOVING:
                destination = self._veh_dest.get(vehicle.id)
                if destination is not None:
                    eta = math.hypot(vehicle.x - destination[0],
                                     vehicle.y - destination[1]) / self.cfg.vehicle_speed
                if job.started_at is not None:
                    eta += remaining
                else:
                    eta += job.duration_s
            elif vehicle.state == VehicleState.WORKING:
                eta = remaining
            slots.append((eta, stand.x, stand.y))
        return slots

    def _refresh(self, rot: Rotation) -> None:
        if rot.state in (RotationState.TAXI_OUT, RotationState.DEPARTED):
            return
        model = self.aircraft[rot.aircraft].model
        rot.margin = J.margin_s(self.cfg, rot, model, self.t)
        rot.risk = float(self.risk_fn(risk_mod.features_for(rot)))

    def _refresh_all(self, events: List[dict]) -> None:
        self._last_refresh = self.t
        for rot in self.rotations.values():
            if rot.state == RotationState.DEPARTED:
                continue
            self._refresh(rot)
            if rot.state in (RotationState.TAXI_OUT,):
                continue
            b = _risk_bucket(rot.risk)
            if self._risk_bucket.get(rot.id) != b:
                self._risk_bucket[rot.id] = b
                self._emit(events, "RISK_UPDATED", {"rotation": rot.id, "risk": round(rot.risk, 3),
                                                    "margin_s": round(rot.margin, 1)})

    def _order(self, vtype: str, reqs: List[dict], policy: Optional[str] = None) -> Tuple[List[dict], str]:
        for r in reqs:
            self._refresh(self.rotations[r["rotation"]])
        return decide.order_requests(
            vtype, reqs, self.rotations, self.t, policy or self.policy, self.risk_fn, self.cfg,
            free=self.pools[vtype].free_count(), busy_remaining=self._busy_remaining(vtype),
            aircraft_models={a.id: a.model for a in self.aircraft.values()},
            vehicle_slots=self._admission_vehicle_slots(vtype))

    def _remote_payload(self, vtype: str, reqs: List[dict]) -> dict:
        """Tout ce dont D a besoin pour décider exactement comme le moteur (voir dispatch/decide.py)."""
        involved = {r["rotation"] for r in reqs}
        for rid in involved:
            self._refresh(self.rotations[rid])
        return {
            "resource": vtype, "sim_t": self.t,
            "requests": [dict(r) for r in reqs],
            "rotations": {rid: self.rotations[rid].to_dict() for rid in involved},
            "models": {self.rotations[rid].aircraft: self.aircraft[self.rotations[rid].aircraft].model
                       for rid in involved},
            "free": self.pools[vtype].free_count(),
            "busy_remaining": self._busy_remaining(vtype),
            "vehicle_slots": [list(s) if math.isfinite(s[0]) else [1e9, s[1], s[2]]
                              for s in self._admission_vehicle_slots(vtype)],
        }

    def _remote_order(self, vtype: str, reqs: List[dict]) -> Optional[Tuple[List[dict], str, str]]:
        """Mode remote : ordre de D s'il est arrivé, repli MARGIN s'il est forcé, sinon None (attendre)."""
        if vtype in self._remote_orders:
            o = self._remote_orders.pop(vtype)
            by_key = {(r["rotation"], r["job"]): r for r in reqs}
            ordered = [by_key.pop((k[0], k[1])) for k in o.get("order", []) if (k[0], k[1]) in by_key]
            ordered += sorted(by_key.values(), key=lambda r: (r["since"], r["rotation"], r["job"]))
            self._dispatch_stats["remote"] += 1
            return ordered, f"D: {o.get('reason', '')}", o.get("policy_used", self.policy)
        if vtype in self._remote_fallback:
            self._remote_fallback.discard(vtype)
            ordered, reason = self._order(vtype, reqs, policy="MARGIN")
            self._dispatch_stats["degraded"] += 1
            return ordered, f"MODE DÉGRADÉ (D sans réponse dans l'échéance) | {reason}", "MARGIN(dégradé)"
        self._remote_pending[vtype] = self._remote_payload(vtype, reqs)
        return None

    def _dispatch(self, events: List[dict]) -> None:
        self._remote_pending = {}
        by_type: Dict[str, List[dict]] = {}
        for rot in self.rotations.values():
            if rot.state not in ACTIVE or self.t < self._hold.get(rot.stand, -math.inf):
                continue
            for j in rot.jobs:
                if j.status == JobStatus.WAITING_RESOURCE:
                    by_type.setdefault(j.resource, []).append(
                        {"rotation": rot.id, "job": j.name, "resource": j.resource, "since": j.requested_at})
        for vtype, reqs in by_type.items():
            pool = self.pools[vtype]
            if pool.free_count() == 0:
                continue
            t0 = time.perf_counter()
            if self.dispatch_mode == "remote":
                got = self._remote_order(vtype, reqs)
                if got is None:
                    continue
                ordered, reason, used = got
            else:
                ordered, reason = self._order(vtype, reqs)
                used = ordered[0].get("policy_used", self.policy) if ordered else self.policy
                self._dispatch_stats["local"] += 1
            granted = []
            for r in ordered:
                rot = self.rotations[r["rotation"]]
                st = self.stands[rot.stand]
                veh = pool.try_acquire(st.x, st.y)
                if veh is None:
                    break
                job = rot.job(r["job"])
                job.vehicle, job.status = veh.id, JobStatus.RUNNING
                veh.state, veh.target, veh.rotation = VehicleState.MOVING, st.id, rot.id
                self._send_vehicle(veh, self._service_point(vtype, st))
                self._veh_job[veh.id] = (rot.id, job.name)
                granted.append({"rotation": rot.id, "job": job.name, "vehicle": veh.id})
                self._emit(events, "RESOURCE_GRANTED",
                           {"rotation": rot.id, "job": job.name, "resource": vtype, "vehicle": veh.id,
                            "policy": used, "reason": reason})
            if granted:
                self._resp_ms.append((time.perf_counter() - t0) * 1000.0)
                self._emit(events, "DISPATCH_DECISION", {
                    "decision": "GRANT", "resource": vtype, "policy": self.policy, "policy_used": used,
                    "reason": reason, "order": [f"{r['rotation']}:{r['job']}" for r in ordered],
                    "granted": granted, "quiet": True})

    # --- véhicules -------------------------------------------------------- #
    def _service_point(self, vtype: str, st: Stand) -> Tuple[float, float]:
        dx, dy = self.cfg.service_points.get(vtype, (0.0, 0.0))
        return (st.x + dx, st.y + dy)

    def _send_vehicle(self, v: Vehicle, dest: Tuple[float, float]) -> None:
        """Itinéraire par la route de service : rejoindre la route, la suivre, puis le point final."""
        road = self.cfg.service_road_y
        route = [(v.x, road), (dest[0], road), dest]
        clean: List[Tuple[float, float]] = []
        prev = (v.x, v.y)
        for p in route:
            if math.hypot(p[0] - prev[0], p[1] - prev[1]) > 0.5:
                clean.append(p)
                prev = p
        self._veh_route[v.id] = clean or [dest]
        self._veh_dest[v.id] = dest

    def _move_vehicles(self, dt: float, events: List[dict]) -> None:
        for v in self.vehicles.values():
            dest = self._veh_dest.get(v.id)
            if v.state == VehicleState.BROKEN or dest is None:
                continue
            budget = self.cfg.vehicle_speed * dt
            route = self._veh_route[v.id] or [dest]
            while route and budget > 0:
                tx, ty = route[0]
                d = math.hypot(tx - v.x, ty - v.y)
                if d > 1e-9:
                    self._veh_heading[v.id] = heading_deg(tx - v.x, ty - v.y)
                if d <= budget:
                    v.x, v.y = tx, ty
                    budget -= d
                    route.pop(0)
                else:
                    k = budget / d
                    v.x, v.y = v.x + (tx - v.x) * k, v.y + (ty - v.y) * k
                    budget = 0.0
            self._veh_route[v.id] = route
            if route:
                continue
            self._veh_dest[v.id] = None
            ref = self._veh_job.get(v.id)
            if ref:
                rot = self.rotations[ref[0]]
                job = rot.job(ref[1])
                v.state = VehicleState.WORKING
                self._veh_heading[v.id] = self.cfg.service_headings.get(v.type, self._veh_heading[v.id])
                if job.started_at is None:
                    job.started_at = self.t
                    self._emit(events, "JOB_STARTED", {"rotation": rot.id, "job": job.name, "vehicle": v.id})
                if job.name == "pushback":
                    rot.state = RotationState.PUSHBACK
            else:
                v.state, v.target = VehicleState.IDLE, None

    def _progress_jobs(self, dt: float, events: List[dict]) -> None:
        for rot in self.rotations.values():
            if rot.state not in ACTIVE or self.t < self._hold.get(rot.stand, -math.inf):
                continue
            for job in rot.jobs:
                if job.status != JobStatus.RUNNING:
                    continue
                if job.resource is not None:
                    v = self.vehicles.get(job.vehicle) if job.vehicle else None
                    if v is None or v.state != VehicleState.WORKING:
                        continue
                job.progress = min(1.0, job.progress + dt / job.duration_s)
                if job.progress >= 1.0:
                    self._complete(rot, job, events)

    def _complete(self, rot: Rotation, job: Job, events: List[dict]) -> None:
        job.status, job.progress, job.finished_at = JobStatus.DONE, 1.0, self.t
        vid = job.vehicle
        if vid:
            v = self.vehicles[vid]
            self.pools[v.type].release(vid)
            self._veh_job[vid] = None
            v.state, v.target, v.rotation = VehicleState.MOVING, None, None
            self._send_vehicle(v, self._home[vid])
        self._emit(events, "JOB_COMPLETED", {"rotation": rot.id, "job": job.name, "vehicle": vid})
        with self._cond:
            self._cond.notify_all()
        if job.name == "pushback":
            self._depart(rot, events)

    def _depart(self, rot: Rotation, events: List[dict]) -> None:
        on_time = self.t <= rot.offblock
        rot.on_time, rot.departed_at, rot.state = on_time, self.t, RotationState.TAXI_OUT
        with self._stand_locks[rot.stand]:
            self.stands[rot.stand].occupied_by = None
        st = self.stands[rot.stand]
        self._out_path[rot.id] = Path([(st.x, st.y), (st.x, self.cfg.taxi_lane_y), *self.cfg.departure_route])
        self._taxi_start[rot.id] = self.t
        rot.margin = rot.offblock - self.t
        rot.risk = 0.0
        late_s = max(0.0, self.t - rot.offblock)
        if on_time:
            self._counters["on_time"] += 1
        else:
            self._counters["missed"] += 1
            self._counters["delay_s"] += late_s
        self._emit(events, "FLIGHT_DEPARTED" if on_time else "FLIGHT_MISSED",
                   {"rotation": rot.id, "stand": rot.stand, "late_min": round(late_s / 60.0, 2),
                    "offblock": rot.offblock})

    def _late_check(self, events: List[dict]) -> None:
        for rot in self.rotations.values():
            if rot.state in (RotationState.TAXI_OUT, RotationState.DEPARTED) or self.t <= rot.offblock:
                continue
            fresh = [j for j in rot.jobs if not j.done and not j.late]
            if fresh and rot.state != RotationState.ARRIVING:
                for j in fresh:
                    j.late = True
                self._emit(events, "JOB_LATE", {"rotation": rot.id, "jobs": [j.name for j in fresh],
                                                "job": fresh[-1].name})

    def _move_aircraft(self, dt: float) -> None:
        cfg = self.cfg
        for rot in self.rotations.values():
            if rot.state != RotationState.TAXI_OUT:
                continue
            ac = self.aircraft[rot.aircraft]
            path = self._out_path[rot.id]
            d = (self.t - self._taxi_start[rot.id]) * cfg.aircraft_taxi_speed
            if d < path.length:
                ac.x, ac.y, ac.heading = path.at(d)
                if d < cfg.pushback_m:
                    ac.heading = cfg.stand_heading          # repoussage : l'avion recule, nez au terminal
                continue
            # décollage : accélération constante le long de la piste, rotation, montée
            if rot.id not in self._takeoff_start:
                self._takeoff_start[rot.id] = self.t
            tau = self.t - self._takeoff_start[rot.id]
            x0 = path.points[-1][0]
            dx = 0.5 * cfg.takeoff_accel * tau * tau
            speed = cfg.takeoff_accel * tau
            x_rot = 0.5 * cfg.rotate_speed ** 2 / cfg.takeoff_accel
            ac.x, ac.y, ac.heading = x0 + dx, cfg.runway_start[1], 0.0
            self._alt[rot.id] = max(0.0, dx - x_rot) * cfg.climb_gradient if speed >= cfg.rotate_speed else 0.0
            if self._alt[rot.id] >= cfg.departed_altitude:
                rot.state = RotationState.DEPARTED
                self._note(f"{rot.id} a décollé")
