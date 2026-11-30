// Simulateur factice (données de démonstration) qui reproduit les règles du moteur Python :
// jobs et dépendances, pools de véhicules, politiques FCFS / MARGIN / AI, marge et risque appris.
// Il produit exactement les messages de la gateway (hello, snapshot, event, ack).
// En plus du moteur, il fait rouler les véhicules sur un vrai réseau de routes (route de tête de
// poste, voies entre postes, dépôt) et fait circuler les avions sur les taxiways.

import type {
  AircraftModel, BusEvent, Command, Hello, JobStatus, Layout, Metrics, NodeId, Policy,
  RotationState, Snapshot, VehicleState, VehicleType,
} from "../types";
import { airportGeometry } from "../geometry";
import { CAR, PLANE, drive, leg, type Driver, type Leg, type Pt } from "./drive";

// ---------------------------------------------------------------- aéroport agrandi : 10 postes
const STAND_X = Array.from({ length: 10 }, (_, i) => -315 + 70 * i);
export const LAYOUT: Layout = {
  stands: Object.fromEntries(STAND_X.map((x, i) => [`S${i + 1}`, { x, y: 0, heading: 270 }])),
  depot: { x: 445, y: -62 },
  runway: { x1: -760, y1: 320, x2: 760, y2: 320 },
  holding: { x: -690, y: 200 },
};
export const GATE_LABELS: Record<string, string> = Object.fromEntries(STAND_X.map((_, i) => [`S${i + 1}`, `G${10 + i}`]));
const GEO = airportGeometry(LAYOUT);

const RESOURCES: Record<VehicleType, number> = { fuel: 3, catering: 3, tractor: 3, cleaning: 3, maintenance: 2, baggage: 5 };
const JOB_SPECS: { name: string; base: number; pre: string[]; res: VehicleType | null }[] = [
  { name: "deboard", base: 8, pre: [], res: null },
  { name: "unload_bags", base: 12, pre: ["deboard"], res: "baggage" },
  { name: "clean", base: 10, pre: ["deboard"], res: "cleaning" },
  { name: "catering", base: 12, pre: ["deboard"], res: "catering" },
  { name: "fuel", base: 15, pre: ["deboard"], res: "fuel" },
  { name: "check", base: 10, pre: ["deboard"], res: "maintenance" },
  { name: "load_bags", base: 12, pre: ["unload_bags"], res: "baggage" },
  { name: "board", base: 15, pre: ["clean", "catering", "load_bags"], res: null },
  { name: "pushback", base: 5, pre: ["board", "fuel", "check"], res: "tractor" },
];
const AC_LEN: Record<AircraftModel, number> = { small: 30, medium: 40, large: 58 };
const AC_SPAN: Record<AircraftModel, number> = { small: 28, medium: 36, large: 52 };
const TURNAROUND_S = 75 * 60;
const SAFETY_HOLD_S = 120;
const REPAIR_S = 30 * 60;
const STAND_UNAVAILABLE_S = 20 * 60;
const CLOCK_ORIGIN_S = 10 * 3600;
const WARMUP_S = 3000;
const TAXI_V = 12;

// Régression logistique apprise (ai/model.json)
const MODEL = {
  mean: [260.381667633801, 2.3712875843111614, 0.3331274748428815, 4.993569949504123],
  std: [821.3308987087958, 7.763140131405855, 0.8837961811940714, 2.762724481534446],
  w: [-4.058967179725095, -0.0695412861236672, 0.26809665671771005, 0.8118055567524471],
  b: -0.3411881530591429,
};
export function learnedRisk(margin: number, delayMin: number, waiting: number, remaining: number): number {
  const f = [margin, delayMin, waiting, remaining];
  let z = MODEL.b;
  for (let i = 0; i < 4; i++) z += MODEL.w[i] * (f[i] - MODEL.mean[i]) / MODEL.std[i];
  z = Math.max(-30, Math.min(30, z));
  return 1 / (1 + Math.exp(-z));
}

