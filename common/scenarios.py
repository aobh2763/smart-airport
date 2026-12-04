"""
common/scenarios.py -- Traduit un scénario de data/scenarios.json en données exécutables.

    plan = resolve(cfg, "tu701", rng)
    plan.flights   -> [FlightPlan(rotation="R1", flight="TU512", model, pax, stand, arrival_s, offblock_s, ...)]
    plan.events    -> [(t_s, "FLIGHT_DELAY", {"rotation": "R9", "minutes": 20}), ...]   (triés)
    plan.resources -> {"fuel": 3, ...} ou None (flotte de airport.json)
    plan.start_s / plan.warmup_to_s

Les événements peuvent désigner un vol (`flight`) ou une porte (`gate`) : ils sont traduits ici en
identifiants internes (`rotation`, `stand`), si bien que le moteur ne manipule que R1.., S1...
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from common import data as _data
from common.config import Config


@dataclass
class FlightPlan:
    rotation: str
    aircraft: str
    flight: str
    model: str
    pax: int
    stand: str
    arrival_s: float
    offblock_s: float
    extra: Dict[str, object] = field(default_factory=dict)   # correspondances, provenance...


@dataclass
class ScenarioPlan:
    id: str
    flights: List[FlightPlan]
    events: List[Tuple[float, str, dict]]
    resources: Optional[Dict[str, int]] = None
    start_s: float = 0.0
    warmup_to_s: Optional[float] = None
    description: str = ""

    def flight_to_rotation(self) -> Dict[str, str]:
        return {f.flight: f.rotation for f in self.flights}

    def labels(self, cfg: Config) -> Dict[str, str]:
        """Libellés affichés : portes (S3 -> G12) et vols (R1 -> TU701)."""
        out = dict(cfg.gate_labels)
        out.update({f.rotation: f.flight for f in self.flights})
        return out


def names(cfg: Config) -> List[str]:
    return list(cfg.scenarios)


def _random_fleet(cfg: Config, rng: random.Random) -> List[FlightPlan]:
    """Générateur des scénarios d'étude. L'ordre des tirages est figé (reproductibilité)."""
    models = list(cfg.model_weights)
    weights = [cfg.model_weights[m] for m in models]
    stands = list(cfg.stands)
    out = []
    for i in range(cfg.n_aircraft):
        model = rng.choices(models, weights)[0]
        pax = rng.randint(*cfg.pax_range[model])
        arrival = cfg.first_arrival_s + i * cfg.arrival_interval_min * 60.0
        out.append(FlightPlan(rotation=f"R{i + 1}", aircraft=f"A{i + 1}",
                              flight=f"{cfg.flight_prefix}{cfg.first_flight_number + i}",
                              model=model, pax=pax, stand=stands[i], arrival_s=arrival,
                              offblock_s=arrival + cfg.turnaround_min * 60.0))
    return out


def _schedule_fleet(cfg: Config, schedule_id: str) -> List[FlightPlan]:
    if schedule_id not in cfg.schedules:
        raise ValueError(f"programme de vols inconnu : {schedule_id!r}")
    out = []
    for i, f in enumerate(cfg.schedules[schedule_id]["flights"]):
        arr = _data.clock_s(f["arrival"], cfg.clock_origin_s)
        dep = (_data.clock_s(f["departure"], cfg.clock_origin_s) if "departure" in f
               else arr + cfg.turnaround_min * 60.0)
        extra = {k: v for k, v in f.items()
                 if k not in ("id", "model", "pax", "stand", "arrival", "departure")}
        out.append(FlightPlan(rotation=f"R{i + 1}", aircraft=f"A{i + 1}", flight=f["id"],
                              model=f["model"], pax=int(f["pax"]), stand=f["stand"],
                              arrival_s=arr, offblock_s=dep, extra=extra))
    return out


def resolve_event(cfg: Config, ev: dict, flight_map: Dict[str, str]) -> Tuple[str, dict]:
    """{'type', 'flight'?, 'gate'?, 'data'} -> (type, data avec rotation/stand)."""
    d = dict(ev.get("data", {}))
    if "flight" in ev:
        if ev["flight"] not in flight_map:
            raise ValueError(f"vol inconnu dans le scénario : {ev['flight']!r}")
        d["rotation"] = flight_map[ev["flight"]]
    if "gate" in ev:
        d["stand"] = cfg.stand_of_gate(ev["gate"])
    return ev["type"], d


def resolve(cfg: Config, scenario_id: str, rng: random.Random) -> ScenarioPlan:
    if scenario_id not in cfg.scenarios:
        raise ValueError(f"scénario inconnu : {scenario_id!r} (attendu : {list(cfg.scenarios)})")
    sc = cfg.scenarios[scenario_id]
    fleet = sc.get("fleet", "random")
    flights = _random_fleet(cfg, rng) if fleet == "random" else _schedule_fleet(cfg, fleet)
    fmap = {f.flight: f.rotation for f in flights}
    events = []
    for ev in sc.get("events", []):
        t = float(ev["at_s"]) if "at_s" in ev else _data.clock_s(ev["at"], cfg.clock_origin_s)
        typ, d = resolve_event(cfg, ev, fmap)
        events.append((t, typ, d))
    events.sort(key=lambda x: x[0])
    start = _data.clock_s(sc["start"], cfg.clock_origin_s) if "start" in sc else 0.0
    warm = _data.clock_s(sc["warmup_to"], cfg.clock_origin_s) if "warmup_to" in sc else None
    return ScenarioPlan(id=scenario_id, flights=flights, events=events,
                        resources=sc.get("resources"), start_s=start, warmup_to_s=warm,
                        description=sc.get("description", ""))


def expand_script(cfg: Config, plan: ScenarioPlan, script_id: str, now_s: float,
                  lead_s: float = 300.0) -> List[Tuple[float, str, dict]]:
    """Script relatif (data/scenarios.json « scripts ») -> événements datés à partir de `now_s`.
    $next_arrival = premier vol dont l'arrivée prévue est à plus de `lead_s` secondes."""
    if script_id not in cfg.scripts:
        raise ValueError(f"script inconnu : {script_id!r}")
    upcoming = sorted((f for f in plan.flights if f.arrival_s > now_s + lead_s), key=lambda f: f.arrival_s)
    nxt = upcoming[0] if upcoming else None
    fmap = plan.flight_to_rotation()
    out = []
    for ev in cfg.scripts[script_id]["events"]:
        ev = dict(ev)
        if ev.get("flight") == "$next_arrival" or ev.get("gate") == "$next_arrival_gate":
            if nxt is None:
                continue
            if ev.get("flight") == "$next_arrival":
                ev["flight"] = nxt.flight
            if ev.get("gate") == "$next_arrival_gate":
                ev["gate"] = cfg.gate_labels[nxt.stand]
        typ, data = resolve_event(cfg, ev, fmap)
        out.append((now_s + float(ev.get("after_s", 0.0)), typ, data))
    return sorted(out, key=lambda e: e[0])
