// Fiche de l'objet sélectionné (avion, véhicule, porte) : informations en direct et actions.
import type { Snapshot, Vehicle, Rotation } from "../types";
import type { Pick } from "../scene/traffic";
import { riskColor } from "../scene/traffic";
import { VEHICLE_COLOR, VEHICLE_LABEL, VEHICLE_SHORT } from "../scene/vehicles";
import { DIMS } from "../scene/aircraft";
import { ICON } from "./icons";
import { hhmm, JOB_FR, minutes, RES_FR, statusOf, type Names } from "./format";

const MODEL_FR = { small: "Court-courrier", medium: "Moyen-courrier", large: "Long-courrier" } as const;

export interface InspectorActions {
  select(p: Pick | null, focus?: boolean): void;
  follow(on: boolean): void;
  isFollowing(): boolean;
  command(kind: "maintenance" | "safety" | "close" | "breakdown", target: string): void;
}

export function vehicleStatus(v: Vehicle, n: Names): string {
  switch (v.state) {
    case "IDLE": return "Au dépôt, disponible";
    case "BROKEN": return "En panne, immobilisé";
    case "WORKING": return `En service sur ${n.flight(v.rotation)} · porte ${n.gate(v.target)}`;
    case "MOVING":
      if (v.target) return `En route vers ${n.gate(v.target)} pour ${n.flight(v.rotation)}`;
      return v.reversing ? "Recule, se dégage de l'avion" : "Retour au dépôt";
  }
}

export class Inspector {
  private el = document.getElementById("inspector")!;
  private key = "";
  pick: Pick | null = null;

  constructor(private names: Names, private act: InspectorActions) {
    this.el.addEventListener("click", (e) => {
      const t = e.target as HTMLElement;
      const b = t.closest<HTMLElement>("[data-act]");
      if (!b) return;
      const a = b.dataset.act!;
      if (a === "close") this.act.select(null);
      else if (a === "follow") { this.act.follow(!this.act.isFollowing()); this.key = ""; }
      else if (a === "goto-veh") this.act.select({ kind: "vehicle", id: b.dataset.id! }, true);
      else if (a === "goto-rot") { const [ac, rot] = b.dataset.id!.split("|"); this.act.select({ kind: "aircraft", id: ac, rot }, true); }
      else if (a === "goto-stand") this.act.select({ kind: "stand", id: b.dataset.id! }, true);
      else if (a === "closegate") this.act.command("close", b.dataset.id!);
      else this.act.command(a as "maintenance" | "safety" | "breakdown", b.dataset.id!);
    });
  }

  show(p: Pick | null) { this.pick = p; this.key = ""; this.el.innerHTML = ""; this.el.hidden = !p; }

  render(s: Snapshot, clock0: number) {
    if (!this.pick) return;
    let html = "";
    if (this.pick.kind === "aircraft") html = this.aircraft(s, clock0, this.pick.id, this.pick.rot);
    else if (this.pick.kind === "vehicle") html = this.vehicle(s, clock0, this.pick.id);
    else html = this.stand(s, clock0, this.pick.id);
    if (html === this.key) return;
    this.key = html;
    // Trois zones mises à jour séparément : les boutons d'action ne sont reconstruits que s'ils
    // changent. Sinon un clic (appui puis relâchement) pouvait tomber sur un bouton remplacé entre-temps.
    const tmp = document.createElement("div");
    tmp.innerHTML = html;
    const parts = { head: tmp.querySelector(".ins-head"), body: tmp.querySelector(".ins-body"), actions: tmp.querySelector(".ins-actions") };
    for (const [k, node] of Object.entries(parts)) {
      let zone = this.el.querySelector<HTMLElement>(`[data-zone="${k}"]`);
      if (!zone) { zone = document.createElement("div"); zone.dataset.zone = k; this.el.appendChild(zone); }
      const next = node ? node.outerHTML : "";
      if (zone.dataset.html === next) continue;
      const scroll = zone.firstElementChild?.scrollTop ?? 0;
      zone.innerHTML = next;
      zone.dataset.html = next;
      if (zone.firstElementChild) zone.firstElementChild.scrollTop = scroll;
    }
  }

  private head(color: string, icon: string, title: string, sub: string): string {
    return `<div class="ins-head"><div class="ins-icon" style="--c:${color}">${icon}</div><div><div class="ins-title">${title}</div><div class="ins-sub">${sub}</div></div>` +
      `<button class="ins-close" data-act="close" aria-label="Fermer la fiche">×</button></div>`;
  }
  private followBtn(): string {
    return `<button class="btn" data-act="follow" aria-pressed="${this.act.isFollowing()}">${ICON.eye}${this.act.isFollowing() ? "Suivi actif" : "Suivre"}</button>`;
  }

