// Dock d'outils façon jeu : on choisit un outil puis on clique sur la cible dans la scène.
import type { Ack, Command, Snapshot } from "../types";
import type { Pick } from "../scene/traffic";
import { ICON } from "./icons";
import type { Names } from "./format";

export type ToolId = "select" | "delay" | "close" | "safety" | "breakdown" | "maintenance" | "plane" | "scenario";

interface ToolDef { id: ToolId; label: string; key: string; icon: string; hint: string }
const TOOLS: ToolDef[] = [
  { id: "select", label: "Sélection", key: "V", icon: ICON.select, hint: "" },
  { id: "delay", label: "Retarder", key: "R", icon: ICON.delay, hint: "Choisissez un vol attendu dans la liste" },
  { id: "close", label: "Fermer porte", key: "F", icon: ICON.gate, hint: "Cliquez sur une porte pour la fermer 20 min" },
  { id: "safety", label: "Alerte", key: "A", icon: ICON.alert, hint: "Cliquez sur une porte pour déclencher une alerte sécurité" },
  { id: "breakdown", label: "Panne", key: "P", icon: ICON.wrench, hint: "Cliquez sur un véhicule pour le mettre en panne" },
  { id: "maintenance", label: "Maintenance", key: "M", icon: ICON.check, hint: "Cliquez sur un avion au contact : contrôle +8 min" },
  { id: "plane", label: "Avion", key: "N", icon: ICON.plane, hint: "Cliquez sur une porte : un nouveau vol y arrivera dès qu'elle sera libre" },
  { id: "scenario", label: "Scénario", key: "T", icon: ICON.play, hint: "" },
];

export class Tools {
  active: ToolId = "select";
  private dock = document.getElementById("dock")!;
  private pop = document.getElementById("popover")!;
  private hint = document.getElementById("hint")!;
  private viewport = document.getElementById("viewport")!;
  private lastFill = 0;

  constructor(private send: (c: Command) => Promise<Ack>, private names: Names, private toast: (m: string, kind?: "ok" | "err" | "alert") => void) {
    this.dock.innerHTML = TOOLS.map((t, i) =>
      (i === 1 || i === 7 ? `<span class="sep"></span>` : "") +
      `<button class="tool" data-tool="${t.id}" aria-pressed="${t.id === "select"}" title="${t.label} (${t.key})">${t.icon}<span class="lbl">${t.label}</span><span class="key">${t.key}</span></button>`).join("");
    this.dock.addEventListener("click", (e) => {
      const b = (e.target as HTMLElement).closest<HTMLButtonElement>("[data-tool]");
      if (b) this.set(b.dataset.tool as ToolId);
    });
    this.pop.addEventListener("click", (e) => {
      const b = (e.target as HTMLElement).closest<HTMLButtonElement>("[data-delay]");
      if (!b) return;
      const [rot, min] = b.dataset.delay!.split("|");
      void this.run({ kind: "inject", name: "FLIGHT_DELAY", data: { rotation: rot, minutes: Number(min) } }, `${this.names.flight(rot)} retardé de ${min} min`);
      this.set("select");
    });
    window.addEventListener("keydown", (e) => {
      if ((e.target instanceof Element && e.target.closest("input, select, textarea")) || document.querySelector(".sched:not([hidden])") || e.ctrlKey || e.metaKey || e.altKey) return;
      const t = TOOLS.find((x) => x.key.toLowerCase() === e.key.toLowerCase());
      if (t) { e.preventDefault(); this.set(t.id); }
    });
  }

