"""
cli/compare.py  [Claude 1] : N seeds x 3 politiques (mêmes seeds pour toutes) -> CSV + résumé.

    python -m cli.compare                       # 50 seeds, scénario par défaut
    python -m cli.compare --seeds 50 --scenario demo --out results/compare.csv
    python -m cli.compare --turnaround 75       # règle la charge du scénario

Colonnes du CSV détaillé : seed, policy, on_time, missed, total_delay_min, avg_response_ms
Résumé : moyenne et écart-type par politique + % d'avions ratés.
"""
from __future__ import annotations

import argparse
import csv
import os
import statistics as st
import sys
from typing import Dict, List

from common.config import POLICIES, default_config
from sim.engine import Airport


def run_one(seed: int, policy: str, scenario: str, cfg, dt: float) -> dict:
    ap = Airport(seed=seed, policy=policy, scenario=scenario, config=cfg)
    ap.step_size = dt
    ap.run(dt=dt)
    m = ap.metrics()
    return {"seed": seed, "policy": policy, "on_time": m["on_time"], "missed": m["missed"],
            "total_delay_min": m["total_delay_min"], "avg_response_ms": m["avg_response_ms"]}


def compare(n_seeds: int = 50, scenario: str = "default", cfg=None, dt: float = 5.0,
            policies=POLICIES) -> List[dict]:
    cfg = cfg or default_config()
    rows = []
    for seed in range(1, n_seeds + 1):
        for pol in policies:
            rows.append(run_one(seed, pol, scenario, cfg, dt))
    return rows


def summarize(rows: List[dict], n_aircraft: int) -> Dict[str, dict]:
    out = {}
    for pol in sorted({r["policy"] for r in rows}, key=POLICIES.index):
        rs = [r for r in rows if r["policy"] == pol]
        f = lambda k: [r[k] for r in rs]
        out[pol] = {
            "runs": len(rs),
            "on_time_mean": st.fmean(f("on_time")), "on_time_std": st.pstdev(f("on_time")),
            "missed_mean": st.fmean(f("missed")), "missed_pct": 100 * st.fmean(f("missed")) / n_aircraft,
            "delay_mean": st.fmean(f("total_delay_min")), "delay_std": st.pstdev(f("total_delay_min")),
            "resp_ms_mean": st.fmean(f("avg_response_ms")), "resp_ms_std": st.pstdev(f("avg_response_ms")),
        }
    return out


def paired_delta(rows: List[dict], a: str, b: str, key: str) -> dict:
    """Différence b - a par seed (comparaison appariée) : moyenne, écart-type, nb de seeds meilleures."""
    by = {(r["seed"], r["policy"]): r[key] for r in rows}
    seeds = sorted({r["seed"] for r in rows})
    d = [by[(s, b)] - by[(s, a)] for s in seeds]
    return {"mean": st.fmean(d), "std": st.pstdev(d), "better": sum(1 for x in d if x < 0),
            "worse": sum(1 for x in d if x > 0), "equal": sum(1 for x in d if x == 0)}


def print_summary(summary: Dict[str, dict], n_aircraft: int) -> None:
    print(f"\n{'politique':<8} {'à l heure':>14} {'ratés (%)':>11} {'retard total (min)':>22} {'réponse (ms)':>16}")
    for pol, s in summary.items():
        print(f"{pol:<8} {s['on_time_mean']:>7.2f} ±{s['on_time_std']:<5.2f} {s['missed_pct']:>10.1f}% "
              f"{s['delay_mean']:>13.1f} ±{s['delay_std']:<7.1f} {s['resp_ms_mean']:>9.3f} ±{s['resp_ms_std']:.3f}")


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--seeds", type=int, default=50)
    p.add_argument("--scenario", choices=tuple(default_config().scenarios), default="default")
    p.add_argument("--dt", type=float, default=5.0)
    p.add_argument("--turnaround", type=float, default=None, help="temps au sol prévu (min)")
    p.add_argument("--interval", type=float, default=None, help="décalage entre arrivées (min)")
    p.add_argument("--out", default="results/compare.csv")
    a = p.parse_args(argv)

    cfg = default_config()
    if a.turnaround is not None:
        cfg = cfg.copy_with(turnaround_min=a.turnaround)
    if a.interval is not None:
        cfg = cfg.copy_with(arrival_interval_min=a.interval)
    print(f"# {a.seeds} seeds x {len(POLICIES)} politiques, scénario={a.scenario}, "
          f"turnaround={cfg.turnaround_min} min, intervalle={cfg.arrival_interval_min} min")
    rows = compare(a.seeds, a.scenario, cfg, a.dt)
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    with open(a.out, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    summary = summarize(rows, cfg.n_aircraft)
    print_summary(summary, cfg.n_aircraft)
    for pol in ("MARGIN", "AI"):
        d = paired_delta(rows, "FCFS", pol, "missed")
        dd = paired_delta(rows, "FCFS", pol, "total_delay_min")
        print(f"{pol} vs FCFS (apparié) : ratés {d['mean']:+.2f} ± {d['std']:.2f} par run "
              f"(mieux {d['better']}, pire {d['worse']}, égal {d['equal']}) ; "
              f"retard {dd['mean']:+.1f} min ± {dd['std']:.1f}")
    print(f"CSV : {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
