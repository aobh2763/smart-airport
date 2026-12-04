"""
net/launcher.py -- Lance le système distribué (5 processus A..E, + G en option) sur TCP local,
déroule un scénario de data/scenarios.json, puis fusionne les journaux : chronologie horodatée et
temps de réponse de chaque flux comparés à son échéance (data/system.json, realtime).

    python -m net.launcher                                  # scénario « final », 35 s réelles, ×60
    python -m net.launcher --scenario tu701 --policy AI
    python -m net.launcher --load 2                         # deux fois plus d'événements
    python -m net.launcher --compare-load                   # normal puis ×2 -> docs/net_charge.md
    python -m net.launcher --duration 0 --gateway           # démo live (front : ?live) jusqu'à Ctrl+C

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
from typing import Dict, List, Optional

from common.config import default_config

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RT = default_config().realtime


def launch(args, log_dir: str, load: int) -> float:
    os.makedirs(log_dir, exist_ok=True)
    for f in glob.glob(os.path.join(log_dir, "node_*.jsonl")):
        os.remove(f)
    t0 = time.time() + 2.5                                   # laisse les processus démarrer
    procs = []
    common = ["--t0", repr(t0), "--duration", repr(args.duration), "--log-dir", log_dir,
              "--seed", str(args.seed), "--scenario", args.scenario, "--load", str(load)]
    if args.policy:
        common += ["--policy", args.policy]
    if args.speed:
        common += ["--speed", repr(args.speed)]
    if not args.gateway:
        common += ["--no-mirror"]
    if args.gateway:
        cmd = [sys.executable, "-m", "gateway.server"]
        if args.record:
            cmd += ["--record", args.record]
        procs.append(("G", subprocess.Popen(cmd, cwd=ROOT)))
    for name in "ABCDE":
        procs.append((name, subprocess.Popen([sys.executable, "-m", f"net.node_{name.lower()}", *common], cwd=ROOT)))
    if args.duration <= 0:
        print("[launcher] système lancé ; front : http://127.0.0.1:5173/?live  (Ctrl+C pour arrêter)")
        try:
            for _, p in procs:
                p.wait()
        except KeyboardInterrupt:
            for _, p in procs:
                p.terminate()
        return t0
    deadline = t0 + args.duration + 15
    for name, p in procs:
        if name == "G":
            continue
        try:
            p.wait(timeout=max(1.0, deadline - time.time()))
        except subprocess.TimeoutExpired:
            p.kill()
            print(f"[launcher] nœud {name} tué (timeout)")
        if p.returncode not in (0, None):
            print(f"[launcher] nœud {name} code retour {p.returncode}")
    for name, p in procs:
        if name == "G":
            p.terminate()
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


def _stats(vals: List[float], deadline: Optional[float] = None) -> str:
    if not vals:
        return "n=  0"
    vals = sorted(vals)
    p95 = vals[min(len(vals) - 1, int(0.95 * len(vals)))]
    s = (f"n={len(vals):>4}  moy={statistics.mean(vals):7.2f}  médiane={statistics.median(vals):7.2f}  "
         f"p95={p95:7.2f}  max={vals[-1]:7.2f} ms")
    if deadline:
        miss = sum(1 for v in vals if v > deadline)
        s += f"  | échéance {deadline:g} ms : {'RESPECTÉE' if miss == 0 else f'{miss} dépassement(s)'}"
    return s


def _row(recs, kind, **match):
    return [r for r in recs if r["kind"] == kind and all(r.get(k) == v for k, v in match.items())]


def analyse(recs: List[dict]) -> Dict[str, object]:
    """Toutes les mesures d'un run (utilisées pour le texte et pour la comparaison de charge)."""
    a = {}
    a["safety_edge"] = [r["latency_ms"] for r in _row(recs, "applied", type="SAFETY_ALERT")]
    a["safety_decision"] = [r["latency_ms"] for r in _row(recs, "decision", decision="STOP_ZONE")]
    chain = defaultdict(list)
    for r in _row(recs, "risk_received"):
        if r["origin_type"] not in ("PREDICT_REQUEST",):
            chain[r["origin_type"]].append(r["latency_ms"])
    a["risk_chain"] = dict(chain)
    a["risk_refresh"] = [r["latency_ms"] for r in _row(recs, "risk_received", origin_type="PREDICT_REQUEST")]
    a["dispatch_rtt"] = [r["latency_ms"] for r in _row(recs, "order_received", action="ORDER")]
    a["dispatch_decide"] = [r["latency_ms"] for r in _row(recs, "decision", decision="ORDER")]
    a["decide_ms"] = [r["decide_ms"] for r in _row(recs, "decision", decision="ORDER")]
    a["gates"] = [r for r in recs if r["kind"] == "decision" and r["decision"] in ("MOVE_STAND", "HOLD")]
    a["fallbacks"] = _row(recs, "dispatch_fallback")
    a["infer_ms"] = [r["infer_ms"] for r in _row(recs, "inference")]
    a["applied"] = defaultdict(list)
    for r in _row(recs, "applied"):
        a["applied"][r["type"]].append(r["latency_ms"])
    a["timing"] = next(iter(_row(recs, "engine_timing")), None)
    a["final"] = next(iter(_row(recs, "final_metrics")), None)
    a["events"] = _row(recs, "event")
    a["stopped"] = _row(recs, "stopped")
    a["ai_with_c"] = sum(1 for r in _row(recs, "decision", decision="ORDER") if r.get("risk_from_c"))
    a["ai_orders"] = sum(1 for r in _row(recs, "decision", decision="ORDER") if r.get("policy") == "AI")
    return a


