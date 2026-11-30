"""
ai/train.py -- entraîne une régression logistique (Python pur, sans dépendance) qui prédit
la probabilité qu'une rotation rate son off-block, à partir de ai/data/risk_dataset.csv.

  - entrées  : margin_s, delay_min, waiting_jobs, remaining_jobs (standardisées)
  - sortie   : P(missed = 1)
  - découpage train/test PAR GRAINE (pas de fuite entre lignes d'un même run)
  - métriques test : accuracy, précision, rappel, F1, log-loss, AUC, comparées à l'heuristique
  - temps d'inférence mesuré (moyenne et p99 sur 10 000 appels)

    python -m ai.dataset --seeds 200 --every 240
    python -m ai.train              # écrit ai/model.json et docs/ai_resultats.md
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import random
import statistics
import time
from typing import Dict, List, Sequence, Tuple

from dispatch.risk import heuristic_risk, learned_risk

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
USED = ("margin_s", "delay_min", "waiting_jobs", "remaining_jobs")   # queue_len toujours 0 ici


def load(path: str) -> List[dict]:
    with open(path, encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    for r in rows:
        for k in USED:
            r[k] = float(r[k])
        r["seed"], r["missed"] = int(r["seed"]), int(r["missed"])
    return rows


def split_by_seed(rows: List[dict], test_frac: float = 0.25, seed: int = 0) -> Tuple[List[dict], List[dict]]:
    seeds = sorted({r["seed"] for r in rows})
    random.Random(seed).shuffle(seeds)
    test = set(seeds[:max(1, int(len(seeds) * test_frac))])
    return [r for r in rows if r["seed"] not in test], [r for r in rows if r["seed"] in test]


def fit(rows: List[dict], epochs: int = 400, lr: float = 0.5, l2: float = 1e-3) -> dict:
    """Descente de gradient (batch) sur la log-loss + pénalité L2, entrées standardisées."""
    n = len(rows)
    mean = [statistics.fmean(r[k] for r in rows) for k in USED]
    std = [statistics.pstdev([r[k] for r in rows]) or 1.0 for k in USED]
    X = [[(r[k] - mu) / sd for k, mu, sd in zip(USED, mean, std)] for r in rows]
    y = [r["missed"] for r in rows]
    pos = sum(y)
    # pondération des classes : les départs ratés sont minoritaires
    w_pos, w_neg = n / (2.0 * max(1, pos)), n / (2.0 * max(1, n - pos))
    w, b = [0.0] * len(USED), 0.0
    for _ in range(epochs):
        gw, gb = [0.0] * len(USED), 0.0
        for xi, yi in zip(X, y):
            z = b + sum(wj * xj for wj, xj in zip(w, xi))
            p = 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, z))))
            e = (p - yi) * (w_pos if yi else w_neg)
            gb += e
            for j, xj in enumerate(xi):
                gw[j] += e * xj
        b -= lr * gb / n
        w = [wj - lr * (g / n + l2 * wj) for wj, g in zip(w, gw)]
    return {"type": "logistic_regression", "features": list(USED), "mean": mean, "std": std,
            "weights": w, "bias": b, "class_weights": {"pos": w_pos, "neg": w_neg}}


def auc(y: Sequence[int], p: Sequence[float]) -> float:
    pairs = sorted(zip(p, y))
    rank_sum, i = 0.0, 0
    while i < len(pairs):                      # rangs moyens en cas d'égalité
        j = i
        while j < len(pairs) and pairs[j][0] == pairs[i][0]:
            j += 1
        r = (i + j + 1) / 2.0
        rank_sum += r * sum(1 for k in range(i, j) if pairs[k][1] == 1)
        i = j
    npos = sum(y)
    nneg = len(y) - npos
    return (rank_sum - npos * (npos + 1) / 2.0) / (npos * nneg) if npos and nneg else float("nan")


def evaluate(rows: List[dict], fn, threshold: float = 0.5) -> Dict[str, float]:
    y = [r["missed"] for r in rows]
    p = [fn({k: r[k] for k in USED}) for r in rows]
    tp = sum(1 for yi, pi in zip(y, p) if yi and pi >= threshold)
    fp = sum(1 for yi, pi in zip(y, p) if not yi and pi >= threshold)
    fn_ = sum(1 for yi, pi in zip(y, p) if yi and pi < threshold)
    tn = len(y) - tp - fp - fn_
    prec = tp / (tp + fp) if tp + fp else 0.0
    rec = tp / (tp + fn_) if tp + fn_ else 0.0
    eps = 1e-12
    ll = -statistics.fmean(yi * math.log(max(pi, eps)) + (1 - yi) * math.log(max(1 - pi, eps))
                           for yi, pi in zip(y, p))
    return {"n": len(y), "accuracy": (tp + tn) / len(y), "precision": prec, "recall": rec,
            "f1": 2 * prec * rec / (prec + rec) if prec + rec else 0.0, "logloss": ll,
            "auc": auc(y, p), "tp": tp, "fp": fp, "fn": fn_, "tn": tn}


def inference_time(model: dict, rows: List[dict], n: int = 10_000) -> Tuple[float, float]:
    feats = [{k: r[k] for k in USED} for r in rows[:200]] or [{k: 0.0 for k in USED}]
    ts = []
    for i in range(n):
        t0 = time.perf_counter()
        learned_risk(feats[i % len(feats)], model)
        ts.append((time.perf_counter() - t0) * 1e6)
    ts.sort()
    return statistics.fmean(ts), ts[int(0.99 * (len(ts) - 1))]


def report(model, train, test, m_learn, m_heur, t_mean, t_p99) -> str:
    def line(name, m):
        return (f"| {name} | {m['accuracy']:.3f} | {m['precision']:.3f} | {m['recall']:.3f} | "
                f"{m['f1']:.3f} | {m['auc']:.3f} | {m['logloss']:.3f} |")
    pos_tr = sum(r["missed"] for r in train)
    pos_te = sum(r["missed"] for r in test)
    coefs = "\n".join(f"| {f} | {mu:.2f} | {sd:.2f} | {w:+.3f} |"
                      for f, mu, sd, w in zip(model["features"], model["mean"], model["std"], model["weights"]))
    return f"""# Modèle IA : risque de départ raté

