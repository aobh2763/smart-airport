// Fenêtre « Ordonnancement » : diagramme de Gantt RM / DM / EDF sur les jeux de tâches de data/rt_tasks.json,
// tâches modifiables, analyse théorique (U, Liu et Layland, RTA, test EDF) à côté de la simulation.
import rtJson from "../../../data/rt_tasks.json";
import {
  defaultHorizon, edfFeasible, liuLayland, rta, SCHED_POLICIES, simulate, utilization,
  type RtTask, type SchedPolicy, type SchedResult,
} from "../sched/sim";

interface TaskSet { id: string; description: string; tasks: RtTask[] }
const SETS = (rtJson as unknown as { task_sets: TaskSet[] }).task_sets;
const SET_LABEL: Record<string, string> = { sujet: "Sujet", a: "(a) RM échoue", b: "(b) D < T", c1: "(c) charge" };
const COLORS = ["#5aa9e6", "#3fbf87", "#e3a04a", "#b48ce0", "#d9c85b", "#6fd3d3"];
type Mode = SchedPolicy | "ALL";

const esc = (s: unknown) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);
const fmt = (x: number, d = 3) => x.toFixed(d).replace(".", ",");

export class SchedView {
  private el = document.getElementById("sched")!;
  private setId = "sujet";
  private tasks: RtTask[] = [];
  private mode: Mode = "ALL";

  constructor() {
    this.el.addEventListener("click", (e) => {
      const t = e.target as HTMLElement;
      if (t === this.el || t.closest("[data-close]")) return this.toggle(false);
      const s = t.closest<HTMLElement>("[data-set]");
      if (s) return this.load(s.dataset.set!);
      const m = t.closest<HTMLElement>("[data-mode]");
      if (m) { this.mode = m.dataset.mode as Mode; return this.render(); }
      if (t.closest("[data-add]")) { this.tasks.push({ name: `T${this.tasks.length + 1}`, C: 5, T: 100 }); return this.render(); }
      const del = t.closest<HTMLElement>("[data-del]");
      if (del && this.tasks.length > 1) { this.tasks.splice(Number(del.dataset.del), 1); return this.render(); }
    });
    this.el.addEventListener("change", (e) => {
      const inp = (e.target as HTMLElement).closest<HTMLInputElement>("input[data-f]");
      if (!inp) return;
      const task = this.tasks[Number(inp.dataset.i)];
      const f = inp.dataset.f as "name" | "C" | "T" | "D";
      if (f === "name") task.name = inp.value.trim().slice(0, 10) || task.name;
      else {
        const v = Math.round(Number(inp.value));
        if (f === "D" && (inp.value.trim() === "" || v === task.T)) delete task.D;
        else if (Number.isFinite(v) && v > 0 && v <= 5000) task[f] = v;
        if (f === "T" && task.arrivals) delete task.arrivals;       // une période modifiée rend la tâche périodique
        if (f === "C" && task.C > (task.D ?? task.T)) task.C = task.D ?? task.T;
      }
      this.render();
    });
    window.addEventListener("keydown", (e) => {
      if (this.el.hidden || e.key !== "Escape") return;
      e.stopImmediatePropagation();
      this.toggle(false);
    }, true);
    this.load(this.setId);
  }

  get open() { return !this.el.hidden; }
  toggle(on = !this.open) { this.el.hidden = !on; if (on) this.render(); }

  private load(id: string) {
    this.setId = id;
    this.tasks = structuredClone(SETS.find((s) => s.id === id)!.tasks);
    this.render();
  }

