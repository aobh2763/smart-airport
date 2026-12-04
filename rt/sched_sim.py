"""
rt/sched_sim.py -- Simulateur d'ordonnancement monoprocesseur préemptif, pas de 1 ms.

Politiques : RM (priorité = période), DM (priorité = échéance relative), EDF (échéance absolue).
Tâches : périodiques (offset, T) ou sporadiques (liste explicite de dates d'arrivée,
l'écart minimal T entre deux arrivées est vérifié).

Sorties : Gantt texte (+ matplotlib optionnel), deadlines manquées, utilisation U,
temps de réponse observés, et analyses théoriques (borne de Liu-Layland, analyse des
temps de réponse RTA, test de la demande processeur pour EDF).

Bibliothèque standard uniquement (matplotlib seulement pour --plot, facultatif).

Lancement (depuis la racine du repo) :
    python -m rt.sched_sim --example all
    python -m rt.sched_sim --example a --plot docs
"""
from __future__ import annotations

import argparse
import math
from dataclasses import dataclass
from functools import reduce
from typing import Dict, List, Optional, Sequence, Tuple

POLICIES = ("RM", "DM", "EDF")


# --------------------------------------------------------------------------- #
#  Modèle
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Task:
    """Tâche temps réel. Unités : ms (entiers).

    C : pire temps d'exécution ; T : période (ou écart minimal si sporadique) ;
    D : échéance relative (défaut T) ; offset : première arrivée (périodique) ;
    arrivals : dates d'arrivée explicites => tâche sporadique.
    """
    name: str
    C: int
    T: int
    D: Optional[int] = None
    offset: int = 0
    arrivals: Optional[Tuple[int, ...]] = None

    def __post_init__(self):
        if self.D is None:
            object.__setattr__(self, "D", self.T)
        if self.C <= 0 or self.T <= 0 or self.D <= 0:
            raise ValueError(f"{self.name}: C, T, D doivent être > 0")
        if self.arrivals is not None:
            arr = tuple(sorted(self.arrivals))
            object.__setattr__(self, "arrivals", arr)
            for a, b in zip(arr, arr[1:]):
                if b - a < self.T:
                    raise ValueError(
                        f"{self.name}: arrivées {a}->{b} plus rapprochées que T={self.T}")

    @property
    def sporadic(self) -> bool:
        return self.arrivals is not None

    def release_times(self, horizon: int) -> List[int]:
        if self.arrivals is not None:
            return [a for a in self.arrivals if a < horizon]
        return list(range(self.offset, horizon, self.T))


@dataclass
class Job:
    ti: int            # index de la tâche
    k: int             # numéro d'instance
    release: int
    deadline: int      # échéance absolue
    remaining: int
    start: Optional[int] = None
    finish: Optional[int] = None
    missed: bool = False
    aborted: bool = False

    @property
    def response(self) -> Optional[int]:
        return None if self.finish is None else self.finish - self.release


@dataclass
class Result:
    policy: str
    tasks: List[Task]
    horizon: int
    timeline: List[int]          # index de tâche exécutée à chaque ms, -1 = repos
    jobs: List[Job]

    # -- métriques ---------------------------------------------------------
    def missed_jobs(self) -> List[Job]:
        return [j for j in self.jobs if j.missed]

    def miss_count(self) -> int:
        return len(self.missed_jobs())

    def first_miss(self) -> Optional[Job]:
        m = self.missed_jobs()
        return min(m, key=lambda j: j.deadline) if m else None

    def busy_ratio(self) -> float:
        return sum(1 for x in self.timeline if x >= 0) / max(1, self.horizon)

    def stats(self) -> List[dict]:
        """Par tâche : instances, ratées, temps de réponse max/moyen observés."""
        out = []
        for ti, t in enumerate(self.tasks):
            js = [j for j in self.jobs if j.ti == ti]
            done = [j for j in js if j.finish is not None]
            resp = [j.response for j in done]
            out.append({
                "task": t.name, "jobs": len(js), "missed": sum(j.missed for j in js),
                "wcrt": max(resp) if resp else None,
                "avg": (sum(resp) / len(resp)) if resp else None,
                "D": t.D,
            })
        return out


