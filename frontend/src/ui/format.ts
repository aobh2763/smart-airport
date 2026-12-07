// Textes affichés : statuts de vol, messages du journal, durées. Tout en français.
import type { BusEvent, Rotation } from "../types";
import { clockText } from "../daylight";

export const JOB_FR: Record<string, string> = {
  deboard: "débarquement", unload_bags: "déchargement bagages", clean: "nettoyage", catering: "catering",
  fuel: "avitaillement", check: "contrôle technique", load_bags: "chargement bagages", board: "embarquement", pushback: "repoussage",
};
export const RES_FR: Record<string, string> = {
  fuel: "carburant", baggage: "bagages", catering: "catering", cleaning: "nettoyage", maintenance: "maintenance", tractor: "tracteur",
};

export const hhmm = (s: number) => clockText(s).slice(0, 5);
export const hhmmss = (s: number) => clockText(s);
export function minutes(sec: number): string {
  const m = sec / 60;
  return `${m >= 0 ? "+" : "−"}${Math.abs(m) < 10 ? Math.abs(m).toFixed(1) : Math.round(Math.abs(m))} min`;
}
const esc = (s: unknown) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

export interface Names { flight(rot: unknown): string; gate(stand: unknown): string }

export function statusOf(r: Rotation, hasAircraft: boolean, clock0: number): { text: string; cls: string } {
  switch (r.state) {
    case "ARRIVING":
      if (!hasAircraft) return r.delay_min > 0.5 ? { text: `Retardé ${minutes(r.delay_min * 60)}`, cls: "warn" } : { text: `Attendu ${hhmm(clock0 + r.arrival)}`, cls: "dim" };
      return { text: "Arrivée", cls: "dim" };
    case "AT_STAND": return { text: "Au contact", cls: "" };
    case "PUSHBACK": return { text: "Repoussage", cls: "ok" };
    case "TAXI_OUT": return r.on_time === false ? { text: "Roulage · en retard", cls: "bad" } : { text: "Roulage", cls: "ok" };
    case "DEPARTED": return r.on_time === false ? { text: "Parti en retard", cls: "bad" } : { text: "Parti", cls: "ok" };
  }
}

/** null = événement masqué par défaut (bruit) */
export function eventText(e: BusEvent, n: Names, all: boolean): { html: string; cls: string } | null {
  const d = e.data as Record<string, any>;
  const f = () => `<b>${esc(n.flight(d.rotation))}</b>`;
  const g = (s = d.stand) => `<b>${esc(n.gate(s))}</b>`;
  switch (e.type) {
    case "FLIGHT_APPROACH": return { html: `${f()} en approche, porte ${g()}`, cls: "" };
    case "FLIGHT_DELAY": return { html: `${f()} retardé de <b>+${Math.round(d.delay_min)} min</b>`, cls: "warn" };
    case "RISK_UPDATED": {
      const p = Math.round(Number(d.risk) * 100);
      return { html: `Risque ${f()} : <b>${p} %</b>${d.margin_s !== undefined ? ` · marge ${minutes(Number(d.margin_s))}` : ""}`, cls: p >= 70 ? "bad" : p >= 30 ? "warn" : "" };
    }
    case "RESOURCE_GRANTED":
      return { html: `<b>${esc(d.vehicle)}</b> → ${f()} (${esc(JOB_FR[d.job] ?? d.job)})<br><span class="why">${esc(d.policy ?? "")} · ${esc(d.reason ?? "")}</span>`, cls: "" };
    case "DISPATCH_DECISION":
      if (d.decision === "MOVE_STAND") return { html: `${f()} réaffecté ${g(d.from)} → ${g(d.to)}`, cls: "warn" };
      if (d.decision === "STOP_ZONE") return { html: `Arrêt des opérations porte ${g()}`, cls: "bad" };
      if (d.decision === "SET_POLICY") return { html: `Politique du dispatcher : <b>${esc(d.policy)}</b>`, cls: "" };
      return { html: `Décision ${esc(d.decision)}`, cls: "" };
    case "STAND_UNAVAILABLE": return { html: `Porte ${g()} indisponible (${Math.round(d.minutes ?? 20)} min)`, cls: "warn" };
    case "SAFETY_ALERT": return { html: `Alerte sécurité porte ${g()}`, cls: "safety" };
    case "VEHICLE_BREAKDOWN": return { html: `Panne du véhicule <b>${esc(d.vehicle)}</b>`, cls: "bad" };
    case "MAINTENANCE_ALERT": return { html: `Maintenance ${f()} : contrôle +${Math.round(d.extra_min)} min`, cls: "warn" };
    case "FLIGHT_ADDED": return { html: `Nouveau vol <b>${esc(d.flight)}</b> attendu porte ${g()}`, cls: "" };
    case "SECURITY_QUEUE": return { html: `File de sécurité : <b>${esc(d.persons)} personnes</b>${Number(d.extra_min) > 0 ? ` · embarquement +${Number(d.extra_min).toFixed(1)} min` : ""}`, cls: Number(d.extra_min) > 0 ? "warn" : "" };
    case "JOB_LATE": return { html: `${f()} : ${esc(JOB_FR[d.job] ?? d.job)} hors délai`, cls: "bad" };
    case "FLIGHT_DEPARTED": return { html: `${f()} parti à l'heure`, cls: "" };
    case "FLIGHT_MISSED": return { html: `${f()} parti en retard (<b>+${Number(d.late_min).toFixed(1)} min</b>)`, cls: "bad" };
  }
  if (!all) return null;
  switch (e.type) {
    case "JOB_STARTED": return { html: `${f()} : ${esc(JOB_FR[d.job] ?? d.job)} commencé${d.vehicle ? ` (${esc(d.vehicle)})` : ""}`, cls: "" };
    case "JOB_COMPLETED": return { html: `${f()} : ${esc(JOB_FR[d.job] ?? d.job)} terminé`, cls: "" };
    case "RESOURCE_REQUEST": return { html: `${f()} demande ${esc(RES_FR[d.resource] ?? d.resource)}`, cls: "" };
    case "PREDICT_REQUEST": return { html: `Prédiction demandée pour ${f()}`, cls: "" };
  }
  return { html: esc(e.type), cls: "" };
}