  set(id: ToolId) {
    if (id === "scenario") {
      void this.run({ kind: "scenario", name: "tu701" }, "Scénario TU701 lancé : retard, fermeture de porte, puis alerte");
      id = "select";
    }
    this.active = this.active === id && id !== "select" ? "select" : id;
    this.dock.querySelectorAll<HTMLButtonElement>("[data-tool]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.tool === this.active)));
    const def = TOOLS.find((t) => t.id === this.active)!;
    this.hint.hidden = !def.hint;
    this.hint.innerHTML = `${def.hint} · <kbd>Échap</kbd> pour annuler`;
    this.viewport.classList.toggle("tool-mode", this.active !== "select");
    this.pop.hidden = this.active !== "delay";
    this.lastFill = 0;
  }

  /** La cible survolée est-elle valide pour l'outil actif ? */
  accepts(p: Pick | null, s: Snapshot | null): boolean {
    if (!p || !s) return false;
    switch (this.active) {
      case "select": return true;
      case "close": case "safety": case "plane": return p.kind === "stand" || (p.kind === "aircraft" && !!p.rot);
      case "breakdown": return p.kind === "vehicle" && s.vehicles.find((v) => v.id === p.id)?.state !== "BROKEN";
      case "maintenance": {
        if (p.kind !== "aircraft" || !p.rot) return false;
        const r = s.rotations.find((x) => x.id === p.rot);
        return r?.state === "AT_STAND" && r.jobs.find((j) => j.name === "check")?.status !== "DONE";
      }
      default: return false;
    }
  }

  /** Applique l'outil actif à la cible cliquée. Renvoie true si le clic a été consommé. */
  apply(p: Pick | null, s: Snapshot | null): boolean {
    if (this.active === "select" || this.active === "delay") return false;
    if (!this.accepts(p, s) || !p || !s) { this.toast("Cible non valide pour cet outil", "err"); return true; }
    const standOf = () => (p.kind === "stand" ? p.id : s.rotations.find((r) => r.id === (p as any).rot)?.stand ?? "");
    switch (this.active) {
      case "close": void this.run({ kind: "inject", name: "STAND_UNAVAILABLE", data: { stand: standOf(), minutes: 20 } }, `Porte ${this.names.gate(standOf())} fermée 20 min`); break;
      case "safety": void this.run({ kind: "inject", name: "SAFETY_ALERT", data: { stand: standOf() } }, `Alerte sécurité porte ${this.names.gate(standOf())}`, "alert"); break;
      case "breakdown": void this.run({ kind: "inject", name: "VEHICLE_BREAKDOWN", data: { vehicle: p.id } }, `${p.id} déclaré en panne`); break;
      case "maintenance": void this.run({ kind: "inject", name: "MAINTENANCE_ALERT", data: { rotation: (p as any).rot, extra_min: 8 } }, `Contrôle de ${this.names.flight((p as any).rot)} prolongé de 8 min`); break;
      case "plane": void this.run({ kind: "inject", name: "FLIGHT_ADDED", data: { stand: standOf() } }, `Nouveau vol attendu porte ${this.names.gate(standOf())}`); break;
    }
    this.set("select");
    return true;
  }

  async run(cmd: Command, okMsg: string, kind: "ok" | "alert" = "ok") {
    const ack = await this.send(cmd);
    if (ack.ok) this.toast(okMsg, kind);
    else this.toast(ack.error ?? "Commande refusée", "err");
  }

  /** Liste des vols attendus pour l'outil Retarder (mise à jour au plus une fois par seconde). */
  refresh(s: Snapshot, now: number) {
    if (this.active !== "delay" || now - this.lastFill < 1) return;
    this.lastFill = now;
    const ac = new Set(s.aircraft.map((a) => a.id));
    const up = s.rotations.filter((r) => r.state === "ARRIVING" && !ac.has(r.aircraft)).sort((a, b) => a.arrival - b.arrival);
    const html = `<h3>Retarder un vol attendu</h3>` + (up.length
      ? `<ul class="pop-list">${up.map((r) => `<li><span class="f">${r.flight}</span><span class="g">porte ${this.names.gate(r.stand)}${r.delay_min > 0.5 ? ` · déjà +${Math.round(r.delay_min)} min` : ""}</span>${[10, 20, 30].map((m) => `<button class="btn" data-delay="${r.id}|${m}">+${m}</button>`).join("")}</li>`).join("")}</ul>`
      : `<p class="muted">Aucun vol attendu pour l'instant (ils apparaissent quand une porte se libère).</p>`);
    if (this.pop.dataset.html !== html) { this.pop.innerHTML = html; this.pop.dataset.html = html; }
  }
}