  private aircraft(s: Snapshot, clock0: number, acId: string, rotId: string | null): string {
    const r = s.rotations.find((x) => x.id === rotId) ?? s.rotations.find((x) => x.aircraft === acId);
    const a = s.aircraft.find((x) => x.id === acId);
    if (!r) return this.gone("Avion parti");
    const model = a?.model ?? r.model ?? "medium";
    const st = statusOf(r, !!a, clock0);
    const flying = r.state === "TAXI_OUT" || r.state === "DEPARTED";
    const vehicles = new Map(s.vehicles.map((v) => [v.id, v]));
    const jobs = r.jobs.map((j) => {
      const label = { PENDING: "en attente", WAITING_RESOURCE: "attend véhicule", RUNNING: "en cours", DONE: "terminé", LATE: "hors délai" }[j.status];
      const v = j.vehicle ? vehicles.get(j.vehicle) : undefined;
      const link = j.vehicle && j.status !== "DONE" ? ` · <button class="link" data-act="goto-veh" data-id="${j.vehicle}">${j.vehicle}</button>` : "";
      let right = "";
      if (j.status === "RUNNING" && v && v.state === "MOVING") right = `<span class="muted">en route</span>`;
      else if (j.status === "RUNNING") right = `<span class="bar"><i style="width:${Math.round(j.progress * 100)}%"></i></span>`;
      else if (j.status === "WAITING_RESOURCE" && j.requested_at != null) right = `<span class="muted">${Math.max(0, Math.round((s.t - j.requested_at) / 60))} min</span>`;
      return `<li><span>${JOB_FR[j.name] ?? j.name}${link}</span><span class="chip ${j.status}">${label}</span><span>${right}</span></li>`;
    }).join("");
    const risk = Math.round(r.risk * 100);
    return this.head(riskColor(r.risk), ICON.plane, `<span class="id">${r.flight ?? r.id}</span>`,
      `${MODEL_FR[model]} · ${DIMS[model].L} m · porte <button class="link" data-act="goto-stand" data-id="${r.stand}">${this.names.gate(r.stand)}</button> · ${st.text}`) +
      `<div class="ins-body"><div class="stats">` +
      `<div class="stat"><div class="k">Départ prévu</div><div class="v">${hhmm(clock0 + r.offblock)}</div></div>` +
      `<div class="stat"><div class="k">Risque IA</div><div class="v ${risk >= 70 ? "bad" : risk >= 30 ? "warn" : "ok"}">${flying ? "—" : risk + " %"}</div></div>` +
      `<div class="stat"><div class="k">Marge</div><div class="v ${r.margin < 0 ? "bad" : ""}">${flying ? "—" : minutes(r.margin)}</div></div>` +
      `<div class="stat"><div class="k">Retard arrivée</div><div class="v ${r.delay_min > 0.5 ? "warn" : ""}">${r.delay_min > 0.5 ? "+" + Math.round(r.delay_min) + " min" : "—"}</div></div>` +
      `</div><div class="ins-sec">Opérations au sol</div><ul class="jobs">${jobs}</ul></div>` +
      `<div class="ins-actions">${a ? this.followBtn() : ""}` +
      (r.state === "AT_STAND" ? `<button class="btn" data-act="maintenance" data-id="${r.id}">${ICON.check}Alerte maintenance</button><button class="btn" data-act="safety" data-id="${r.stand}">${ICON.alert}Alerte sécurité</button>` : "") +
      `</div>`;
  }

