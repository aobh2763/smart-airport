// Panneaux HTML : tableau des départs, journal, vue réseau, métriques.
import type { BusEvent, NodeId, Snapshot, VehicleType } from "../types";
import { VEHICLE_TYPES } from "../types";
import { VEHICLE_COLOR, VEHICLE_SHORT } from "../scene/vehicles";
import { riskColor } from "../scene/traffic";
import { eventText, hhmm, hhmmss, minutes, statusOf, type Names } from "./format";

const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;

// ------------------------------------------------------------------ départs
export class Departures {
  private list = $("fids");
  private note = $("dep-note");
  private rows = new Map<string, HTMLLIElement>();
  constructor(private names: Names, onSelect: (rot: string) => void) {
    this.list.addEventListener("click", (e) => {
      const li = (e.target as HTMLElement).closest("li");
      if (li?.dataset.rot) onSelect(li.dataset.rot);
    });
  }

  render(s: Snapshot, clock0: number, selected: string | null) {
    const ac = new Set(s.aircraft.map((a) => a.id));
    const rots = [...s.rotations].sort((a, b) => {
      const gone = (r: typeof a) => (r.state === "DEPARTED" ? 1 : 0);
      return gone(a) - gone(b) || a.offblock - b.offblock;
    });
    const atStand = s.rotations.filter((r) => r.state === "AT_STAND" || r.state === "PUSHBACK").length;
    this.note.textContent = `${atStand} au contact · ${s.rotations.filter((r) => r.state === "ARRIVING").length} attendus`;
    const keep = new Set<string>();
    rots.forEach((r, i) => {
      keep.add(r.id);
      let li = this.rows.get(r.id);
      if (!li) { li = document.createElement("li"); li.dataset.rot = r.id; this.rows.set(r.id, li); }
      const st = statusOf(r, ac.has(r.aircraft), clock0);
      const showRisk = r.state !== "DEPARTED" && r.state !== "TAXI_OUT";
      const c = riskColor(r.risk);
      const html =
        `<div class="fids-row"><span class="f-flight">${this.names.flight(r.id)}</span><span class="f-gate">${this.names.gate(r.stand)}</span>` +
        `<span class="f-time">${hhmm(clock0 + r.offblock)}</span><span class="f-status ${st.cls}">${st.text}</span>` +
        `<span class="f-risk">${showRisk ? `<span class="riskbar" style="--c:${c}"><i style="width:${Math.round(r.risk * 100)}%"></i></span>${String(Math.round(r.risk * 100)).padStart(3, " ")}%` : ""}</span></div>` +
        `<div class="fids-sub"><span class="pips">${r.jobs.map((j) => `<i class="pip ${j.status}" title="${j.name}"></i>`).join("")}</span>` +
        (showRisk ? `<span class="margin${r.margin < 0 ? " neg" : ""}">marge ${minutes(r.margin)}</span>` : "") + `</div>`;
      if (li.dataset.html !== html) { li.innerHTML = html; li.dataset.html = html; }
      li.classList.toggle("is-selected", r.id === selected);
      li.classList.toggle("is-gone", r.state === "DEPARTED");
      if (this.list.children[i] !== li) this.list.insertBefore(li, this.list.children[i] ?? null);
    });
    for (const [id, li] of this.rows) if (!keep.has(id)) { li.remove(); this.rows.delete(id); }
  }

  reveal(rot: string) { this.rows.get(rot)?.scrollIntoView({ block: "nearest", behavior: "smooth" }); }
}