# --------------------------------------------------------------------------- #
#  Simulation
# --------------------------------------------------------------------------- #
def lcm(a: int, b: int) -> int:
    return a * b // math.gcd(a, b)


def hyperperiod(tasks: Sequence[Task]) -> int:
    return reduce(lcm, (t.T for t in tasks), 1)


def default_horizon(tasks: Sequence[Task]) -> int:
    h = hyperperiod(tasks) + max((t.offset for t in tasks), default=0)
    for t in tasks:
        if t.arrivals:
            h = max(h, t.arrivals[-1] + t.D)
    return h


def _key(policy: str, tasks: Sequence[Task], j: Job):
    """Clé de priorité (plus petit = plus prioritaire). Départage : release, puis index."""
    t = tasks[j.ti]
    if policy == "RM":
        p = t.T
    elif policy == "DM":
        p = t.D
    elif policy == "EDF":
        p = j.deadline
    else:
        raise ValueError(f"politique inconnue : {policy}")
    return (p, j.release, j.ti)


def simulate(tasks: Sequence[Task], policy: str, horizon: Optional[int] = None,
             abort_on_miss: bool = False) -> Result:
    """Simule [0, horizon) ms. Préemptif, 1 ms par pas.

    Une instance qui rate son échéance continue à s'exécuter (comportement par défaut,
    montre l'effet domino) sauf si abort_on_miss=True (elle est abandonnée).
    """
    tasks = list(tasks)
    if horizon is None:
        horizon = default_horizon(tasks)

    arrivals: Dict[int, List[Job]] = {}
    all_jobs: List[Job] = []
    for ti, t in enumerate(tasks):
        for k, r in enumerate(t.release_times(horizon)):
            j = Job(ti, k, r, r + t.D, t.C)
            all_jobs.append(j)
            arrivals.setdefault(r, []).append(j)

    ready: List[Job] = []
    timeline: List[int] = []
    for now in range(horizon):
        ready.extend(arrivals.get(now, []))
        if ready:
            job = min(ready, key=lambda j: _key(policy, tasks, j))
            if job.start is None:
                job.start = now
            job.remaining -= 1
            timeline.append(job.ti)
            if job.remaining == 0:
                job.finish = now + 1
                ready.remove(job)
                if job.finish > job.deadline:
                    job.missed = True
        else:
            timeline.append(-1)
        # détection : à l'instant now+1, toute instance non terminée dont l'échéance est atteinte
        for j in ready:
            if not j.missed and j.deadline <= now + 1:
                j.missed = True
        if abort_on_miss:
            for j in [j for j in ready if j.missed]:
                j.aborted = True
                ready.remove(j)

    # instances dont l'échéance tombe après l'horizon : non jugées
    jobs = [j for j in all_jobs if j.finish is not None or j.missed or j.deadline <= horizon]
    return Result(policy, tasks, horizon, timeline, jobs)


# --------------------------------------------------------------------------- #
#  Analyses théoriques
# --------------------------------------------------------------------------- #
def utilization(tasks: Sequence[Task]) -> float:
    return sum(t.C / t.T for t in tasks)


def density(tasks: Sequence[Task]) -> float:
    return sum(t.C / min(t.D, t.T) for t in tasks)


def liu_layland_bound(n: int) -> float:
    """Borne RM (D=T) : U <= n (2^(1/n) - 1). Condition suffisante seulement."""
    return n * (2 ** (1.0 / n) - 1)


