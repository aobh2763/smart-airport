import { describe, expect, it } from "vitest";
import { headingToYaw, lerpAngleDeg, offsetLocal, simToWorld } from "../scene/coords";
import { ambienceAt, clockText, phaseAt } from "../daylight";
import { learnedRisk, MockAirport } from "../mock/sim";
import type { BusEvent, Snapshot } from "../types";

describe("repère simulation -> three.js", () => {
  it("place y de la simulation sur -Z", () => {
    const v = simToWorld(10, 200, 5);
    expect([v.x, v.y, v.z]).toEqual([10, 5, -200]);
  });
  it("un cap de 90° pointe le nez vers +y (donc -Z dans three)", () => {
    const yaw = headingToYaw(90);
    // le nez est +X au repos : après rotation de yaw autour de Y -> (cos, 0, -sin)
    expect(Math.cos(yaw)).toBeCloseTo(0);
    expect(-Math.sin(yaw)).toBeCloseTo(-1);
  });
  it("interpole les angles par le plus court chemin", () => {
    expect(lerpAngleDeg(350, 10, 0.5)).toBeCloseTo(360);
    expect(lerpAngleDeg(10, 350, 0.5)).toBeCloseTo(0);
  });
  it("décale dans le repère de l'avion (avant, droite)", () => {
    const p = offsetLocal(0, 0, 90, 10, 2);           // nez vers +y, droite vers +x
    expect(p.x).toBeCloseTo(2);
    expect(p.y).toBeCloseTo(10);
  });
});

describe("moment de la journée", () => {
  it("découpe la journée en aube, midi, crépuscule, nuit", () => {
    expect(phaseAt(6.5)).toBe("dawn");
    expect(phaseAt(12)).toBe("noon");
    expect(phaseAt(18.5)).toBe("dusk");
    expect(phaseAt(23)).toBe("night");
    expect(phaseAt(2)).toBe("night");
  });
  it("allume le balisage la nuit et l'éteint à midi", () => {
    expect(ambienceAt(12).lights).toBe(0);
    expect(ambienceAt(1).lights).toBe(1);
    expect(ambienceAt(12).sunIntensity).toBeGreaterThan(ambienceAt(23).sunIntensity);
  });
  it("formate l'horloge", () => {
    expect(clockText(10 * 3600 + 5 * 60 + 7)).toBe("10:05:07");
    expect(clockText(86400 + 60)).toBe("00:01:00");
  });
});

describe("simulateur factice", () => {
  it("reprend le modèle appris : moins de marge => plus de risque", () => {
    expect(learnedRisk(-600, 0, 0, 5)).toBeGreaterThan(learnedRisk(0, 0, 0, 5));
    expect(learnedRisk(0, 0, 0, 5)).toBeGreaterThan(learnedRisk(600, 0, 0, 5));
    expect(learnedRisk(5000, 0, 0, 1)).toBeLessThan(0.1);
  });

  it("produit des snapshots au format de la gateway et fait partir des avions", () => {
    const sim = new MockAirport(3);
    let last: Snapshot | null = null;
    const events: BusEvent[] = [];
    sim.on((m) => { if (m.kind === "snapshot") last = m; if (m.kind === "event") events.push(m); });
    for (let i = 0; i < 4000; i++) sim.advance(1);
    const snap = sim.snapshot();
    expect(last).not.toBeNull();
    expect(snap.stands).toHaveLength(10);
    expect(snap.vehicles).toHaveLength(19);
    expect(snap.metrics.on_time + snap.metrics.missed).toBeGreaterThan(0);
    expect(events.some((e) => e.type === "RESOURCE_GRANTED")).toBe(true);
    // jamais deux véhicules sur le même job, jamais deux avions au même poste
    const atStand = snap.rotations.filter((r) => r.state === "AT_STAND" || r.state === "PUSHBACK").map((r) => r.stand);
    expect(new Set(atStand).size).toBe(atStand.length);
    const jobVehicles = snap.rotations.flatMap((r) => r.jobs.filter((j) => j.status === "RUNNING" && j.vehicle).map((j) => j.vehicle));
    expect(new Set(jobVehicles).size).toBe(jobVehicles.length);
  });

  it("un retard décale l'arrivée mais pas l'heure de départ, et fait monter le risque", () => {
    const sim = new MockAirport(5);
    const before = sim.snapshot().rotations.find((r) => r.flight === "TU701")!;
    expect(sim.command({ kind: "inject", name: "FLIGHT_DELAY", data: { rotation: before.id, minutes: 25 } }).ok).toBe(true);
    const after = sim.snapshot().rotations.find((r) => r.id === before.id)!;
    expect(after.offblock).toBe(before.offblock);
    expect(after.delay_min).toBe(25);
    expect(after.risk).toBeGreaterThan(before.risk);
  });

  it("refuse une commande invalide sans planter", () => {
    const sim = new MockAirport(1);
    expect(sim.command({ kind: "inject", name: "SAFETY_ALERT", data: { stand: "S99" } }).ok).toBe(false);
  });

  it("les véhicules avancent dans l'axe de leur cap (aucun glissement latéral)", () => {
    const sim = new MockAirport(9);
    let prev = sim.snapshot();
    let checked = 0, worst = 0;
    for (let i = 0; i < 3000; i++) {
      sim.advance(0.5);
      const cur = sim.snapshot();
      for (const v of cur.vehicles) {
        const p = prev.vehicles.find((x) => x.id === v.id)!;
        const dx = v.x - p.x, dy = v.y - p.y, d = Math.hypot(dx, dy);
        if (d < 0.4 || v.state === "WORKING" || p.state === "WORKING" || v.job === "pushback") continue;
        const h = ((v.heading! + p.heading!) / 2) * (Math.PI / 180);
        const lateral = Math.abs(-Math.sin(h) * dx + Math.cos(h) * dy) / d;   // composante perpendiculaire au cap
        worst = Math.max(worst, lateral);
        checked++;
      }
      prev = cur;
    }
    expect(checked).toBeGreaterThan(500);
    expect(worst).toBeLessThan(0.35);
    expect(sim.snapshot().vehicles.some((v) => (v.served ?? 0) > 0)).toBe(true);
  });
});

