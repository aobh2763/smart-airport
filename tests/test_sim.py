import json

import pytest

from common.config import default_config
from common.models import JobStatus, RotationState
from sim.engine import Airport


def run(seed=1, policy="FCFS", scenario="default", dt=5.0, cfg=None):
    ap = Airport(seed=seed, policy=policy, scenario=scenario, config=cfg)
    ap.step_size = dt
    ap.run(dt=dt)
    return ap


def test_full_run_finishes_and_counts():
    ap = run(seed=3)
    assert ap.is_finished()
    m = ap.metrics()
    assert m["on_time"] + m["missed"] == 6
    assert all(r.state == RotationState.DEPARTED for r in ap.rotations.values())
    assert all(v.state == "IDLE" for v in ap.vehicles.values())
    ap.check_invariants()


def test_precedence_respected_in_times():
    ap = run(seed=5)
    for r in ap.rotations.values():
        for j in r.jobs:
            assert j.status == JobStatus.DONE
            for p in j.prereqs:
                assert r.job(p).finished_at <= j.started_at + 1e-6, (r.id, j.name, p)


def test_deterministic_same_seed_and_differs_across_seeds():
    a, b, c = run(seed=7), run(seed=7), run(seed=8)
    strip = lambda ap: [(e["id"], e["type"], e["ts"], e["data"]) for e in ap.events]
    assert strip(a) == strip(b)
    assert strip(a) != strip(c)


def test_snapshot_json_ready_and_spec_keys():
    ap = Airport(seed=1)
    ap.step(120)
    snap = ap.snapshot()
    json.dumps(snap)
    assert {"t", "layout", "rotations", "vehicles", "aircraft", "metrics", "policy"} <= set(snap)
    assert {"id", "x", "y", "heading", "state"} <= set(snap["aircraft"][0])
    assert {"on_time", "missed", "total_delay_min", "avg_response_ms", "resources"} <= set(snap["metrics"])
    assert set(snap["metrics"]["resources"]["fuel"]) == {"free", "total", "queue"}


def test_flight_delay_shifts_arrival_not_offblock():
    ap = Airport(seed=1)
    r4 = ap.rotations["R4"]
    off, arr = r4.offblock, r4.arrival
    ap.inject("FLIGHT_DELAY", {"rotation": "R4", "minutes": 25})
    ev = ap.step(1)
    assert r4.arrival == arr + 1500 and r4.offblock == off and r4.delay_min == 25
    assert any(e["type"] == "FLIGHT_DELAY" for e in ev)        # l'événement injecté sort au prochain step


def test_vehicle_breakdown_interrupts_and_repairs():
    ap = Airport(seed=2)
    ap.step_size = 5.0
    while not any(r.job("fuel").vehicle for r in ap.rotations.values()):
        ap.step(5)
    ap.inject("VEHICLE_BREAKDOWN", {"vehicle": "FUEL1"})
    ap.step(5)
    ap.check_invariants()
    assert ap.vehicles["FUEL1"].state == "BROKEN"
    assert ap.pools["fuel"].free_count() <= 1
    ap.step(31 * 60)                                      # réparation après 30 min
    assert ap.vehicles["FUEL1"].state != "BROKEN"
    ap.check_invariants()


def test_breakdown_of_idle_vehicle_removes_capacity():
    ap = Airport(seed=2)
    ap.inject("VEHICLE_BREAKDOWN", {"vehicle": "FUEL2"})
    assert ap.pools["fuel"].free_count() == 1 and ap.pools["fuel"].permits() == 1
    ap.check_invariants()


def test_stand_unavailable_reassigns_or_delays():
    cfg = default_config().copy_with(n_aircraft=5)         # S6 libre pour la réaffectation
    ap = Airport(seed=1, config=cfg)
    ap.inject("STAND_UNAVAILABLE", {"stand": "S5", "minutes": 60})
    assert ap.rotations["R5"].stand == "S6"
    full = default_config().copy_with(n_aircraft=len(default_config().stands))
    ap2 = Airport(seed=1, config=full)                      # autant d'avions que de stands : pas d'alternative
    ap2.inject("STAND_UNAVAILABLE", {"stand": "S1", "minutes": 10})
    ap2.step(60)
    assert ap2.rotations["R1"].state == RotationState.ARRIVING      # attend
    ap2.step(10 * 60)
    assert ap2.rotations["R1"].state == RotationState.AT_STAND
    assert ap2.rotations["R1"].delay_min >= 9


def test_safety_alert_freezes_stand_work():
    ap = Airport(seed=1)
    ap.step(60)
    p0 = ap.rotations["R1"].job("deboard").progress
    ap.inject("SAFETY_ALERT", {"stand": "S1", "seconds": 100})
    ap.step(50)
    assert ap.rotations["R1"].job("deboard").progress == p0
    ap.step(100)
    assert ap.rotations["R1"].job("deboard").progress > p0


def test_maintenance_alert_extends_check():
    ap = Airport(seed=1)
    d0 = ap.rotations["R2"].job("check").duration_s
    ap.inject("MAINTENANCE_ALERT", {"rotation": "R2", "extra_min": 8})
    assert ap.rotations["R2"].job("check").duration_s == pytest.approx(d0 + 480)


def test_invalid_inject_rejected():
    ap = Airport(seed=1)
    with pytest.raises(ValueError):
        ap.inject("JOB_COMPLETED", {})


def test_demo_scenario_runs_with_all_events():
    ap = run(seed=1, scenario="demo")
    types = {e["type"] for e in ap.events}
    assert {"FLIGHT_DELAY", "STAND_UNAVAILABLE", "VEHICLE_BREAKDOWN", "SAFETY_ALERT",
            "MAINTENANCE_ALERT", "DISPATCH_DECISION", "FLIGHT_MISSED"} <= types
    ap.check_invariants()


def test_invariants_hold_throughout_run():
    ap = Airport(seed=4, scenario="demo")
    ap.step_size = 5.0
    while not ap.is_finished():
        ap.step(5)
        ap.check_invariants()


def test_flight_added_arrives_after_stand_frees():
    ap = Airport(seed=3, scenario="tu701")
    ap.step(60)
    stand = ap.rotations["R1"].stand
    n = len(ap.rotations)
    ap.inject("FLIGHT_ADDED", {"stand": stand, "model": "small"})
    new = [r for r in ap.rotations.values()][n:]
    assert len(new) == 1 and new[0].stand == stand
    assert new[0].arrival >= ap.rotations["R1"].offblock + 300 - 1e-6
    assert ap.flight_of[new[0].id] not in [ap.flight_of[r] for r in list(ap.rotations)[:n]]
    ap.run(max_t=8 * 3600)
    assert new[0].state in (RotationState.TAXI_OUT, RotationState.DEPARTED)
    ap.check_invariants()
