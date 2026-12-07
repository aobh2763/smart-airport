import json
import threading

import pytest

from common import data
from common.config import Config, default_config, JOB_SPECS
from common.messages import (MESSAGE_TYPES, MessageFactory, decode, encode,
                             make_message, validate)
from common.models import (Aircraft, Job, JobStatus, Rotation, RotationState,
                           Stand, Vehicle, VehicleState)


# ------------------------------- config ------------------------------------ #

def test_default_config_comes_from_data_files():
    """Les valeurs de Config sont celles de data/*.json (aucune donnée en dur dans le code)."""
    airport = data.clean(data.load("airport"))
    ops = data.clean(data.load("operations"))
    system = data.clean(data.load("system"))
    c = default_config()
    assert list(c.stands) == [s["id"] for s in airport["stands"]]
    assert [c.stands[s["id"]] for s in airport["stands"]] == [(s["x"], s["y"]) for s in airport["stands"]]
    assert c.gate_labels["S3"] == "G12"                       # porte du scénario du sujet
    assert c.depot == (airport["depot"]["x"], airport["depot"]["y"])
    assert c.runway_start == (airport["runway"]["x1"], airport["runway"]["y1"])
    assert c.resources == airport["fleet"]
    assert c.time_scale == system["time"]["time_scale"] and c.vehicle_speed == ops["vehicle_speed"]
    assert c.turnaround_min == ops["random_fleet"]["turnaround_min"]
    assert c.ports == {n: v["port"] for n, v in system["network"]["nodes"].items() if n != "G"}
    assert c.gateway_port == system["network"]["nodes"]["G"]["port"]
    assert set(c.scenarios) >= {"default", "demo", "tu701", "final", "gates"}


def test_data_dir_can_be_replaced(tmp_path):
    """SMART_AIRPORT_DATA pointe vers une autre copie des données : la config suit."""
    import os
    import shutil
    import subprocess
    import sys
    for name in data.FILES:
        shutil.copy(os.path.join(data.data_dir(), f"{name}.json"), tmp_path / f"{name}.json")
    ops = json.loads((tmp_path / "operations.json").read_text(encoding="utf-8"))
    ops["vehicle_speed"] = 12.5
    (tmp_path / "operations.json").write_text(json.dumps(ops), encoding="utf-8")
    out = subprocess.run([sys.executable, "-c", "from common.config import CONFIG; print(CONFIG.vehicle_speed)"],
                         cwd=data.ROOT, env={**os.environ, "SMART_AIRPORT_DATA": str(tmp_path)},
                         capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "12.5"


def test_collections_have_ids():
    cols = data.collections()
    for name, items in cols.items():
        assert items, name
        assert all("id" in it for it in items), name
    assert any(f["id"] == "TU701" and f["pax"] == 240 for f in cols["flights"])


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
    assert len(ids) == sum(default_config().resources.values())
    assert ids["FUEL1"] == "fuel" and ids["BAGGAGE3"] == "baggage"


def test_config_is_modifiable_and_validated():
    c = Config(n_aircraft=4, turnaround_min=50)
    assert c.n_aircraft == 4
    d = c.copy_with(arrival_interval_min=3)
    assert d.arrival_interval_min == 3 and c.arrival_interval_min == default_config().arrival_interval_min
    with pytest.raises(ValueError):
        Config(n_aircraft=len(default_config().stands) + 1)     # plus d'avions que de stands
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
    assert len(MESSAGE_TYPES) == 20 and "DISPATCH_DECISION" in MESSAGE_TYPES
    assert {"STATE_SNAPSHOT", "CONTROL", "SECURITY_QUEUE"} <= set(MESSAGE_TYPES)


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
