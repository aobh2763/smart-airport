"""
dispatch/decide.py -- Une décision du dispatcher pour UNE file de véhicules.

Fonction pure, partagée par :
  * le moteur en mode local (sim/engine.py, comparaison FCFS / MARGIN / AI) ;
  * le nœud D en mode distribué (net/node_d.py), qui reçoit l'état nécessaire dans le message
    RESOURCE_REQUEST envoyé par E.

Étapes : 1) `policies.prioritize` ordonne les demandes (sécurité d'abord, puis la politique) ;
2) si l'ordre diffère de FCFS, `admission.check` vérifie qu'aucune deadline tenable en FCFS
n'est perdue ; sinon on revient à l'ordre FCFS. L'IA PROPOSE un ordre, l'admission DISPOSE.
"""
from __future__ import annotations

from typing import Callable, Dict, List, Optional, Tuple

from common.config import Config
from common.models import Rotation
from dispatch import admission, policies


def order_requests(resource: str, reqs: List[dict], rotations: Dict[str, Rotation], now: float,
                   policy: str, risk_fn: Callable[[dict], float], cfg: Config, *,
                   free: int, busy_remaining: List[float], aircraft_models: Dict[str, str],
                   vehicle_slots: Optional[List[Tuple[float, float, float]]] = None,
                   risk_override: Optional[Dict[str, float]] = None) -> Tuple[List[dict], str]:
    """Renvoie (demandes ordonnées, raison lisible)."""
    ordered = policies.prioritize(reqs, rotations, now, policy, risk_fn, cfg, risk_override=risk_override)
    reason = ordered[0].get("reason", "") if ordered else ""
    if policy != "FCFS" and len(reqs) > 1:
        base = policies.prioritize(reqs, rotations, now, "FCFS", risk_fn, cfg)
        key = lambda lst: [(r["rotation"], r["job"]) for r in lst]
        if key(base) != key(ordered):
            ok, why = admission.check(
                ordered, base, free, busy_remaining, now, rotations, aircraft_models, cfg,
                vehicle_slots=vehicle_slots, vehicle_speed=cfg.vehicle_speed)
            reason = f"{ordered[0]['policy_used']}: {reason} | admission {why}"
            if not ok:
                ordered = base
        else:
            reason = f"{ordered[0]['policy_used']}: {reason} | même ordre que FCFS"
    return ordered, reason
