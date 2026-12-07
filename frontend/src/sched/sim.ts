// Simulateur d'ordonnancement monoprocesseur préemptif, pas de 1 ms : portage de rt/sched_sim.py
// (mêmes règles : clé de priorité, départage release puis index, instance en retard non abandonnée).
export type SchedPolicy = "RM" | "DM" | "EDF";
export const SCHED_POLICIES: SchedPolicy[] = ["RM", "DM", "EDF"];

export interface RtTask { name: string; C: number; T: number; D?: number; arrivals?: number[] }
export interface SJob { ti: number; k: number; release: number; deadline: number; remaining: number; start: number | null; finish: number | null; missed: boolean }
export interface SchedResult { policy: SchedPolicy; tasks: Required<Pick<RtTask, "name" | "C" | "T" | "D">>[]; horizon: number; timeline: number[]; jobs: SJob[] }

const gcd = (a: number, b: number): number => (b ? gcd(b, a % b) : a);
export const hyperperiod = (ts: RtTask[]) => ts.reduce((h, t) => (h * t.T) / gcd(h, t.T), 1);
const dOf = (t: RtTask) => t.D ?? t.T;

export function defaultHorizon(ts: RtTask[], cap = 4000): number {
  let h = hyperperiod(ts);
  for (const t of ts) if (t.arrivals?.length) h = Math.max(h, t.arrivals[t.arrivals.length - 1] + dOf(t));
  return Math.min(h, cap);
}

function releases(t: RtTask, horizon: number): number[] {
  if (t.arrivals) return t.arrivals.filter((a) => a < horizon);
  const out: number[] = [];
  for (let r = 0; r < horizon; r += t.T) out.push(r);
  return out;
}

export function simulate(ts: RtTask[], policy: SchedPolicy, horizon = defaultHorizon(ts)): SchedResult {
  const tasks = ts.map((t) => ({ name: t.name, C: t.C, T: t.T, D: dOf(t) }));
  const byRelease = new Map<number, SJob[]>();
  const all: SJob[] = [];
  ts.forEach((t, ti) => releases(t, horizon).forEach((r, k) => {
    const j: SJob = { ti, k, release: r, deadline: r + tasks[ti].D, remaining: t.C, start: null, finish: null, missed: false };
    all.push(j);
    (byRelease.get(r) ?? byRelease.set(r, []).get(r)!).push(j);
  }));
  const key = (j: SJob): [number, number, number] =>
    [policy === "RM" ? tasks[j.ti].T : policy === "DM" ? tasks[j.ti].D : j.deadline, j.release, j.ti];
  const less = (a: SJob, b: SJob) => { const x = key(a), y = key(b); return x[0] - y[0] || x[1] - y[1] || x[2] - y[2]; };
  const ready: SJob[] = [];
  const timeline: number[] = [];
  for (let now = 0; now < horizon; now++) {
    ready.push(...(byRelease.get(now) ?? []));
    if (ready.length) {
      const job = ready.reduce((a, b) => (less(b, a) < 0 ? b : a));
      if (job.start === null) job.start = now;
      job.remaining -= 1;
      timeline.push(job.ti);
      if (job.remaining === 0) {
        job.finish = now + 1;
        ready.splice(ready.indexOf(job), 1);
        if (job.finish > job.deadline) job.missed = true;
      }
    } else timeline.push(-1);
    for (const j of ready) if (!j.missed && j.deadline <= now + 1) j.missed = true;
  }
  const jobs = all.filter((j) => j.finish !== null || j.missed || j.deadline <= horizon);
  return { policy, tasks, horizon, timeline, jobs };
}

export const utilization = (ts: RtTask[]) => ts.reduce((u, t) => u + t.C / t.T, 0);
export const liuLayland = (n: number) => n * (2 ** (1 / n) - 1);

/** Analyse des temps de réponse (priorités fixes RM ou DM). R = null si R dépasse l'horizon d'itération. */
export function rta(ts: RtTask[], policy: "RM" | "DM"): { name: string; R: number | null; ok: boolean }[] {
  const prio = ts.map((t, i) => ({ t, i })).sort((a, b) =>
    (policy === "RM" ? a.t.T - b.t.T : dOf(a.t) - dOf(b.t)) || a.i - b.i);
  const res = new Map<number, { name: string; R: number | null; ok: boolean }>();
  prio.forEach(({ t, i }, rank) => {
    const hp = prio.slice(0, rank).map((x) => x.t);
    let R = t.C, prev = -1, guard = 0;
    while (R !== prev && R <= 100 * dOf(t) && guard++ < 10000) {
      prev = R;
      R = t.C + hp.reduce((s, h) => s + Math.ceil(prev / h.T) * h.C, 0);
    }
    const conv = R === prev;
    res.set(i, { name: t.name, R: conv ? R : null, ok: conv && R <= dOf(t) });
  });
  return ts.map((_, i) => res.get(i)!);
}

/** Test exact EDF : U ≤ 1 si D = T, sinon fonction de demande dbf(t) ≤ t sur [0, H + max D]. */
export function edfFeasible(ts: RtTask[]): { ok: boolean; why: string } {
  const U = utilization(ts);
  if (U > 1 + 1e-9) return { ok: false, why: `U = ${U.toFixed(3)} > 1` };
  if (ts.every((t) => dOf(t) >= t.T)) return { ok: true, why: `U = ${U.toFixed(3)} ≤ 1` };
  const end = hyperperiod(ts) + Math.max(...ts.map(dOf));
  const points = new Set<number>();
  for (const t of ts) for (let d = dOf(t); d <= end; d += t.T) points.add(d);
  for (const L of [...points].sort((a, b) => a - b)) {
    const dbf = ts.reduce((s, t) => s + (L >= dOf(t) ? (Math.floor((L - dOf(t)) / t.T) + 1) * t.C : 0), 0);
    if (dbf > L) return { ok: false, why: `dbf(${L}) = ${dbf} > ${L}` };
  }
  return { ok: true, why: `dbf(t) ≤ t pour tout t ≤ ${end}` };
}
