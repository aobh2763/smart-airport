"""Tests de rt/sched_sim.py :  pytest rt/test_sched_sim.py"""
import math

import pytest

from rt.sched_sim import (Task, simulate, rta, utilization, liu_layland_bound,
                          edf_feasible, example_a, example_b, base_c1,
                          breaking_point, gantt_text, hyperperiod)


def test_utilisation_et_borne():
    ts = example_a()
    assert utilization(ts) == pytest.approx(20 / 50 + 40 / 70)
    assert liu_layland_bound(2) == pytest.approx(2 * (math.sqrt(2) - 1))
    assert liu_layland_bound(1) == pytest.approx(1.0)


def test_exemple_a_rm_rate_edf_reussit():
    ts = example_a()
    assert simulate(ts, "RM").miss_count() == 1          # T2#0 rate (R=80 > 70)
    assert simulate(ts, "DM").miss_count() == 1          # D=T => DM == RM
    assert simulate(ts, "EDF").miss_count() == 0
    assert edf_feasible(ts)[0]


def test_exemple_a_rta():
    r = rta(example_a(), "RM")
    assert r["T1"] == (20, True)
    assert r["T2"][0] == 80 and r["T2"][1] is False


def test_exemple_b_dm_differe_de_rm():
    ts = example_b()
    assert simulate(ts, "RM").miss_count() == 3          # l'alerte rate à chaque arrivée
    assert simulate(ts, "DM").miss_count() == 0
    assert simulate(ts, "EDF").miss_count() == 0
    assert all(m.ti == 0 for m in simulate(ts, "RM").missed_jobs())


def test_rta_egale_simulation_au_pire_cas():
    """Instant critique (arrivées simultanées) : le R_max simulé = R de la RTA."""
    ts = [Task("A", 10, 100, 100), Task("B", 25, 150, 150), Task("C", 40, 350, 350)]
    for pol in ("RM", "DM"):
        analyse = rta(ts, pol)
        stats = {s["task"]: s["wcrt"] for s in simulate(ts, pol).stats()}
        for name, (r, ok) in analyse.items():
            assert ok and stats[name] == r


def test_edf_pas_de_manque_si_u_inferieur_a_1():
    ts = [Task("A", 10, 40), Task("B", 20, 60), Task("C", 30, 120)]   # U = 0.8333
    assert utilization(ts) < 1
    assert simulate(ts, "EDF").miss_count() == 0


def test_surcharge_edf_rate():
    ts = [Task("A", 30, 50), Task("B", 30, 60)]   # U = 1.1
    assert simulate(ts, "EDF").miss_count() > 0
    assert not edf_feasible(ts)[0]


def test_sporadique_ecart_minimal_verifie():
    with pytest.raises(ValueError):
        Task("S", 5, 200, 50, arrivals=(0, 100))


def test_conservation_du_travail():
    """Le temps CPU consommé = somme des C des instances terminées (+ partielles)."""
    ts = example_a()
    res = simulate(ts, "EDF")
    busy = sum(1 for x in res.timeline if x >= 0)
    assert busy == sum(ts[j.ti].C for j in res.jobs if j.finish)


def test_seuils_de_rupture_c1():
    rows, thr = breaking_point(base_c1(), [round(0.4 + 0.01 * k, 2) for k in range(0, 71)])
    # EDF (D=T) ne rate rien tant que U <= 1 ; RM rompt avant, mais au-dessus de la borne de L&L
    assert thr["EDF"][1] > 1.0
    assert thr["RM"][1] < thr["EDF"][1]
    assert thr["RM"][1] > liu_layland_bound(3)
    for r in rows:
        if r["U"] <= 1.0:
            assert r["EDF"] == 0


def test_gantt_contient_la_marque_de_deadline_ratee():
    txt = gantt_text(simulate(example_a(), "RM"), 0, 350)
    assert "X" in txt and "T1" in txt and "T2" in txt
    assert "X" not in gantt_text(simulate(example_a(), "EDF"), 0, 350)


def test_hyperperiode():
    assert hyperperiod(example_a()) == 350