function mulberry32(seed: number) {
  return () => {
    seed |= 0; seed = (seed + 0x6d2b79f5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// ---------------------------------------------------------------- points de service autour de l'avion
// Avion au contact : nez vers le terminal (cap 270), donc la droite de l'avion est vers -x.
// dx, dy relatifs au centre du poste pour un avion de 40 m ; cap de stationnement du véhicule.
const SERVICE: Record<VehicleType, { dx: number; dy: number; h: number }> = {
  fuel: { dx: -16, dy: -10, h: 90 },         // devant l'aile droite, à l'écart du réacteur
  baggage: { dx: -5.5, dy: -12, h: 0 },      // soute avant, perpendiculaire
  catering: { dx: -5.6, dy: 12, h: 0 },      // porte arrière droite
  cleaning: { dx: 5.6, dy: 12, h: 180 },     // porte arrière gauche
  maintenance: { dx: 11, dy: -10, h: 90 },   // devant le réacteur gauche
  tractor: { dx: 0, dy: -24, h: 90 },        // face au nez
};
export function servicePoint(type: VehicleType, standX: number, model: AircraftModel): { x: number; y: number; h: number } {
  const s = SERVICE[type];
  const k = AC_LEN[model] / 40, ks = AC_SPAN[model] / 36;
  if (type === "tractor") return { x: standX, y: -AC_LEN[model] / 2 - 4, h: 90 };
  const lateral = type === "fuel" || type === "maintenance" ? ks : Math.max(1, k * 0.9);
  return { x: standX + s.dx * lateral, y: s.dy * k, h: s.h };
}

const laneY = (dirX: number) => GEO.serviceRoadY - GEO.laneOffset * (dirX >= 0 ? 1 : -1);
const fwd = (h: number): Pt => [Math.cos((h * Math.PI) / 180), Math.sin((h * Math.PI) / 180)];

/** Colonne d'accès (x) pour rejoindre un point de service depuis la route de tête de poste. */
function accessColumn(sp: { x: number; y: number; h: number }, standX: number): number {
  const [fx] = fwd(sp.h);
  if (sp.y > 3) return standX + Math.sign(sp.x - standX || 1) * GEO.interLaneDx;   // derrière l'aile : voie entre postes
  return sp.x - fx * 12;
}

/** Trajet complet de la position actuelle vers un point de service ou une place au dépôt. */
function routeTo(from: { x: number; y: number }, dest: { x: number; y: number; h: number }, col: number, apronV = 5.5): Leg[] {
  const [fx, fy] = fwd(dest.h);
  const p0: Pt = [dest.x - fx * 12, dest.y - fy * 12];
  const inDepot = from.x > GEO.roadX2 - 4;
  const dir = Math.sign(col - from.x) || 1;
  const road: Pt[] = [];
  if (inDepot) road.push([from.x, laneY(-1)], [GEO.roadX2 - 6, laneY(-1)]);
  else road.push([from.x, laneY(dir)]);
  road.push([col, laneY(dir)]);
  return [
    leg([[from.x, from.y], ...road], false, 9),
    leg([[col, laneY(dir)], [col, p0[1]], p0, [dest.x, dest.y]], false, apronV, dest.h),
  ];
}

/** Sortie en marche arrière d'un point de service jusqu'à la route ou la voie entre postes. */
function backOut(d: Driver, standX: number | null): Leg {
  const [fx, fy] = fwd(d.heading);
  if (standX === null) return leg([[d.x, d.y], [d.x - fx * 10, d.y - fy * 10]], true, 2);
  if (Math.abs(fy) > 0.7) return leg([[d.x, d.y], [d.x, laneY(1)]], true, 2);      // recule jusqu'à la route
  const col = standX + Math.sign(d.x - standX || 1) * (d.y > 3 ? GEO.interLaneDx : 18);
  return leg([[d.x, d.y], [col, d.y]], true, 2);
}

// ---------------------------------------------------------------- état interne
interface MJob {
  name: string; base: number; pre: string[]; res: VehicleType | null;
  duration: number; status: JobStatus; progress: number; vehicle: string | null;
  requested_at: number | null; late: boolean;
}
type Phase = "scheduled" | "approach" | "rollout" | "taxi_in" | "stand" | "pushback" | "taxi_out" | "hold" | "takeoff" | "gone";
interface MRot {
  id: string; flight: string; aircraft: string; model: AircraftModel; stand: string;
  arrivalPlanned: number; offblock: number; delay_min: number; state: RotationState; phase: Phase;
  jobs: MJob[]; risk: number; margin: number; arrival: number; departed_at: number | null;
  on_time: boolean | null; z: number; v: number; drv: Driver; riskBucket: number;
}
interface MVeh {
  id: string; type: VehicleType; state: VehicleState; target: string | null; rotation: string | null;
  job: string | null; repairAt: number; drv: Driver; slot: { x: number; y: number }; served: number;
  goal: "service" | "depot" | "none";
}

type Listener = (m: Hello | Snapshot | BusEvent) => void;
const smooth = (k: number) => k * k * (3 - 2 * k);
const newDriver = (x: number, y: number, heading: number): Driver => ({ x, y, heading, speed: 0, legs: [], leg: 0, pi: 0 });
const lastPt = (l: Leg): Pt => l.pts[l.pts.length - 1];

export class MockAirport {
  t = -WARMUP_S;
  speed = 10;
  paused = false;
  policy: Policy = "AI";
  private rng = mulberry32(7);
  private rots = new Map<string, MRot>();
  private vehs = new Map<string, MVeh>();
  private standAvailUntil = new Map<string, number>();
  private standHoldUntil = new Map<string, number>();
  private counters = { on_time: 0, missed: 0, delay_s: 0 };
  private respMs: number[] = [];
  private nextRot = 1;
  private nextFlight = 702;
  private evId = 1;
  private listeners: Listener[] = [];
  private silent = true;
  private timer: ReturnType<typeof setInterval> | null = null;
  private lastDispatch = -1e9;
  private scripted: { at: number; run: () => void }[] = [];

  constructor(seed = 7) {
    this.rng = mulberry32(seed);
    let i = 0;
    for (const [type, n] of Object.entries(RESOURCES) as [VehicleType, number][]) {
      for (let k = 1; k <= n; k++, i++) {
        const id = `${type.toUpperCase()}${k}`;
        const slot = { x: GEO.depot.x - 48 + (i % 10) * 10.5, y: GEO.depot.y - 6 - Math.floor(i / 10) * 16 };
        this.vehs.set(id, { id, type, state: "IDLE", target: null, rotation: null, job: null, repairAt: 0, drv: newDriver(slot.x, slot.y, 270), slot, served: 0, goal: "none" });
      }
    }
    // vague initiale : neuf avions déjà au contact, TU701 attendu à 10:20 en G12 (scénario du sujet)
    const flights = ["TU512", "TU538", "TU603", "TU611", "TU618", "TU624", "TU630", "TU645", "TU652"];
    const stands = ["S1", "S2", "S4", "S5", "S6", "S7", "S8", "S9", "S10"];
    stands.forEach((s, k) => this.schedule(flights[k], s, -2700 + k * 300));
    this.schedule("TU701", "S3", 1200);
    while (this.t < 0) this.advance(1);
    this.silent = false;
  }

  // ------------------------------------------------------------ API « gateway »
  on(fn: Listener) { this.listeners.push(fn); fn(this.hello()); fn(this.snapshot()); }
  start() {
    if (this.timer) return;
    this.timer = setInterval(() => {
      if (!this.paused) this.advance(0.1 * this.speed);
      this.emitMsg(this.snapshot());
    }, 100);
  }
  stop() { if (this.timer) clearInterval(this.timer); this.timer = null; }

  command(cmd: Command): { ok: boolean; error?: string } {
    switch (cmd.kind) {
      case "set_policy": this.policy = cmd.policy; this.log("DISPATCH_DECISION", "G", "D", { decision: "SET_POLICY", policy: cmd.policy }); return { ok: true };
      case "pause": this.paused = true; return { ok: true };
      case "resume": this.paused = false; return { ok: true };
      case "set_speed": this.speed = Math.max(0.5, Math.min(1200, cmd.time_scale)); return { ok: true };
      case "scenario": return this.scenarioTU701();
      case "reset": return { ok: false, error: "recharger la page pour réinitialiser le mock" };
      case "inject": return this.inject(cmd.name, cmd.data);
    }
  }

  hello(): Hello {
    return {
      kind: "hello", mode: "mock", layout: LAYOUT,
      aircraft_models: Object.fromEntries([...this.rots.values()].map((r) => [r.aircraft, r.model])),
      labels: { ...GATE_LABELS, ...Object.fromEntries([...this.rots.values()].map((r) => [r.id, r.flight])) },
      policies: ["FCFS", "MARGIN", "AI"], nodes: ["A", "B", "C", "D", "E", "G"],
      time_scale: this.speed, clock_origin_s: CLOCK_ORIGIN_S,
    };
  }

  snapshot(): Snapshot {
    const rots = [...this.rots.values()].filter((r) => r.phase !== "gone" || (r.departed_at !== null && this.t - r.departed_at < 900));
    return {
      kind: "snapshot", t: this.t, policy: this.policy, speed: this.speed, paused: this.paused, wall_ts: Date.now() / 1000,
      rotations: rots.map((r) => ({
        id: r.id, flight: r.flight, aircraft: r.aircraft, stand: r.stand, offblock: r.offblock, state: r.state,
        risk: r.risk, margin: r.margin, arrival: r.arrival, delay_min: r.delay_min, departed_at: r.departed_at, on_time: r.on_time,
        model: r.model,
        jobs: r.jobs.map((j) => ({ name: j.name, status: j.late && j.status !== "DONE" ? "LATE" : j.status, progress: j.progress, resource: j.res, vehicle: j.vehicle, requested_at: j.requested_at })),
      })) as Snapshot["rotations"],
      aircraft: [...this.rots.values()].filter((r) => r.phase !== "scheduled" && r.phase !== "gone").map((r) => ({
        id: r.aircraft, x: r.drv.x, y: r.drv.y, z: r.z, heading: r.drv.heading, state: r.state, model: r.model,
      })),
      vehicles: [...this.vehs.values()].map((v) => ({
        id: v.id, type: v.type, x: v.drv.x, y: v.drv.y, heading: v.drv.heading, speed: v.drv.speed,
        state: v.state, target: v.target, rotation: v.rotation, job: v.job, served: v.served,
        reversing: v.state === "MOVING" && (v.drv.legs[v.drv.leg]?.reverse ?? false),
      })),
      stands: Object.entries(LAYOUT.stands).map(([id, s]) => ({
        id, x: s.x, y: s.y, heading: s.heading,
        available: (this.standAvailUntil.get(id) ?? -Infinity) <= this.t,
        available_at: (this.standAvailUntil.get(id) ?? -Infinity) > this.t ? this.standAvailUntil.get(id)! : null,
        occupied_by: [...this.rots.values()].find((r) => r.stand === id && (r.phase === "stand" || r.phase === "pushback" || r.phase === "taxi_in"))?.id ?? null,
        hold_until: (this.standHoldUntil.get(id) ?? -Infinity) > this.t ? this.standHoldUntil.get(id)! : null,
      })),
      metrics: this.metrics(),
    };
  }

  // ------------------------------------------------------------ planification
  private schedule(flight: string, stand: string, arrivalPlanned: number) {
    const n = this.nextRot++;
    const r = this.rng();
    const model: AircraftModel = r < 0.3 ? "small" : r < 0.8 ? "medium" : "large";
    const large = model === "large" ? 1.2 : 1;
    const rot: MRot = {
      id: `R${n}`, flight, aircraft: `A${n}`, model, stand, arrivalPlanned, offblock: arrivalPlanned + TURNAROUND_S,
      delay_min: 0, state: "ARRIVING", phase: "scheduled", risk: 0, margin: 0, arrival: arrivalPlanned, departed_at: null,
      on_time: null, z: 90, v: 72, riskBucket: 0, drv: newDriver(-1800, LAYOUT.runway.y1, 0),
      jobs: JOB_SPECS.map((s) => ({
        name: s.name, base: s.base, pre: s.pre, res: s.res, duration: s.base * 60 * (0.8 + 0.6 * this.rng()) * large,
        status: "PENDING", progress: 0, vehicle: null, requested_at: null, late: false,
      })),
    };
    this.rots.set(rot.id, rot);
  }

  private taxiInPath(standX: number): Pt[] {
    const cx = GEO.connectors.reduce((a, b) => (Math.abs(b - standX) < Math.abs(a - standX) ? b : a));
    return [GEO.runwayExit[0], GEO.runwayExit[1], [cx, GEO.parallelY], [cx, GEO.taxilaneY], [standX, GEO.taxilaneY], [standX, 0]];
  }

  private travelTime(stand: string): number {
    const s = LAYOUT.stands[stand];
    const p = this.taxiInPath(s.x);
    const taxi = p.slice(1).reduce((acc, q, i) => acc + Math.hypot(q[0] - p[i][0], q[1] - p[i][1]), 0);
    return (1800 - 650) / 72 + 900 / 30 + taxi / (TAXI_V * 0.75);
  }

  private freeStand(prefer: string): string | null {
    const busy = new Set([...this.rots.values()].filter((r) => ["approach", "rollout", "taxi_in", "stand", "pushback"].includes(r.phase)).map((r) => r.stand));
    const ok = (id: string) => !busy.has(id) && (this.standAvailUntil.get(id) ?? -Infinity) <= this.t;
    if (prefer && ok(prefer)) return prefer;
    return Object.keys(LAYOUT.stands).find(ok) ?? null;
  }

  private runwayBusyForLanding(): boolean {
    return [...this.rots.values()].some((r) => (r.phase === "takeoff" && r.z < 30) || (r.phase === "hold" && r.drv.speed > 0.1));
  }
  private runwayBusyForTakeoff(): boolean {
    return [...this.rots.values()].some((r) => (r.phase === "approach" && r.drv.x > -1400) || r.phase === "rollout" || (r.phase === "takeoff" && r.z < 30));
  }

  // ------------------------------------------------------------ boucle
  advance(dtTotal: number) {
    let left = dtTotal;
    while (left > 1e-9) {
      const dt = Math.min(1, left);
      this.substep(dt);
      left -= dt;
    }
  }

  private substep(dt: number) {
    this.t += dt;
    while (this.scripted.length && this.scripted[0].at <= this.t) this.scripted.shift()!.run();
    for (const rot of this.rots.values()) this.moveAircraft(rot, dt);
    for (const v of this.vehs.values()) this.moveVehicle(v, dt);
    for (const rot of this.rots.values()) this.progressJobs(rot, dt);
    if (this.t - this.lastDispatch >= 1) { this.lastDispatch = this.t; this.refreshRisk(); this.dispatch(); }
  }

  private moveAircraft(r: MRot, dt: number) {
    const s = LAYOUT.stands[r.stand];
    const d = r.drv;
    switch (r.phase) {
      case "scheduled": {
        if (this.t < r.arrivalPlanned - this.travelTime(r.stand)) return;
        if (this.runwayBusyForLanding()) { r.arrivalPlanned += 20; return; }
        const st = this.freeStand(r.stand);
        if (!st) { r.arrivalPlanned += 120; return; }
        if (st !== r.stand) {
          this.log("DISPATCH_DECISION", "D", "A", { decision: "MOVE_STAND", rotation: r.id, from: r.stand, to: st });
          r.stand = st;
        }
        r.phase = "approach"; d.x = -1800; d.y = LAYOUT.runway.y1; r.z = 95; r.v = 72; d.heading = 0;
        this.log("FLIGHT_APPROACH", "A", "B", { rotation: r.id, stand: r.stand });
        return;
      }
      case "approach": {
        d.x += r.v * dt;
        const k = Math.min(1, (d.x + 1800) / (1800 - 650));
        r.z = 95 * (1 - smooth(k));
        if (d.x >= -650) { r.phase = "rollout"; r.z = 0; }
        return;
      }
      case "rollout": {
        r.v = Math.max(14, r.v - 3.5 * dt);
        d.x += r.v * dt;
        if (d.x >= GEO.runwayExit[0][0] - 40) {
          r.phase = "taxi_in";
          d.speed = r.v; d.leg = 0; d.pi = 0;
          d.legs = [leg([[d.x, d.y], ...this.taxiInPath(s.x)], false, TAXI_V, 270)];
        }
        return;
      }
      case "taxi_in": {
        if (drive(d, dt, PLANE)) {
          r.phase = "stand"; r.state = "AT_STAND"; d.x = s.x; d.y = s.y; d.heading = 270;
          r.arrival = this.t;
          const late = (this.t - r.arrivalPlanned) / 60;
          if (late > 0.5) r.delay_min = Math.max(r.delay_min, late);
          this.log("JOB_STARTED", "E", "B", { rotation: r.id, job: "deboard", stand: r.stand });
        }
        return;
      }
      case "pushback": {
        const job = r.jobs.find((j) => j.name === "pushback")!;
        const p = job.progress;
        d.y = s.y + (GEO.taxilaneY - s.y) * smooth(Math.min(1, p / 0.85));
        d.x = s.x;
        const k = smooth(Math.max(0, (p - 0.85) / 0.15));
        d.heading = 270 - 90 * k;     // le nez pivote vers l'ouest (piste en service 09, seuil ouest)
        this.attachTractor(r);
        return;
      }
      case "taxi_out": {
        // roule jusqu'au point d'attente, puis attend que la piste soit libre
        if (d.leg === 0) { drive(d, dt, PLANE); return; }
        r.phase = "hold"; d.speed = 0;
        return;
      }
      case "hold": {
        if (d.speed === 0 && this.runwayBusyForTakeoff()) return;
        if (!drive(d, dt, PLANE)) return;
        r.phase = "takeoff"; r.state = "DEPARTED"; r.v = 6; d.heading = 0; d.y = LAYOUT.runway.y1; r.departed_at = this.t;
        return;
      }
      case "takeoff": {
        r.v = Math.min(88, r.v + 3.2 * dt);
        d.x += r.v * dt;
        if (r.v > 70) r.z += 0.17 * r.v * dt;
        if (d.x > 3200) r.phase = "gone";
        return;
      }
      default:
    }
  }

  /** Pendant le repoussage, le tracteur est accroché au train avant, face à l'avion. */
  private attachTractor(r: MRot) {
    const j = r.jobs.find((x) => x.name === "pushback")!;
    const v = j.vehicle ? this.vehs.get(j.vehicle) : undefined;
    if (!v || v.state !== "WORKING") return;
    const L = AC_LEN[r.model];
    const h = (r.drv.heading * Math.PI) / 180;
    v.drv.x = r.drv.x + Math.cos(h) * (L / 2 + 4);
    v.drv.y = r.drv.y + Math.sin(h) * (L / 2 + 4);
    v.drv.heading = r.drv.heading + 180;
  }

  private moveVehicle(v: MVeh, dt: number) {
    if (v.state === "BROKEN") {
      v.drv.speed = 0;
      if (this.t >= v.repairAt) this.sendHome(v);
      return;
    }
    if (v.state !== "MOVING") return;
    if (!drive(v.drv, dt, CAR)) return;
    if (v.goal === "service" && v.rotation) {
      v.state = "WORKING";
      const rot = this.rots.get(v.rotation)!;
      const job = rot.jobs.find((j) => j.name === v.job)!;
      this.log("JOB_STARTED", "E", "B", { rotation: rot.id, job: job.name, vehicle: v.id });
      if (job.name === "pushback") { rot.phase = "pushback"; rot.state = "PUSHBACK"; }
    } else if (v.goal === "depot") {
      v.state = "IDLE"; v.goal = "none"; v.drv.heading = 270;
    }
  }

  private sendHome(v: MVeh, standX: number | null = null) {
    v.state = "MOVING"; v.target = null; v.rotation = null; v.job = null; v.goal = "depot";
    const out = standX !== null || v.drv.y > GEO.serviceRoadY + 6 ? [backOut(v.drv, standX)] : [];
    const start = out.length ? lastPt(out[0]) : [v.drv.x, v.drv.y];
    const legs = routeTo({ x: start[0], y: start[1] }, { x: v.slot.x, y: v.slot.y, h: 270 }, v.slot.x, 4);
    v.drv.legs = [...out, ...legs]; v.drv.leg = 0; v.drv.pi = 0;
  }

  private progressJobs(r: MRot, dt: number) {
    if (r.phase !== "stand" && r.phase !== "pushback") return;
    const held = (this.standHoldUntil.get(r.stand) ?? -Infinity) > this.t;
    const byName = new Map(r.jobs.map((j) => [j.name, j]));
    for (const j of r.jobs) {
      if (j.status === "PENDING" && j.pre.every((p) => byName.get(p)!.status === "DONE")) {
        if (j.res) { j.status = "WAITING_RESOURCE"; j.requested_at = this.t; } else j.status = "RUNNING";
      }
      if (j.status !== "RUNNING" || held) continue;
      if (j.res) {
        const v = j.vehicle ? this.vehs.get(j.vehicle) : undefined;
        if (!v || v.state !== "WORKING") continue;
      }
      j.progress = Math.min(1, j.progress + dt / j.duration);
      if (j.progress >= 1) this.finishJob(r, j);
    }
    if (this.t > r.offblock) {
      for (const j of r.jobs) if (j.status !== "DONE" && !j.late) {
        j.late = true;
        if (j.name === "pushback") this.log("JOB_LATE", "B", "D", { rotation: r.id, job: j.name });
      }
    }
  }

  private finishJob(r: MRot, j: MJob) {
    j.status = "DONE"; j.progress = 1;
    this.log("JOB_COMPLETED", "E", "B", { rotation: r.id, job: j.name, vehicle: j.vehicle });
    const s = LAYOUT.stands[r.stand];
    if (j.vehicle) {
      const v = this.vehs.get(j.vehicle)!;
      v.served++;
      if (j.name === "pushback") {
        // le tracteur se décroche, recule, puis rentre au dépôt par la voie entre postes
        v.state = "MOVING"; v.target = null; v.rotation = null; v.job = null; v.goal = "depot";
        const [fx, fy] = fwd(v.drv.heading);
        const back = leg([[v.drv.x, v.drv.y], [v.drv.x - fx * 14, v.drv.y - fy * 14]], true, 2);
        const e = lastPt(back);
        const col = s.x - GEO.interLaneDx;
        v.drv.legs = [back, leg([e, [col, GEO.taxilaneY - 30], [col, laneY(1)]], false, 5), ...routeTo({ x: col, y: laneY(1) }, { x: v.slot.x, y: v.slot.y, h: 270 }, v.slot.x, 4)];
        v.drv.leg = 0; v.drv.pi = 0;
      } else this.sendHome(v, s.x);
    }
    if (j.name === "pushback") {
      const onTime = this.t <= r.offblock;
      r.on_time = onTime; r.phase = "taxi_out"; r.state = "TAXI_OUT";
      const cx = GEO.connectors[0];
      const d = r.drv;
      d.speed = 0; d.leg = 0; d.pi = 0;
      d.legs = [
        leg([[d.x, d.y], [cx, GEO.taxilaneY], [cx, GEO.parallelY], GEO.runwayEntry[0]], false, TAXI_V),
        leg([GEO.runwayEntry[0], [GEO.runwayEntry[1][0], LAYOUT.runway.y1 - 45], GEO.runwayEntry[1], [GEO.runwayEntry[1][0] + 140, LAYOUT.runway.y1]], false, 6, 0),
      ];
      if (onTime) this.counters.on_time++; else { this.counters.missed++; this.counters.delay_s += this.t - r.offblock; }
      this.log(onTime ? "FLIGHT_DEPARTED" : "FLIGHT_MISSED", "E", "B", { rotation: r.id, stand: r.stand, late_min: Math.max(0, (this.t - r.offblock) / 60) });
      this.schedule(`TU${this.nextFlight++}`, r.stand, this.t + 300 + this.rng() * 900 + this.travelTime(r.stand));
    }
  }

  // ------------------------------------------------------------ marge, risque, dispatch
  private expected(j: MJob, model: AircraftModel) { return j.base * 60 * 1.1 * (model === "large" ? 1.2 : 1); }

  private computeMargin(r: MRot): number {
    const finish = new Map<string, number>();
    const notThere = ["scheduled", "approach", "rollout", "taxi_in"].includes(r.phase);
    const start0 = Math.max(this.t, notThere ? r.arrivalPlanned : this.t);
    for (const j of r.jobs) {
      const ready = Math.max(start0, ...j.pre.map((p) => finish.get(p)!));
      const rem = j.status === "DONE" ? 0 : this.expected(j, r.model) * (1 - j.progress);
      finish.set(j.name, ready + rem);
    }
    return r.offblock - finish.get("pushback")!;
  }

  private refreshRisk() {
    for (const r of this.rots.values()) {
      if (["taxi_out", "hold", "takeoff", "gone"].includes(r.phase)) { r.risk = 0; continue; }
      r.margin = this.computeMargin(r);
      const waiting = r.jobs.filter((j) => j.status === "WAITING_RESOURCE").length;
      const remaining = r.jobs.filter((j) => j.status !== "DONE").length;
      r.risk = learnedRisk(r.margin, r.delay_min, waiting, remaining);
      const bucket = r.risk >= 0.7 ? 2 : r.risk >= 0.3 ? 1 : 0;
      if (bucket !== r.riskBucket) {
        r.riskBucket = bucket;
        this.log("PREDICT_REQUEST", "B", "C", { rotation: r.id });
        this.log("RISK_UPDATED", "C", "D", { rotation: r.id, risk: r.risk, margin_s: r.margin });
      }
    }
  }

  private dispatch() {
    const byType = new Map<VehicleType, { rot: MRot; job: MJob }[]>();
    for (const r of this.rots.values()) {
      if (r.phase !== "stand") continue;
      if ((this.standHoldUntil.get(r.stand) ?? -Infinity) > this.t) continue;
      for (const j of r.jobs) if (j.status === "WAITING_RESOURCE" && j.res) {
        if (!byType.has(j.res)) byType.set(j.res, []);
        byType.get(j.res)!.push({ rot: r, job: j });
      }
    }
    for (const [type, reqs] of byType) {
      const free = [...this.vehs.values()].filter((v) => v.type === type && (v.state === "IDLE" || (v.state === "MOVING" && v.goal === "depot" && !v.drv.legs[v.drv.leg]?.reverse)));
      if (!free.length) continue;
      const t0 = performance.now();
      const order = this.order(reqs);
      for (const { rot, job, reason } of order) {
        if (!free.length) break;
        const s = LAYOUT.stands[rot.stand];
        free.sort((a, b) => Math.hypot(a.drv.x - s.x, a.drv.y - s.y) - Math.hypot(b.drv.x - s.x, b.drv.y - s.y));
        const v = free.shift()!;
        const sp = servicePoint(type, s.x, rot.model);
        v.state = "MOVING"; v.target = rot.stand; v.rotation = rot.id; v.job = job.name; v.goal = "service";
        v.drv.legs = routeTo(v.drv, sp, accessColumn(sp, s.x));
        v.drv.leg = 0; v.drv.pi = 0;
        job.vehicle = v.id; job.status = "RUNNING";
        const lat = 2 + this.rng() * 7;
        this.log("RESOURCE_REQUEST", "E", "D", { rotation: rot.id, job: job.name, resource: type }, true);
        this.log("RESOURCE_GRANTED", "D", "E", { rotation: rot.id, job: job.name, resource: type, vehicle: v.id, reason, policy: this.policy }, false, lat);
      }
      this.respMs.push(performance.now() - t0);
      if (this.respMs.length > 200) this.respMs.shift();
    }
  }

  private order(reqs: { rot: MRot; job: MJob }[]) {
    const tie = (a: { job: MJob; rot: MRot }, b: { job: MJob; rot: MRot }) => (a.job.requested_at! - b.job.requested_at!) || a.rot.id.localeCompare(b.rot.id);
    const fmt = (m: number) => `${m >= 0 ? "+" : "−"}${Math.abs(m / 60).toFixed(1)} min`;
    if (this.policy === "FCFS") return [...reqs].sort(tie).map((r) => ({ ...r, reason: "plus ancienne demande" }));
    if (this.policy === "MARGIN") return [...reqs].sort((a, b) => a.rot.margin - b.rot.margin || tie(a, b)).map((r) => ({ ...r, reason: `marge ${fmt(r.rot.margin)}` }));
    const score = (r: MRot) => 0.5 * r.risk + 0.5 * (1 - Math.max(0, Math.min(1, r.margin / 3600)));
    return [...reqs].sort((a, b) => score(b.rot) - score(a.rot) || tie(a, b))
      .map((r) => ({ ...r, reason: `risque ${r.rot.risk.toFixed(2)}, marge ${fmt(r.rot.margin)} → score ${score(r.rot).toFixed(2)}` }));
  }

  private metrics(): Metrics {
    const res = {} as Metrics["resources"];
    for (const type of Object.keys(RESOURCES) as VehicleType[]) {
      const vs = [...this.vehs.values()].filter((v) => v.type === type);
      let queue = 0;
      for (const r of this.rots.values()) for (const j of r.jobs) if (j.res === type && j.status === "WAITING_RESOURCE") queue++;
      res[type] = { free: vs.filter((v) => v.state === "IDLE" || (v.state === "MOVING" && v.goal === "depot")).length, total: vs.length, queue };
    }
    const avg = this.respMs.length ? this.respMs.reduce((a, b) => a + b, 0) / this.respMs.length : 0;
    return { on_time: this.counters.on_time, missed: this.counters.missed, total_delay_min: this.counters.delay_s / 60, avg_response_ms: avg, resources: res };
  }

  // ------------------------------------------------------------ injections
  private inject(name: string, d: Record<string, unknown>): { ok: boolean; error?: string } {
    switch (name) {
      case "FLIGHT_DELAY": {
        const r = this.rots.get(String(d.rotation));
        const m = Number(d.minutes ?? 20);
        if (!r || r.phase !== "scheduled") return { ok: false, error: "vol introuvable ou déjà en approche" };
        r.arrivalPlanned += m * 60; r.delay_min += m;   // l'off-block ne bouge pas (même règle que le moteur)
        this.log("FLIGHT_DELAY", "A", "B", { rotation: r.id, delay_min: m });
        this.log("PREDICT_REQUEST", "B", "C", { rotation: r.id });
        r.margin = this.computeMargin(r);
        r.risk = learnedRisk(r.margin, r.delay_min, 0, 9);
        r.riskBucket = r.risk >= 0.7 ? 2 : r.risk >= 0.3 ? 1 : 0;
        this.log("RISK_UPDATED", "C", "D", { rotation: r.id, risk: r.risk, margin_s: r.margin });
        return { ok: true };
      }
      case "STAND_UNAVAILABLE": {
        const s = String(d.stand);
        if (!LAYOUT.stands[s]) return { ok: false, error: "porte inconnue" };
        const minutes = Number(d.minutes ?? STAND_UNAVAILABLE_S / 60);
        this.standAvailUntil.set(s, this.t + minutes * 60);
        this.log("STAND_UNAVAILABLE", "A", "D", { stand: s, minutes });
        for (const r of this.rots.values()) if (r.stand === s && r.phase === "scheduled") {
          const alt = this.freeStand("");
          if (alt) { this.log("DISPATCH_DECISION", "D", "A", { decision: "MOVE_STAND", rotation: r.id, from: s, to: alt }); r.stand = alt; }
        }
        return { ok: true };
      }
      case "SAFETY_ALERT": {
        const s = String(d.stand);
        if (!LAYOUT.stands[s]) return { ok: false, error: "porte inconnue" };
        this.standHoldUntil.set(s, this.t + Number(d.seconds ?? SAFETY_HOLD_S));
        this.log("SAFETY_ALERT", "A", "D", { stand: s }, false, 1.5 + this.rng());
        this.log("DISPATCH_DECISION", "D", "E", { decision: "STOP_ZONE", stand: s }, false, 2 + this.rng());
        return { ok: true };
      }
      case "VEHICLE_BREAKDOWN": {
        const v = this.vehs.get(String(d.vehicle));
        if (!v) return { ok: false, error: "véhicule inconnu" };
        if (v.state === "BROKEN") return { ok: false, error: "déjà en panne" };
        if (v.rotation && v.job) {
          const j = this.rots.get(v.rotation)!.jobs.find((x) => x.name === v.job)!;
          if (j.status !== "DONE") { j.status = "WAITING_RESOURCE"; j.vehicle = null; j.requested_at = this.t; }
        }
        v.state = "BROKEN"; v.repairAt = this.t + REPAIR_S; v.job = null; v.target = null; v.rotation = null; v.goal = "none";
        v.drv.legs = []; v.drv.speed = 0;
        this.log("VEHICLE_BREAKDOWN", "E", "D", { vehicle: v.id });
        return { ok: true };
      }
      case "MAINTENANCE_ALERT": {
        const r = this.rots.get(String(d.rotation));
        if (!r) return { ok: false, error: "rotation inconnue" };
        const check = r.jobs.find((j) => j.name === "check")!;
        if (check.status === "DONE") return { ok: false, error: "contrôle déjà terminé" };
        const extra = Number(d.extra_min ?? 8) * 60;
        check.progress = (check.progress * check.duration) / (check.duration + extra);
        check.duration += extra;
        this.log("MAINTENANCE_ALERT", "A", "B", { rotation: r.id, extra_min: extra / 60 });
        return { ok: true };
      }
    }
    return { ok: false, error: `événement inconnu : ${name}` };
  }

  /** Scénario du sujet : retard du prochain vol, sa porte devient indisponible, alerte sécurité. */
  private scenarioTU701(): { ok: boolean; error?: string } {
    const next = [...this.rots.values()].filter((r) => r.phase === "scheduled").sort((a, b) => a.arrivalPlanned - b.arrivalPlanned)[0];
    if (!next) return { ok: false, error: "aucun vol à venir" };
    this.inject("FLIGHT_DELAY", { rotation: next.id, minutes: 25 });
    const gate = next.stand;
    this.scripted.push({ at: this.t + 60, run: () => this.inject("STAND_UNAVAILABLE", { stand: gate, minutes: 30 }) });
    const busy = [...this.rots.values()].find((r) => r.phase === "stand");
    if (busy) this.scripted.push({ at: this.t + 150, run: () => this.inject("SAFETY_ALERT", { stand: busy.stand }) });
    this.scripted.sort((a, b) => a.at - b.at);
    return { ok: true };
  }

  // ------------------------------------------------------------ messages
  private log(type: string, src: NodeId, dst: NodeId, data: Record<string, unknown>, quiet = false, latency?: number) {
    if (this.silent) return;
    const ev: BusEvent = {
      kind: "event", id: this.evId++, type, src, dst, ts: this.t,
      latency_ms: latency ?? 0.4 + this.rng() * 2.5, data: quiet ? { ...data, quiet: true } : data,
    };
    this.emitMsg(ev);
  }

  private emitMsg(m: Hello | Snapshot | BusEvent) { for (const fn of this.listeners) fn(m); }
}
