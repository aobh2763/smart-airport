"""
sim/jobs.py  [Claude 1] : tirage des durées, estimations (marge, chemin critique).

Le moteur connaît les durées RÉELLES (tirées au hasard) ; le dispatcher/IA ne doit utiliser que
les durées ESPÉRÉES (expected_*) : il ne peut pas deviner l'aléa.
"""
from __future__ import annotations

import random
from typing import Dict, List

from common.config import Config
from common.models import Job, JobStatus, Rotation


def expected_factor(cfg: Config) -> float:
    lo, hi = cfg.duration_factor_range
    return (lo + hi) / 2.0


def model_factor(cfg: Config, model: str) -> float:
    return cfg.large_penalty if model == "large" else 1.0


def expected_duration_s(cfg: Config, job_name: str, model: str) -> float:
    return cfg.job_spec(job_name).base_min * 60.0 * expected_factor(cfg) * model_factor(cfg, model)


def draw_jobs(cfg: Config, rng: random.Random, model: str) -> List[Job]:
    """Un Job par JobSpec, durée réelle = base * U(lo,hi) * (1.2 si large). Ordre de tirage fixe."""
    lo, hi = cfg.duration_factor_range
    jobs: List[Job] = []
    for spec in cfg.job_specs:
        dur = spec.base_min * 60.0 * rng.uniform(lo, hi) * model_factor(cfg, model)
        jobs.append(Job(name=spec.name, resource=spec.resource, base_min=spec.base_min,
                        duration_s=dur, prereqs=list(spec.prereqs)))
    return jobs


def remaining_critical_path_s(cfg: Config, rot: Rotation, model: str) -> float:
    """Durée espérée restante jusqu'à la fin du pushback (chemin critique), sans attente de ressource."""
    fin: Dict[str, float] = {}
    for spec in cfg.job_specs:
        job = rot.job(spec.name)
        if job.status == JobStatus.DONE:
            fin[spec.name] = 0.0
            continue
        dur = expected_duration_s(cfg, spec.name, model) * (1.0 - job.progress)
        start = max((fin[p] for p in spec.prereqs), default=0.0)
        fin[spec.name] = start + dur
    return max(fin.values()) if fin else 0.0


def tail_after_s(cfg: Config, rot: Rotation, model: str, job_name: str) -> float:
    """Durée espérée du chemin critique restant APRÈS la fin de `job_name`."""
    succ: Dict[str, List[str]] = {s.name: [] for s in cfg.job_specs}
    for s in cfg.job_specs:
        for p in s.prereqs:
            succ[p].append(s.name)
    memo: Dict[str, float] = {}

    def longest_from(name: str) -> float:
        if name in memo:
            return memo[name]
        job = rot.job(name)
        if job.status == JobStatus.DONE:
            memo[name] = 0.0
            return 0.0
        d = expected_duration_s(cfg, name, model) * (1.0 - job.progress)
        nxt = max((longest_from(s) for s in succ[name]), default=0.0)
        memo[name] = d + nxt
        return memo[name]

    return max((longest_from(s) for s in succ[job_name]), default=0.0)


def margin_s(cfg: Config, rot: Rotation, model: str, now: float) -> float:
    """marge = off-block - maintenant - durée restante prévue (en s sim)."""
    lead = max(0.0, rot.arrival - now) if rot.state == "ARRIVING" else 0.0
    return rot.offblock - now - lead - remaining_critical_path_s(cfg, rot, model)