def rta(tasks: Sequence[Task], policy: str) -> Dict[str, Tuple[int, bool]]:
    """Analyse des temps de réponse (priorités fixes : RM ou DM).

    R_i = C_i + sum_{j in hp(i)} ceil(R_i / T_j) * C_j, itéré jusqu'au point fixe.
    Retourne {tâche: (R, R <= D)}. Si R dépasse D, on arrête l'itération (R = première
    valeur > D, non définitive).
    """
    if policy not in ("RM", "DM"):
        raise ValueError("RTA : priorités fixes uniquement (RM, DM)")
    prio = (lambda t: t.T) if policy == "RM" else (lambda t: t.D)
    order = sorted(range(len(tasks)), key=lambda i: (prio(tasks[i]), i))
    res: Dict[str, Tuple[int, bool]] = {}
    for rank, i in enumerate(order):
        ti = tasks[i]
        hp = [tasks[j] for j in order[:rank]]
        r = ti.C
        while True:
            nr = ti.C + sum(math.ceil(r / h.T) * h.C for h in hp)
            if nr == r:
                res[ti.name] = (r, r <= ti.D)
                break
            if nr > ti.D:
                res[ti.name] = (nr, False)
                break
            r = nr
    return res


def edf_feasible(tasks: Sequence[Task]) -> Tuple[bool, str]:
    """EDF : si D=T partout, U<=1 (nécessaire et suffisant). Sinon test de la demande
    processeur dbf(t) = sum max(0, floor((t-D_i)/T_i)+1) C_i <= t sur les échéances <= H."""
    u = utilization(tasks)
    if u > 1 + 1e-12:
        return False, f"U={u:.3f} > 1"
    if all(t.D >= t.T for t in tasks):
        return True, f"U={u:.3f} <= 1 (D>=T)"
    h = hyperperiod(tasks)
    points = sorted({t.D + k * t.T for t in tasks for k in range(h // t.T + 1)
                     if t.D + k * t.T <= h})
    for p in points:
        dem = sum(max(0, (p - t.D) // t.T + 1) * t.C for t in tasks)
        if dem > p:
            return False, f"dbf({p})={dem} > {p}"
    return True, f"dbf(t) <= t pour toutes les échéances <= {h}"


# --------------------------------------------------------------------------- #
#  Affichage : Gantt texte, rapport, matplotlib
# --------------------------------------------------------------------------- #
def _auto_scale(res: Result, start: int, end: int, width: int) -> int:
    vals = [t.C for t in res.tasks] + [t.D for t in res.tasks] + [t.T for t in res.tasks]
    for t in res.tasks:
        vals.append(t.offset)
        vals.extend(t.arrivals or ())
    g = reduce(math.gcd, [v for v in vals if v > 0], 0) or 1
    scale = g
    while (end - start) / scale > width:
        scale *= 2
    return scale


def gantt_text(res: Result, start: int = 0, end: Optional[int] = None,
               scale: Optional[int] = None, width: int = 100) -> str:
    """Gantt ASCII. '#' exécute, '.' non. Ligne de marques : ^ arrivée, v échéance,
    X échéance manquée, * arrivée et échéance dans la même case."""
    end = res.horizon if end is None else min(end, res.horizon)
    scale = scale or _auto_scale(res, start, end, width)
    nb = (end - start + scale - 1) // scale
    lines = [f"{res.policy}  [{start}..{end}) ms, 1 caractère = {scale} ms"]
    # axe
    axis = [" "] * nb
    for b in range(0, nb, 10):
        label = str(start + b * scale)
        for k, ch in enumerate(label):
            if b + k < nb:
                axis[b + k] = ch
    pad = max(len(t.name) for t in res.tasks) + 1
    lines.append(" " * (pad + 1) + "".join(axis))
    for ti, t in enumerate(res.tasks):
        row = []
        for b in range(nb):
            lo, hi = start + b * scale, min(start + (b + 1) * scale, end)
            run = sum(1 for x in res.timeline[lo:hi] if x == ti)
            row.append("#" if run * 2 >= (hi - lo) else ".")
        marks = [" "] * nb
        for j in (j for j in res.jobs if j.ti == ti):
            if start <= j.release < end:
                marks[(j.release - start) // scale] = "^"
            d = j.deadline
            if start < d <= end:
                b = (d - 1 - start) // scale
                if j.missed:
                    marks[b] = "X"
                elif marks[b] == "^":
                    marks[b] = "*"
                elif marks[b] != "X":
                    marks[b] = "v"
        lines.append(f"{t.name:<{pad}}|{''.join(row)}|")
        lines.append(f"{'':<{pad}} {''.join(marks)}")
    return "\n".join(lines)


def describe_tasks(tasks: Sequence[Task]) -> str:
    rows = ["  tâche   C    T    D   type"]
    for t in tasks:
        kind = f"sporadique {list(t.arrivals)}" if t.sporadic else f"périodique (offset {t.offset})"
        rows.append(f"  {t.name:<7}{t.C:>3} {t.T:>4} {t.D:>4}   {kind}")
    n = len(tasks)
    rows.append(f"  U = {utilization(tasks):.4f}   densité = {density(tasks):.4f}   "
                f"borne RM n={n} : {liu_layland_bound(n):.4f}   H = {hyperperiod(tasks)} ms")
    return "\n".join(rows)


def report(tasks: Sequence[Task], policies: Sequence[str] = POLICIES,
           window: Optional[Tuple[int, int]] = None, show_gantt: bool = True,
           abort_on_miss: bool = False) -> str:
    out = [describe_tasks(tasks), ""]
    for pol in policies:
        res = simulate(tasks, pol, abort_on_miss=abort_on_miss)
        out.append(f"=== {pol} ===")
        if pol in ("RM", "DM"):
            r = rta(tasks, pol)
            out.append("  RTA : " + ", ".join(
                f"{n}: R={v}{'' if ok else ' > D'}" for n, (v, ok) in r.items()))
        else:
            ok, why = edf_feasible(tasks)
            out.append(f"  Test EDF : {'faisable' if ok else 'NON faisable'} ({why})")
        if show_gantt:
            s, e = window if window else (0, min(res.horizon, 400))
            out.append(gantt_text(res, s, e))
        out.append(f"  Simulation sur {res.horizon} ms : charge CPU {res.busy_ratio():.1%}, "
                   f"deadlines manquées = {res.miss_count()}")
        fm = res.first_miss()
        if fm:
            out.append(f"  1re deadline manquée : {tasks[fm.ti].name}#{fm.k} "
                       f"(arrivée {fm.release}, échéance {fm.deadline})")
        out.append("  tâche  jobs ratés  R_max  R_moy   D")
        for s in res.stats():
            avg = "-" if s["avg"] is None else f"{s['avg']:.1f}"
            out.append(f"  {s['task']:<6}{s['jobs']:>5}{s['missed']:>8}"
                       f"{'-' if s['wcrt'] is None else s['wcrt']:>8}{avg:>7}{s['D']:>5}")
        out.append("")
    return "\n".join(out)


def plot_gantt(res: Result, path: str, start: int = 0, end: Optional[int] = None) -> bool:
    """Gantt matplotlib (facultatif). Retourne False si matplotlib est absent."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return False
    end = res.horizon if end is None else min(end, res.horizon)
    fig, ax = plt.subplots(figsize=(11, 1.0 + 0.8 * len(res.tasks)))
    colors = ["#4c78a8", "#f58518", "#54a24b", "#b279a2", "#e45756", "#72b7b2"]
    for ti, t in enumerate(res.tasks):
        segs, cur = [], None
        for ms in range(start, end):
            if res.timeline[ms] == ti:
                cur = [ms, 1] if cur is None else [cur[0], cur[1] + 1]
            elif cur:
                segs.append(tuple(cur)); cur = None
        if cur:
            segs.append(tuple(cur))
        ax.broken_barh(segs, (ti - 0.35, 0.7), facecolors=colors[ti % len(colors)])
        for j in (j for j in res.jobs if j.ti == ti):
            if start <= j.release < end:
                ax.plot([j.release], [ti + 0.45], marker="^", color="black", ms=5)
            if start < j.deadline <= end:
                ax.plot([j.deadline], [ti + 0.45], marker="x" if j.missed else "v",
                        color="red" if j.missed else "gray", ms=8 if j.missed else 5)
    ax.set_yticks(range(len(res.tasks)))
    ax.set_yticklabels([t.name for t in res.tasks])
    ax.invert_yaxis()
    ax.set_xlim(start, end)
    ax.set_xlabel("temps (ms)   ^ arrivée   v échéance   x échéance manquée")
    ax.set_title(f"{res.policy} — {res.miss_count()} deadline(s) manquée(s)")
    ax.grid(axis="x", alpha=0.3)
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)
    return True


# --------------------------------------------------------------------------- #
#  Exemples
# --------------------------------------------------------------------------- #
def task_set(name: str) -> List[Task]:
    """Jeu de tâches nommé de data/rt_tasks.json (ms entières ; D absent = T)."""
    from common import data
    for ts in data.load("rt_tasks")["task_sets"]:
        if ts["id"] == name:
            return [Task(t["name"], int(t["C"]), int(t["T"]), t.get("D"), int(t.get("offset", 0)),
                         tuple(t["arrivals"]) if t.get("arrivals") is not None else None)
                    for t in ts["tasks"]]
    raise KeyError(f"jeu de tâches inconnu : {name!r}")


def example_a() -> List[Task]:
    """(a) T1(C=20,T=50), T2(C=40,T=70) : U=0.971. RM rate T2, EDF réussit."""
    return task_set("a")


def example_b() -> List[Task]:
    """(b) D<T : alerte sécurité sporadique (T=200, D=50) + acquisition + suivi.
    RM donne la priorité à l'acquisition (T=100 < 200) et l'alerte rate ; DM l'inverse."""
    return task_set("b")


def example_sujet() -> List[Task]:
    """Exemple du sujet (milestone 5) : SURV 20/5, PAX 50/10, IA 100/20."""
    return task_set("sujet")


def scale_to_utilization(tasks: Sequence[Task], u_target: float) -> List[Task]:
    """Multiplie tous les C par le même facteur (arrondi, min 1 ms) pour viser u_target."""
    f = u_target / utilization(tasks)
    return [Task(t.name, max(1, round(t.C * f)), t.T, t.D, t.offset, t.arrivals) for t in tasks]


def base_c1() -> List[Task]:
    """Jeu de base (c1) : D=T, périodes 50/70/110, charge répartie 40/35/25 %."""
    return task_set("c1")


def breaking_point(base: Sequence[Task], u_grid: Sequence[float],
                   policies: Sequence[str] = POLICIES):
    """Pour chaque U visé, simule chaque politique. Retourne (lignes, seuils).
    seuil[p] = (dernier U réel sans échec avant la rupture, premier U réel avec échec).
    Les C étant des entiers (arrondis), les U réels forment une suite discrète."""
    rows = []
    thr = {p: (None, None) for p in policies}
    seen = set()
    for u in u_grid:
        ts = scale_to_utilization(base, u)
        ua = round(utilization(ts), 4)
        if ua in seen:
            continue
        seen.add(ua)
        row = {"U": ua}
        for p in policies:
            m = simulate(ts, p).miss_count()
            row[p] = m
            ok_before, first_fail = thr[p]
            if first_fail is None:
                thr[p] = (ua, None) if m == 0 else (ok_before, ua)
        rows.append(row)
    return rows, thr


def example_c_text(base: Optional[Sequence[Task]] = None, label: str = "c1") -> str:
    base = list(base or base_c1())
    grid = [round(0.40 + 0.005 * k, 3) for k in range(0, 145)]   # 0.40 .. 1.12
    rows, thr = breaking_point(base, grid)
    out = [f"--- Montée en charge ({label}) : tous les C multipliés par un même facteur, T et D fixes ---",
           describe_tasks(base), "",
           "  Nombre de deadlines manquées sur l'hyperpériode (extrait, pas de ~0.05) :",
           "  U réel |  RM   DM  EDF"]
    next_show = 0.0
    for r in rows:
        if r["U"] >= next_show:
            out.append(f"  {r['U']:.3f}  | {r['RM']:>3}  {r['DM']:>3}  {r['EDF']:>3}")
            next_show = r["U"] + 0.05
    out.append("")
    for p in POLICIES:
        ok, bad = thr[p]
        out.append(f"  {p:<3}: dernier U sans échec = {ok if ok is None else format(ok, '.3f')}, "
                   f"première rupture à U = {'aucune' if bad is None else format(bad, '.3f')}")
    out.append(f"  (borne RM Liu-Layland n={len(base)} : {liu_layland_bound(len(base)):.4f} ; "
               f"EDF théorique : 1.0000 si D=T. Seuil = 1re rupture rencontrée en montant U.)")
    return "\n".join(out)


def run_examples(which: str, plot_dir: Optional[str] = None) -> str:
    parts = []
    if which in ("a", "all"):
        parts += ["#" * 78, "# (a) RM rate, EDF réussit : T1(C=20,T=50), T2(C=40,T=70)", "#" * 78,
                  report(example_a(), window=(0, 350))]
    if which in ("b", "all"):
        parts += ["#" * 78, "# (b) D<T : alerte sécurité (C=10, T=200, D=50) -> DM diffère de RM",
                  "#" * 78, report(example_b(), window=(0, 400))]
    if which in ("sujet", "all"):
        parts += ["#" * 78, "# (sujet) Exemple du sujet : SURV(C=5,T=20), PAX(C=10,T=50), IA(C=20,T=100)",
                  "#" * 78, report(example_sujet(), window=(0, 200)), "",
                  example_c_text(example_sujet(), "sujet : montée en charge du jeu du sujet")]
    if which in ("c", "all"):
        parts += ["#" * 78, "# (c) Montée en charge : seuil de rupture de chaque politique", "#" * 78,
                  example_c_text(base_c1(), "c1 : D=T, T=50/70/110"), "",
                  example_c_text(scale_to_utilization(example_b(), 0.62), "c2 : jeu (b), D<T"), ""]
    text = "\n".join(parts)
    if plot_dir:
        import os
        os.makedirs(plot_dir, exist_ok=True)
        sets = {"a": example_a(), "b": example_b(), "sujet": example_sujet()}
        for key, ts in sets.items():
            if which in (key, "all"):
                for p in POLICIES:
                    res = simulate(ts, p)
                    path = os.path.join(plot_dir, f"gantt_{key}_{p.lower()}.png")
                    ok = plot_gantt(res, path, 0, min(res.horizon, 400))
                    text += f"\n[plot] {path}" if ok else "\n[plot] matplotlib absent : ignoré"
    return text


def main(argv: Optional[Sequence[str]] = None) -> None:
    ap = argparse.ArgumentParser(description="Simulateur d'ordonnancement RM/DM/EDF (pas de 1 ms)")
    ap.add_argument("--example", choices=["a", "b", "c", "sujet", "all"], default="all")
    ap.add_argument("--plot", metavar="DIR", help="écrit des PNG matplotlib (optionnel) dans DIR")
    ap.add_argument("--out", metavar="FICHIER", help="écrit aussi la sortie texte dans FICHIER")
    args = ap.parse_args(argv)
    text = run_examples(args.example, args.plot)
    print(text)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text + "\n")


if __name__ == "__main__":
    main()
