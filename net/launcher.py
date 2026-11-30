"""
net/launcher.py -- lance les 5 nœuds (processus séparés, TCP local), déroule le scénario demo,
puis fusionne les journaux : chronologie horodatée + temps événement->décision.

Lancement (racine du repo) :
    python -m net.launcher [--duration 5] [--docs docs]

Sorties : docs/net_chronologie.txt, docs/net_scenario_latences.csv, docs/net_logs/node_*.jsonl
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import os
import statistics
import subprocess
import sys
import time
from collections import defaultdict
from typing import Dict, List

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def launch(duration: float, log_dir: str, seed: int = 1) -> float:
    os.makedirs(log_dir, exist_ok=True)
    for f in glob.glob(os.path.join(log_dir, "node_*.jsonl")):
        os.remove(f)
    t0 = time.time() + 1.5                                   # laisse les processus démarrer
    procs = []
    for name in "ABCDE":
        cmd = [sys.executable, "-m", f"net.node_{name.lower()}", "--t0", repr(t0),
               "--duration", repr(duration), "--log-dir", log_dir, "--seed", str(seed)]
        procs.append((name, subprocess.Popen(cmd, cwd=ROOT)))
    deadline = t0 + duration + 10
    for name, p in procs:
        try:
            p.wait(timeout=max(1.0, deadline - time.time()))
        except subprocess.TimeoutExpired:
            p.kill()
            print(f"[launcher] nœud {name} tué (timeout)")
        if p.returncode not in (0, None):
            print(f"[launcher] nœud {name} code retour {p.returncode}")
    return t0


def load_logs(log_dir: str) -> List[dict]:
    recs = []
    for f in sorted(glob.glob(os.path.join(log_dir, "node_*.jsonl"))):
        with open(f, encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    recs.append(json.loads(line))
    recs.sort(key=lambda r: r["ts"])
    return recs


def _short(data) -> str:
    if not data:
        return ""
    keep = {k: v for k, v in data.items() if k not in ("origin", "features", "since", "ranking")}
    s = json.dumps(keep, separators=(",", ":"), ensure_ascii=False)
    return s if len(s) <= 70 else s[:67] + "..."


def _group_key(r: dict):
    """Clé de regroupement des envois à fort volume (rafale)."""
    d = r.get("data") or {}
    return (r["node"], r["dst"], r["type"], d.get("action") or d.get("decision") or "")


def chronology(recs: List[dict], t0: float) -> str:
    """Chronologie des envois et décisions de D. Un groupe (src, dst, type, action) de plus
    de 3 messages (la rafale) est résumé en une ligne : 'xN de +a ms à +b ms'."""
    groups: Dict[tuple, List[float]] = defaultdict(list)
    for r in recs:
        if r["kind"] == "send":
            groups[_group_key(r)].append(r["ts"])
    lines, printed = [], set()
    for r in recs:
        if r["kind"] == "send":
            k = _group_key(r)
            ts = groups[k]
            if len(ts) > 3:
                if k in printed:
                    continue
                printed.add(k)
                extra = f" [{k[3]}]" if k[3] else ""
                lines.append(f"+{(ts[0] - t0) * 1e3:9.1f} ms  {k[0]}->{k[1]}  {k[2]:<18}{extra} "
                             f"x{len(ts)} de +{(ts[0] - t0) * 1e3:.1f} à +{(ts[-1] - t0) * 1e3:.1f} ms")
            else:
                lines.append(f"+{(r['ts'] - t0) * 1e3:9.1f} ms  {r['node']}->{r['dst']}  "
                             f"{r['type']:<18} {_short(r.get('data'))}")
        elif r["kind"] == "decision" and r["origin_type"] != "RESOURCE_REQUEST":
            lines.append(f"+{(r['ts'] - t0) * 1e3:9.1f} ms  D      DÉCISION {r['decision']:<18} "
                         f"(origine {r['origin_type']}, événement->décision {r['latency_ms']:.1f} ms, "
                         f"file {r['queue_ms']:.1f} ms, prio {r['prio']})")
    return "\n".join(lines)


def _stats(vals: List[float]) -> str:
    vals = sorted(vals)
    p95 = vals[min(len(vals) - 1, int(0.95 * len(vals)))]
    return (f"n={len(vals):>3}  moy={statistics.mean(vals):7.1f}  "
            f"médiane={statistics.median(vals):7.1f}  p95={p95:7.1f}  max={vals[-1]:7.1f} ms")


def latency_tables(recs: List[dict]) -> str:
    dec: Dict[str, List[float]] = defaultdict(list)
    exe: Dict[str, List[float]] = defaultdict(list)
    for r in recs:
        if r["kind"] == "decision":
            dec[r["origin_type"]].append(r["latency_ms"])
        elif r["kind"] == "order_received":
            exe[r["origin_type"]].append(r["latency_ms"])
    out = ["Temps événement -> décision de D (ms), par type d'événement d'origine :"]
    for k in sorted(dec):
        out.append(f"  {k:<18} {_stats(dec[k])}")
    out.append("")
    out.append("Temps événement -> ordre reçu par E (ms) :")
    for k in sorted(exe):
        out.append(f"  {k:<18} {_stats(exe[k])}")
    # preuve de priorité : SAFETY_ALERT vs rafale
    s = [r for r in recs if r["kind"] == "decision" and r["origin_type"] == "SAFETY_ALERT"]
    b = [r for r in recs if r["kind"] == "decision" and r["origin_type"] == "RESOURCE_REQUEST"]
    if s and b:
        out.append("")
        out.append(f"Priorité sécurité : SAFETY_ALERT décidée en {s[0]['latency_ms']:.1f} ms "
                   f"(file {s[0]['queue_ms']:.1f} ms) pendant une rafale dont la file monte jusqu'à "
                   f"{max(r['queue_depth'] for r in b)} demandes ; la dernière demande de la rafale "
                   f"est décidée en {max(r['latency_ms'] for r in b):.1f} ms.")
        later = [r for r in b if r["ts"] > s[0]["ts"]]
        out.append(f"  {len(later)} demandes de la rafale ont été décidées APRÈS l'alerte "
                   f"(l'alerte les a doublées).")
    return "\n".join(out)


def node_counters(recs: List[dict]) -> str:
    out = ["Compteurs par nœud (envoyés / reçus / lignes invalides / reconnexions / échecs) :"]
    for r in recs:
        if r["kind"] == "stopped":
            out.append(f"  {r['node']}: {r['sent']:>4} / {r['received']:>4} / {r['bad']} / "
                       f"{r['reconnects']} / {r['failures']}")
    return "\n".join(out)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Lance les 5 nœuds TCP et le scénario demo")
    ap.add_argument("--duration", type=float, default=5.0)
    ap.add_argument("--docs", default=os.path.join(ROOT, "docs"))
    ap.add_argument("--seed", type=int, default=1)
    args = ap.parse_args(argv)

    log_dir = os.path.join(args.docs, "net_logs")
    print(f"[launcher] 5 nœuds, scénario de {args.duration} s ...")
    t0 = launch(args.duration, log_dir, args.seed)
    recs = load_logs(log_dir)

    chrono = chronology(recs, t0)
    tables = latency_tables(recs)
    counters = node_counters(recs)
    text = "== Chronologie (t=0 : départ du scénario) ==\n" + chrono + "\n\n== Latences ==\n" \
           + tables + "\n\n" + counters + "\n"
    print(text)
    with open(os.path.join(args.docs, "net_chronologie.txt"), "w", encoding="utf-8") as f:
        f.write(text)
    with open(os.path.join(args.docs, "net_scenario_latences.csv"), "w", newline="",
              encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["t_ms", "origine", "decision", "evenement_vers_decision_ms", "file_ms", "prio"])
        for r in recs:
            if r["kind"] == "decision":
                w.writerow([round((r["ts"] - t0) * 1e3, 1), r["origin_type"], r["decision"],
                            r["latency_ms"], r["queue_ms"], r["prio"]])
    print(f"[launcher] écrit {args.docs}/net_chronologie.txt et net_scenario_latences.csv")


if __name__ == "__main__":
    main()
