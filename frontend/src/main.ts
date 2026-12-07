// Point d'entrée : source de données -> store -> scène 3D et interface.
import "./styles.css";
import { Raycaster, Vector2, Vector3 } from "three";
import { World } from "./scene/world";
import { buildAirport, glowTexture, type AirportDecor } from "./scene/airport";
import { Traffic, type Pick } from "./scene/traffic";
import { Effects } from "./scene/effects";
import { People } from "./scene/people";
import { Store } from "./state/store";
import { LiveSource, MockSource, type Source } from "./net/source";
import { ambienceAt, lerpAmbience, PHASE_LABEL, phaseAt, presetAmbience, clockText, type PhaseName } from "./daylight";
import { Departures, Journal, MetricsBar, NetView } from "./ui/panels";
import { Inspector, vehicleStatus } from "./ui/inspector";
import { Tools } from "./ui/tools";
import { Help } from "./ui/help";
import { SchedView } from "./ui/sched";
import { statusOf, type Names } from "./ui/format";
import { VEHICLE_LABEL } from "./scene/vehicles";
import type { Policy, VehicleType } from "./types";

const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;

// ------------------------------------------------------------------ source (mock par défaut ; ?live = gateway locale, ?live=ws://… sinon)
const params = new URLSearchParams(location.search);
const wantLive = params.has("live") || (import.meta.env.VITE_LIVE === "1" && !params.has("sim"));   // image Docker : live par défaut
const liveUrl = wantLive ? params.get("live") || `ws://${location.hostname || "127.0.0.1"}:8765/` : null;
// badge de la barre du haut : système réel (Live) ou simulateur interne du navigateur
const badge = (state: "sim" | "connecting" | "open" | "closed") => {
  const c = $("conn");
  c.hidden = false;
  c.dataset.state = state;
  c.textContent = { sim: "Simulateur", connecting: "Live · connexion…", open: "Live", closed: "Live · déconnecté" }[state];
  c.title = state === "sim"
    ? "Simulateur interne du navigateur (données non issues des nœuds). Ajoutez ?live à l'adresse pour le système réel."
    : `Système distribué réel via la passerelle ${liveUrl}`;
};
const source: Source = liveUrl ? new LiveSource(liveUrl, badge) : new MockSource();
if (!liveUrl) badge("sim");

const store = new Store();
const world = new World($("viewport"));
const glow = glowTexture();

const flightNames = new Map<string, string>();
const names: Names = {
  flight: (r) => flightNames.get(String(r)) ?? store.hello?.labels[String(r)] ?? String(r ?? "?"),
  gate: (s) => store.hello?.labels[String(s)] ?? String(s ?? "?"),
};

let decor: AirportDecor | null = null;
let traffic: Traffic | null = null;
let effects: Effects | null = null;
let people: People | null = null;
let selected: Pick | null = null;

// ------------------------------------------------------------------ notifications
const toastEl = $("toast");
let toastTimer = 0;
function toast(msg: string, kind: "ok" | "err" | "alert" = "ok") {
  toastEl.textContent = msg;
  toastEl.className = `toast show${kind === "ok" ? "" : " " + kind}`;
  clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => (toastEl.className = "toast"), 2600);
}

// ------------------------------------------------------------------ sélection, fiche, suivi
function worldOf(p: Pick): Vector3 | null {
  if (!traffic) return null;
  if (p.kind === "stand") { const s = store.hello?.layout.stands[p.id]; return s ? new Vector3(s.x, 0, -s.y) : null; }
  return traffic.worldPos.get(p.id)?.clone() ?? null;
}
function select(p: Pick | null, focus = false) {
  selected = p;
  if (traffic) traffic.selected = p;
  world.follow = null;
  inspector.show(p);
  if (!p) return;
  if (p.kind === "aircraft" && p.rot) departures.reveal(p.rot);
  const w = worldOf(p);
  if (focus && w) world.focus(w);
  else if (focus && p.kind === "aircraft") toast(`${names.flight(p.rot)} n'est pas encore visible`);
}
function selectRotation(rot: string, focus: boolean) {
  const r = store.cur?.rotations.find((x) => x.id === rot);
  if (r) select({ kind: "aircraft", id: r.aircraft, rot }, focus);
}

