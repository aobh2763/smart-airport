"""
common/config.py  [propriétaire : Claude 1]

Tous les paramètres du SPEC, au même endroit et modifiables.

Usage :
    from common.config import Config, default_config
    cfg = default_config()                     # instance fraîche, modifiable
    cfg = Config(n_aircraft=8, turnaround_min=55)   # ou on surcharge à la création
    cfg2 = cfg.copy_with(arrival_interval_min=4)    # copie modifiée (cfg inchangé)

Unités : distances en mètres, vitesses en m/s, durées de jobs en MINUTES SIM,
temps de simulation (t) en SECONDES SIM. 1 s réelle = `time_scale` s sim.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Dict, Optional, Tuple

# --------------------------------------------------------------------------- #
# Constantes de domaine (vocabulaire figé par le SPEC)
# --------------------------------------------------------------------------- #

AIRCRAFT_MODELS = ("small", "medium", "large")
VEHICLE_TYPES = ("fuel", "catering", "tractor", "cleaning", "baggage", "maintenance")
POLICIES = ("FCFS", "MARGIN", "AI")
NODES = ("A", "B", "C", "D", "E")


@dataclass(frozen=True)
class JobSpec:
    """Description statique d'un job (le modèle d'exécution est models.Job)."""
    name: str
    base_min: float                     # durée de base en minutes sim
    prereqs: Tuple[str, ...] = ()       # jobs qui doivent être DONE avant
    resource: Optional[str] = None      # type de véhicule/équipe requis, ou None


# Ordre = ordre topologique valide (utile pour l'affichage).
JOB_SPECS: Tuple[JobSpec, ...] = (
    JobSpec("deboard",     8,  (),                                   None),
    JobSpec("unload_bags", 12, ("deboard",),                         "baggage"),
    JobSpec("clean",       10, ("deboard",),                         "cleaning"),
    JobSpec("catering",    12, ("deboard",),                         "catering"),
    JobSpec("fuel",        15, ("deboard",),                         "fuel"),
    JobSpec("check",       10, ("deboard",),                         "maintenance"),
    JobSpec("load_bags",   12, ("unload_bags",),                     "baggage"),
    JobSpec("board",       15, ("clean", "catering", "load_bags"),   None),
    JobSpec("pushback",    5,  ("board", "fuel", "check"),           "tractor"),
)


def _default_stands() -> Dict[str, Tuple[float, float]]:
    xs = (-150.0, -90.0, -30.0, 30.0, 90.0, 150.0)
    return {f"S{i + 1}": (x, 0.0) for i, x in enumerate(xs)}


def _default_resources() -> Dict[str, int]:
    return {"fuel": 2, "catering": 2, "tractor": 2,
            "cleaning": 2, "maintenance": 2, "baggage": 3}


@dataclass
class Config:
    # --- carte (SPEC) ---------------------------------------------------- #
    stands: Dict[str, Tuple[float, float]] = field(default_factory=_default_stands)
    stand_heading: float = 90.0                 # cap de l'avion au stand (deg, nez vers +y)
    depot: Tuple[float, float] = (0.0, -120.0)
    runway_start: Tuple[float, float] = (-250.0, 200.0)
    runway_end: Tuple[float, float] = (250.0, 200.0)
    holding: Tuple[float, float] = (0.0, 120.0)
    aircraft_spawn: Tuple[float, float] = (250.0, 200.0)   # point d'atterrissage (arrivée)

    # --- mouvement ------------------------------------------------------- #
    vehicle_speed: float = 8.0                  # m/s (monde réel, appliqué en temps sim)
    aircraft_taxi_speed: float = 10.0           # m/s

    # --- temps ----------------------------------------------------------- #
    time_scale: float = 30.0                    # 1 s réelle = 30 s sim
    default_step_s: float = 1.0                 # pas de simulation par défaut (s sim)

    # --- ressources et jobs ---------------------------------------------- #
    resources: Dict[str, int] = field(default_factory=_default_resources)
    job_specs: Tuple[JobSpec, ...] = JOB_SPECS
    duration_factor_range: Tuple[float, float] = (0.8, 1.4)   # aléa multiplicatif
    large_penalty: float = 1.2                  # +20 % de durée pour un gros avion

    breakdown_repair_min: float = 30.0          # durée d'une panne de véhicule (min sim)
    stand_unavailable_min: float = 20.0         # durée d'une indisponibilité de stand (min sim)
    safety_hold_s: float = 120.0                # arrêt des opérations d'un stand après SAFETY_ALERT (s sim)

    # --- scénario par défaut --------------------------------------------- #
    n_aircraft: int = 6
    first_arrival_s: float = 0.0                # arrivée au stand du 1er avion (t sim)
    arrival_interval_min: float = 5.0           # décalage entre avions
    turnaround_min: float = 75.0                # temps au sol prévu => off-block = arrivée + ça (calibré : FCFS rate ~23 %)
    model_weights: Dict[str, float] = field(
        default_factory=lambda: {"small": 0.3, "medium": 0.5, "large": 0.2})
    pax_range: Dict[str, Tuple[int, int]] = field(
        default_factory=lambda: {"small": (40, 90), "medium": (100, 180), "large": (220, 350)})

    # --- dispatcher / IA (valeurs par défaut, utilisées à partir de l'étape 4) #
    default_policy: str = "FCFS"
    risk_timeout_s: float = 0.2                 # au-delà : mode dégradé (marge seule)
    safety_deadline_s: float = 0.05             # deadline des alertes sécurité (50 ms)
    ai_weight_risk: float = 0.5                 # AI = w_r*risque + w_m*(1-marge_norm)
    ai_weight_margin: float = 0.5
    margin_norm_s: float = 3600.0               # marge (s) ramenée à [0,1] pour la priorité

    # --- réseau (SPEC) --------------------------------------------------- #
    ports: Dict[str, int] = field(
        default_factory=lambda: {"A": 9001, "B": 9002, "C": 9003, "D": 9004, "E": 9005})
    host: str = "127.0.0.1"
    ws_port: int = 8765                         # gateway WebSocket (plus tard)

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

    def layout(self) -> dict:
        """Carte au format JSON du SPEC (pour snapshot / front)."""
        return {
            "stands": {sid: {"x": x, "y": y, "heading": self.stand_heading}
                       for sid, (x, y) in self.stands.items()},
            "depot": {"x": self.depot[0], "y": self.depot[1]},
            "runway": {"x1": self.runway_start[0], "y1": self.runway_start[1],
                       "x2": self.runway_end[0], "y2": self.runway_end[1]},
            "holding": {"x": self.holding[0], "y": self.holding[1]},
        }


def default_config() -> Config:
    """Instance fraîche avec les valeurs du SPEC."""
    return Config()


# Instance globale pratique (à ne pas muter dans les tests : préférer default_config()).
CONFIG = default_config()
