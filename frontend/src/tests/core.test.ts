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