const tools = new Tools((c) => source.send(c), names, toast);
const inspector = new Inspector(names, {
  select: (p, focus) => select(p, focus),
  follow: (on) => {
    world.follow = on && selected ? () => (selected ? worldOf(selected) : null) : null;
  },
  isFollowing: () => world.follow !== null,
  command: (kind, target) => {
    if (kind === "maintenance") void tools.run({ kind: "inject", name: "MAINTENANCE_ALERT", data: { rotation: target, extra_min: 8 } }, `Contrôle de ${names.flight(target)} prolongé de 8 min`);
    else if (kind === "safety") void tools.run({ kind: "inject", name: "SAFETY_ALERT", data: { stand: target } }, `Alerte sécurité porte ${names.gate(target)}`, "alert");
    else if (kind === "close") void tools.run({ kind: "inject", name: "STAND_UNAVAILABLE", data: { stand: target, minutes: 20 } }, `Porte ${names.gate(target)} fermée 20 min`);
    else if (kind === "breakdown") void tools.run({ kind: "inject", name: "VEHICLE_BREAKDOWN", data: { vehicle: target } }, `${target} déclaré en panne`);
  },
});
const departures = new Departures(names, (rot) => selectRotation(rot, true));
const journal = new Journal(names, () => store.hello?.clock_origin_s ?? 0, (k, id) => {
  if (k === "rot") selectRotation(id, true);
  else if (k === "veh") select({ kind: "vehicle", id }, true);
  else select({ kind: "stand", id }, true);
});
const net = new NetView();
const metrics = new MetricsBar();

// ------------------------------------------------------------------ données
let fontsReady = false;
// les numéros de porte sont peints en B612 sur des textures : on attend que la police soit chargée
const fontsLoaded = Promise.all(["700 64px B612", "400 16px B612", "400 16px 'B612 Mono'"].map((f) => document.fonts.load(f))).catch(() => []).then(() => (fontsReady = true));
store.onHello((h) => {
  if (decor) return;
  if (!fontsReady) { void fontsLoaded.then(() => buildScene(h)); return; }
  buildScene(h);
});
function buildScene(h: NonNullable<typeof store.hello>) {
  if (decor) return;
  decor = buildAirport(h.layout, h.labels);
  world.scene.add(decor.group);
  traffic = new Traffic(world.scene, glow, (s) => names.gate(s));
  traffic.setHello(h);
  traffic.hud = hudVisible;
  effects = new Effects(world.scene, h.layout);
  people = new People(world.scene, decor.geo, h.layout.stands);
}
store.onHello((h) => traffic?.setHello(h));
store.onEvent((e) => {
  journal.add(e);
  net.send(e, performance.now() / 1000);
  if (e.type === "RESOURCE_GRANTED" && traffic && effects && store.cur) {
    const d = e.data as { vehicle: string; rotation: string; resource: VehicleType };
    const r = store.cur.rotations.find((x) => x.id === d.rotation);
    const from = traffic.vehicleWorld(d.vehicle);
    if (r && from) effects.beam(from, r.stand, d.resource, performance.now() / 1000);
  }
  if (e.type === "SAFETY_ALERT") toast(`Alerte sécurité porte ${names.gate((e.data as any).stand)}`, "alert");
});
source.onMessage((m) => {
  if (m.kind === "snapshot") for (const r of m.rotations) if (r.flight) flightNames.set(r.id, r.flight);
  store.push(m);
});
source.start();

