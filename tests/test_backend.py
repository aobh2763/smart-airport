"""Tests du backend finalisé : scénarios JSON, mode remote du moteur, portes, file de sécurité."""
import random
import threading

from common.config import default_config
from common.models import JobStatus, RotationState
from common.scenarios import expand_script, resolve
from dispatch.gates import GateBoard, choose_gate
from sim.engine import Airport
from sim.runner import EngineRunner


# ------------------------------------------------------------- scénarios ---- #
def test_tu701_scenario_follows_the_subject():
    cfg = default_config()
    plan = resolve(cfg, "tu701", random.Random(1))
    tu701 = next(f for f in plan.flights if f.flight == "TU701")
    assert tu701.stand == "S3" and cfg.gate_labels["S3"] == "G12" and tu701.pax == 240
    assert tu701.arrival_s == 20 * 60                       # 10:20, origine de l'horloge 10:00
    assert tu701.extra["connecting_pax"] == 35
    types = [(t, typ, d) for t, typ, d in plan.events]
    assert (300.0, "FLIGHT_DELAY", {"minutes": 20, "rotation": tu701.rotation}) in types
    assert any(typ == "STAND_UNAVAILABLE" and d["stand"] == "S3" for _, typ, d in types)   # G12 -> S3
    assert any(typ == "SECURITY_QUEUE" and d["persons"] == 120 for _, typ, d in types)
    assert plan.labels(cfg)[tu701.rotation] == "TU701"


def test_script_targets_next_arrival():
    cfg = default_config()
    plan = resolve(cfg, "tu701", random.Random(1))
    ev = expand_script(cfg, plan, "tu701", now_s=0.0)
    delay = next(d for _, typ, d in ev if typ == "FLIGHT_DELAY")
    nxt = min((f for f in plan.flights if f.arrival_s > 300), key=lambda f: f.arrival_s)
    assert delay["rotation"] == nxt.rotation and delay["minutes"] == 25


def test_scenario_fleet_override_and_warmup():
    r = EngineRunner(scenario="tu701", dispatch_mode="local")
    assert r.ap.t >= 0.0                                     # préchauffé jusqu'à 10:00
    assert r.ap.pools["baggage"].total == default_config().scenarios["tu701"]["resources"]["baggage"]
    at_stand = [x for x in r.ap.rotations.values() if x.state == RotationState.AT_STAND]
    assert len(at_stand) >= 6                                 # la vague du matin est au contact


# ---------------------------------------------------------------- moteur ---- #
def test_security_queue_lengthens_boarding_once():
    ap = Airport(seed=1, scenario="default")
    before = ap.rotations["R1"].job("board").duration_s
    ap.inject("SECURITY_QUEUE", {"persons": 160})
    cfg = ap.cfg
    extra = (160 - cfg.security_nominal_persons) / cfg.security_throughput_per_min * 60
    assert abs(ap.rotations["R1"].job("board").duration_s - before - extra) < 1e-6
    ap.inject("SECURITY_QUEUE", {"persons": 160})            # même niveau : pas de cumul
    assert abs(ap.rotations["R1"].job("board").duration_s - before - extra) < 1e-6
    ap.inject("SECURITY_QUEUE", {"persons": 0})              # file résorbée
    assert abs(ap.rotations["R1"].job("board").duration_s - before) < 1e-6


def _advance_until_requests(ap, kind="vehicles", limit=3000):
    for _ in range(limit):
        ap.step(5)
        reqs = ap.remote_requests()[kind]
        if reqs:
            return reqs
    raise AssertionError("aucune file publiée")


def test_remote_mode_waits_for_d_then_applies_order():
    ap = Airport(seed=3, policy="FCFS", scenario="default", dispatch_mode="remote")
    reqs = _advance_until_requests(ap)
    vtype, payload = next(iter(reqs.items()))
    assert {"requests", "rotations", "free", "vehicle_slots", "models"} <= set(payload)
    waiting = [(r["rotation"], r["job"]) for r in payload["requests"]]
    ap.step(5)                                               # sans ordre de D : rien n'est attribué
    assert all(ap.rotations[r].job(j).status == JobStatus.WAITING_RESOURCE for r, j in waiting)
    order = list(reversed(waiting))
    ap.apply_remote_order("vehicles", vtype, {"order": [list(k) for k in order], "reason": "test",
                                              "policy_used": "AI"})
    events = ap.step(1)
    grants = [e["data"] for e in events if e["type"] == "RESOURCE_GRANTED" and e["data"]["resource"] == vtype]
    assert grants and (grants[0]["rotation"], grants[0]["job"]) == order[0]
    assert grants[0]["reason"].startswith("D:")
    ap.check_invariants()


def test_remote_mode_fallback_is_margin_and_counted():
    ap = Airport(seed=3, scenario="default", dispatch_mode="remote")
    reqs = _advance_until_requests(ap)
    vtype = next(iter(reqs))
    ap.remote_fallback("vehicles", vtype)
    events = ap.step(1)
    grants = [e["data"] for e in events if e["type"] == "RESOURCE_GRANTED"]
    assert grants and "DÉGRADÉ" in grants[0]["reason"]
    assert ap.metrics()["dispatch"]["degraded"] == 1


def test_remote_gate_request_and_order():
    cfg = default_config().copy_with(n_aircraft=5)
    ap = Airport(seed=1, config=cfg, dispatch_mode="remote")
    ap.inject("STAND_UNAVAILABLE", {"stand": "S5", "minutes": 60})
    ap.step(1)
    gates = ap.remote_requests()["gates"]
    assert "R5" in gates and "S6" in gates["R5"]["candidates"]
    ap.apply_remote_order("gates", "R5", {"stand": "S9"})
    events = ap.step(1)
    assert ap.rotations["R5"].stand == "S9"
    assert any(e["type"] == "DISPATCH_DECISION" and e["data"]["decision"] == "MOVE_STAND" for e in events)


def test_remote_and_local_reach_the_end_without_violations():
    ap = Airport(seed=2, scenario="demo", dispatch_mode="remote")
    while not ap.is_finished() and ap.t < 6 * 3600:
        ap.step(5)
        for vtype in ap.remote_requests()["vehicles"]:
            ap.remote_fallback("vehicles", vtype)            # D « absent » : tout en repli
        for rot in ap.remote_requests()["gates"]:
            ap.remote_fallback("gates", rot)
        ap.check_invariants()
    assert ap.is_finished()


# ----------------------------------------------------------------- portes ---- #
def test_choose_gate_nearest():
    stands = default_config().stands
    assert choose_gate(["S1", "S4", "S10"], stands["S3"], stands) == "S4"
    assert choose_gate([], stands["S3"], stands) is None


def test_gateboard_never_gives_the_same_gate_twice():
    board = GateBoard(default_config().stands, hold_s=30)
    got, barrier = [], threading.Barrier(8)

    def worker(i):
        barrier.wait()
        got.append(board.reserve(f"R{i}", "S3", ["S1", "S2"], work_s=0.002))

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    winners = [g for g in got if g]
    assert sorted(winners) == ["S1", "S2"]                  # deux portes, deux gagnants, aucun doublon
    assert board.conflicts_avoided >= 1
