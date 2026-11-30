"""
rt/measure.py -- Lance les tâches du système en threads (runtime.py) dans 3 phases et exporte
les mesures : temps d'exécution réel C, temps de réponse, deadlines manquées.

  Phase 1  base        : aucune charge de fond
  Phase 2  retrain-py  : réentraînement en Python pur en arrière-plan (préemptible par le GIL)
  Phase 3  retrain-c   : réentraînement avec un appel C long non interruptible (tri 500 000 floats)

Sorties dans --out (défaut docs/) :
  rt_jobs.csv          une ligne par activation (temps relatifs au début de la phase, en ms)
  rt_tableau_ctd.csv   tableau C / T / D mesuré, par phase et par tâche
  rt_resultats.md      tableaux lisibles + analyse RM/DM/EDF avec les C mesurés (sched_sim)

Lancement :  python -m rt.measure [--duration 10] [--out docs]
"""
from __future__ import annotations

import argparse
import csv
import math
import os
import statistics
import sys
from typing import Dict, List

from rt.runtime import JobRecord, Runtime
from rt.sched_sim import Task, rta, edf_feasible, simulate, utilization
from rt.tasks import TaskSpec, default_specs

PHASES = [("base", "none"), ("retrain-py", "python"), ("retrain-c", "c")]


def pct(vals: List[float], p: float) -> float:
    v = sorted(vals)
    return v[min(len(v) - 1, int(round(p / 100 * (len(v) - 1))))] if v else float("nan")


def summarize(spec: TaskSpec, recs: List[JobRecord]) -> dict:
    ms = 1e3
    cpu = [r.cpu * ms for r in recs]
    wall = [(r.end - r.start) * ms for r in recs]
    resp = [r.response * ms for r in recs]
    lag = [(r.start - r.release) * ms for r in recs]
    return {
        "task": spec.name, "type": spec.kind, "jobs": len(recs),
        "C_cpu_moy": statistics.mean(cpu), "C_cpu_max": max(cpu),
        "C_wall_max": max(wall),
        "T": spec.T_ms, "D": spec.D_ms,
        "R_moy": statistics.mean(resp), "R_p99": pct(resp, 99), "R_max": max(resp),
        "lag_max": max(lag),
        "missed": sum(r.missed for r in recs),
    } if recs else {"task": spec.name, "type": spec.kind, "jobs": 0}


def run_all(duration: float, seed: int = 1):
    out = {}
    for name, mode in PHASES:
        specs = default_specs(mode)
        rt = Runtime(specs, seed=seed)
        print(f"[phase {name}] {duration:.0f} s ...", flush=True)
        recs = rt.run(duration)
        out[name] = (specs, recs, rt.t_start)
    return out


def fmt(x, nd=3):
    return "-" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x:.{nd}f}"


