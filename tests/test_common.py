import json
import threading

import pytest

from common.config import Config, default_config, JOB_SPECS
from common.messages import (MESSAGE_TYPES, MessageFactory, decode, encode,
                             make_message, validate)
from common.models import (Aircraft, Job, JobStatus, Rotation, RotationState,
                           Stand, Vehicle, VehicleState)


# ------------------------------- config ------------------------------------ #

def test_default_config_matches_spec():
    c = default_config()
    assert list(c.stands) == ["S1", "S2", "S3", "S4", "S5", "S6"]
    assert [c.stands[s][0] for s in c.stands] == [-150, -90, -30, 30, 90, 150]
    assert all(y == 0 for _, y in c.stands.values())
    assert c.depot == (0, -120) and c.holding == (0, 120)
    assert c.runway_start == (-250, 200) and c.runway_end == (250, 200)
    assert c.resources == {"fuel": 2, "catering": 2, "tractor": 2,
                           "cleaning": 2, "maintenance": 2, "baggage": 3}
    assert c.time_scale == 30 and c.vehicle_speed == 8
    assert c.ports == {"A": 9001, "B": 9002, "C": 9003, "D": 9004, "E": 9005}


def test_job_graph_is_acyclic_and_matches_spec():
    c = default_config()
    base = {j.name: j.base_min for j in c.job_specs}
    assert base == {"deboard": 8, "unload_bags": 12, "clean": 10, "catering": 12,
                    "fuel": 15, "check": 10, "load_bags": 12, "board": 15, "pushback": 5}
    assert c.job_spec("board").prereqs == ("clean", "catering", "load_bags")
    assert c.job_spec("pushback").prereqs == ("board", "fuel", "check")
    assert c.job_spec("pushback").resource == "tractor"
    done = set()
    for j in c.job_specs:                # l'ordre de JOB_SPECS est topologique
        assert set(j.prereqs) <= done
        done.add(j.name)


def test_vehicle_ids():
    ids = default_config().vehicle_ids()
    assert len(ids) == 13
    assert ids["FUEL1"] == "fuel" and ids["BAGGAGE3"] == "baggage"


def test_config_is_modifiable_and_validated():
    c = Config(n_aircraft=4, turnaround_min=50)
    assert c.n_aircraft == 4
    d = c.copy_with(arrival_interval_min=3)
    assert d.arrival_interval_min == 3 and c.arrival_interval_min == 5
    with pytest.raises(ValueError):
        Config(n_aircraft=7)                       # plus d'avions que de stands
    with pytest.raises(ValueError):
        Config(default_policy="LIFO")


def test_layout_is_json_ready():
    json.dumps(default_config().layout())


# ------------------------------- modèles ----------------------------------- #

def _sample_rotation() -> Rotation:
    cfg = default_config()
    jobs = [Job(name=j.name, resource=j.resource, base_min=j.base_min,
                duration_s=j.base_min * 60, prereqs=list(j.prereqs)) for j in cfg.job_specs]
    return Rotation(id="R1", aircraft="A1", stand="S3", offblock=3600.0, jobs=jobs)


def test_rotation_roundtrip_json():
    r = _sample_rotation()
    d = r.to_dict()
    s = json.dumps(d)                              # doit être JSON-ready
    r2 = Rotation.from_dict(json.loads(s))
    assert r2 == r
    assert d["state"] == "ARRIVING" and d["jobs"][0]["name"] == "deboard"
    assert isinstance(d["jobs"][0], dict)


def test_spec_keys_present():
    d = _sample_rotation().to_dict()
    assert {"id", "aircraft", "stand", "offblock", "state", "jobs", "risk", "margin"} <= set(d)
    assert {"name", "status", "progress", "resource", "vehicle"} <= set(d["jobs"][0])
    v = Vehicle(id="FUEL1", type="fuel").to_dict()
    assert {"id", "type", "x", "y", "state", "target"} <= set(v)
    a = Aircraft(id="A1", model="small", pax=50).to_dict()
    assert {"id", "model", "pax"} <= set(a)


def test_invalid_values_rejected():
    with pytest.raises(ValueError):
        Aircraft(id="A1", model="jumbo", pax=1)
    with pytest.raises(ValueError):
        Vehicle(id="X", type="fuel", state="PARKED")
    with pytest.raises(ValueError):
        Rotation(id="R1", aircraft="A1", stand="S1", offblock=1.0, state="FLYING")
    with pytest.raises(ValueError):
        Job(name="x", status="HALF")


def test_helpers():
    r = _sample_rotation()
    assert r.job("fuel").resource == "fuel"
    assert not r.all_done()
    for j in r.jobs:
        j.status = JobStatus.DONE
    assert r.all_done()
    assert Stand(id="S1", x=0, y=0).available


# ------------------------------- messages ---------------------------------- #

def test_envelope_shape_and_roundtrip():
    m = make_message("FLIGHT_DELAY", "A", {"rotation": "R1", "minutes": 25}, ts=12.5)
    assert set(m) == {"id", "type", "src", "ts", "data"}
    line = encode(m)
    assert line.endswith(b"\n") and line.count(b"\n") == 1
    assert decode(line) == m


def test_unknown_type_or_src_rejected():
    with pytest.raises(ValueError):
        make_message("NOPE", "A")
    with pytest.raises(ValueError):
        make_message("SAFETY_ALERT", "Z")
    with pytest.raises(ValueError):
        validate({"id": 1, "type": "SAFETY_ALERT", "src": "A"})      # clés manquantes
    with pytest.raises(ValueError):
        decode(b'{"id":1,"type":"SAFETY_ALERT","src":"A","ts":0,"data":[]}\n')


def test_all_spec_types_covered():
    assert len(MESSAGE_TYPES) == 16 and "DISPATCH_DECISION" in MESSAGE_TYPES


def test_ids_unique_and_increasing_under_threads():
    f = MessageFactory()
    n_threads, per = 8, 2000
    results = [[] for _ in range(n_threads)]

    def work(k: int) -> None:
        for _ in range(per):
            results[k].append(f.make("JOB_STARTED", "E")["id"])

    ts = [threading.Thread(target=work, args=(k,)) for k in range(n_threads)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    flat = [i for r in results for i in r]
    assert len(flat) == len(set(flat)) == n_threads * per          # aucun doublon
    assert sorted(flat) == list(range(1, n_threads * per + 1))     # aucun trou
    for r in results:                                              # croissant par thread
        assert r == sorted(r)
