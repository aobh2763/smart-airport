"""Admission guard for comparing a proposed ready-queue order with FCFS.

The estimate can include vehicle positions and travel time when supplied by the
engine. It is still not a hard real-time safety proof: future arrivals, disruptions,
and queues for other resource types are outside this short-horizon model.
"""
from __future__ import annotations

import math
from typing import Dict, List, Tuple

from common.config import Config
from common.models import Rotation
from sim import jobs as J


def _simulate(order: List[dict], free: int, busy_remaining: List[float], now: float,
              rotations: Dict[str, Rotation], aircraft_model: Dict[str, str],
              cfg: Config, vehicle_slots: List[Tuple[float, float, float]] | None = None,
              vehicle_speed: float | None = None) -> Dict[Tuple[str, str], bool]:
    if vehicle_speed is not None and vehicle_speed <= 0:
        raise ValueError("vehicle_speed doit être positif")
    if vehicle_slots is None:
        slots = [(0.0, cfg.depot[0], cfg.depot[1]) for _ in range(free)]
        slots.extend((max(0.0, b), cfg.depot[0], cfg.depot[1]) for b in busy_remaining)
        speed = None
    else:
        slots = list(vehicle_slots)
        speed = vehicle_speed or cfg.vehicle_speed

    successors: Dict[str, List[str]] = {spec.name: [] for spec in cfg.job_specs}
    for spec in cfg.job_specs:
        for prereq in spec.prereqs:
            successors[prereq].append(spec.name)

    def duration(rot: Rotation, job_name: str, model: str) -> float:
        job = rot.job(job_name)
        return job.duration_s or J.expected_duration_s(cfg, job_name, model)

    def tail_after(rot: Rotation, model: str, job_name: str) -> float:
        memo: Dict[str, float] = {}

        def longest_from(name: str) -> float:
            if name in memo:
                return memo[name]
            job = rot.job(name)
            if job.done:
                memo[name] = 0.0
                return 0.0
            remaining = duration(rot, name, model) * (1.0 - job.progress)
            memo[name] = remaining + max(
                (longest_from(child) for child in successors[name]), default=0.0)
            return memo[name]

        return max((longest_from(child) for child in successors[job_name]), default=0.0)

    out: Dict[Tuple[str, str], bool] = {}
    for r in order:
        if not slots:
            out[(r["rotation"], r["job"])] = False
            continue
        rot = rotations[r["rotation"]]
        model = aircraft_model[rot.aircraft]
        x, y = cfg.stands[rot.stand]
        candidates = [
            (ready + (math.hypot(vx - x, vy - y) / speed if speed else 0.0), i)
            for i, (ready, vx, vy) in enumerate(slots)
        ]
        start, slot_index = min(candidates)
        dur = duration(rot, r["job"], model) * (1.0 - rot.job(r["job"]).progress)
        end = start + dur
        slots[slot_index] = (end, x, y)
        finish = now + end + tail_after(rot, model, r["job"])
        out[(r["rotation"], r["job"])] = finish <= rot.offblock
    return out


def check(proposed: List[dict], baseline: List[dict], free: int, busy_remaining: List[float],
          now: float, rotations: Dict[str, Rotation], aircraft_model: Dict[str, str],
          cfg: Config, vehicle_slots: List[Tuple[float, float, float]] | None = None,
          vehicle_speed: float | None = None) -> Tuple[bool, str]:
    """Return whether the proposed order preserves baseline-predicted feasible deadlines.

    `vehicle_slots`, when provided, contains (available_after_s, x, y) per usable
    vehicle. On rejection, the caller should use `baseline`.
    """
    base = _simulate(baseline, free, busy_remaining, now, rotations, aircraft_model, cfg,
                     vehicle_slots, vehicle_speed)
    prop = _simulate(proposed, free, busy_remaining, now, rotations, aircraft_model, cfg,
                     vehicle_slots, vehicle_speed)
    broken = [k for k in base if base[k] and not prop.get(k, False)]
    if broken:
        names = ", ".join(f"{r}:{j}" for r, j in broken)
        return False, f"refusé : {names} respectait sa deadline en FCFS et la raterait"
    return True, "admis par estimation : aucune deadline FCFS estimée tenable n'est perdue"