  private vehicle(s: Snapshot, clock0: number, id: string): string {
    const v = s.vehicles.find((x) => x.id === id);
    if (!v) return this.gone("Véhicule introuvable");
    const rot = v.rotation ? s.rotations.find((r) => r.id === v.rotation) : undefined;
    const job = rot && v.job ? rot.jobs.find((j) => j.name === v.job) : undefined;
    const stand = v.target ? s.stands.find((x) => x.id === v.target) : undefined;
    const dist = stand ? Math.hypot(stand.x - v.x, stand.y - v.y) : 0;
    const eta = v.state === "MOVING" && v.target && (v.speed ?? 0) > 0.5 ? `${Math.max(1, Math.round(dist / Math.max(4, v.speed ?? 6)))} s` : "—";
    // vols qui attendent ce type de véhicule (la file que le dispatcher ordonne)
    const waiting: { r: Rotation; since: number }[] = [];
    for (const r of s.rotations) for (const j of r.jobs) if (j.status === "WAITING_RESOURCE" && j.resource === v.type) waiting.push({ r, since: j.requested_at ?? s.t });
    waiting.sort((a, b) => b.r.risk - a.r.risk);
    const wl = waiting.length
      ? `<ul class="waitlist">${waiting.slice(0, 6).map((w) => `<li><button class="link" data-act="goto-rot" data-id="${w.r.aircraft}|${w.r.id}">${w.r.flight}</button><span>${this.names.gate(w.r.stand)}</span><span class="muted">attend ${Math.round((s.t - w.since) / 60)} min</span><span style="color:${riskColor(w.r.risk)}">${Math.round(w.r.risk * 100)} %</span></li>`).join("")}</ul>`
      : `<p class="muted" style="margin:2px 0">Aucun vol n'attend de ${RES_FR[v.type] ?? v.type} pour l'instant.</p>`;
    return this.head(VEHICLE_COLOR[v.type], ICON.truck, `<span class="id">${v.id}</span>`, `${VEHICLE_LABEL[v.type]} · ${vehicleStatus(v, this.names)}`) +
      `<div class="ins-body"><div class="stats">` +
      `<div class="stat"><div class="k">Vitesse</div><div class="v">${Math.round((v.speed ?? 0) * 3.6)} km/h${v.reversing ? " ↶" : ""}</div></div>` +
      `<div class="stat"><div class="k">Mission</div><div class="v">${job ? JOB_FR[job.name] : "—"}</div></div>` +
      `<div class="stat"><div class="k">Arrivée</div><div class="v">${eta}</div></div>` +
      `<div class="stat"><div class="k">Services</div><div class="v">${v.served ?? "—"}</div></div>` +
      `</div>` +
      (rot && job ? `<div class="ins-sec">Avion servi</div><p style="margin:0 0 4px"><button class="link" data-act="goto-rot" data-id="${rot.aircraft}|${rot.id}">${rot.flight}</button> · porte ${this.names.gate(rot.stand)} · départ ${hhmm(clock0 + rot.offblock)} · ${job.status === "RUNNING" && v.state === "WORKING" ? `${Math.round(job.progress * 100)} % fait` : "pas encore commencé"}</p>` +
        (v.state === "WORKING" ? `<div class="bar"><i style="width:${Math.round(job.progress * 100)}%"></i></div>` : "") : "") +
      `<div class="ins-sec">Vols en attente de ${VEHICLE_SHORT[v.type].toLowerCase()} (${waiting.length})</div>${wl}</div>` +
      `<div class="ins-actions">${this.followBtn()}${v.state !== "BROKEN" ? `<button class="btn" data-act="breakdown" data-id="${v.id}">${ICON.wrench}Déclarer une panne</button>` : ""}</div>`;
  }

  private stand(s: Snapshot, clock0: number, id: string): string {
    const st = s.stands.find((x) => x.id === id);
    if (!st) return this.gone("Porte inconnue");
    const occ = st.occupied_by ? s.rotations.find((r) => r.id === st.occupied_by) : undefined;
    const next = s.rotations.filter((r) => r.stand === id && r.state === "ARRIVING" && r.id !== st.occupied_by).sort((a, b) => a.arrival - b.arrival)[0];
    const held = st.hold_until != null && st.hold_until > s.t;
    const status = held ? `Arrêt sécurité jusqu'à ${hhmm(clock0 + st.hold_until!)}` : !st.available ? `Fermée${st.available_at ? ` jusqu'à ${hhmm(clock0 + st.available_at)}` : ""}` : occ ? "Occupée" : "Libre";
    const working = s.vehicles.filter((v) => v.target === id && (v.state === "WORKING" || v.state === "MOVING"));
    return this.head(held ? "#cf3f3f" : !st.available ? "#b8650c" : "#4c5866", ICON.door, `Porte ${this.names.gate(id)}`, status) +
      `<div class="ins-body"><div class="stats">` +
      `<div class="stat"><div class="k">Avion</div><div class="v">${occ ? `<button class="link" data-act="goto-rot" data-id="${occ.aircraft}|${occ.id}">${occ.flight}</button>` : "—"}</div></div>` +
      `<div class="stat"><div class="k">Départ</div><div class="v">${occ ? hhmm(clock0 + occ.offblock) : "—"}</div></div>` +
      `<div class="stat"><div class="k">Prochain vol</div><div class="v">${next ? `<button class="link" data-act="goto-rot" data-id="${next.aircraft}|${next.id}">${next.flight}</button>` : "—"}</div></div>` +
      `<div class="stat"><div class="k">Véhicules</div><div class="v">${working.length}</div></div>` +
      `</div>` +
      (working.length ? `<div class="ins-sec">Véhicules affectés</div><ul class="waitlist">${working.map((v) => `<li><button class="link" data-act="goto-veh" data-id="${v.id}">${v.id}</button><span>${VEHICLE_SHORT[v.type]}</span><span class="muted">${v.state === "WORKING" ? "en service" : "en route"}</span></li>`).join("")}</ul>` : "") +
      `</div><div class="ins-actions">` +
      (st.available ? `<button class="btn" data-act="closegate" data-id="${id}">${ICON.gate}Fermer 20 min</button>` : "") +
      `<button class="btn" data-act="safety" data-id="${id}">${ICON.alert}Alerte sécurité</button></div>`;
  }

  private gone(msg: string): string {
    return `<div class="ins-head"><div class="ins-title">${msg}</div><button class="ins-close" data-act="close" aria-label="Fermer la fiche">×</button></div>`;
  }
}