describe("outil Avion (FLIGHT_ADDED)", () => {
  it("ajoute un vol qui rejoint sa porte après le vol en place", () => {
    const sim = new MockAirport(4);
    const before = sim.snapshot().rotations.length;
    expect(sim.command({ kind: "inject", name: "FLIGHT_ADDED", data: { stand: "S1" } }).ok).toBe(true);
    const added = sim.snapshot().rotations.at(-1)!;
    expect(sim.snapshot().rotations.length).toBe(before + 1);
    expect(added.stand).toBe("S1");
    let reached = false;
    for (let i = 0; i < 4 * 3600 && !reached; i++) {
      sim.advance(1);
      reached = sim.snapshot().rotations.find((r) => r.id === added.id)?.state === "AT_STAND";
    }
    expect(reached).toBe(true);
  });
});

describe("simulateur d'ordonnancement (portage de rt/sched_sim.py)", async () => {
  const { simulate, rta, edfFeasible } = await import("../sched/sim");
  const sets = (await import("../../../data/rt_tasks.json")).default.task_sets as { id: string; tasks: any[] }[];
  const set = (id: string) => sets.find((s) => s.id === id)!.tasks;
  const misses = (r: ReturnType<typeof simulate>, name: string) => r.jobs.filter((j) => j.missed && r.tasks[j.ti].name === name).length;
  it("exemple du sujet : RTA RM = 5 / 15 / 40 ms", () => {
    expect(rta(set("sujet"), "RM").map((x) => x.R)).toEqual([5, 15, 40]);
    expect(simulate(set("sujet"), "RM").jobs.some((j) => j.missed)).toBe(false);
  });
  it("exemple (a) : RM rate T2, EDF tient", () => {
    expect(misses(simulate(set("a"), "RM"), "T2")).toBeGreaterThan(0);
    expect(simulate(set("a"), "EDF").jobs.some((j) => j.missed)).toBe(false);
    expect(edfFeasible(set("a")).ok).toBe(true);
  });
  it("exemple (b) : RM rate l'alerte, DM la tient", () => {
    expect(misses(simulate(set("b"), "RM"), "ALERTE")).toBeGreaterThan(0);
    expect(simulate(set("b"), "DM").jobs.some((j) => j.missed)).toBe(false);
  });
});

describe("dock : chaque outil produit une commande acceptée", () => {
  it("retarder, fermer, alerte, panne, maintenance, avion, scénario", () => {
    const sim = new MockAirport(7);
    const snap = () => sim.snapshot();
    const inj = (name: string, data: Record<string, unknown>) => sim.command({ kind: "inject", name: name as any, data });
    // Retarder : mêmes candidats que la liste de l'outil (vols attendus, pas encore visibles)
    const ac = new Set(snap().aircraft.map((a) => a.id));
    const waiting = snap().rotations.filter((r) => r.state === "ARRIVING" && !ac.has(r.aircraft));
    expect(waiting.length).toBeGreaterThan(0);
    expect(inj("FLIGHT_DELAY", { rotation: waiting[0].id, minutes: 10 }).ok).toBe(true);
    // Fermer porte / Alerte : sur une porte
    expect(inj("STAND_UNAVAILABLE", { stand: "S3", minutes: 20 }).ok).toBe(true);
    expect(inj("SAFETY_ALERT", { stand: "S4" }).ok).toBe(true);
    // Panne : un véhicule non en panne
    const v = snap().vehicles.find((x) => x.state !== "BROKEN")!;
    expect(inj("VEHICLE_BREAKDOWN", { vehicle: v.id }).ok).toBe(true);
    expect(snap().vehicles.find((x) => x.id === v.id)!.state).toBe("BROKEN");
    // Maintenance : avion au contact dont le contrôle n'est pas terminé
    let target = null as null | string;
    for (let i = 0; i < 3600 && !target; i++) {
      sim.advance(1);
      target = snap().rotations.find((r) => r.state === "AT_STAND" && r.jobs.find((j) => j.name === "check")?.status !== "DONE")?.id ?? null;
    }
    expect(target).not.toBeNull();
    expect(inj("MAINTENANCE_ALERT", { rotation: target, extra_min: 8 }).ok).toBe(true);
    // Avion et scénario
    expect(inj("FLIGHT_ADDED", { stand: "S2" }).ok).toBe(true);
    expect(sim.command({ kind: "scenario", name: "tu701" }).ok).toBe(true);
    for (let i = 0; i < 600; i++) sim.advance(1);   // les événements programmés du scénario s'exécutent sans erreur
  });
});
