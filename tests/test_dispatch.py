import time

import pytest

from common.config import default_config
from common.models import Job, Rotation
from dispatch import admission
from dispatch.policies import prioritize
from dispatch.risk import heuristic_risk, learned_risk, load_model, risk
from sim.engine import Airport


def rot(rid, margin, offblock=10000.0):
    cfg = default_config()
    jobs = [Job(name=j.name, resource=j.resource, base_min=j.base_min, prereqs=list(j.prereqs))
            for j in cfg.job_specs]
    r = Rotation(id=rid, aircraft="A" + rid[1:], stand="S1", offblock=offblock, jobs=jobs)
    r.margin = margin
    return r


def reqs(*pairs):
    return [{"rotation": rid, "job": "fuel", "resource": "fuel", "since": s} for rid, s in pairs]


def order(lst):
    return [r["rotation"] for r in lst]


def test_heuristic_risk_monotonic_and_bounded():
    assert 0 <= heuristic_risk({"margin_s": 5000}) < 0.1
    assert heuristic_risk({"margin_s": -5000}) > 0.9
    assert heuristic_risk({"margin_s": 0}) == pytest.approx(0.5)
    assert heuristic_risk({"margin_s": 100, "delay_min": 30}) > heuristic_risk({"margin_s": 100})


def test_learned_model_present_and_sensible():
    model = load_model()
    assert model is not None, "ai/model.json manquant : lancer python -m ai.dataset puis python -m ai.train"
    base = {"margin_s": 0.0, "delay_min": 0.0, "waiting_jobs": 0, "remaining_jobs": 5, "queue_len": 0}
    p = lambda **kw: learned_risk({**base, **kw}, model)
    assert 0.0 <= p(margin_s=5000) < 0.1
    assert p(margin_s=-3000) > 0.9
    assert p(margin_s=-600) > p(margin_s=0) > p(margin_s=600)       # moins de marge => plus de risque
    assert p(waiting_jobs=3) > p(waiting_jobs=0)
    assert model["metrics_test"]["auc"] > 0.85
    assert risk(base) == pytest.approx(learned_risk(base, model))


def test_fcfs_margin_ai_orders():
    rots = {"R1": rot("R1", 3000), "R2": rot("R2", -100), "R3": rot("R3", 500)}
    rq = reqs(("R1", 10.0), ("R2", 30.0), ("R3", 20.0))
    assert order(prioritize(rq, rots, 0, "FCFS")) == ["R1", "R3", "R2"]
    assert order(prioritize(rq, rots, 0, "MARGIN")) == ["R2", "R3", "R1"]
    out = prioritize(rq, rots, 0, "AI")
    assert order(out) == ["R2", "R3", "R1"] and out[0]["policy_used"] == "AI"
    assert all("reason" in r and "score" in r for r in out)


def test_safety_requests_always_first_and_not_reordered():
    rots = {"R1": rot("R1", 3000), "R2": rot("R2", -100), "R3": rot("R3", 500)}
    rq = reqs(("R1", 10.0), ("R2", 30.0), ("R3", 20.0))
    rq[0]["safety"] = True                         # R1 a la meilleure marge mais est une alerte sécurité
    for pol in ("FCFS", "MARGIN", "AI"):
        out = prioritize(rq, rots, 0, pol)
        assert out[0]["rotation"] == "R1" and out[0]["policy_used"] == "SAFETY"


def test_degraded_mode_on_slow_or_failing_ai():
    rots = {"R1": rot("R1", 3000), "R2": rot("R2", -100)}
    rq = reqs(("R1", 10.0), ("R2", 30.0))
    cfg = default_config().copy_with(risk_timeout_s=0.05)

    def slow(_):
        time.sleep(0.08)
        return 0.5

    out = prioritize(rq, rots, 0, "AI", slow, cfg)
    assert out[0]["policy_used"] == "MARGIN(dégradé)" and order(out) == ["R2", "R1"]
    out = prioritize(rq, rots, 0, "AI", lambda f: float("nan"), cfg)
    assert out[0]["policy_used"] == "MARGIN(dégradé)"
    out = prioritize(rq, rots, 0, "AI", lambda f: 1 / 0, cfg)
    assert out[0]["policy_used"] == "MARGIN(dégradé)"


def test_unknown_policy():
    with pytest.raises(ValueError):
        prioritize([], {}, 0, "LIFO")


def test_admission_refuses_order_that_loses_a_deadline():
    cfg = default_config()
    # R1 et R2 veulent le même camion (1 libre). Servir R2 (grosse marge) d'abord fait rater R1.
    r1, r2 = rot("R1", 0, offblock=1400.0), rot("R2", 0, offblock=100000.0)
    rots = {"R1": r1, "R2": r2}
    models = {"A1": "small", "A2": "small"}
    base = reqs(("R1", 0.0), ("R2", 1.0))
    prop = reqs(("R2", 1.0), ("R1", 0.0))
    ok, why = admission.check(prop, base, free=1, busy_remaining=[], now=0.0, rotations=rots,
                              aircraft_model=models, cfg=cfg)
    # fuel small espéré = 15*60*1.1 = 990 s, + pushback 330 s : R1 en premier finit à 1320 <= 1400 ;
    # R1 en second finit à 1980 + 330 > 1400 => l'ordre proposé lui fait perdre sa deadline.
    assert not ok and "R1:fuel" in why
    ok, _ = admission.check(base, base, 1, [], 0.0, rots, models, cfg)
    assert ok


def test_admission_accounts_for_vehicle_travel_time():
    cfg = default_config()
    r1, r2 = rot("R1", 0, offblock=540.0), rot("R2", 0, offblock=100000.0)
    r1.stand, r2.stand = "S1", "S2"
    r1.job("fuel").duration_s = 100.0
    r2.job("fuel").duration_s = 100.0
    rots = {"R1": r1, "R2": r2}
    models = {"A1": "small", "A2": "small"}
    base = reqs(("R1", 0.0), ("R2", 1.0))
    proposed = reqs(("R2", 1.0), ("R1", 0.0))

    ok, why = admission.check(
        proposed, base, free=1, busy_remaining=[], now=0.0, rotations=rots,
        aircraft_model=models, cfg=cfg, vehicle_slots=[(0.0, *cfg.depot)],
        vehicle_speed=cfg.vehicle_speed)

    assert not ok and "R1:fuel" in why


@pytest.mark.parametrize("policy", ["FCFS", "MARGIN", "AI"])
def test_engine_runs_with_each_policy_and_logs_reason(policy):
    ap = Airport(seed=6, policy=policy, scenario="demo")
    ap.step_size = 5.0
    while not ap.is_finished():
        ap.step(5)
    ap.check_invariants()
    dec = [e for e in ap.events if e["type"] == "DISPATCH_DECISION"]
    grants = [e for e in dec if e["data"]["decision"] == "GRANT"]
    assert grants and all(e["data"]["reason"] and e["data"]["policy"] == policy for e in grants)
    assert all(e["data"]["reason"] for e in dec)            # MOVE_STAND aussi justifié


def test_set_policy_switches_midrun():
    ap = Airport(seed=6)
    ap.step(600)
    ap.set_policy("AI")
    assert ap.snapshot()["policy"] == "AI"
    with pytest.raises(ValueError):
        ap.set_policy("XXX")
