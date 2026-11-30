"""Tests de rt/runtime.py et rt/measure.py : pytest rt/test_runtime.py  (runs courts, ~1-3 s)"""
import time

from rt.measure import summarize, pct
from rt.runtime import JobRecord, Runtime
from rt.tasks import TaskSpec, default_specs


def noop(_):
    pass


def slow(_):
    time.sleep(0.030)                                   # 30 ms > D=10 ms


def test_periodique_nombre_d_activations_et_pas_de_derive():
    spec = TaskSpec("P", "periodic", 50, 50, noop)
    rec = Runtime([spec]).run(1.5, warmup_s=0.0)["P"]
    assert 29 <= len(rec) <= 31                          # 1.5 s / 50 ms = 30
    rel = [r.release for r in sorted(rec, key=lambda r: r.k)]
    assert all(abs((b - a) - 0.05) < 1e-9 for a, b in zip(rel, rel[1:]))   # horloge absolue
    assert all(r.response < 0.02 for r in rec)           # tâche vide : réponse << T


def test_sporadique_respecte_l_ecart_minimal():
    spec = TaskSpec("S", "sporadic", 100, 50, noop, mean_extra_ms=50)
    rec = Runtime([spec], seed=3).run(3.0, warmup_s=0.0)["S"]
    rel = sorted(r.release for r in rec)
    assert len(rel) >= 10
    assert all(b - a >= 0.1 - 1e-9 for a, b in zip(rel, rel[1:]))


def test_arrivees_deterministes_pour_une_graine():
    a = Runtime([TaskSpec("S", "sporadic", 100, 50, noop, 80)], seed=5)
    b = Runtime([TaskSpec("S", "sporadic", 100, 50, noop, 80)], seed=5)
    pa = [round(t - 10.0, 9) for t in a._plan_arrivals(a.specs[0], 10.0, 3.0)]
    pb = [round(t - 20.0, 9) for t in b._plan_arrivals(b.specs[0], 20.0, 3.0)]
    assert pa == pb


def test_deadline_manquee_detectee():
    spec = TaskSpec("L", "periodic", 100, 10, slow)
    rec = Runtime([spec]).run(1.0, warmup_s=0.0)["L"]
    assert rec and all(r.missed for r in rec)
    assert all(r.cpu < 0.005 for r in rec)               # dormir ne consomme pas de CPU : C_cpu ≈ 0


def test_cpu_mesure_un_vrai_calcul():
    def burn(_):
        s = 0
        for i in range(300_000):
            s += i * i
    rec = Runtime([TaskSpec("B", "periodic", 100, 100, burn)]).run(0.8, warmup_s=0.0)["B"]
    assert all(r.cpu > 0.005 for r in rec)               # > 5 ms de CPU


def test_specs_par_defaut():
    names = [s.name for s in default_specs("none")]
    assert names == ["ALERTE", "ACQ", "RESA", "INFER", "SUIVI"]
    assert default_specs("c")[-1].name == "RETRAIN" and default_specs("c")[-1].kind == "aperiodic"
    alerte = default_specs("none")[0]
    assert (alerte.kind, alerte.T_ms, alerte.D_ms) == ("sporadic", 200, 50)


def test_summarize_synthetique():
    spec = TaskSpec("X", "periodic", 100, 100, noop)
    recs = [JobRecord("X", k, k * 0.1, k * 0.1 + 0.001, k * 0.1 + 0.003, 0.002, k * 0.1 + 0.1)
            for k in range(10)]
    recs.append(JobRecord("X", 10, 1.0, 1.0, 1.2, 0.05, 1.1))      # une instance en retard
    s = summarize(spec, recs)
    assert s["jobs"] == 11 and s["missed"] == 1
    assert abs(s["R_max"] - 200.0) < 1e-6 and abs(s["C_cpu_max"] - 50.0) < 1e-6
    assert pct([1, 2, 3, 4, 5], 100) == 5
