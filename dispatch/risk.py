"""
dispatch/risk.py  [Claude 1]

risk(features) -> float dans [0,1] : probabilité que la rotation rate son off-block.

Deux implémentations, même signature :
  - learned_risk   : régression logistique APPRISE sur des données simulées (ai/train.py),
                     poids lus dans ai/model.json. C'est le modèle utilisé par défaut.
  - heuristic_risk : sigmoïde écrite à la main (marge + retard + jobs en attente). Sert de
                     référence et de repli si ai/model.json est absent ou illisible.

L'IA ne fait qu'ORDONNER les demandes non critiques ; les alertes sécurité et le contrôle
d'admission (dispatch/admission.py) restent déterministes.

features = {"margin_s", "delay_min", "waiting_jobs", "remaining_jobs", "queue_len"}
"""
from __future__ import annotations

import json
import math
import os
from typing import Dict, Optional

from common.models import JobStatus, Rotation

FEATURES = ("margin_s", "delay_min", "waiting_jobs", "remaining_jobs", "queue_len")
MODEL_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ai", "model.json")


def _sigmoid(z: float) -> float:
    z = max(-30.0, min(30.0, z))
    return 1.0 / (1.0 + math.exp(-z))


def heuristic_risk(features: Dict[str, float]) -> float:
    z = (-features.get("margin_s", 0.0) / 600.0
         + 0.03 * features.get("delay_min", 0.0)
         + 0.15 * features.get("waiting_jobs", 0.0))
    return _sigmoid(z)


def load_model(path: str = MODEL_PATH) -> Optional[dict]:
    try:
        with open(path, encoding="utf-8") as fh:
            m = json.load(fh)
        if not {"features", "mean", "std", "weights", "bias"} <= set(m):
            return None
        return m
    except (OSError, ValueError):
        return None


_MODEL = load_model()


def learned_risk(features: Dict[str, float], model: Optional[dict] = None) -> float:
    m = model or _MODEL
    if m is None:
        return heuristic_risk(features)
    z = m["bias"]
    for name, mu, sd, w in zip(m["features"], m["mean"], m["std"], m["weights"]):
        z += w * (float(features.get(name, 0.0)) - mu) / sd
    return _sigmoid(z)


def risk(features: Dict[str, float]) -> float:
    """Risque utilisé par le moteur : modèle appris si disponible, sinon heuristique."""
    return learned_risk(features)


def model_name() -> str:
    return "logistic-regression (ai/model.json)" if _MODEL is not None else "heuristic-sigmoid"


def features_for(rot: Rotation, queue_len: int = 0) -> Dict[str, float]:
    return {
        "margin_s": rot.margin,
        "delay_min": rot.delay_min,
        "waiting_jobs": sum(1 for j in rot.jobs if j.status == JobStatus.WAITING_RESOURCE),
        "remaining_jobs": sum(1 for j in rot.jobs if j.status != JobStatus.DONE),
        "queue_len": queue_len,
    }
