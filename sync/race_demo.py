"""
sync/race_demo.py -- Race condition sur la réservation d'un stand, puis sémaphore compteur.

Scénario : deux threads (deux rotations, AF101 et TU202) veulent réserver le même stand S1.
Section critique = lecture du propriétaire -> décision -> écriture du propriétaire
(« check-then-act »). Sans protection, les deux peuvent lire « libre » puis écrire :
les deux croient avoir le stand = DOUBLE ATTRIBUTION.

Variantes testées (10 000 essais chacune) :
  1. SANS protection, sans délai   : race « naturelle » (le GIL la rend très rare)
  2. SANS protection, avec sleep   : fenêtre de conflit forcée entre lecture et écriture
  3. AVEC threading.Lock           : check-then-act atomique
  4. AVEC threading.Semaphore(1)   : même garantie, sémaphore binaire

Démo 2 : sémaphore compteur = 5 bus partagés par 12 vols (jamais plus de 5 en service).

Lancement :  python -m sync.race_demo [--trials 10000] [--out docs]
"""
from __future__ import annotations

import argparse
import csv
import os
import threading
import time
from typing import Callable, Dict, List, Optional

SLEEP_S = 0.0002          # fenêtre de conflit forcée entre lecture et écriture


class StandBoard:
    """Tableau des stands : stand -> id de la rotation propriétaire (ou None)."""

    def __init__(self, stands=("S1",)):
        self.owner: Dict[str, Optional[str]] = {s: None for s in stands}


# --------------------------------------------------------------------------- #
#  Les 4 façons de réserver. Retour : True si le thread croit avoir obtenu le stand.
# --------------------------------------------------------------------------- #
def reserve_unsafe(board: StandBoard, stand: str, who: str, delay: float, guard=None) -> bool:
    current = board.owner[stand]            # 1) lecture
    if current is not None:
        return False
    if delay:
        time.sleep(delay)                   # fenêtre où l'autre thread peut lire « libre » aussi
    board.owner[stand] = who                # 2) écriture (écrase silencieusement l'autre)
    return True


def reserve_lock(board: StandBoard, stand: str, who: str, delay: float, guard: threading.Lock) -> bool:
    with guard:                             # lecture + décision + écriture = section critique
        return reserve_unsafe(board, stand, who, delay)


def reserve_semaphore(board: StandBoard, stand: str, who: str, delay: float,
                      guard: threading.Semaphore) -> bool:
    guard.acquire()                         # sémaphore binaire (valeur initiale 1)
    try:
        return reserve_unsafe(board, stand, who, delay)
    finally:
        guard.release()


VARIANTS = [
    # (nom, fonction, délai, fabrique de garde)
    ("SANS protection, sans sleep", reserve_unsafe, 0.0, lambda: None),
    ("SANS protection, avec sleep", reserve_unsafe, SLEEP_S, lambda: None),
    ("AVEC Lock", reserve_lock, SLEEP_S, threading.Lock),
    ("AVEC Semaphore(1)", reserve_semaphore, SLEEP_S, lambda: threading.Semaphore(1)),
]


