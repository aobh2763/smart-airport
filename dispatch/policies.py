"""
dispatch/policies.py  [Claude 1]

prioritize(requests, rotations, now, policy, risk_fn, cfg) -> list[dict]
  request = {"rotation", "job", "resource", "since", ["safety": True]}
  Retourne les requêtes ORDONNÉES (copies enrichies de "score", "policy_used", "reason").

Politiques :
  FCFS   : la demande la plus ancienne d'abord
  MARGIN : la plus faible marge d'abord (marge = off-block - maintenant - durée restante espérée)
  AI     : score = w_r*risque + w_m*(1 - marge_normalisée) ; le plus haut d'abord

Règles de sécurité :
  - les requêtes marquées "safety": True passent TOUJOURS en premier, dans leur ordre d'arrivée,
    quelle que soit la politique (l'IA ne les réordonne jamais) ;
  - mode dégradé : si risk_fn dépasse cfg.risk_timeout_s (temps mural), plante ou renvoie NaN,
    on retombe sur MARGIN (marge seule) pour cette décision.
"""
from __future__ import annotations

import math
import time
from typing import Callable, Dict, List, Optional

from common.config import Config, POLICIES, default_config
from common.models import Rotation
from dispatch.risk import features_for, risk as default_risk


def _tie(r: dict):
    return (r["since"], r["rotation"], r["job"])


def prioritize(requests: List[dict], rotations: Dict[str, Rotation], now: float, policy: str,
               risk_fn: Optional[Callable[[dict], float]] = None,
               cfg: Optional[Config] = None,
               risk_override: Optional[Dict[str, float]] = None) -> List[dict]:
    """risk_override : risques déjà calculés par le nœud IA (C), par rotation. S'il est fourni et
    qu'une rotation n'y figure pas (C n'a pas répondu à temps), la décision passe en mode dégradé."""
    if policy not in POLICIES:
        raise ValueError(f"politique inconnue : {policy!r}")
    cfg = cfg or default_config()
    risk_fn = risk_fn or default_risk
    reqs = [dict(r) for r in requests]
    safety = sorted([r for r in reqs if r.get("safety")], key=_tie)
    normal = [r for r in reqs if not r.get("safety")]
    for r in safety:
        r.update(score=float("inf"), policy_used="SAFETY", reason="alerte sécurité : jamais réordonnée")

    used = policy
    degraded_why = None
    if policy == "AI":
        t0 = time.perf_counter()
        try:
            for r in normal:
                if risk_override is not None:
                    if r["rotation"] not in risk_override:
                        raise KeyError(f"pas de risque récent de C pour {r['rotation']}")
                    rk = float(risk_override[r["rotation"]])
                else:
                    rk = float(risk_fn(features_for(rotations[r["rotation"]])))
                if math.isnan(rk):
                    raise ValueError("risque NaN")
                r["risk"] = rk
                if time.perf_counter() - t0 > cfg.risk_timeout_s:
                    raise TimeoutError(f"risque > {cfg.risk_timeout_s * 1000:.0f} ms")
        except Exception as exc:                      # mode dégradé
            used, degraded_why = "MARGIN", f"{type(exc).__name__}: {exc}"

    if used == "FCFS":
        for r in normal:
            r.update(score=-r["since"], policy_used="FCFS", reason="plus ancienne demande")
        normal.sort(key=_tie)
    elif used == "MARGIN":
        for r in normal:
            m = rotations[r["rotation"]].margin
            r.update(score=-m, policy_used="MARGIN" if degraded_why is None else "MARGIN(dégradé)",
                     reason=f"marge {m / 60:+.1f} min" + (f" [IA indisponible : {degraded_why}]" if degraded_why else ""))
        normal.sort(key=lambda r: (-r["score"], *_tie(r)))
    else:  # AI
        for r in normal:
            m = rotations[r["rotation"]].margin
            m_norm = max(0.0, min(1.0, m / cfg.margin_norm_s))
            sc = cfg.ai_weight_risk * r["risk"] + cfg.ai_weight_margin * (1.0 - m_norm)
            r.update(score=sc, policy_used="AI",
                     reason=f"risque {r['risk']:.2f}, marge {m / 60:+.1f} min -> score {sc:.2f}")
        normal.sort(key=lambda r: (-r["score"], *_tie(r)))
    return safety + normal