def chronology(recs: List[dict], t0: float, limit: int = 120) -> str:
    lines = []
    for r in recs:
        k = r["kind"]
        t = f"+{(r['ts'] - t0) * 1e3:9.1f} ms"
        if k == "event":
            lines.append(f"{t}  A      {r['type']:<18} {json.dumps(r.get('data'), ensure_ascii=False)[:70]} ({r.get('why')})")
        elif k == "applied":
            dl = f" / échéance {r['deadline_ms']} ms" if r.get("deadline_ms") else ""
            lines.append(f"{t}  E      appliqué {r['type']:<17} événement->application {r['latency_ms']:.1f} ms{dl}")
        elif k == "risk_received" and r["origin_type"] != "PREDICT_REQUEST":
            lines.append(f"{t}  D      risque {r['rotation']} = {r['risk']}  (chaîne {r['origin_type']} -> B -> C -> D "
                         f"{r['latency_ms']:.1f} ms, inférence {r.get('infer_ms')} ms)")
        elif k == "decision" and r["decision"] != "ORDER":
            extra = ""
            if r["decision"] in ("MOVE_STAND", "HOLD"):
                extra = f" {r.get('rotation')} -> {r.get('gate')} ({r.get('thread')}, candidats {r.get('candidates')})"
            lines.append(f"{t}  D      DÉCISION {r['decision']:<11}{extra} (origine {r['origin_type']}, "
                         f"{r['latency_ms']:.1f} ms, file {r['queue_ms']:.1f} ms, prio {r['prio']})")
        elif k == "dispatch_fallback":
            lines.append(f"{t}  E      MODE DÉGRADÉ {r['kind']}:{r['key']} (D muet {r['waited_ms']} ms)")
        elif k == "departure":
            lines.append(f"{t}  B      {r['type']} {r['rotation']} (retard {r.get('late_min')} min)")
    if len(lines) > limit:
        lines = lines[:limit] + [f"... ({len(lines) - limit} lignes de plus dans docs/net_logs)"]
    return "\n".join(lines)