def run_trial(reserve: Callable, delay: float, make_guard: Callable) -> int:
    """Un essai : 2 threads lancés en même temps (Barrier). Retourne le nombre de
    threads qui croient avoir le stand (1 = correct, 2 = double attribution)."""
    board = StandBoard()
    guard = make_guard()
    barrier = threading.Barrier(2)
    winners: List[bool] = []

    def worker(who: str):
        barrier.wait()
        ok = reserve(board, "S1", who, delay, guard)
        winners.append(ok)                  # list.append est atomique en CPython

    threads = [threading.Thread(target=worker, args=(w,)) for w in ("AF101", "TU202")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return sum(winners)


def run_race(trials: int = 10_000) -> List[dict]:
    rows = []
    for name, fn, delay, make_guard in VARIANTS:
        doubles = 0
        t0 = time.perf_counter()
        for _ in range(trials):
            if run_trial(fn, delay, make_guard) >= 2:
                doubles += 1
        dt = time.perf_counter() - t0
        rows.append({"variante": name, "essais": trials, "doubles_attributions": doubles,
                     "pourcentage": 100.0 * doubles / trials, "duree_s": dt})
    return rows


def format_race_table(rows: List[dict]) -> str:
    out = ["| Variante | Essais | Doubles attributions | % | Durée (s) |",
           "|---|---:|---:|---:|---:|"]
    for r in rows:
        out.append(f"| {r['variante']} | {r['essais']} | {r['doubles_attributions']} | "
                   f"{r['pourcentage']:.2f} | {r['duree_s']:.1f} |")
    return "\n".join(out)


# --------------------------------------------------------------------------- #
#  Démo sémaphore compteur : 5 bus, 12 vols
# --------------------------------------------------------------------------- #
def bus_demo(n_flights: int = 12, n_buses: int = 5, service_s: float = 0.05,
             protected: bool = True) -> dict:
    """Chaque vol demande un bus, l'utilise `service_s` secondes, le rend.
    protected=True : Semaphore(n_buses). protected=False : aucune limite."""
    sem = threading.Semaphore(n_buses)
    lock = threading.Lock()
    free_ids = list(range(1, n_buses + 1))
    in_use = 0
    max_in_use = 0
    log: List[dict] = []
    t_zero = time.perf_counter()

    def flight(i: int):
        nonlocal in_use, max_in_use
        t_req = time.perf_counter() - t_zero
        if protected:
            sem.acquire()
        with lock:
            in_use += 1
            max_in_use = max(max_in_use, in_use)
            bus = free_ids.pop(0) if (protected and free_ids) else None
        t_start = time.perf_counter() - t_zero
        time.sleep(service_s)
        t_end = time.perf_counter() - t_zero
        with lock:
            in_use -= 1
            if bus is not None:
                free_ids.append(bus)
            log.append({"vol": f"V{i:02d}", "bus": bus, "demande_ms": t_req * 1e3,
                        "debut_ms": t_start * 1e3, "fin_ms": t_end * 1e3,
                        "attente_ms": (t_start - t_req) * 1e3})
        if protected:
            sem.release()

    threads = [threading.Thread(target=flight, args=(i,)) for i in range(1, n_flights + 1)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    log.sort(key=lambda r: r["debut_ms"])
    return {"protected": protected, "capacite": n_buses, "vols": n_flights,
            "max_simultanes": max_in_use, "log": log}


def format_bus(res: dict) -> str:
    mode = "AVEC Semaphore(5)" if res["protected"] else "SANS sémaphore"
    ok = "respectée" if res["max_simultanes"] <= res["capacite"] else "VIOLÉE"
    out = [f"{mode} : {res['vols']} vols, capacité {res['capacite']} bus -> "
           f"max simultanés = {res['max_simultanes']} (capacité {ok})"]
    if res["protected"]:
        out.append("  vol   bus  attente(ms)  début(ms)  fin(ms)")
        for r in res["log"]:
            out.append(f"  {r['vol']}   B{r['bus']}   {r['attente_ms']:9.1f}  "
                       f"{r['debut_ms']:9.1f}  {r['fin_ms']:7.1f}")
    return "\n".join(out)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Race condition vs Lock/Semaphore")
    ap.add_argument("--trials", type=int, default=10_000)
    ap.add_argument("--out", metavar="DIR", help="écrit race_results.csv et sync_resultats.md dans DIR")
    args = ap.parse_args(argv)

    print(f"== Race condition : {args.trials} essais par variante ==")
    rows = run_race(args.trials)
    table = format_race_table(rows)
    print(table)
    print("\n== Sémaphore compteur : 5 bus, 12 vols ==")
    unprot, prot = bus_demo(protected=False), bus_demo(protected=True)
    bus_txt = format_bus(unprot) + "\n\n" + format_bus(prot)
    print(bus_txt)

    if args.out:
        os.makedirs(args.out, exist_ok=True)
        with open(os.path.join(args.out, "race_results.csv"), "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
        with open(os.path.join(args.out, "sync_resultats.md"), "w", encoding="utf-8") as f:
            f.write("# Synchronisation : résultats\n\n## Race condition (réservation de stand)\n\n")
            f.write(table + "\n\n## Sémaphore compteur (5 bus)\n\n```\n" + bus_txt + "\n```\n")
        print(f"\n[écrit] {args.out}/race_results.csv, {args.out}/sync_resultats.md")


if __name__ == "__main__":
    main()