// ------------------------------------------------------------------ barre du haut
type PhaseMode = "auto" | PhaseName;
let phaseMode: PhaseMode = "auto";
const SPEEDS = [1, 10, 60, 300];
function segment(host: HTMLElement, items: [string, string][], current: string, onPick: (v: string) => void) {
  host.innerHTML = items.map(([v, l]) => `<button data-v="${v}" aria-pressed="${v === current}">${l}</button>`).join("");
  host.addEventListener("click", (e) => {
    const b = (e.target as HTMLElement).closest<HTMLButtonElement>("button");
    if (!b) return;
    host.querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
    onPick(b.dataset.v!);
  });
}
segment($("seg-speed"), SPEEDS.map((s) => [String(s), `×${s}`]), "10", (v) => void source.send({ kind: "set_speed", time_scale: Number(v) }));
segment($("seg-policy"), (["FCFS", "MARGIN", "AI"] as Policy[]).map((p) => [p, p]), "AI", (v) => { void source.send({ kind: "set_policy", policy: v as Policy }); toast(`Politique du dispatcher : ${v}`); });
// menu « Ciel » : suit l'horloge (Auto) ou force un moment de la journée
const skyBtn = $("sky-btn"), skyMenu = $("sky-menu"), skyLabel = $("sky-label");
const SKY_ITEMS: [PhaseMode, string, string][] = [["auto", "Auto", "suit l'horloge"], ["dawn", "Aube", "6 h 40"], ["noon", "Midi", "12 h 30"], ["dusk", "Crépuscule", "18 h 40"], ["night", "Nuit", "23 h"]];
function renderSky() {
  skyMenu.innerHTML = SKY_ITEMS.map(([v, l, h]) => `<button role="menuitemradio" aria-checked="${v === phaseMode}" data-v="${v}">${l}<small>${h}</small></button>`).join("");
  skyLabel.textContent = SKY_ITEMS.find((x) => x[0] === phaseMode)![1];
}
function openSky(on: boolean) { skyMenu.hidden = !on; skyBtn.setAttribute("aria-expanded", String(on)); }
renderSky();
skyBtn.addEventListener("click", (e) => { e.stopPropagation(); openSky(skyMenu.hidden === true); });
skyMenu.addEventListener("click", (e) => {
  const b = (e.target as HTMLElement).closest<HTMLButtonElement>("[data-v]");
  if (!b) return;
  phaseMode = b.dataset.v as PhaseMode;
  renderSky();
  openSky(false);
});
document.addEventListener("click", (e) => { if (!(e.target instanceof Element && e.target.closest("#sky"))) openSky(false); });

const playBtn = $("btn-play");
const PAUSE_SVG = `<svg viewBox="0 0 24 24"><path d="M7 5h3v14H7zM14 5h3v14h-3z"/></svg>`;
const PLAY_SVG = `<svg viewBox="0 0 24 24"><path d="M8 5l11 7-11 7z"/></svg>`;
const togglePause = () => void source.send({ kind: store.cur?.paused ? "resume" : "pause" });
playBtn.addEventListener("click", togglePause);
document.querySelectorAll<HTMLButtonElement>("[data-view]").forEach((b) => b.addEventListener("click", () => world.setView(b.dataset.view as any)));

// panneaux repliables (l'état est mémorisé dans le navigateur)
function setCollapsed(id: string, collapsed: boolean) {
  $(id).classList.toggle("collapsed", collapsed);
  document.querySelector(`[data-expand="${id}"]`)!.classList.toggle("show", collapsed);
  if (id === "departures") document.body.classList.toggle("left-collapsed", collapsed);
  try { localStorage.setItem(`sa-collapsed-${id}`, collapsed ? "1" : "0"); } catch { /* stockage indisponible */ }
}
document.querySelectorAll<HTMLButtonElement>("[data-collapse]").forEach((b) => b.addEventListener("click", () => setCollapsed(b.dataset.collapse!, true)));
document.querySelectorAll<HTMLButtonElement>("[data-expand]").forEach((b) => b.addEventListener("click", () => setCollapsed(b.dataset.expand!, false)));
for (const id of ["departures", "journal"]) {
  let v: string | null = null;
  try { v = localStorage.getItem(`sa-collapsed-${id}`); } catch { /* ignore */ }
  setCollapsed(id, v === "1" || (v === null && window.innerWidth < 1000));
}

