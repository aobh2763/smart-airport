"""
sim/engine.py  [Claude 1]

Moteur de simulation à pas de temps. API figée (SPEC) :

    ap = Airport(seed=1, policy="FCFS", scenario="default")
    events = ap.step(dt)                 # avance de dt s SIM ; renvoie les événements (enveloppes)
    ap.inject("FLIGHT_DELAY", {...})     # événement externe (pris en compte tout de suite)
    ap.set_policy("MARGIN")
    ap.snapshot(); ap.metrics(); ap.is_finished()

Thread-safety : un RWLock protège la table des rotations (step/inject = écrivains,
snapshot/metrics = lecteurs). Ordre des verrous : RW -> stand -> pool -> véhicule (voir sim/sync.py).
Déterminisme : appelé depuis un seul thread avec la même seed, le résultat est identique.

Décisions de modélisation (documentées pour le rapport) :
 - L'off-block est la deadline pour QUITTER le stand : une rotation est "à l'heure" si son job
   `pushback` se termine avant `offblock`. Un FLIGHT_DELAY décale l'arrivée, pas l'off-block.
 - Les durées réelles des jobs sont tirées à la création du scénario (seed) ; le dispatcher ne voit
   que les durées espérées.
 - Les véhicules roulent à 8 m/s (temps sim) du dépôt/de leur position vers le stand ; le travail
   ne progresse qu'une fois le véhicule arrivé. Les véhicules libres retournent au dépôt.
 - avg_response_ms = temps MURAL moyen d'une décision du dispatcher (tri + contrôle d'admission +
   attributions), pas un temps simulé.
"""
from __future__ import annotations

import math
import random
import statistics
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from common.config import Config, POLICIES, default_config
from common.messages import INJECTABLE, MessageFactory
from common.models import (Aircraft, Job, JobStatus, Rotation, RotationState, Stand,
                           Vehicle, VehicleState)
from dispatch import admission, policies
from dispatch import risk as risk_mod
from sim import jobs as J
from sim.movement import Path, heading_deg, move_toward
from sim.resources import VehiclePool
from sim.sync import RWLock

ACTIVE = (RotationState.AT_STAND, RotationState.PUSHBACK)
SRC = {  # nœud émetteur logique de chaque type d'événement
    "FLIGHT_DELAY": "A", "STAND_UNAVAILABLE": "A", "SAFETY_ALERT": "A", "MAINTENANCE_ALERT": "A",
    "JOB_LATE": "B", "RESOURCE_REQUEST": "B", "FLIGHT_DEPARTED": "B", "FLIGHT_MISSED": "B",
    "RISK_UPDATED": "C",
    "RESOURCE_GRANTED": "D", "DISPATCH_DECISION": "D", "DISPATCH_ORDER": "D",
    "JOB_STARTED": "E", "JOB_COMPLETED": "E", "VEHICLE_BREAKDOWN": "E",
}


def _risk_bucket(r: float) -> int:
    return 0 if r < 0.33 else (1 if r < 0.66 else 2)


