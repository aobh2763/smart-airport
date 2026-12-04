"""
ai/dataset.py -- génère un jeu de données SIMULÉ pour apprendre le risque de départ raté.

Principe : on exécute le moteur `sim.engine.Airport` sur de nombreuses graines, avec une charge
(temps au sol) et des perturbations tirées au hasard (retards de vol, pannes, alertes
maintenance). Toutes les `--every` secondes simulées, on photographie chaque rotation encore au
stand : ses caractéristiques (les mêmes que `dispatch.risk.features_for`) forment une ligne.
L'étiquette est connue à la fin du run : 1 si la rotation a raté son off-block, 0 sinon.

Les politiques FCFS et MARGIN sont utilisées pour produire les données (pas AI, pour ne pas
apprendre sur des décisions prises par le modèle lui-même).

    python -m ai.dataset --seeds 200 --every 240 --out ai/data/risk_dataset.csv
"""
from __future__ import annotations

import argparse
import csv
import os
import random
from typing import List

from common import data
from common.config import default_config
from common.models import RotationState
from dispatch.risk import FEATURES, features_for
from sim.engine import Airport

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_OUT = os.path.join(HERE, "data", "risk_dataset.csv")
GEN = data.clean(data.load("operations"))["risk_dataset"]          # paramètres : data/operations.json


def _perturbations(rng: random.Random, cfg) -> List[tuple]:
    """Perturbations aléatoires (t sim en s, nom, données) pour diversifier les situations."""
    out = []
    fd, bd, mt = GEN["flight_delays"], GEN["breakdown"], GEN["maintenance"]
    for _ in range(rng.randint(*fd["count"])):
        r = f"R{rng.randint(1, cfg.n_aircraft)}"
        out.append((rng.uniform(*fd["window_s"]), "FLIGHT_DELAY", {"rotation": r, "minutes": rng.randint(*fd["minutes"])}))
    if rng.random() < bd["probability"]:
        vtype = rng.choice(sorted(cfg.resources))
        vid = rng.choice([v for v, t in cfg.vehicle_ids().items() if t == vtype])
        out.append((rng.uniform(*bd["window_s"]), "VEHICLE_BREAKDOWN", {"vehicle": vid}))
    if rng.random() < mt["probability"]:
        r = f"R{rng.randint(1, cfg.n_aircraft)}"
        out.append((rng.uniform(*mt["window_s"]), "MAINTENANCE_ALERT", {"rotation": r, "extra_min": rng.randint(*mt["extra_min"])}))
    return sorted(out, key=lambda x: x[0])


def run_episode(seed: int, policy: str, every: float = 120.0, dt: float = 5.0) -> List[dict]:
    rng = random.Random(10_000 + seed)
    cfg = default_config().copy_with(turnaround_min=rng.choice(GEN["turnaround_choices_min"]))
    ap = Airport(seed=seed, policy=policy, scenario="default", config=cfg)
    pending = _perturbations(rng, cfg)
    samples, next_sample = [], every
    while not ap.is_finished() and ap.t < GEN["horizon_s"]:
        while pending and pending[0][0] <= ap.t:
            _, name, data = pending.pop(0)
            ap.inject(name, data)
        ap.step(dt)
        if ap.t >= next_sample:
            next_sample += every
            for rot in ap.rotations.values():
                if rot.state == RotationState.AT_STAND:
                    f = features_for(rot)
                    samples.append({"seed": seed, "policy": policy, "t": round(ap.t, 1),
                                    "rotation": rot.id, **{k: f[k] for k in FEATURES}})
    for s in samples:
        s["missed"] = 0 if ap.rotations[s["rotation"]].on_time else 1
    return samples


def build(n_seeds: int, every: float = 120.0, policies=tuple(GEN["policies"])) -> List[dict]:
    rows = []
    for seed in range(1, n_seeds + 1):
        for pol in policies:
            rows.extend(run_episode(seed, pol, every))
    return rows


def write_csv(rows: List[dict], path: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    cols = ["seed", "policy", "t", "rotation", *FEATURES, "missed"]
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Génère le jeu de données de risque (simulé)")
    ap.add_argument("--seeds", type=int, default=200)
    ap.add_argument("--every", type=float, default=240.0, help="période d'échantillonnage (s sim)")
    ap.add_argument("--out", default=DEFAULT_OUT)
    args = ap.parse_args(argv)
    rows = build(args.seeds, args.every)
    write_csv(rows, args.out)
    pos = sum(r["missed"] for r in rows)
    print(f"{len(rows)} lignes écrites dans {args.out} ({pos} positives = {100 * pos / max(1, len(rows)):.1f} %)")


if __name__ == "__main__":
    main()