// aide (manuel illustré, affiché à la première visite)
const help = new Help();
const showHelp = (on: boolean) => help.toggle(on);
const sched = new SchedView();
$("btn-sched").addEventListener("click", () => sched.toggle());
$("btn-help").addEventListener("click", () => showHelp(!help.open));
try { if (localStorage.getItem("sa-help-seen") === null) showHelp(true); } catch { showHelp(true); }

// masquer toute l'interface (touche U) : vue 3D seule, plein écran, pour regarder ou faire des captures
let hudVisible = true;
function toggleHud(on = !hudVisible) {
  hudVisible = on;
  document.body.classList.toggle("hud-hidden", !on);
  if (traffic) traffic.hud = on;
  if (!on) { tools.set("select"); openSky(false); tooltip.hidden = true; }
  toast(on ? "Interface affichée" : "Interface masquée · U pour la réafficher");
}

const fpsEl = $("fps");
window.addEventListener("keydown", (e) => {
  if ((e.target instanceof Element && e.target.closest("input, select, textarea"))) return;
  if (e.key === " ") { e.preventDefault(); togglePause(); }
  else if (e.key === "1") world.setView("overview");
  else if (e.key === "2") world.setView("stands");
  else if (e.key === "3") world.setView("runway");
  else if (e.key === "i" || e.key === "I") fpsEl.hidden = !fpsEl.hidden;
  else if (e.key === "u" || e.key === "U") toggleHud();
  else if (e.key === "h" || e.key === "H") showHelp(!help.open);
  else if (e.key === "o" || e.key === "O") { if (help.open) showHelp(false); sched.toggle(); }
  else if (e.key === "Escape") { if (tools.active !== "select") tools.set("select"); else if (help.open) showHelp(false); else if (!skyMenu.hidden) openSky(false); else select(null); }
});

// ------------------------------------------------------------------ survol et clic dans la scène
const ray = new Raycaster();
const ndc = new Vector2();
const canvas = world.renderer.domElement;
const tooltip = $("tooltip");
const viewportEl = $("viewport");
let pointer: { x: number; y: number } | null = null;
let down: { x: number; y: number } | null = null;
function pickAt(x: number, y: number): Pick | null {
  if (!traffic || !decor) return null;
  const rect = canvas.getBoundingClientRect();
  ndc.set(((x - rect.left) / rect.width) * 2 - 1, -((y - rect.top) / rect.height) * 2 + 1);
  ray.setFromCamera(ndc, world.camera);
  return traffic.pick(ray, store.cur, [...decor.standPads.values()]);
}
canvas.addEventListener("pointermove", (e) => (pointer = { x: e.clientX, y: e.clientY }));
canvas.addEventListener("pointerleave", () => { pointer = null; tooltip.hidden = true; if (traffic) traffic.hovered = null; });
canvas.addEventListener("pointerdown", (e) => (down = { x: e.clientX, y: e.clientY }));
canvas.addEventListener("pointerup", (e) => {
  if (!down || Math.hypot(e.clientX - down.x, e.clientY - down.y) > 5) return;
  const p = pickAt(e.clientX, e.clientY);
  if (tools.apply(p, store.cur)) return;
  select(p);
});
world.labels.domElement.addEventListener("click", (e) => {
  const l = (e.target as HTMLElement).closest<HTMLElement>(".ac-label");
  const ac = l?.dataset.ac;
  if (!ac) return;
  const p: Pick = { kind: "aircraft", id: ac, rot: store.cur?.rotations.find((r) => r.aircraft === ac)?.id ?? null };
  if (!tools.apply(p, store.cur)) select(p, true);
});