  private render() {
    if (this.el.hidden) return;
    const set = SETS.find((s) => s.id === this.setId);
    const edited = !set || JSON.stringify(set.tasks) !== JSON.stringify(this.tasks);
    const horizon = defaultHorizon(this.tasks, 2000);
    const policies = this.mode === "ALL" ? SCHED_POLICIES : [this.mode];
    const results = policies.map((p) => simulate(this.tasks, p, horizon));
    const U = utilization(this.tasks), n = this.tasks.length, LL = liuLayland(n);
    const rm = rta(this.tasks, "RM"), dm = rta(this.tasks, "DM"), edf = edfFeasible(this.tasks);
    const verdict = (ok: boolean) => `<b class="${ok ? "ok" : "bad"}">${ok ? "faisable" : "non faisable"}</b>`;

    this.el.innerHTML = `
      <div class="sched-card" role="dialog" aria-label="Ordonnancement temps réel">
        <header class="sched-head">
          <h2>Ordonnancement temps réel</h2>
          <span class="muted">Monoprocesseur préemptif, pas de 1 ms · même algorithme que <code>rt/sched_sim.py</code></span>
          <button class="ctl round" data-close aria-label="Fermer" title="Fermer (Échap)">✕</button>
        </header>
        <div class="sched-body">
          <aside class="sched-side">
            <h3>Jeu de tâches</h3>
            <div class="seg wrap">${SETS.map((s) => `<button data-set="${s.id}" aria-pressed="${s.id === this.setId}">${esc(SET_LABEL[s.id] ?? s.id)}</button>`).join("")}</div>
            <p class="muted small">${edited ? "Jeu modifié" : esc(set?.description ?? "")}</p>
            <table class="sched-tasks">
              <thead><tr><th></th><th>Tâche</th><th>C</th><th>T</th><th>D</th><th></th></tr></thead>
              <tbody>${this.tasks.map((t, i) => `<tr>
                <td><span class="sw" style="background:${COLORS[i % COLORS.length]}"></span></td>
                <td><input data-f="name" data-i="${i}" value="${esc(t.name)}" /></td>
                <td><input data-f="C" data-i="${i}" type="number" min="1" value="${t.C}" /></td>
                <td><input data-f="T" data-i="${i}" type="number" min="1" value="${t.T}" title="${t.arrivals ? `sporadique : arrivées ${t.arrivals.join(", ")} ms` : "période"}" /></td>
                <td><input data-f="D" data-i="${i}" type="number" min="1" placeholder="${t.T}" value="${t.D ?? ""}" /></td>
                <td><button class="x" data-del="${i}" title="Supprimer" ${n > 1 ? "" : "disabled"}>✕</button></td></tr>`).join("")}</tbody>
            </table>
            <button class="btn" data-add ${n >= 6 ? "disabled" : ""}>+ Tâche</button>
            <h3>Analyse théorique</h3>
            <dl class="sched-an">
              <dt>Utilisation U</dt><dd>${fmt(U)}</dd>
              <dt>Borne de Liu et Layland (n = ${n})</dt><dd>${fmt(LL)} → ${this.tasks.some((t) => (t.D ?? t.T) < t.T) ? "non applicable (D &lt; T)" : U <= LL ? "RM garanti" : "RM non garanti par la borne"}</dd>
              <dt>RTA en RM</dt><dd>${rm.map((r) => `${esc(r.name)} ${r.R ?? "∞"}`).join(" · ")} → ${verdict(rm.every((r) => r.ok))}</dd>
              <dt>RTA en DM</dt><dd>${dm.map((r) => `${esc(r.name)} ${r.R ?? "∞"}`).join(" · ")} → ${verdict(dm.every((r) => r.ok))}</dd>
              <dt>Test EDF</dt><dd>${esc(edf.why)} → ${verdict(edf.ok)}</dd>
            </dl>
          </aside>
          <section class="sched-main">
            <div class="sched-toolbar">
              <div class="seg">${(["RM", "DM", "EDF", "ALL"] as Mode[]).map((m) => `<button data-mode="${m}" aria-pressed="${m === this.mode}">${m === "ALL" ? "Comparer" : m}</button>`).join("")}</div>
              <span class="legend"><i class="rel"></i>arrivée <i class="dl"></i>échéance <i class="miss"></i>échéance ratée</span>
            </div>
            <div class="sched-charts">${results.map((r) => this.gantt(r)).join("")}</div>
          </section>
        </div>
      </div>`;
  }

  private gantt(r: SchedResult): string {
    const rowH = 26, top = 8, left = 70, axisH = 22;
    const card = Math.min(1320, window.innerWidth - 32);
    const avail = Math.max(560, card - (window.innerWidth > 900 ? 330 : 0) - 40);
    const k = Math.max(1, Math.min(8, (avail - left - 12) / r.horizon));
    const W = left + r.horizon * k + 12, H = top + r.tasks.length * rowH + axisH;
    const y = (ti: number) => top + ti * rowH;
    const parts: string[] = [];
    // grille et axe
    const step = [5, 10, 20, 25, 50, 100, 200, 250, 500].find((s) => s * k >= 42) ?? 1000;
    for (let t = 0; t <= r.horizon; t += step) {
      const x = left + t * k;
      parts.push(`<line x1="${x}" y1="${top}" x2="${x}" y2="${H - axisH}" class="grid"/><text x="${x}" y="${H - 6}" class="ax">${t}</text>`);
    }
    // exécution : segments contigus par tâche
    let s = 0;
    for (let t = 1; t <= r.timeline.length; t++) {
      if (t === r.timeline.length || r.timeline[t] !== r.timeline[s]) {
        const ti = r.timeline[s];
        if (ti >= 0) parts.push(`<rect x="${left + s * k}" y="${y(ti) + 5}" width="${(t - s) * k}" height="${rowH - 10}" rx="2" fill="${COLORS[ti % COLORS.length]}"><title>${esc(r.tasks[ti].name)} : ${s} → ${t} ms</title></rect>`);
        s = t;
      }
    }
    // arrivées, échéances, ratés
    for (const j of r.jobs) {
      const xr = left + j.release * k, xd = left + j.deadline * k, yy = y(j.ti);
      parts.push(`<path d="M${xr} ${yy + rowH - 3} V${yy + 2} l-3 4 M${xr} ${yy + 2} l3 4" class="rel"/>`);
      if (j.deadline <= r.horizon) parts.push(`<path d="M${xd} ${yy + 2} V${yy + rowH - 3} l-3 -4 M${xd} ${yy + rowH - 3} l3 -4" class="${j.missed ? "miss" : "dl"}"><title>${esc(r.tasks[j.ti].name)}#${j.k + 1} échéance ${j.deadline} ms${j.missed ? " RATÉE" : ""}${j.finish !== null ? ` · fin ${j.finish} ms` : ""}</title></path>`);
    }
    const names = r.tasks.map((t, i) => `<text x="${left - 8}" y="${y(i) + rowH / 2 + 4}" class="nm">${esc(t.name)}</text>`).join("");
    const missed = r.jobs.filter((j) => j.missed).length;
    const worst = r.tasks.map((t, i) => {
      const resp = r.jobs.filter((j) => j.ti === i && j.finish !== null).map((j) => j.finish! - j.release);
      return `${esc(t.name)} ${resp.length ? Math.max(...resp) : "–"}`;
    }).join(" · ");
    return `<figure class="gantt">
      <figcaption><b>${r.policy}</b> <span class="${missed ? "bad" : "ok"}">${missed ? `${missed} échéance${missed > 1 ? "s" : ""} ratée${missed > 1 ? "s" : ""}` : "aucune échéance ratée"}</span>
        <span class="muted">R max observé (ms) : ${worst} · horizon ${r.horizon} ms</span></figcaption>
      <div class="gantt-scroll"><svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}">${names}${parts.join("")}</svg></div>
    </figure>`;
  }
}
