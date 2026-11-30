"""
net/bench.py -- Mesures de latence du bus TCP (client et écho dans deux PROCESSUS distincts).

  1) RTT sur 1000 messages en ping-pong (un message en vol à la fois)
  2) Latence aller-retour sous charge à 10 / 100 / 1000 msg/s (envoi cadencé, réponses
     asynchrones), avec taux de perte.

Charge utile ~200 octets (enveloppe SPEC + données). Horloge : time.perf_counter.
RTT = envoi par A -> écho de B (PREDICT_REQUEST -> RISK_UPDATED) -> réception par A.

Lancement :  python -m net.bench [--rtt 1000] [--out docs]
"""
from __future__ import annotations

import argparse
import csv
import os
import statistics
import subprocess
import sys
import threading
import time
from typing import Dict, List

from net.bus import BusNode, make_msg

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORTS = {"A": 9101, "B": 9102}       # ports dédiés : n'entrent pas en conflit avec 9001..9005
PAYLOAD = {"rotation": "R3", "features": {"offblock_min": 85, "delay_min": 25, "severity": 1},
           "pad": "x" * 80}


def percentile(sorted_vals: List[float], p: float) -> float:
    if not sorted_vals:
        return float("nan")
    k = min(len(sorted_vals) - 1, max(0, int(round(p / 100 * (len(sorted_vals) - 1)))))
    return sorted_vals[k]


def summarize(rtts_ms: List[float]) -> Dict[str, float]:
    v = sorted(rtts_ms)
    return {"n": len(v), "mean": statistics.mean(v), "p50": percentile(v, 50),
            "p95": percentile(v, 95), "p99": percentile(v, 99), "max": v[-1], "min": v[0]}


def run_echo() -> None:
    """Processus écho : renvoie chaque PREDICT_REQUEST en RISK_UPDATED à A."""
    node = BusNode("B", ports=PORTS)

    def echo(msg):
        node.send("A", make_msg("RISK_UPDATED", "B", msg["data"]))

    node.on("PREDICT_REQUEST", echo)
    node.start()
    while True:
        time.sleep(1)


class Client:
    def __init__(self):
        self.node = BusNode("A", ports=PORTS)
        self.recv_t: Dict[int, float] = {}
        self.evt = threading.Event()
        self.node.on("RISK_UPDATED", self._on_reply)
        self.node.start()

    def _on_reply(self, msg):
        self.recv_t[msg["data"]["seq"]] = time.perf_counter()
        self.evt.set()

    def ping(self, seq: int) -> float:
        self.evt.clear()
        t = time.perf_counter()
        self.node.send("B", make_msg("PREDICT_REQUEST", "A", {**PAYLOAD, "seq": seq}))
        self.evt.wait(2.0)
        return (self.recv_t.get(seq, float("nan")) - t) * 1e3

    def rate_test(self, rate: int, duration: float) -> dict:
        n = int(rate * duration)
        self.recv_t.clear()
        send_t = [0.0] * n
        start = time.perf_counter()
        for i in range(n):
            target = start + i / rate                       # cadence régulière
            while True:
                rem = target - time.perf_counter()
                if rem <= 0:
                    break
                # PAS d'attente active : une boucle qui spin garde le GIL et affame le thread
                # lecteur des réponses (les latences mesurées seraient un artefact du banc).
                time.sleep(rem / 2 if rem > 0.0004 else 0)       # sleep(0) = cède le GIL
            send_t[i] = time.perf_counter()
            self.node.send("B", make_msg("PREDICT_REQUEST", "A", {**PAYLOAD, "seq": i}))
        send_dur = time.perf_counter() - start
        deadline = time.perf_counter() + 2.0                # laisse finir les réponses
        while len(self.recv_t) < n and time.perf_counter() < deadline:
            time.sleep(0.01)
        rtts = [(self.recv_t[i] - send_t[i]) * 1e3 for i in range(n) if i in self.recv_t]
        res = summarize(rtts) if rtts else {"n": 0}
        res.update({"rate": rate, "sent": n, "lost": n - len(rtts),
                    "achieved_rate": n / send_dur})
        return res


