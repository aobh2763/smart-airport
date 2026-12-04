"""
common/models.py  [propriétaire : Claude 1]

Dataclasses du domaine. Tout est sérialisable en dict JSON-ready :
    d = rotation.to_dict()          # uniquement str / int / float / bool / None / list / dict
    r = Rotation.from_dict(d)       # aller-retour sans perte

Les états sont des CHAÎNES (pas d'Enum) pour que json.dumps marche directement.
Les noms de clés du SPEC sont respectés ; les champs en plus sont marqués [extra]
(ajouts compatibles : un consommateur du SPEC peut les ignorer).
"""
from __future__ import annotations

from dataclasses import dataclass, field, fields
from typing import Any, Dict, List, Optional


# --------------------------------------------------------------------------- #
# Vocabulaire d'états (valeurs figées par le SPEC)
# --------------------------------------------------------------------------- #

class RotationState:
    ARRIVING = "ARRIVING"
    AT_STAND = "AT_STAND"
    PUSHBACK = "PUSHBACK"
    TAXI_OUT = "TAXI_OUT"
    DEPARTED = "DEPARTED"
    ALL = (ARRIVING, AT_STAND, PUSHBACK, TAXI_OUT, DEPARTED)


class VehicleState:
    IDLE = "IDLE"
    MOVING = "MOVING"
    WORKING = "WORKING"
    BROKEN = "BROKEN"
    ALL = (IDLE, MOVING, WORKING, BROKEN)


class JobStatus:
    PENDING = "PENDING"
    WAITING_RESOURCE = "WAITING_RESOURCE"
    RUNNING = "RUNNING"
    DONE = "DONE"
    LATE = "LATE"       # en retard (dépasse l'off-block) ; continue de tourner
    ALL = (PENDING, WAITING_RESOURCE, RUNNING, DONE, LATE)


# Vocabulaire lu dans data/ (operations.json, airport.json) via common.config
from common.config import AIRCRAFT_MODELS, VEHICLE_TYPES  # noqa: E402


def _check(value: str, allowed: tuple, what: str) -> None:
    if value not in allowed:
        raise ValueError(f"{what} invalide : {value!r} (attendu : {allowed})")


# --------------------------------------------------------------------------- #
# Base de sérialisation
# --------------------------------------------------------------------------- #

class _Serializable:
    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        for f in fields(self):                       # type: ignore[arg-type]
            v = getattr(self, f.name)
            out[f.name] = _to_plain(v)
        return out

    @classmethod
    def from_dict(cls, d: Dict[str, Any]):
        known = {f.name for f in fields(cls)}        # type: ignore[arg-type]
        return cls(**{k: v for k, v in d.items() if k in known})


def _to_plain(v: Any) -> Any:
    if isinstance(v, _Serializable):
        return v.to_dict()
    if isinstance(v, (list, tuple)):
        return [_to_plain(x) for x in v]
    if isinstance(v, dict):
        return {k: _to_plain(x) for k, x in v.items()}
    return v


# --------------------------------------------------------------------------- #
# Entités
# --------------------------------------------------------------------------- #

@dataclass
class Aircraft(_Serializable):
    id: str                          # "A1"
    model: str                       # small | medium | large
    pax: int
    x: float = 0.0                   # [extra] position courante (m)
    y: float = 0.0
    heading: float = 90.0            # [extra] degrés

    def __post_init__(self) -> None:
        _check(self.model, AIRCRAFT_MODELS, "model")


@dataclass
class Job(_Serializable):
    name: str
    status: str = JobStatus.PENDING
    progress: float = 0.0                    # 0..1
    resource: Optional[str] = None           # type de ressource requis ("fuel") ou None
    vehicle: Optional[str] = None            # id du véhicule affecté ("FUEL1") ou None
    # [extra] utiles au moteur, à la politique AI et au rapport :
    base_min: float = 0.0                    # durée de base (min sim)
    duration_s: float = 0.0                  # durée réelle tirée (s sim) = base*aléa*(1.2 si large)
    prereqs: List[str] = field(default_factory=list)
    requested_at: Optional[float] = None     # t où le job est devenu prêt (attend sa ressource)
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    late: bool = False                       # dépasse l'off-block (le snapshot exporte alors status="LATE")

    def __post_init__(self) -> None:
        _check(self.status, JobStatus.ALL, "status")

    @property
    def done(self) -> bool:
        return self.status == JobStatus.DONE


@dataclass
class Rotation(_Serializable):
    id: str                          # "R1"
    aircraft: str                    # id de l'avion ("A1")
    stand: str                       # "S3"
    offblock: float                  # deadline : t sim (s) où l'avion doit avoir quitté le stand
    state: str = RotationState.ARRIVING
    jobs: List[Job] = field(default_factory=list)
    risk: float = 0.0                # 0..1, mis à jour par risk()/IA
    margin: float = 0.0              # s sim = offblock - now - durée restante prévue
    # [extra] :
    arrival: float = 0.0             # t d'arrivée au stand (décalé par FLIGHT_DELAY)
    delay_min: float = 0.0           # retard d'arrivée cumulé (min). L'offblock NE bouge PAS.
    departed_at: Optional[float] = None
    on_time: Optional[bool] = None   # renseigné au départ (True/False)

    def __post_init__(self) -> None:
        _check(self.state, RotationState.ALL, "state")

    # accès pratiques ---------------------------------------------------- #
    def job(self, name: str) -> Job:
        for j in self.jobs:
            if j.name == name:
                return j
        raise KeyError(name)

    def all_done(self) -> bool:
        return all(j.done for j in self.jobs)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Rotation":
        d = dict(d)
        d["jobs"] = [Job.from_dict(j) if isinstance(j, dict) else j for j in d.get("jobs", [])]
        return super().from_dict(d)


@dataclass
class Vehicle(_Serializable):
    id: str                          # "FUEL1"
    type: str                        # fuel|catering|tractor|cleaning|baggage|maintenance
    x: float = 0.0
    y: float = 0.0
    state: str = VehicleState.IDLE
    target: Optional[str] = None     # id de stand ("S3") ou None
    # [extra] :
    rotation: Optional[str] = None   # rotation servie actuellement (R1) ou None

    def __post_init__(self) -> None:
        _check(self.type, VEHICLE_TYPES, "type")
        _check(self.state, VehicleState.ALL, "state")


@dataclass
class Stand(_Serializable):
    id: str                          # "S3"
    x: float
    y: float
    heading: float = 90.0
    available: bool = True           # False après STAND_UNAVAILABLE
    occupied_by: Optional[str] = None   # id de rotation ou None