// ------------------------------------------------------------------ journal
export class Journal {
  private list = $("log");
  private all = $<HTMLInputElement>("chk-all");
  constructor(private names: Names, private clock0: () => number, onPick: (kind: "rot" | "veh" | "stand", id: string) => void) {
    this.all.addEventListener("change", () => (this.list.innerHTML = ""));
    this.list.addEventListener("click", (e) => {
      const li = (e.target as HTMLElement).closest<HTMLElement>("li[data-pick]");
      if (li) { const [k, id] = li.dataset.pick!.split(":"); onPick(k as "rot" | "veh" | "stand", id); }
    });
  }
  add(e: BusEvent) {
    const t = eventText(e, this.names, this.all.checked);
    if (!t || (e.data as any).quiet) return;
    const li = document.createElement("li");
    li.className = `${t.cls} new`;
    const d = e.data as Record<string, unknown>;
    if (d.vehicle && e.type !== "RESOURCE_GRANTED") li.dataset.pick = `veh:${d.vehicle}`;
    else if (d.rotation) li.dataset.pick = `rot:${d.rotation}`;
    else if (d.vehicle) li.dataset.pick = `veh:${d.vehicle}`;
    else if (d.stand) li.dataset.pick = `stand:${d.stand}`;
    li.innerHTML = `<span class="t">${hhmmss(this.clock0() + e.ts).slice(0, 5)}</span><span class="route">${e.src}→${e.dst}</span>` +
      `<span class="msg">${t.html}${e.latency_ms !== undefined && (e.type === "RESOURCE_GRANTED" || e.type === "SAFETY_ALERT" || e.type === "RISK_UPDATED" || e.type === "DISPATCH_DECISION") ? ` <span class="lat">${e.latency_ms.toFixed(1)} ms</span>` : ""}</span>`;
    this.list.prepend(li);
    while (this.list.children.length > 120) this.list.lastElementChild!.remove();
  }
}

// ------------------------------------------------------------------ vue réseau (nœuds A–E et gateway)
const NODE_POS: Record<NodeId, [number, number]> = { G: [44, 30], A: [36, 104], E: [104, 104], B: [172, 104], C: [240, 104], D: [308, 104] };
const NODE_SUB: Record<NodeId, string> = { G: "gateway", A: "vols", E: "terrain", B: "suivi", C: "IA", D: "décision" };
interface Pkt { el: SVGCircleElement; a: [number, number]; b: [number, number]; c: [number, number]; born: number }

export class NetView {
  private svg: SVGSVGElement;
  private pkts: Pkt[] = [];
  private count = 0;
  private rateEl: SVGTextElement;
  private lastRate = 0;
  constructor() {
    const host = $("netview");
    const NS = "http://www.w3.org/2000/svg";
    this.svg = document.createElementNS(NS, "svg");
    this.svg.setAttribute("viewBox", "0 0 344 136");
    this.svg.setAttribute("role", "img");
    this.svg.setAttribute("aria-label", "Messages échangés entre les nœuds du système");
    const edges: [NodeId, NodeId][] = [["G", "A"], ["A", "E"], ["E", "B"], ["B", "C"], ["C", "D"]];
    for (const [a, b] of edges) {
      const l = document.createElementNS(NS, "line");
      const [x1, y1] = NODE_POS[a], [x2, y2] = NODE_POS[b];
      l.setAttribute("x1", String(x1)); l.setAttribute("y1", String(y1)); l.setAttribute("x2", String(x2)); l.setAttribute("y2", String(y2));
      l.setAttribute("class", "edge");
      this.svg.appendChild(l);
    }
    const back = document.createElementNS(NS, "path");
    back.setAttribute("d", "M308 118 Q206 150 104 118");
    back.setAttribute("class", "edge"); back.setAttribute("fill", "none");
    this.svg.appendChild(back);
    for (const id of Object.keys(NODE_POS) as NodeId[]) {
      const [x, y] = NODE_POS[id];
      const gEl = document.createElementNS(NS, "g");
      gEl.setAttribute("class", "node");
      gEl.innerHTML = `<rect x="${x - 24}" y="${y - 15}" width="48" height="30" rx="2"/><text x="${x}" y="${y - 1}" text-anchor="middle">${id}</text><text class="sub" x="${x}" y="${y + 10}" text-anchor="middle">${NODE_SUB[id]}</text>`;
      this.svg.appendChild(gEl);
    }
    this.rateEl = document.createElementNS(NS, "text");
    this.rateEl.setAttribute("x", "336"); this.rateEl.setAttribute("y", "22"); this.rateEl.setAttribute("text-anchor", "end");
    this.rateEl.setAttribute("class", "cap");
    this.svg.appendChild(this.rateEl);
    host.appendChild(this.svg);
  }