def report(a: Dict[str, object]) -> str:
    out = ["Temps de réponse par flux (ms réelles) et échéances (data/system.json) :"]
    out.append(f"  SAFETY_ALERT A -> E appliqué (Edge)        {_stats(a['safety_edge'], RT['safety_deadline_ms'])}")
    out.append(f"  SAFETY_ALERT A -> D décision STOP_ZONE     {_stats(a['safety_decision'], RT['safety_deadline_ms'])}")
    for k, v in sorted(a["risk_chain"].items()):
        out.append(f"  {k:<18} A -> B -> C -> D (risque)  {_stats(v, RT['dispatch_deadline_ms'])}")
    out.append(f"  Rafraîchissement B -> C -> D (risque)       {_stats(a['risk_refresh'])}")
    out.append(f"  Files véhicules E -> D (décision)           {_stats(a['dispatch_decide'])}")
    out.append(f"  Files véhicules E -> D -> E (aller-retour)  {_stats(a['dispatch_rtt'], RT['dispatch_deadline_ms'])}")
    out.append(f"  Calcul d'une décision dans D               {_stats(a['decide_ms'])}")
    out.append(f"  Inférence du modèle dans C                 {_stats(a['infer_ms'], RT['inference_deadline_ms'])}")
    for k, v in sorted(a["applied"].items()):
        if k != "SAFETY_ALERT":
            out.append(f"  {k:<18} A -> E appliqué          {_stats(v)}")
    out.append(f"  Replis locaux (D sans réponse en {RT['dispatch_deadline_ms']} ms) : {len(a['fallbacks'])}")
    if a["ai_orders"]:
        out.append(f"  Décisions AI utilisant le risque de C : {a['ai_with_c']} / {a['ai_orders']}")
    if a["gates"]:
        out.append("  Portes (GateBoard, réservation sous sémaphore + verrou) :")
        for r in a["gates"]:
            out.append(f"    {r['rotation']} -> {r.get('gate')}  par {r.get('thread')}  ({r['latency_ms']:.1f} ms, "
                       f"conflits évités : {r.get('conflicts_avoided')})")
    if a["timing"]:
        t = a["timing"]
        out.append(f"  Tâche périodique de E (période {t['period_ms']:.0f} ms) : {t['ticks']} réveils, "
                   f"{t['overruns']} dépassements, gigue moy {t['jitter_mean_ms']} / p95 {t['jitter_p95_ms']} / "
                   f"max {t['jitter_max_ms']} ms, exécution moy {t['exec_mean_ms']} / max {t['exec_max_ms']} ms")
    if a["final"]:
        f = a["final"]
        m = f["metrics"]
        out.append(f"  Fin (t sim {f['sim_t']:.0f} s, politique {f['policy']}) : à l'heure {m['on_time']}, ratés {m['missed']}, "
                   f"retard cumulé {m['total_delay_min']} min, décisions {m.get('dispatch')}")
    return "\n".join(out)


def counters(a) -> str:
    out = ["Compteurs par nœud (envoyés / reçus / lignes invalides / reconnexions / échecs) :"]
    for r in a["stopped"]:
        out.append(f"  {r['node']}: {r['sent']:>5} / {r['received']:>5} / {r['bad']} / {r['reconnects']} / {r['failures']}")
    return "\n".join(out)


def run_once(args, load: int, docs: str):
    log_dir = os.path.join(docs, "net_logs" if load == 1 else f"net_logs_x{load}")
    print(f"[launcher] scénario {args.scenario}, politique {args.policy}, charge ×{load}, "
          f"{args.duration} s réelles à ×{args.speed} ...", flush=True)
    t0 = launch(args, log_dir, load)
    recs = load_logs(log_dir)
    return t0, recs, analyse(recs)


