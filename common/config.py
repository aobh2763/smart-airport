"""
common/config.py

Tous les paramètres au même endroit et modifiables. Les VALEURS viennent des fichiers JSON de
`data/` (voir common/data.py) : ce module ne contient aucune donnée métier en dur.

Usage :
    from common.config import Config, default_config
    cfg = default_config()                          # instance fraîche, modifiable
    cfg = Config(n_aircraft=4, turnaround_min=55)   # ou on surcharge à la création
    cfg2 = cfg.copy_with(arrival_interval_min=4)    # copie modifiée (cfg inchangé)

Unités : distances en mètres, vitesses en m/s, durées de jobs en MINUTES SIM,
temps de simulation (t) en SECONDES SIM. 1 s réelle = `time_scale` s sim.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Dict, List, Optional, Tuple

from common import data as _data

# --------------------------------------------------------------------------- #
# Lecture des fichiers de données (une fois, à l'import)
# --------------------------------------------------------------------------- #
_AIRPORT = _data.clean(_data.load("airport"))
_OPS = _data.clean(_data.load("operations"))
_SYSTEM = _data.clean(_data.load("system"))
_SCEN = _data.clean(_data.load("scenarios"))
_FLIGHTS = _data.clean(_data.load("flights"))

Point = Tuple[float, float]

# Vocabulaire (dérivé des données, figé pour la durée du processus)
AIRCRAFT_MODELS = tuple(_OPS["random_fleet"]["model_weights"])
VEHICLE_TYPES = tuple(_AIRPORT["fleet"])
POLICIES = tuple(_SYSTEM["dispatcher"]["policies"])
NODES = tuple(n for n in _SYSTEM["network"]["nodes"] if n != "G")      # nœuds métier A..E
ALL_NODES = tuple(_SYSTEM["network"]["nodes"])                          # + gateway G


@dataclass(frozen=True)
class JobSpec:
    """Description statique d'un job (le modèle d'exécution est models.Job)."""
    name: str
    base_min: float                     # durée de base en minutes sim
    prereqs: Tuple[str, ...] = ()       # jobs qui doivent être DONE avant
    resource: Optional[str] = None      # type de véhicule/équipe requis, ou None


JOB_SPECS: Tuple[JobSpec, ...] = tuple(
    JobSpec(j["name"], float(j["base_min"]), tuple(j["prereqs"]), j["resource"]) for j in _OPS["jobs"])


def _pt(p) -> Point:
    if isinstance(p, dict):
        return (float(p["x"]), float(p["y"]))
    return (float(p[0]), float(p[1]))


def _stands() -> Dict[str, Point]:
    return {s["id"]: (float(s["x"]), float(s["y"])) for s in _AIRPORT["stands"]}


def _gate_labels() -> Dict[str, str]:
    return {s["id"]: s.get("gate", s["id"]) for s in _AIRPORT["stands"]}


_RW = _AIRPORT["runway"]
_ROUTES = _AIRPORT["routes"]
_DIS = _OPS["disruptions"]
_RF = _OPS["random_fleet"]
_DISP = _SYSTEM["dispatcher"]
_NET = _SYSTEM["network"]


@dataclass
class Config:
    # --- carte ------------------------------------------------------------ #
    stands: Dict[str, Point] = field(default_factory=_stands)
    gate_labels: Dict[str, str] = field(default_factory=_gate_labels)
    stand_heading: float = float(_AIRPORT["stand_heading"])
    depot: Point = _pt(_AIRPORT["depot"])
    depot_slots: Dict[str, float] = field(default_factory=lambda: dict(_AIRPORT["depot_slots"]))
    runway_start: Point = (float(_RW["x1"]), float(_RW["y1"]))
    runway_end: Point = (float(_RW["x2"]), float(_RW["y2"]))
    holding: Point = _pt(_AIRPORT["holding"])
    aircraft_spawn: Point = _pt(_ROUTES["arrival"][0])          # toucher des roues
    arrival_route: Tuple[Point, ...] = tuple(_pt(p) for p in _ROUTES["arrival"])
    departure_route: Tuple[Point, ...] = tuple(_pt(p) for p in _ROUTES["departure"])
    taxi_lane_y: float = float(_ROUTES["taxi_lane_y"])
    service_road_y: float = float(_ROUTES["service_road_y"])
    pushback_m: float = float(_ROUTES["pushback_m"])
    takeoff_accel: float = float(_ROUTES["takeoff_accel"])
    rotate_speed: float = float(_ROUTES["rotate_speed"])
    climb_gradient: float = float(_ROUTES["climb_gradient"])
    departed_altitude: float = float(_ROUTES["departed_altitude"])
    approach_s: float = float(_ROUTES["approach_s"])
    approach_speed: float = float(_ROUTES["approach_speed"])
    glide_slope: float = float(_ROUTES["glide_slope"])
    service_points: Dict[str, Point] = field(
        default_factory=lambda: {k: (float(v["dx"]), float(v["dy"])) for k, v in _AIRPORT["service_points"].items()})
    service_headings: Dict[str, float] = field(
        default_factory=lambda: {k: float(v.get("h", 0.0)) for k, v in _AIRPORT["service_points"].items()})
    clock_origin_s: float = _data.hhmm_to_s(_AIRPORT["clock_origin"])

    # --- mouvement ------------------------------------------------------- #
    vehicle_speed: float = float(_OPS["vehicle_speed"])
    aircraft_taxi_speed: float = float(_OPS["aircraft_taxi_speed"])

    # --- temps ----------------------------------------------------------- #
    time_scale: float = float(_SYSTEM["time"]["time_scale"])
    default_step_s: float = float(_SYSTEM["time"]["default_step_s"])

    # --- ressources et jobs ---------------------------------------------- #
    resources: Dict[str, int] = field(default_factory=lambda: dict(_AIRPORT["fleet"]))
    job_specs: Tuple[JobSpec, ...] = JOB_SPECS
    duration_factor_range: Tuple[float, float] = tuple(_OPS["duration_factor_range"])
    large_penalty: float = float(_OPS["large_penalty"])

    breakdown_repair_min: float = float(_DIS["breakdown_repair_min"])
    stand_unavailable_min: float = float(_DIS["stand_unavailable_min"])
    safety_hold_s: float = float(_DIS["safety_hold_s"])
    maintenance_extra_min: float = float(_DIS["maintenance_extra_min"])
    security_nominal_persons: float = float(_OPS["security_queue"]["nominal_persons"])
    security_throughput_per_min: float = float(_OPS["security_queue"]["throughput_per_min"])

    # --- scénario aléatoire (générateur) ---------------------------------- #
    n_aircraft: int = int(_RF["n_aircraft"])
    first_arrival_s: float = float(_RF["first_arrival_s"])
    arrival_interval_min: float = float(_RF["arrival_interval_min"])
    turnaround_min: float = float(_RF["turnaround_min"])
    flight_prefix: str = _RF["flight_prefix"]
    first_flight_number: int = int(_RF["first_flight_number"])
    model_weights: Dict[str, float] = field(default_factory=lambda: dict(_RF["model_weights"]))
    pax_range: Dict[str, Tuple[int, int]] = field(
        default_factory=lambda: {k: tuple(v) for k, v in _RF["pax_range"].items()})

    # --- scénarios et programmes de vols ---------------------------------- #
    scenarios: Dict[str, dict] = field(default_factory=lambda: {s["id"]: s for s in _SCEN["scenarios"]})
    scripts: Dict[str, dict] = field(default_factory=lambda: {s["id"]: s for s in _SCEN["scripts"]})
    schedules: Dict[str, dict] = field(default_factory=lambda: {s["id"]: s for s in _FLIGHTS["schedules"]})

    # --- dispatcher / IA ------------------------------------------------- #
    default_policy: str = _DISP["default_policy"]
    risk_timeout_s: float = float(_DISP["risk_timeout_s"])
    safety_deadline_s: float = float(_SYSTEM["realtime"]["safety_deadline_ms"]) / 1000.0
    ai_weight_risk: float = float(_DISP["ai_weight_risk"])
    ai_weight_margin: float = float(_DISP["ai_weight_margin"])
    margin_norm_s: float = float(_DISP["margin_norm_s"])
    risk_max_age_s: float = float(_DISP["risk_max_age_s"])
    gate_workers: int = int(_DISP["gate_workers"])

    # --- réseau ---------------------------------------------------------- #
    ports: Dict[str, int] = field(
        default_factory=lambda: {n: int(v["port"]) for n, v in _NET["nodes"].items() if n != "G"})
    gateway_port: int = int(_NET["nodes"]["G"]["port"])
    host: str = _NET["host"]
    ws_port: int = int(_NET["gateway_http_port"])
    realtime: Dict[str, float] = field(default_factory=lambda: dict(_SYSTEM["realtime"]))

    # --- reproductibilité ------------------------------------------------ #
    seed: int = 1

    # ------------------------------------------------------------------ #
    def __post_init__(self) -> None:
        self.validate()

    def validate(self) -> None:
        names = [j.name for j in self.job_specs]
        if len(set(names)) != len(names):
            raise ValueError("noms de jobs dupliqués")
        for j in self.job_specs:
            for p in j.prereqs:
                if p not in names:
                    raise ValueError(f"prérequis inconnu {p!r} pour le job {j.name!r}")
            if j.resource is not None and j.resource not in self.resources:
                raise ValueError(f"ressource inconnue {j.resource!r} (job {j.name!r})")
        if self.default_policy not in POLICIES:
            raise ValueError(f"politique inconnue {self.default_policy!r}")
        if self.n_aircraft > len(self.stands):
            raise ValueError("plus d'avions que de stands")
        lo, hi = self.duration_factor_range
        if not (0 < lo <= hi):
            raise ValueError("duration_factor_range invalide")
        for sch in self.schedules.values():
            for f in sch["flights"]:
                if f["stand"] not in self.stands:
                    raise ValueError(f"vol {f['id']} : stand inconnu {f['stand']!r}")
                if f["model"] not in self.model_weights:
                    raise ValueError(f"vol {f['id']} : modèle inconnu {f['model']!r}")

    # --- aides ------------------------------------------------------------ #
    def copy_with(self, **changes) -> "Config":
        """Copie modifiée ; l'original n'est pas touché."""
        return replace(self, **changes)

    def job_spec(self, name: str) -> JobSpec:
        for j in self.job_specs:
            if j.name == name:
                return j
        raise KeyError(name)

    def vehicle_ids(self) -> Dict[str, str]:
        """{id: type}, ex. {'FUEL1': 'fuel', 'FUEL2': 'fuel', 'TRACTOR1': 'tractor', ...}"""
        out: Dict[str, str] = {}
        for vtype, n in self.resources.items():
            for i in range(1, n + 1):
                out[f"{vtype.upper()}{i}"] = vtype
        return out

    def depot_slot(self, index: int) -> Point:
        """Place de stationnement n° index au dépôt."""
        s = self.depot_slots
        per = max(1, int(s.get("per_row", 10)))
        return (float(s["x0"]) + (index % per) * float(s["dx"]),
                float(s["y0"]) + (index // per) * float(s["dy"]))

    def stand_of_gate(self, gate: str) -> str:
        for sid, g in self.gate_labels.items():
            if g == gate or sid == gate:
                return sid
        raise KeyError(f"porte inconnue : {gate!r}")

    def layout(self) -> dict:
        """Carte au format JSON (snapshot / hello du front)."""
        return {
            "stands": {sid: {"x": x, "y": y, "heading": self.stand_heading}
                       for sid, (x, y) in self.stands.items()},
            "depot": {"x": self.depot[0], "y": self.depot[1]},
            "runway": {"x1": self.runway_start[0], "y1": self.runway_start[1],
                       "x2": self.runway_end[0], "y2": self.runway_end[1]},
            "holding": {"x": self.holding[0], "y": self.holding[1]},
        }


def default_config() -> Config:
    """Instance fraîche avec les valeurs des fichiers de données."""
    return Config()


def system_settings() -> Dict[str, Any]:
    """system.json complet (sans commentaires)."""
    return _data.clean(_data.load("system"))


# Instance globale pratique (à ne pas muter dans les tests : préférer default_config()).
CONFIG = default_config()
