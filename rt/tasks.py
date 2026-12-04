"""
rt/tasks.py -- Les tâches du système AI Smart Airport, exécutées en threads (voir runtime.py).

Chaque tâche fait un VRAI calcul Python (pas un sleep), pour que le temps d'exécution C
mesuré ait un sens. Ce sont des charges représentatives, pas les algorithmes finaux.

Tâche      Type         T (ms)        D (ms)   Travail
ALERTE     sporadique   200 (écart)    50      alerte sécurité : zone -> véhicules proches arrêtés -> ordre
ACQ        périodique   100           100      acquisition : intégrer les positions de 40 véhicules, snapshot JSON
RESA       sporadique   100 (écart)   100      réservation de stand (Lock) + sérialisation du message à envoyer
INFER      sporadique   200 (écart)   200      inférence : risque de 6 rotations (régression logistique pure Python)
SUIVI      périodique   500           500      suivi global : marges, tri, agrégats, JSON
RETRAIN    apériodique  -             -        réentraînement du modèle (calcul lourd, arrière-plan)

T de RESA et D de RESA/INFER : choix de C2 (le SPEC ne donne que ALERTE D=50, ACQ 100,
INFER D=200, SUIVI 500).
"""
from __future__ import annotations

import json
import math
import random
import threading
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional


class SharedState:
    """État partagé entre les tâches (protégé par un Lock où nécessaire)."""

    def __init__(self, seed: int = 0):
        rng = random.Random(seed)
        self.lock = threading.Lock()
        self.vehicles = [{"id": f"V{i:02d}", "x": rng.uniform(-150, 150), "y": rng.uniform(-120, 0),
                          "vx": rng.uniform(-8, 8), "vy": rng.uniform(-8, 8), "state": "MOVING"}
                         for i in range(40)]
        self.rotations = [{"id": f"R{i}", "stand": f"S{i}", "offblock": 3600 + 300 * i,
                           "progress": rng.random(), "risk": rng.random(),
                           "features": [rng.random() for _ in range(12)]} for i in range(1, 7)]
        self.stands = {f"S{i}": None for i in range(1, 7)}
        self.weights = [rng.uniform(-1, 1) for _ in range(12)]
        self.outbox: List[str] = []
        self.alert_zone = (-90.0, 0.0)
        # données d'entraînement pour RETRAIN
        self.train_x = [[rng.random() for _ in range(6)] for _ in range(2000)]
        self.train_y = [1.0 if sum(r) > 3.0 else 0.0 for r in self.train_x]
        self.big = [rng.random() for _ in range(500_000)]
        self._seq = 0

    def push(self, payload: dict) -> None:
        self._seq += 1
        payload["seq"] = self._seq
        self.outbox.append(json.dumps(payload))
        if len(self.outbox) > 1000:
            del self.outbox[:500]


# --------------------------------------------------------------------------- #
#  Travaux (une fonction = une activation de la tâche)
# --------------------------------------------------------------------------- #
def work_alerte(st: SharedState) -> None:
    zx, zy = st.alert_zone
    near = [v["id"] for v in st.vehicles if math.hypot(v["x"] - zx, v["y"] - zy) < 60.0]
    with st.lock:
        for v in st.vehicles:
            if v["id"] in near:
                v["state"] = "IDLE"
    st.push({"type": "SAFETY_ALERT", "zone": "S2", "stopped": near})


def work_acquisition(st: SharedState) -> None:
    dt = 0.1 * 30                                   # 100 ms réelles = 3 s sim
    with st.lock:
        for v in st.vehicles:
            if v["state"] == "MOVING":
                v["x"] += v["vx"] * dt
                v["y"] += v["vy"] * dt
                if abs(v["x"]) > 250 or abs(v["y"]) > 200:
                    v["vx"], v["vy"] = -v["vx"], -v["vy"]
        snap = [{"id": v["id"], "x": round(v["x"], 1), "y": round(v["y"], 1),
                 "h": round(math.atan2(v["vy"], v["vx"]), 2)} for v in st.vehicles]
    st.push({"type": "SNAPSHOT", "vehicles": snap})