def compare_table(a1, a2) -> str:
    def row(label, v1, v2, dl=None):
        def cell(v):
            if not v:
                return "—"
            v = sorted(v)
            p95 = v[min(len(v) - 1, int(0.95 * len(v)))]
            return f"{statistics.mean(v):.2f} / {p95:.2f} / {v[-1]:.2f} (n={len(v)})"
        ok = lambda v: "—" if not v or dl is None else ("oui" if max(v) <= dl else "NON")
        return f"| {label} | {cell(v1)} | {cell(v2)} | {dl if dl else '—'} | {ok(v1)} / {ok(v2)} |"
    lines = ["| Flux | Normal : moy / p95 / max (ms) | ×2 : moy / p95 / max (ms) | Échéance (ms) | Respectée (normal / ×2) |",
             "|---|---|---|---:|---|",
             row("SAFETY_ALERT A → E (Edge)", a1["safety_edge"], a2["safety_edge"], RT["safety_deadline_ms"]),
             row("SAFETY_ALERT A → D (STOP_ZONE)", a1["safety_decision"], a2["safety_decision"], RT["safety_deadline_ms"])]
    for k in sorted(set(a1["risk_chain"]) | set(a2["risk_chain"])):
        lines.append(row(f"{k} A → B → C → D", a1["risk_chain"].get(k), a2["risk_chain"].get(k), RT["dispatch_deadline_ms"]))
    lines += [row("Files véhicules E → D → E", a1["dispatch_rtt"], a2["dispatch_rtt"], RT["dispatch_deadline_ms"]),
              row("Inférence C", a1["infer_ms"], a2["infer_ms"], RT["inference_deadline_ms"])]
    n1 = sum(r["sent"] for r in a1["stopped"])
    n2 = sum(r["sent"] for r in a2["stopped"])
    lines.append("")
    lines.append(f"Événements émis par A : {len(a1['events'])} (normal) contre {len(a2['events'])} (×2). "
                 f"Messages envoyés sur le bus : {n1} contre {n2}. Replis locaux : {len(a1['fallbacks'])} contre {len(a2['fallbacks'])}.")
    return "\n".join(lines)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Lance les nœuds A..E (TCP local) et mesure les temps de réponse")
    ap.add_argument("--duration", type=float, default=35.0, help="s réelles ; 0 = démo jusqu'à Ctrl+C")
    ap.add_argument("--scenario", default="final")
    ap.add_argument("--policy", default="AI")
    ap.add_argument("--speed", type=float, default=60.0, help="time_scale (s sim par s réelle)")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--load", type=int, default=1)
    ap.add_argument("--compare-load", action="store_true", help="normal puis ×2, écrit docs/net_charge.md")
    ap.add_argument("--gateway", action="store_true", help="lance aussi la gateway G (front en direct)")
    ap.add_argument("--record", default=None, help="avec --gateway : enregistre le flux du front (JSONL)")
    ap.add_argument("--docs", default=os.path.join(ROOT, "docs"))
    args = ap.parse_args(argv)

    if args.duration <= 0:
        args.gateway = True
        launch(args, os.path.join(args.docs, "net_logs_live"), args.load)
        return

    t0, recs, a = run_once(args, args.load, args.docs)
    text = (f"== Scénario {args.scenario} · politique {args.policy} · ×{args.speed} · charge ×{args.load} ==\n\n"
            f"== Chronologie (t=0 : départ) ==\n{chronology(recs, t0)}\n\n== Latences ==\n{report(a)}\n\n{counters(a)}\n")
    print(text)
    suffix = "" if args.load == 1 else f"_x{args.load}"
    with open(os.path.join(args.docs, f"net_chronologie{suffix}.txt"), "w", encoding="utf-8") as f:
        f.write(text)
    with open(os.path.join(args.docs, f"net_scenario_latences{suffix}.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["t_ms", "origine", "decision", "evenement_vers_decision_ms", "file_ms", "prio"])
        for r in recs:
            if r["kind"] == "decision":
                w.writerow([round((r["ts"] - t0) * 1e3, 1), r["origin_type"], r["decision"],
                            r["latency_ms"], r["queue_ms"], r["prio"]])
    if args.compare_load:
        _, _, a2 = run_once(args, 2, args.docs)
        table = compare_table(a, a2)
        md = (f"# Effet d'un doublement des événements\n\nScénario `{args.scenario}`, politique {args.policy}, "
              f"×{args.speed}, {args.duration} s réelles, TCP local (localhost). Généré par "
              f"`python -m net.launcher --compare-load`.\n\n{table}\n\n## Run ×2 (détail)\n\n```\n{report(a2)}\n```\n")
        with open(os.path.join(args.docs, "net_charge.md"), "w", encoding="utf-8") as f:
            f.write(md)
        print(md)
    print(f"[launcher] écrit {args.docs}/net_chronologie{suffix}.txt et net_scenario_latences{suffix}.csv")


if __name__ == "__main__":
    main()
