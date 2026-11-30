"""Tests : pytest sync/test_race_demo.py"""
from sync.race_demo import run_trial, reserve_unsafe, reserve_lock, reserve_semaphore, \
    SLEEP_S, bus_demo
import threading


def count_doubles(fn, delay, make_guard, n=300):
    return sum(1 for _ in range(n) if run_trial(fn, delay, make_guard) >= 2)


def test_sans_protection_avec_sleep_produit_des_doubles():
    assert count_doubles(reserve_unsafe, SLEEP_S, lambda: None) > 0


def test_lock_aucun_double():
    assert count_doubles(reserve_lock, SLEEP_S, threading.Lock) == 0


def test_semaphore_binaire_aucun_double():
    assert count_doubles(reserve_semaphore, SLEEP_S, lambda: threading.Semaphore(1)) == 0


def test_exactement_un_gagnant_avec_lock():
    assert all(run_trial(reserve_lock, SLEEP_S, threading.Lock) == 1 for _ in range(100))


def test_bus_semaphore_respecte_capacite():
    r = bus_demo(n_flights=12, n_buses=5, service_s=0.02, protected=True)
    assert r["max_simultanes"] <= 5
    assert len(r["log"]) == 12
    assert all(1 <= x["bus"] <= 5 for x in r["log"])


def test_bus_sans_semaphore_depasse_capacite():
    r = bus_demo(n_flights=12, n_buses=5, service_s=0.05, protected=False)
    assert r["max_simultanes"] > 5