def work_reservation(st: SharedState) -> None:
    with st.lock:                                   # réservation atomique (cf. sync/race_demo.py)
        free = [s for s, o in st.stands.items() if o is None]
        if free:
            st.stands[free[0]] = "AF101"
            got = free[0]
        else:
            got = None
            for s in st.stands:                     # libère tout : le cycle continue
                st.stands[s] = None
    st.push({"type": "RESOURCE_REQUEST", "stand": got, "rotation": "AF101"})


def work_inference(st: SharedState) -> None:
    w = st.weights
    for r in st.rotations:
        z = sum(a * b for a, b in zip(w, r["features"]))
        r["risk"] = 1.0 / (1.0 + math.exp(-z))
    st.push({"type": "RISK_UPDATED", "risks": [round(r["risk"], 3) for r in st.rotations]})


def work_suivi(st: SharedState) -> None:
    rows = sorted(st.rotations, key=lambda r: (-r["risk"], r["offblock"]))
    moving = sum(1 for v in st.vehicles if v["state"] == "MOVING")
    mean_risk = sum(r["risk"] for r in rows) / len(rows)
    st.push({"type": "TRACKING", "order": [r["id"] for r in rows], "moving": moving,
             "mean_risk": round(mean_risk, 3), "stands": dict(st.stands)})


def _train_python(st: SharedState, epochs: int = 20) -> None:
    """Descente de gradient en Python pur : préemptible (le GIL change de thread toutes les 5 ms)."""
    w = [0.0] * 6
    lr = 0.1
    xs, ys = st.train_x, st.train_y
    for _ in range(epochs):
        g = [0.0] * 6
        for x, y in zip(xs, ys):
            z = sum(a * b for a, b in zip(w, x))
            p = 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, z))))
            e = p - y
            for j in range(6):
                g[j] += e * x[j]
        w = [wi - lr * gi / len(xs) for wi, gi in zip(w, g)]


def work_retrain_python(st: SharedState) -> None:
    _train_python(st)


def work_retrain_with_c_call(st: SharedState) -> None:
    """Idem + un appel C long non interruptible (tri d'un gros tableau) : pendant cet appel,
    le GIL n'est PAS rendu, aucun autre thread Python ne tourne."""
    _train_python(st, epochs=10)
    sorted(st.big)                                  # ~100-200 ms d'un seul bloc


# --------------------------------------------------------------------------- #
#  Spécifications
# --------------------------------------------------------------------------- #
@dataclass
class TaskSpec:
    name: str
    kind: str                       # "periodic" | "sporadic" | "aperiodic"
    T_ms: Optional[float]           # période, ou écart minimal entre arrivées ; None si apériodique
    D_ms: Optional[float]           # échéance relative ; None si apériodique
    work: Callable[[SharedState], None]
    mean_extra_ms: float = 0.0      # sporadique/apériodique : écart moyen AU-DELÀ de T (exponentiel)
    min_gap_ms: float = 0.0         # apériodique : écart minimal entre arrivées


WORKS: Dict[str, Callable[[SharedState], None]] = {
    "alerte": work_alerte, "acquisition": work_acquisition, "reservation": work_reservation,
    "inference": work_inference, "suivi": work_suivi,
    "retrain_python": work_retrain_python, "retrain_c": work_retrain_with_c_call,
}


def default_specs(retrain: str = "none") -> List[TaskSpec]:
    """Paramètres des tâches lus dans data/rt_tasks.json (runtime_tasks).
    retrain : 'none' | 'python' | 'c' (voir work_retrain_*)."""
    from common import data
    rt = data.load("rt_tasks")["runtime_tasks"]
    specs = [TaskSpec(t["name"], t["kind"], t.get("T_ms"), t.get("D_ms"), WORKS[t["work"]],
                      mean_extra_ms=float(t.get("mean_extra_ms", 0.0)), min_gap_ms=float(t.get("min_gap_ms", 0.0)))
             for t in rt["tasks"]]
    if retrain in ("python", "c"):
        r = rt["retrain"]
        specs.append(TaskSpec(r["name"], r["kind"], r.get("T_ms"), r.get("D_ms"), WORKS[f"retrain_{retrain}"],
                              mean_extra_ms=float(r.get("mean_extra_ms", 0.0)), min_gap_ms=float(r.get("min_gap_ms", 0.0))))
    elif retrain != "none":
        raise ValueError(retrain)
    return specs
