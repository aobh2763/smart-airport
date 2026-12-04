"""
cli/run_sim.py  [Claude 1] : lance une simulation et affiche chronologie + métriques.

    python -m cli.run_sim --seed 3 --policy FCFS
    python -m cli.run_sim --scenario demo --policy AI --dt 5 --quiet
"""
from __future__ import annotations

import argparse
import sys

from common.config import POLICIES, default_config
from sim.engine import Airport


def fmt_t(t: float) -> str:
    t = int(round(t))
    return f"T+{t // 3600:02d}:{t % 3600 // 60:02d}:{t % 60:02d}"


def fmt_event(e: dict) -> str:
    d = e["data"]
    if e["type"] == "DISPATCH_DECISION":
        g = ", ".join(f"{x['rotation']}:{x['job']}<-{x['vehicle']}" for x in d["granted"])
        return f"DISPATCH_DECISION   {d['resource']:<11} [{d['policy']}] grants: {g} | {d['reason']}"
    body = " ".join(f"{k}={v}" for k, v in d.items())
    return f"{e['type']:<19} {body}"


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Simulation de l'aéroport (chronologie + métriques)")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--policy", choices=POLICIES, default="FCFS")
    p.add_argument("--scenario", choices=tuple(default_config().scenarios), default="default",
                   help="scénario de data/scenarios.json")
    p.add_argument("--dt", type=float, default=1.0, help="pas de simulation (s sim)")
    p.add_argument("--quiet", action="store_true", help="n'affiche que départs et métriques")
    p.add_argument("--no-risk", action="store_true", help="masque RISK_UPDATED")
    a = p.parse_args(argv)

    ap = Airport(seed=a.seed, policy=a.policy, scenario=a.scenario, config=default_config())
    ap.step_size = a.dt
    print(f"# seed={a.seed} policy={a.policy} scenario={a.scenario} dt={a.dt}s")
    notes_seen = 0
    while not ap.is_finished() and ap.t < 6 * 3600:
        for e in ap.step(a.dt):
            if a.quiet and e["type"] not in ("FLIGHT_DEPARTED", "FLIGHT_MISSED"):
                continue
            if a.no_risk and e["type"] == "RISK_UPDATED":
                continue
            print(f"{fmt_t(e['ts'])} [{e['src']}] {fmt_event(e)}")
        if not a.quiet:
            while notes_seen < len(ap.notes):
                t, txt = ap.notes[notes_seen]
                print(f"{fmt_t(t)}  ·  {txt}")
                notes_seen += 1
    m = ap.metrics()
    print("\n=== Rotations ===")
    for r in ap.rotations.values():
        late = max(0.0, (r.departed_at or 0) - r.offblock) / 60
        print(f"{r.id} {ap.aircraft[r.aircraft].model:<6} {r.stand} offblock={fmt_t(r.offblock)} "
              f"parti={fmt_t(r.departed_at or 0)} {'A L HEURE' if r.on_time else f'RATE (+{late:.1f} min)'}")
    print("\n=== Métriques ===")
    print(f"à l'heure={m['on_time']}  ratés={m['missed']}  retard total={m['total_delay_min']} min  "
          f"réponse dispatcher moy.={m['avg_response_ms']} ms  fin à {fmt_t(ap.t)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