Question posée au modèle : *« cette rotation, dans l'état où elle est maintenant, va-t-elle
rater son off-block ? »* La sortie est une probabilité, utilisée par la politique `AI` du
dispatcher pour ordonner les demandes de véhicules. Elle ne remplace ni les alertes sécurité ni
le contrôle d'admission.

## Données (simulées)

Générées par `python -m ai.dataset` : moteur `sim/` sur {len({r['seed'] for r in train + test})} graines,
politiques FCFS et MARGIN, temps au sol tiré entre 60 et 90 min, retards de vol, pannes et
alertes maintenance aléatoires. Une ligne = une rotation au stand, photographiée à intervalle
régulier (`--every`, 240 s simulées) ; étiquette = départ raté (1) ou à l'heure (0) en fin de run.

- apprentissage : {len(train)} lignes ({pos_tr} positives, {100 * pos_tr / len(train):.1f} %)
- test : {len(test)} lignes ({pos_te} positives, {100 * pos_te / len(test):.1f} %)
- découpage par graine (25 % des graines en test) : aucune ligne d'un même run des deux côtés.

## Modèle

Régression logistique, entrées standardisées, descente de gradient avec pénalité L2 et
pondération des classes (Python pur, sans numpy). Coefficients appris :

| Variable | Moyenne | Écart-type | Poids |
|---|---:|---:|---:|
{coefs}
| *(biais)* | | | {model['bias']:+.3f} |

## Performances sur le jeu de test (seuil 0,5)

| Modèle | Accuracy | Précision | Rappel | F1 | AUC | Log-loss |
|---|---:|---:|---:|---:|---:|---:|
{line("Régression logistique apprise", m_learn)}
{line("Heuristique (sigmoïde manuelle)", m_heur)}

Matrice de confusion du modèle appris : TP={m_learn['tp']}, FP={m_learn['fp']},
FN={m_learn['fn']}, TN={m_learn['tn']}.

## Temps d'inférence

{t_mean:.2f} µs en moyenne, p99 = {t_p99:.2f} µs (10 000 appels, Python {'.'.join(map(str, __import__('sys').version_info[:3]))}).
C'est très inférieur au budget de 200 ms (`risk_timeout_s`) au-delà duquel le dispatcher
retombe sur MARGIN.

## Limites

Les données sont simulées par notre propre moteur : le modèle apprend les régularités de ce
simulateur, pas celles d'un aéroport réel. La probabilité aide à **ordonner** ; elle ne
garantit aucune deadline.
"""


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Entraîne le modèle de risque")
    ap.add_argument("--data", default=os.path.join(HERE, "data", "risk_dataset.csv"))
    ap.add_argument("--out", default=os.path.join(HERE, "model.json"))
    ap.add_argument("--docs", default=os.path.join(ROOT, "docs"))
    ap.add_argument("--epochs", type=int, default=400)
    args = ap.parse_args(argv)

    rows = load(args.data)
    train, test = split_by_seed(rows)
    model = fit(train, epochs=args.epochs)
    m_learn = evaluate(test, lambda f: learned_risk(f, model))
    m_heur = evaluate(test, heuristic_risk)
    t_mean, t_p99 = inference_time(model, test)
    model["metrics_test"] = m_learn
    model["inference_us"] = {"mean": t_mean, "p99": t_p99}
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(model, fh, indent=2)
    text = report(model, train, test, m_learn, m_heur, t_mean, t_p99)
    os.makedirs(args.docs, exist_ok=True)
    with open(os.path.join(args.docs, "ai_resultats.md"), "w", encoding="utf-8") as fh:
        fh.write(text)
    print(text)
    print(f"Modèle écrit dans {args.out}")


if __name__ == "__main__":
    main()