def _max_throughput(cli: "Client", n: int = 5000) -> float:
    """Débit maximal soutenu : n messages envoyés sans cadence, on mesure le temps jusqu'à
    la dernière réponse (aller-retour complet)."""
    cli.recv_t.clear()
    t = time.perf_counter()
    for i in range(n):
        cli.node.send("B", make_msg("PREDICT_REQUEST", "A", {**PAYLOAD, "seq": i}))
    deadline = time.perf_counter() + 30
    while len(cli.recv_t) < n and time.perf_counter() < deadline:
        time.sleep(0.005)
    return len(cli.recv_t) / (time.perf_counter() - t)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--echo", action="store_true", help="(interne) lance le processus écho")
    ap.add_argument("--rtt", type=int, default=1000, help="nombre de messages pour le RTT")
    ap.add_argument("--out", metavar="DIR")
    args = ap.parse_args(argv)
    if args.echo:
        run_echo()
        return

    echo = subprocess.Popen([sys.executable, "-m", "net.bench", "--echo"], cwd=ROOT)
    try:
        cli = Client()
        if not cli.node.wait_ready(["B"], 10):
            raise SystemExit("écho injoignable")
        for i in range(50):                                  # échauffement
            cli.ping(-1 - i)
        rtts = [cli.ping(i) for i in range(args.rtt)]
        rtt = summarize([x for x in rtts if x == x])
        lines = [f"RTT ping-pong sur {args.rtt} messages (ms) : "
                 f"moy={rtt['mean']:.3f}  médiane={rtt['p50']:.3f}  p95={rtt['p95']:.3f}  "
                 f"p99={rtt['p99']:.3f}  max={rtt['max']:.3f}  min={rtt['min']:.3f}",
                 "", "Latence aller-retour sous charge (ms) :",
                 "| Débit visé | Envoyés | Perdus | Débit réel | moy | médiane | p95 | p99 | max |",
                 "|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
        rows = []
        plan = [(10, 10, 1), (100, 5, 1), (1000, 3, 5)]       # (débit, durée s, répétitions)
        for rate, dur, reps in plan:
          for rep in range(reps):
            r = cli.rate_test(rate, dur)
            r["label"] = f"{rate} msg/s" + (f" (essai {rep + 1}/{reps})" if reps > 1 else "")
            rows.append(r)
            time.sleep(1.0)                                  # laisse retomber les files
            lines.append(f"| {r['label']} | {r['sent']} | {r['lost']} | {r['achieved_rate']:.0f} | "
                         f"{r['mean']:.3f} | {r['p50']:.3f} | {r['p95']:.3f} | {r['p99']:.3f} | "
                         f"{r['max']:.3f} |")
        thr = _max_throughput(cli)
        lines += ["", f"Débit maximal soutenu (5000 messages sans cadence, aller-retour complet) : "
                      f"{thr:.0f} msg/s"]
        text = "\n".join(lines)
        print(text)
        if args.out:
            os.makedirs(args.out, exist_ok=True)
            with open(os.path.join(args.out, "net_latence.csv"), "w", newline="",
                      encoding="utf-8") as f:
                w = csv.writer(f)
                w.writerow(["test", "debit_vise", "envoyes", "perdus", "debit_reel", "moy_ms",
                            "p50_ms", "p95_ms", "p99_ms", "max_ms"])
                w.writerow(["ping-pong", "-", rtt["n"], 0, "-", f"{rtt['mean']:.4f}",
                            f"{rtt['p50']:.4f}", f"{rtt['p95']:.4f}", f"{rtt['p99']:.4f}",
                            f"{rtt['max']:.4f}"])
                for r in rows:
                    w.writerow([r["label"], r["rate"], r["sent"], r["lost"], f"{r['achieved_rate']:.1f}",
                                f"{r['mean']:.4f}", f"{r['p50']:.4f}", f"{r['p95']:.4f}",
                                f"{r['p99']:.4f}", f"{r['max']:.4f}"])
            with open(os.path.join(args.out, "net_latence.txt"), "w", encoding="utf-8") as f:
                f.write(text + "\n")
            print(f"\n[écrit] {args.out}/net_latence.csv, net_latence.txt")
        cli.node.stop()
    finally:
        echo.terminate()
        echo.wait(timeout=5)


if __name__ == "__main__":
    main()
