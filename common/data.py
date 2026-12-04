"""
common/data.py -- Accès aux données JSON du projet (dossier `data/`).

Aucune donnée métier n'est écrite en dur dans le code : la carte, la flotte, les jobs, les vols,
les scénarios, les ports réseau, les échéances et les jeux de tâches temps réel sont lus ici.

    from common import data
    data.load("airport")            # -> dict (copie profonde : on peut la modifier sans risque)
    data.collections()              # -> {"stands": [...], "flights": [...], ...} (API JSON de la gateway)

Le dossier peut être remplacé par la variable d'environnement SMART_AIRPORT_DATA (tests, variantes).
"""
from __future__ import annotations

import copy
import json
import os
from functools import lru_cache
from typing import Any, Dict, List

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILES = ("airport", "operations", "flights", "scenarios", "system", "rt_tasks")


def data_dir() -> str:
    return os.environ.get("SMART_AIRPORT_DATA") or os.path.join(ROOT, "data")


@lru_cache(maxsize=None)
def _read(path: str) -> Any:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def load(name: str) -> Dict[str, Any]:
    """Contenu de data/<name>.json (copie profonde)."""
    if name not in FILES:
        raise KeyError(f"fichier de données inconnu : {name!r} (attendu : {FILES})")
    return copy.deepcopy(_read(os.path.join(data_dir(), f"{name}.json")))


def reload() -> None:
    """Oublie le cache (après modification des fichiers)."""
    _read.cache_clear()


def clean(obj: Any) -> Any:
    """Retire les clés de commentaire ("$comment") récursivement."""
    if isinstance(obj, dict):
        return {k: clean(v) for k, v in obj.items() if not k.startswith("$")}
    if isinstance(obj, list):
        return [clean(v) for v in obj]
    return obj


def hhmm_to_s(text: str) -> float:
    """'10:05' -> secondes depuis minuit."""
    h, m = text.split(":")
    return int(h) * 3600.0 + int(m) * 60.0


def clock_s(text: str, origin_s: float) -> float:
    """Heure HH:MM -> temps de simulation (s) relatif à l'origine de l'horloge."""
    return hhmm_to_s(text) - origin_s


# --------------------------------------------------------------------------- #
#  Vue « collections » (style json-server) pour l'API REST de la gateway
# --------------------------------------------------------------------------- #
def collections() -> Dict[str, List[dict]]:
    """Toutes les données sous forme de collections d'objets ayant un champ `id`."""
    airport = clean(load("airport"))
    ops = clean(load("operations"))
    flights = clean(load("flights"))
    scen = clean(load("scenarios"))
    system = clean(load("system"))
    rt = clean(load("rt_tasks"))
    out: Dict[str, List[dict]] = {
        "stands": [{**s, "heading": airport["stand_heading"]} for s in airport["stands"]],
        "vehicle_types": [{"id": k, "count": v, "service_point": airport["service_points"].get(k)}
                          for k, v in airport["fleet"].items()],
        "jobs": [{"id": j["name"], **j} for j in ops["jobs"]],
        "schedules": [{k: v for k, v in s.items() if k != "flights"} | {"flights": [f["id"] for f in s["flights"]]}
                      for s in flights["schedules"]],
        "flights": [{**f, "schedule": s["id"]} for s in flights["schedules"] for f in s["flights"]],
        "scenarios": scen["scenarios"],
        "scripts": scen["scripts"],
        "nodes": [{"id": n, **v} for n, v in system["network"]["nodes"].items()],
        "policies": [{"id": p} for p in system["dispatcher"]["policies"]],
        "task_sets": rt["task_sets"],
        "runtime_tasks": [{"id": t["name"], **t} for t in rt["runtime_tasks"]["tasks"]],
    }
    return out


def documents() -> Dict[str, dict]:
    """Documents uniques (non-collections) exposés tels quels : /api/airport, /api/system..."""
    return {name: clean(load(name)) for name in FILES}