class Airport:
    # ------------------------------------------------------------------ #
    # construction
    # ------------------------------------------------------------------ #
    def __init__(self, seed: int = 1, policy: Optional[str] = None, scenario: str = "default",
                 config: Optional[Config] = None) -> None:
        self.cfg = config or default_config()
        policy = policy or self.cfg.default_policy
        if policy not in POLICIES:
            raise ValueError(f"politique inconnue : {policy!r}")
        self.seed, self.scenario, self.policy = seed, scenario, policy
        self.rng = random.Random(seed)
        self.t = 0.0
        self.step_size = self.cfg.default_step_s
        self.risk_fn: Callable[[dict], float] = risk_mod.risk

        self._rw = RWLock()
        self._cond = threading.Condition()             # signalé à chaque JOB_COMPLETED
        self._factory = MessageFactory()               # ids déterministes par moteur
        self._outbox: List[dict] = []
        self.events: List[dict] = []                   # journal complet
        self.notes: List[Tuple[float, str]] = []       # journal lisible (arrivées, etc.)
        self._resp_ms: List[float] = []

        cfg = self.cfg
        self.stands: Dict[str, Stand] = {sid: Stand(id=sid, x=x, y=y, heading=cfg.stand_heading)
                                         for sid, (x, y) in cfg.stands.items()}
        self._stand_locks = {sid: threading.Lock() for sid in self.stands}     # rang 2
        self._stand_back: Dict[str, float] = {}        # stand indisponible jusqu'à t
        self._hold: Dict[str, float] = {}              # arrêt sécurité jusqu'à t

        self.vehicles: Dict[str, Vehicle] = {}
        self.pools: Dict[str, VehiclePool] = {}
        for vid, vtype in cfg.vehicle_ids().items():
            self.vehicles[vid] = Vehicle(id=vid, type=vtype, x=cfg.depot[0], y=cfg.depot[1])
        for vtype in cfg.resources:
            self.pools[vtype] = VehiclePool(vtype, [v for v in self.vehicles.values() if v.type == vtype])
        self._veh_dest: Dict[str, Optional[Tuple[float, float]]] = {v: None for v in self.vehicles}
        self._veh_job: Dict[str, Optional[Tuple[str, str]]] = {v: None for v in self.vehicles}
        self._repair_at: Dict[str, float] = {}

        self.aircraft: Dict[str, Aircraft] = {}
        self.rotations: Dict[str, Rotation] = {}
        self._in_path: Dict[str, Path] = {}
        self._in_dist: Dict[str, float] = {}
        self._out_path: Dict[str, Path] = {}
        self._taxi_start: Dict[str, float] = {}
        self._risk_bucket: Dict[str, int] = {}
        self._last_refresh = -1e9
        self._scheduled: List[Tuple[float, str, dict]] = []
        self._counters = {"on_time": 0, "missed": 0, "delay_s": 0.0}

        self._build_scenario(scenario)

    # ------------------------------------------------------------------ #
    # scénarios
    # ------------------------------------------------------------------ #
    def _build_scenario(self, scenario: str) -> None:
        cfg = self.cfg
        if scenario not in ("default", "demo"):
            raise ValueError(f"scénario inconnu : {scenario!r}")
        models = list(cfg.model_weights)
        weights = [cfg.model_weights[m] for m in models]
        sx0, sy0 = cfg.aircraft_spawn
        for i in range(cfg.n_aircraft):
            aid, rid, sid = f"A{i + 1}", f"R{i + 1}", f"S{i + 1}"
            model = self.rng.choices(models, weights)[0]
            pax = self.rng.randint(*cfg.pax_range[model])
            arrival = cfg.first_arrival_s + i * cfg.arrival_interval_min * 60.0
            offblock = arrival + cfg.turnaround_min * 60.0
            jobs = J.draw_jobs(cfg, self.rng, model)
            stx, sty = self.stands[sid].x, self.stands[sid].y
            path = Path([(sx0, sy0), cfg.holding, (stx, 60.0), (stx, sty)])
            self._in_path[rid] = path
            self.aircraft[aid] = Aircraft(id=aid, model=model, pax=pax, x=sx0, y=sy0, heading=180.0)
            self.rotations[rid] = Rotation(id=rid, aircraft=aid, stand=sid, offblock=offblock,
                                           jobs=jobs, arrival=arrival)
        if scenario == "demo" and cfg.n_aircraft >= 6:
            self._scheduled = [
                (240.0, "FLIGHT_DELAY", {"rotation": "R4", "minutes": 25}),
                (300.0, "STAND_UNAVAILABLE", {"stand": "S6", "minutes": cfg.stand_unavailable_min}),
                (1500.0, "VEHICLE_BREAKDOWN", {"vehicle": "FUEL1"}),
                (1800.0, "MAINTENANCE_ALERT", {"rotation": "R2", "extra_min": 8}),
                (2400.0, "SAFETY_ALERT", {"stand": "S2"}),
            ]
        self._scheduled.sort(key=lambda x: x[0])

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
            self._apply_injection(name, data or {}, self._outbox)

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

    # ------------------------------------------------------------------ #
    # lecture d'état
    # ------------------------------------------------------------------ #
    def snapshot(self) -> dict:
        with self._rw.read():
            return self._snapshot()

    def metrics(self) -> dict:
        with self._rw.read():
            return self._metrics()

    def _export_rotation(self, rot: Rotation) -> dict:
        d = rot.to_dict()
        for jd in d["jobs"]:
            if jd["late"] and jd["status"] != JobStatus.DONE:
                jd["status"] = JobStatus.LATE
        return d

    def _snapshot(self) -> dict:
        ac = []
        for rot in self.rotations.values():
            a = self.aircraft[rot.aircraft]
            ac.append({"id": a.id, "x": round(a.x, 2), "y": round(a.y, 2),
                       "heading": round(a.heading, 1), "state": rot.state})
        return {
            "t": self.t, "policy": self.policy, "speed": self.cfg.time_scale,
            "layout": self.cfg.layout(),
            "rotations": [self._export_rotation(r) for r in self.rotations.values()],
            "vehicles": [v.to_dict() for v in self.vehicles.values()],
            "aircraft": ac,
            "stands": [s.to_dict() for s in self.stands.values()],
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
        }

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
        while self._scheduled and self._scheduled[0][0] <= self.t:
            _, name, data = self._scheduled.pop(0)
            self._apply_injection(name, data, events)
        self._repairs(events)
        self._stands_back()
        self._arrivals(events)
        self._release_ready_jobs(events)
        self._dispatch(events)
        self._move_vehicles(dt, events)
        self._progress_jobs(dt, events)
        self._late_check(events)
        self._move_aircraft()
        if self.t - self._last_refresh >= 30.0:
            self._refresh_all(events)

    # --- injections ----------------------------------------------------- #
    def _apply_injection(self, name: str, data: dict, events: List[dict]) -> None:
        cfg = self.cfg
        if name == "FLIGHT_DELAY":
            rot = self.rotations[data["rotation"]]
            minutes = float(data["minutes"])
            if rot.state == RotationState.ARRIVING:
                rot.arrival += minutes * 60.0
                rot.delay_min += minutes
                self._emit(events, name, {"rotation": rot.id, "minutes": minutes,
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
            self._emit(events, name, {"vehicle": vid, "type": v.type, "interrupted_job": interrupted,
                                      "repair_at": self._repair_at[vid]})
        elif name == "STAND_UNAVAILABLE":
            sid = data["stand"]
            minutes = float(data.get("minutes", cfg.stand_unavailable_min))
            self._set_stand_unavailable(sid, self.t + minutes * 60.0)
            self._emit(events, name, {"stand": sid, "until": self.t + minutes * 60.0})
        elif name == "SAFETY_ALERT":
            sid = data["stand"]
            until = self.t + float(data.get("seconds", cfg.safety_hold_s))
            self._hold[sid] = max(self._hold.get(sid, 0.0), until)
            self._emit(events, name, {"stand": sid, "hold_until": until})
        elif name == "MAINTENANCE_ALERT":
            rot = self.rotations[data["rotation"]]
            extra = float(data.get("extra_min", 10.0)) * 60.0
            job = rot.job("check")
            if not job.done:
                job.duration_s += extra
            self._emit(events, name, {"rotation": rot.id, "extra_min": extra / 60.0})
        else:
            raise ValueError(name)

    def _set_stand_unavailable(self, sid: str, until: float) -> None:
        with self._stand_locks[sid]:
            self.stands[sid].available = False
            self._stand_back[sid] = max(self._stand_back.get(sid, 0.0), until)
        # une rotation encore en approche est réaffectée si un autre stand est libre
        for rot in self.rotations.values():
            if rot.state == RotationState.ARRIVING and rot.stand == sid:
                alt = self._find_alt_stand()
                if alt:
                    self._note(f"{rot.id} réaffecté {sid} -> {alt}")
                    rot.stand = alt

    def _find_alt_stand(self) -> Optional[str]:
        taken = {r.stand for r in self.rotations.values()
                 if r.state in (RotationState.ARRIVING, *ACTIVE, RotationState.PUSHBACK)}
        for sid, st in self.stands.items():
            if st.available and not st.occupied_by and sid not in taken:
                return sid
        return None

    def _repairs(self, events: List[dict]) -> None:
        for vid, at in list(self._repair_at.items()):
            if self.t >= at:
                del self._repair_at[vid]
                v = self.vehicles[vid]
                if self.pools[v.type].repair(vid):
                    self._veh_dest[vid] = self.cfg.depot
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
            self._in_dist[rot.id] = d
            ac.x, ac.y, ac.heading = path.at(d)
            if self.t < rot.arrival:
                continue
            st = self.stands[rot.stand]
            if not st.available or st.occupied_by:
                alt = self._find_alt_stand()
                if not alt:
                    continue                       # attend qu'un stand se libère
                self._note(f"{rot.id} réaffecté {rot.stand} -> {alt}")
                rot.stand, st = alt, self.stands[alt]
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

    def _order(self, vtype: str, reqs: List[dict]) -> Tuple[List[dict], str]:
        for r in reqs:
            self._refresh(self.rotations[r["rotation"]])
        ordered = policies.prioritize(reqs, self.rotations, self.t, self.policy, self.risk_fn, self.cfg)
        reason = ordered[0].get("reason", "") if ordered else ""
        if self.policy != "FCFS" and len(reqs) > 1:
            base = policies.prioritize(reqs, self.rotations, self.t, "FCFS", self.risk_fn, self.cfg)
            key = lambda lst: [(r["rotation"], r["job"]) for r in lst]
            if key(base) != key(ordered):
                ok, why = admission.check(
                    ordered, base, self.pools[vtype].free_count(), self._busy_remaining(vtype),
                    self.t, self.rotations, {a.id: a.model for a in self.aircraft.values()}, self.cfg,
                    vehicle_slots=self._admission_vehicle_slots(vtype),
                    vehicle_speed=self.cfg.vehicle_speed)
                reason = f"{ordered[0]['policy_used']}: {reason} | admission {why}"
                if not ok:
                    ordered = base
            else:
                reason = f"{ordered[0]['policy_used']}: {reason} | même ordre que FCFS"
        return ordered, reason

    def _dispatch(self, events: List[dict]) -> None:
        by_type: Dict[str, List[dict]] = {}
        for rot in self.rotations.values():
            if rot.state not in ACTIVE or self.t < self._hold.get(rot.stand, 0.0):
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
            ordered, reason = self._order(vtype, reqs)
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
                self._veh_dest[veh.id] = (st.x, st.y)
                self._veh_job[veh.id] = (rot.id, job.name)
                granted.append({"rotation": rot.id, "job": job.name, "vehicle": veh.id})
                self._emit(events, "RESOURCE_GRANTED",
                           {"rotation": rot.id, "job": job.name, "resource": vtype, "vehicle": veh.id})
            if granted:
                self._resp_ms.append((time.perf_counter() - t0) * 1000.0)
                self._emit(events, "DISPATCH_DECISION", {
                    "resource": vtype, "policy": self.policy, "reason": reason,
                    "order": [f"{r['rotation']}:{r['job']}" for r in ordered],
                    "granted": granted})

    def _move_vehicles(self, dt: float, events: List[dict]) -> None:
        sp = self.cfg.vehicle_speed * dt
        for v in self.vehicles.values():
            dest = self._veh_dest.get(v.id)
            if v.state == VehicleState.BROKEN or dest is None:
                continue
            v.x, v.y, arrived = move_toward(v.x, v.y, dest[0], dest[1], sp)
            if not arrived:
                continue
            self._veh_dest[v.id] = None
            ref = self._veh_job.get(v.id)
            if ref:
                rot = self.rotations[ref[0]]
                job = rot.job(ref[1])
                v.state = VehicleState.WORKING
                if job.started_at is None:
                    job.started_at = self.t
                    self._emit(events, "JOB_STARTED", {"rotation": rot.id, "job": job.name, "vehicle": v.id})
                if job.name == "pushback":
                    rot.state = RotationState.PUSHBACK
            else:
                v.state, v.target = VehicleState.IDLE, None

    def _progress_jobs(self, dt: float, events: List[dict]) -> None:
        for rot in self.rotations.values():
            if rot.state not in ACTIVE or self.t < self._hold.get(rot.stand, 0.0):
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
            self._veh_dest[vid] = self.cfg.depot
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
        self._out_path[rot.id] = Path([(st.x, st.y), (st.x, 60.0), self.cfg.holding, self.cfg.runway_start])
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
                self._emit(events, "JOB_LATE", {"rotation": rot.id, "jobs": [j.name for j in fresh]})

    def _move_aircraft(self) -> None:
        for rot in self.rotations.values():
            if rot.state not in (RotationState.TAXI_OUT,):
                continue
            ac = self.aircraft[rot.aircraft]
            path = self._out_path[rot.id]
            d = (self.t - self._taxi_start[rot.id]) * self.cfg.aircraft_taxi_speed
            ac.x, ac.y, ac.heading = path.at(d)
            if d >= path.length:
                rot.state = RotationState.DEPARTED
                self._note(f"{rot.id} a quitté la zone")