  send(e: BusEvent, now: number) {
    this.count++;
    if (this.pkts.length > 90) return;
    const a = NODE_POS[e.src], b = NODE_POS[e.dst];
    if (!a || !b || e.src === e.dst) return;
    const adjacent = Math.abs(a[0] - b[0]) <= 70 || a[1] !== b[1];
    const c: [number, number] = adjacent ? [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2] : [(a[0] + b[0]) / 2, 140];
    const el = document.createElementNS("http://www.w3.org/2000/svg", "circle");
    el.setAttribute("r", "3.4");
    el.setAttribute("class", `pkt${e.type === "SAFETY_ALERT" ? " safety" : ""}`);
    this.svg.appendChild(el);
    this.pkts.push({ el, a, b, c, born: now });
  }

  update(now: number) {
    this.pkts = this.pkts.filter((p) => {
      const t = (now - p.born) / 0.5;
      if (t >= 1) { p.el.remove(); return false; }
      const u = 1 - t;
      const x = u * u * p.a[0] + 2 * u * t * p.c[0] + t * t * p.b[0];
      const y = u * u * p.a[1] + 2 * u * t * p.c[1] + t * t * p.b[1];
      p.el.setAttribute("cx", x.toFixed(1)); p.el.setAttribute("cy", y.toFixed(1));
      return true;
    });
    if (now - this.lastRate >= 1) {
      this.rateEl.textContent = `${Math.round(this.count / (now - this.lastRate || 1))} msg/s`;
      this.count = 0; this.lastRate = now;
    }
  }
}

// ------------------------------------------------------------------ métriques et ressources
export class MetricsBar {
  private host = $("metrics");
  private built = false;
  render(s: Snapshot, people?: { crew: number; pax: number }) {
    const m = s.metrics;
    if (!this.built) {
      this.host.innerHTML =
        `<div class="kpi"><span class="v" id="k-ppl">0</span><span class="k">Personnes</span></div>` +
        `<div class="kpi"><span class="v" id="k-on">0</span><span class="k">À l'heure</span></div>` +
        `<div class="kpi"><span class="v" id="k-miss">0</span><span class="k">Ratés</span></div>` +
        `<div class="kpi"><span class="v" id="k-delay">0</span><span class="k">Retard cumulé</span></div>` +
        `<div class="kpi"><span class="v" id="k-resp">0</span><span class="k">Décision</span></div>` +
        `<div class="res" id="res">${VEHICLE_TYPES.map((t) => `<div class="res-item" style="--c:${VEHICLE_COLOR[t]}"><i class="swatch"></i><span class="res-name">${VEHICLE_SHORT[t]}<span class="n" id="rn-${t}"></span></span><span class="slots" id="rs-${t}"></span></div>`).join("")}</div>`;
      this.built = true;
    }
    if (people) $("k-ppl").textContent = String(people.crew + people.pax);
    $("k-ppl").parentElement!.title = people ? `${people.crew} agents au sol, ${people.pax} passagers` : "";
    $("k-on").textContent = String(m.on_time);
    const miss = $("k-miss");
    miss.textContent = String(m.missed);
    miss.classList.toggle("bad", m.missed > 0);
    $("k-delay").textContent = `${m.total_delay_min.toFixed(1)} min`;
    $("k-resp").textContent = `${m.avg_response_ms.toFixed(3)} ms`;
    for (const t of VEHICLE_TYPES as VehicleType[]) {
      const r = m.resources[t];
      if (!r) continue;
      const broken = s.vehicles.filter((v) => v.type === t && v.state === "BROKEN").length;
      const busy = r.total - r.free - broken;
      $("rn-" + t).textContent = `${r.free}/${r.total}`;
      const slots = Array.from({ length: r.total }, (_, i) => `<i class="slot${i < busy ? " busy" : i < busy + broken ? " broken" : ""}"></i>`).join("");
      $("rs-" + t).innerHTML = slots + (r.queue ? `<span class="queue">file ${r.queue}</span>` : "");
    }
  }
}