def phase_table(rows: List[dict]) -> str:
    out = ["| Tâche | Type | Jobs | C moy (ms) | C max (ms) | T (ms) | D (ms) | R moy | R p99 | R max (ms) | Deadlines manquées |",
           "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for r in rows:
        if not r["jobs"]:
            out.append(f"| {r['task']} | {r['type']} | 0 | | | | | | | | |")
            continue
        miss = "-" if r["D"] is None else f"{r['missed']}/{r['jobs']}"
        out.append(f"| {r['task']} | {r['type']} | {r['jobs']} | {fmt(r['C_cpu_moy'])} | "
                   f"{fmt(r['C_cpu_max'])} | {fmt(r['T'], 0)} | {fmt(r['D'], 0)} | {fmt(r['R_moy'], 2)} | "
                   f"{fmt(r['R_p99'], 2)} | {fmt(r['R_max'], 2)} | {miss} |")
    return "\n".join(out)


def sched_with_measured(rows: List[dict]) -> str:
    """Rejoue l'analyse RM/DM/EDF de sched_sim avec les C mesurés (C max CPU arrondi à la ms
    supérieure, min 1 ms, car le simulateur travaille au pas de 1 ms). Tâches sporadiques
    prises à leur écart minimal (pire cas). RETRAIN exclu (apériodique, traité en arrière-plan)."""
    tasks = []
    for r in rows:
        if r["jobs"] and r["D"] is not None:
            tasks.append(Task(r["task"], max(1, math.ceil(r["C_cpu_max"])), int(r["T"]), int(r["D"])))
    lines = [f"C max CPU arrondis à 1 ms : " + ", ".join(f"{t.name}={t.C}" for t in tasks),
             f"U = {utilization(tasks):.3f}"]
    for pol in ("RM", "DM"):
        res = rta(tasks, pol)
        lines.append(f"{pol} RTA : " + ", ".join(f"{n}: R={v}{'' if ok else ' > D'}"
                                                  for n, (v, ok) in res.items()))
    ok, why = edf_feasible(tasks)
    lines.append(f"EDF : {'faisable' if ok else 'NON faisable'} ({why})")
    return "\n".join(lines)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--duration", type=float, default=10.0, help="durée de chaque phase (s)")
    ap.add_argument("--out", default="docs")
    ap.add_argument("--seed", type=int, default=1)
    args = ap.parse_args(argv)
    os.makedirs(args.out, exist_ok=True)

    results = run_all(args.duration, args.seed)

    jobs_path = os.path.join(args.out, "rt_jobs.csv")
    tab_path = os.path.join(args.out, "rt_tableau_ctd.csv")
    md_path = os.path.join(args.out, "rt_resultats.md")
    md = ["# Mesures des tâches du système (threads Python)\n",
          f"Python {sys.version.split()[0]}, GIL activé : "
          f"{getattr(sys, '_is_gil_enabled', lambda: True)()}. Durée par phase : {args.duration:.0f} s "
          f"(0,5 s d'échauffement exclu), graine {args.seed}. "
          "C = temps CPU du thread (time.thread_time) ; R = temps de réponse (fin − arrivée nominale). "
          "**Limites : voir docs/limites_gil.md.**\n"]
    with open(jobs_path, "w", newline="", encoding="utf-8") as fj, \
            open(tab_path, "w", newline="", encoding="utf-8") as ft:
        wj, wt = csv.writer(fj), csv.writer(ft)
        wj.writerow(["phase", "task", "k", "release_ms", "start_ms", "end_ms", "c_cpu_ms",
                     "c_wall_ms", "response_ms", "deadline_ms", "missed"])
        wt.writerow(["phase", "task", "type", "jobs", "C_cpu_moy_ms", "C_cpu_max_ms", "C_wall_max_ms",
                     "T_ms", "D_ms", "R_moy_ms", "R_p99_ms", "R_max_ms", "start_lag_max_ms",
                     "deadlines_manquees"])
        for phase, (specs, recs, t0) in results.items():
            rows = []
            for spec in specs:
                rs = sorted(recs[spec.name], key=lambda r: r.k)
                for r in rs:
                    wj.writerow([phase, r.task, r.k, f"{(r.release - t0) * 1e3:.3f}",
                                 f"{(r.start - t0) * 1e3:.3f}", f"{(r.end - t0) * 1e3:.3f}",
                                 f"{r.cpu * 1e3:.4f}", f"{(r.end - r.start) * 1e3:.4f}",
                                 f"{r.response * 1e3:.4f}",
                                 "" if r.deadline is None else f"{(r.deadline - t0) * 1e3:.3f}",
                                 int(r.missed)])
                s = summarize(spec, rs)
                rows.append(s)
                if s["jobs"]:
                    wt.writerow([phase, s["task"], s["type"], s["jobs"], f"{s['C_cpu_moy']:.4f}",
                                 f"{s['C_cpu_max']:.4f}", f"{s['C_wall_max']:.4f}",
                                 "" if s["T"] is None else s["T"], "" if s["D"] is None else s["D"],
                                 f"{s['R_moy']:.4f}", f"{s['R_p99']:.4f}", f"{s['R_max']:.4f}",
                                 f"{s['lag_max']:.4f}", s["missed"]])
            md.append(f"## Phase « {phase} »\n")
            md.append(phase_table(rows) + "\n")
            print(f"\n== Phase {phase} ==\n" + phase_table(rows))
            if phase == "base":
                sched = sched_with_measured(rows)
                base_rows = rows
        md.append("## Analyse RM/DM/EDF avec les C mesurés (phase base)\n")
        md.append("```\n" + sched + "\n```\n")
        md.append("Les C mesurés (quelques centaines de µs) sont ≪ 1 ms ; arrondis à 1 ms ils "
                  "donnent une utilisation très faible : le système est ordonnançable avec une "
                  "grande marge dans le modèle. Ce qui menace les échéances n'est pas la charge CPU "
                  "nominale mais l'interférence du GIL (phases retrain-*).\n")
        print("\n== Analyse avec C mesurés ==\n" + sched)
    with open(md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(md))
    print(f"\n[écrit] {jobs_path}, {tab_path}, {md_path}")


if __name__ == "__main__":
    main()