function tooltipFor(p: Pick): string {
  const s = store.cur!;
  const clock0 = store.hello?.clock_origin_s ?? 0;
  if (p.kind === "vehicle") {
    const v = s.vehicles.find((x) => x.id === p.id);
    return v ? `<b>${v.id}</b> · ${VEHICLE_LABEL[v.type]}<br><span class="s">${vehicleStatus(v, names)}</span>` : "";
  }
  if (p.kind === "aircraft") {
    const r = s.rotations.find((x) => x.id === p.rot);
    if (!r) return `<b>${p.id}</b>`;
    return `<b>${r.flight}</b> · porte ${names.gate(r.stand)}<br><span class="s">${statusOf(r, true, clock0).text} · risque ${Math.round(r.risk * 100)} %</span>`;
  }
  const st = s.stands.find((x) => x.id === p.id);
  if (!st) return "";
  return `<b>Porte ${names.gate(p.id)}</b><br><span class="s">${st.hold_until && st.hold_until > s.t ? "Arrêt sécurité" : !st.available ? "Fermée" : st.occupied_by ? `Occupée · ${names.flight(st.occupied_by)}` : "Libre"}</span>`;
}

// ------------------------------------------------------------------ boucle de rendu
const amb = presetAmbience("noon");
let last = performance.now();
let uiAt = 0, hoverAt = 0;
let frames = 0, fpsAt = 0;

function frame(nowMs: number) {
  const dt = Math.min(0.1, (nowMs - last) / 1000);
  last = nowMs;
  const now = nowMs / 1000;
  const clock = store.clockSeconds(nowMs);
  const hour = clock / 3600;

  const target = phaseMode === "auto" ? ambienceAt(hour) : presetAmbience(phaseMode);
  lerpAmbience(amb, target, phaseMode === "auto" ? Math.min(1, dt * 4) : 1 - Math.exp(-dt * 2.2), amb);
  world.applyAmbience(amb);
  const phase: PhaseName = phaseMode === "auto" ? phaseAt(hour) : phaseMode;
  if (document.documentElement.dataset.phase !== phase) document.documentElement.dataset.phase = phase;

  // survol (au plus 20 fois par seconde)
  if (pointer && traffic && store.cur && now - hoverAt > 0.05) {
    hoverAt = now;
    const p = pickAt(pointer.x, pointer.y);
    const ok = !!p && tools.accepts(p, store.cur);
    traffic.hovered = ok ? p : null;
    viewportEl.classList.toggle("hovering", ok && tools.active === "select");
    const html = ok && p ? tooltipFor(p) : "";
    if (html) {
      tooltip.innerHTML = html;
      tooltip.style.left = `${pointer.x}px`; tooltip.style.top = `${pointer.y}px`;
      tooltip.hidden = false;
    } else tooltip.hidden = true;
  }

  if (store.cur && traffic && decor && effects) {
    traffic.update(store.prev, store.cur, store.alpha(nowMs), dt, now, amb.lights);
    decor.update(amb.lights, now, store.cur, (rot) => traffic!.aircraftLength(rot, store.cur!));
    effects.update(store.cur, now);
    people?.update(store.cur, dt, now);
  }
  net.update(now);
  world.render();

  $("clock").textContent = store.cur ? clockText(clock) : "--:--:--";
  if (now - uiAt > 0.25 && store.cur) {
    uiAt = now;
    const clock0 = store.hello?.clock_origin_s ?? 0;
    departures.render(store.cur, clock0, selected?.kind === "aircraft" ? selected.rot : null);
    metrics.render(store.cur, people?.count);
    inspector.render(store.cur, clock0);
    tools.refresh(store.cur, now);
    $("phase-name").textContent = phaseMode === "auto" ? PHASE_LABEL[phaseAt(hour)] : `${PHASE_LABEL[phaseMode]} (forcé)`;
    const paused = !!store.cur.paused;
    if (playBtn.dataset.p !== String(paused)) {
      playBtn.dataset.p = String(paused);
      playBtn.innerHTML = paused ? PLAY_SVG : PAUSE_SVG;
      playBtn.setAttribute("aria-label", paused ? "Reprendre" : "Pause");
    }
  }
  frames++;
  if (now - fpsAt >= 1) {
    fpsEl.textContent = `${frames} i/s · ${world.renderer.info.render.calls} appels`;
    frames = 0; fpsAt = now;
  }
  requestAnimationFrame(frame);
}
requestAnimationFrame(frame);

if (import.meta.env.DEV) (window as any).__sa = { world, store, get traffic() { return traffic; }, select };
