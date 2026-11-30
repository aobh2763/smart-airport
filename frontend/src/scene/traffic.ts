// Avions et véhicules animés à partir des snapshots (interpolation), halos de risque, étiquettes,
// survol / sélection et sélection à la souris (avions, véhicules, postes).
import {
  DoubleSide, Group, Mesh, MeshBasicMaterial, MeshStandardMaterial, Object3D, Raycaster, RingGeometry,
  Scene, SpriteMaterial, Texture, Vector3,
} from "three";
import { CSS2DObject } from "three/addons/renderers/CSS2DRenderer.js";
import type { AircraftModel, Hello, Rotation, Snapshot, Vehicle } from "../types";
import { buildAircraft, type AircraftView } from "./aircraft";
import { buildVehicle, brokenMat, type VehicleView } from "./vehicles";
import { headingToYaw, lerpAngleDeg, offsetLocal, simToWorld } from "./coords";

export function riskColor(r: number): string {
  if (r >= 0.7) return "#e5484d";
  if (r >= 0.3) return "#e8a33a";
  return "#3fb27f";
}

export type Pick = { kind: "aircraft"; id: string; rot: string | null } | { kind: "vehicle"; id: string } | { kind: "stand"; id: string };

interface AcEntry { view: AircraftView; halo: Mesh; ring: Mesh; label: CSS2DObject; el: HTMLDivElement; labelKey: string; x: number; y: number; z: number; h: number; pitch: number }
interface VhEntry {
  view: VehicleView; x: number; y: number; h: number; broken: boolean; mats: MeshStandardMaterial[]; ring: Mesh;
  carts: { x: number; y: number; h: number }[]; speed: number;
}

const SELECT = "#4f9dff";
const HOVER = "#e8edf2";

export class Traffic {
  private aircraft = new Map<string, AcEntry>();
  private vehicles = new Map<string, VhEntry>();
  private root = new Group();
  private hello: Hello | null = null;
  selected: Pick | null = null;
  /** false : interface masquée (touche U) -> ni halos de risque ni anneaux de sélection */
  hud = true;
  hovered: Pick | null = null;
  readonly worldPos = new Map<string, Vector3>();     // avions (id avion) et véhicules (id véhicule)

  constructor(scene: Scene, private glow: Texture, private gateLabel: (stand: string) => string) {
    scene.add(this.root);
  }

  setHello(h: Hello) { this.hello = h; }

  aircraftLength(rotId: string, snap: Snapshot): number {
    const r = snap.rotations.find((x) => x.id === rotId);
    const e = r ? this.aircraft.get(r.aircraft) : undefined;
    return e ? e.view.dims.L : 40;
  }

  private modelOf(id: string, snapModel?: AircraftModel): AircraftModel {
    return snapModel ?? this.hello?.aircraft_models[id] ?? "medium";
  }

  private isSel(kind: Pick["kind"], id: string, which: Pick | null) { return !!which && which.kind === kind && which.id === id; }

  update(prev: Snapshot | null, cur: Snapshot, k: number, dt: number, time: number, night: number) {
    const prevAc = new Map(prev?.aircraft.map((a) => [a.id, a]) ?? []);
    const rotByAc = new Map<string, Rotation>(cur.rotations.map((r) => [r.aircraft, r]));
    const seen = new Set<string>();

    // ------------------------------------------------ avions
    for (const a of cur.aircraft) {
      seen.add(a.id);
      let e = this.aircraft.get(a.id);
      const rot = rotByAc.get(a.id);
      if (!e) {
        const view = buildAircraft(this.modelOf(a.id, a.model), rot?.flight ?? a.id, this.glow);
        const halo = new Mesh(new RingGeometry(1, 1.22, 48).rotateX(-Math.PI / 2), new MeshBasicMaterial({ color: "#3fb27f", transparent: true, opacity: 0.55, depthWrite: false, side: DoubleSide }));
        const ring = new Mesh(new RingGeometry(1.3, 1.37, 64).rotateX(-Math.PI / 2), new MeshBasicMaterial({ color: SELECT, transparent: true, opacity: 0.95, depthWrite: false }));
        const s = view.dims.span * 0.55;
        halo.scale.setScalar(s); ring.scale.setScalar(s);
        halo.renderOrder = ring.renderOrder = 2;
        const el = document.createElement("div");
        el.className = "ac-label";
        const label = new CSS2DObject(el);
        label.position.set(0, view.dims.finH + view.dims.r * 2 + 6, 0);
        view.group.add(label);
        view.group.userData.pick = { kind: "aircraft", id: a.id };
        this.root.add(view.group, halo, ring);
        e = { view, halo, ring, label, el, labelKey: "", x: a.x, y: a.y, z: a.z ?? 0, h: a.heading, pitch: 0 };
        this.aircraft.set(a.id, e);
      }
      const p = prevAc.get(a.id);
      const x = p ? p.x + (a.x - p.x) * k : a.x;
      const y = p ? p.y + (a.y - p.y) * k : a.y;
      const z = p ? (p.z ?? 0) + ((a.z ?? 0) - (p.z ?? 0)) * k : a.z ?? 0;
      const h = p ? lerpAngleDeg(p.heading, a.heading, k) : a.heading;
      const climb = z - e.z;
      e.x = x; e.y = y; e.z = z; e.h = h;
      const pitchTarget = z > 0.5 ? (a.state === "DEPARTED" ? 0.15 : 0.05) : climb > 0.02 ? 0.12 : 0;
      e.pitch += (pitchTarget - e.pitch) * Math.min(1, dt * 2);

      const { group, body, gear } = e.view;
      simToWorld(x, y, z, group.position);
      group.rotation.y = headingToYaw(h);
      body.rotation.z = e.pitch;
      gear.visible = z < 60;
      this.worldPos.set(a.id, group.position.clone());

      const engines = a.state !== "AT_STAND" || (rot?.jobs.find((j) => j.name === "pushback")?.status === "RUNNING");
      const onRunway = z > 0.3 || a.state === "DEPARTED" || (a.state === "ARRIVING" && Math.abs(y - (this.hello?.layout.runway.y1 ?? 200)) < 25);
      const vis = 0.35 + 0.65 * night;
      for (const b of e.view.beacons) { b.visible = engines && Math.sin(time * 7.5) > 0.55; (b.material as SpriteMaterial).opacity = vis; }
      for (const s of e.view.strobes) s.visible = onRunway && (time * 1.3) % 1 < 0.07;
      for (const n of e.view.nav) { n.visible = night > 0.15 || engines; (n.material as SpriteMaterial).opacity = vis; }
      e.view.landing.visible = onRunway && night > 0.2;

      const showRisk = rot && (a.state === "AT_STAND" || a.state === "PUSHBACK" || (a.state === "ARRIVING" && z < 1));
      e.halo.visible = !!showRisk && this.hud;
      if (rot && showRisk) {
        const mat = e.halo.material as MeshBasicMaterial;
        mat.color.set(riskColor(rot.risk));
        mat.opacity = rot.risk >= 0.7 ? 0.45 + 0.3 * (0.5 + 0.5 * Math.sin(time * 4)) : 0.5;
      }
      e.halo.position.set(group.position.x, 0.12, group.position.z);
      e.ring.position.set(group.position.x, 0.14, group.position.z);
      const sel = this.isSel("aircraft", a.id, this.selected), hov = this.isSel("aircraft", a.id, this.hovered);
      e.ring.visible = (sel || hov) && z < 5 && this.hud;
      (e.ring.material as MeshBasicMaterial).color.set(sel ? SELECT : HOVER);

      if (rot) {
        const risk = a.state === "TAXI_OUT" || a.state === "DEPARTED" ? null : rot.risk;
        const key = `${rot.flight}|${rot.stand}|${risk === null ? "" : Math.round(risk * 100)}|${sel}|${hov}|${rot.on_time}`;
        if (key !== e.labelKey) {
          e.labelKey = key;
          e.el.className = `ac-label${sel ? " is-selected" : ""}${hov ? " is-hover" : ""}${rot.on_time === false ? " is-missed" : ""}`;
          e.el.style.setProperty("--risk", risk === null ? "#8a96a3" : riskColor(risk));
          e.el.innerHTML = `<span class="ac-flight">${rot.flight ?? rot.id}</span><span class="ac-gate">${this.gateLabel(rot.stand)}</span>` +
            (risk === null ? "" : `<span class="ac-risk">${Math.round(risk * 100)}%</span>`);
          e.el.dataset.ac = a.id;
        }
      }
      e.label.visible = z < 150;
    }
    for (const [id, e] of this.aircraft) if (!seen.has(id)) {
      this.root.remove(e.view.group, e.halo, e.ring);
      e.view.group.remove(e.label);
      e.el.remove();
      this.aircraft.delete(id);
      this.worldPos.delete(id);
    }

    // ------------------------------------------------ véhicules
    const prevV = new Map(prev?.vehicles.map((v) => [v.id, v]) ?? []);
    const rotById = new Map(cur.rotations.map((r) => [r.id, r]));
    cur.vehicles.forEach((v, i) => {
      let e = this.vehicles.get(v.id);
      if (!e) {
        const view = buildVehicle(v.type, this.glow);
        const mats = view.paint.map((p) => p.material as MeshStandardMaterial);
        view.group.userData.pick = { kind: "vehicle", id: v.id };
        const ring = new Mesh(new RingGeometry(1, 1.12, 40).rotateX(-Math.PI / 2), new MeshBasicMaterial({ color: SELECT, transparent: true, depthWrite: false }));
        ring.scale.setScalar(view.length * 0.62 + (view.carts ? 4 : 0));
        ring.renderOrder = 3;
        this.root.add(view.group, ring);
        for (const c of view.carts ?? []) { c.group.userData.pick = { kind: "vehicle", id: v.id }; this.root.add(c.group); }
        const h0 = ((v.heading ?? 0) * Math.PI) / 180;
        const carts = (view.carts ?? []).map((c, j) => {
          const back = view.hitchBack + 1.3 + c.len / 2 + j * (c.len + 1.5);
          return { x: v.x - Math.cos(h0) * back, y: v.y - Math.sin(h0) * back, h: v.heading ?? 0 };
        });
        e = { view, x: v.x, y: v.y, h: v.heading ?? 0, broken: false, mats, ring, carts, speed: 0 };
        this.vehicles.set(v.id, e);
      }
      const p = prevV.get(v.id);
      let x: number, y: number, h: number;
      if (v.heading !== undefined) {
        // pose réelle fournie par la simulation : on interpole, sans aucun décalage latéral
        x = p ? p.x + (v.x - p.x) * k : v.x;
        y = p ? p.y + (v.y - p.y) * k : v.y;
        h = p && p.heading !== undefined ? lerpAngleDeg(p.heading, v.heading, k) : v.heading;
      } else {
        const t = this.legacyTarget(v, p ? p.x + (v.x - p.x) * k : v.x, p ? p.y + (v.y - p.y) * k : v.y, rotById);
        x = t.x; y = t.y;
        const moved = Math.hypot(x - e.x, y - e.y);
        h = moved > 0.05 ? (Math.atan2(y - e.y, x - e.x) * 180) / Math.PI : e.h;
      }
      const moved = Math.hypot(x - e.x, y - e.y);
      e.speed += ((dt > 0 ? moved / dt : 0) - e.speed) * Math.min(1, dt * 6);
      e.x = x; e.y = y; e.h = h;
      const g = e.view.group;
      simToWorld(x, y, 0, g.position);
      g.rotation.y = headingToYaw(h);
      this.worldPos.set(v.id, g.position.clone());
      const dir = v.reversing ? -1 : 1;
      for (const w of e.view.wheels) w.rotation.z -= (dir * e.speed * dt) / e.view.wheelR;

      // chariots remorqués : chaque chariot suit son point d'attelage (pas de glissement)
      if (e.view.carts) {
        let hx = x - Math.cos((h * Math.PI) / 180) * e.view.hitchBack, hy = y - Math.sin((h * Math.PI) / 180) * e.view.hitchBack;
        e.view.carts.forEach((c, j) => {
          const st = e!.carts[j];
          const bar = c.len / 2 + 1.3;
          let dx = hx - st.x, dy = hy - st.y;
          const d = Math.hypot(dx, dy) || 1;
          dx /= d; dy /= d;
          st.x = hx - dx * bar; st.y = hy - dy * bar; st.h = (Math.atan2(dy, dx) * 180) / Math.PI;
          simToWorld(st.x, st.y, 0, c.group.position);
          c.group.rotation.y = headingToYaw(st.h);
          hx = st.x - dx * (c.len / 2 + 0.2); hy = st.y - dy * (c.len / 2 + 0.2);
        });
      }

      // pièces animées : nacelle catering, tuyau de la citerne
      const working = v.state === "WORKING";
      if (e.view.lift) {
        const L = e.view.lift;
        L.h += ((working ? 4.0 : 0) - L.h) * Math.min(1, dt * 0.8);
        L.box.position.y = 1.25 + L.h;
        const ang = Math.asin(Math.min(0.95, (L.h + 0.15) / 4.6));
        for (const a of L.arms) { a.rotation.z = a.userData.k * ang; a.position.y = 1.3 + L.h / 2; }
        const ext = Math.max(0, (L.h - 3) / 1) * 2.8;
        L.platform.scale.x = 1 + ext * 10;
        L.platform.position.x = 2.75 + ext / 2;
      }
      if (e.view.hose) e.view.hose.visible = working;

      const broken = v.state === "BROKEN";
      if (broken !== e.broken) { e.broken = broken; e.view.paint.forEach((m, j) => (m.material = broken ? brokenMat : e!.mats[j])); }
      e.view.beacon.visible = (v.state === "MOVING" || working || broken) && Math.sin(time * 9 + i) > 0.2;
      (e.view.beacon.material as SpriteMaterial).opacity = 0.45 + 0.55 * night;
      for (const hl of e.view.heads) hl.visible = night > 0.3 && v.state === "MOVING" && !v.reversing;
      for (const tl of e.view.tails) { tl.visible = night > 0.3 || v.reversing === true; (tl.material as SpriteMaterial).opacity = 0.5 + 0.5 * night; }
      for (const rl of e.view.reverse) rl.visible = v.reversing === true;

      const sel = this.isSel("vehicle", v.id, this.selected), hov = this.isSel("vehicle", v.id, this.hovered);
      e.ring.visible = (sel || hov) && this.hud;
      (e.ring.material as MeshBasicMaterial).color.set(sel ? SELECT : HOVER);
      e.ring.position.set(g.position.x, 0.15, g.position.z);
    });
  }

  /** Repli pour le backend sans cap : position moteur rapprochée du point de service de l'avion. */
  private legacyTarget(v: Vehicle, ex: number, ey: number, rotById: Map<string, Rotation>): { x: number; y: number } {
    const layout = this.hello?.layout;
    if (v.rotation && v.target && layout) {
      const rot = rotById.get(v.rotation);
      const ac = rot ? this.aircraft.get(rot.aircraft) : undefined;
      const st = layout.stands[v.target];
      if (ac && st) {
        const w = Math.max(0, Math.min(1, 1 - Math.hypot(ex - st.x, ey - st.y) / 45));
        const anchor = offsetLocal(ac.x, ac.y, ac.h, v.type === "tractor" ? ac.view.dims.L / 2 + 4 : 0, v.type === "tractor" ? 0 : 10);
        return { x: ex + (anchor.x - ex) * w, y: ey + (anchor.y - ey) * w };
      }
    }
    return { x: ex, y: ey };
  }

  vehicleWorld(id: string): Vector3 | null { return this.worldPos.get(id)?.clone().setY(2) ?? null; }

  /** Objet 3D sous le pointeur. Les véhicules passent avant les avions, puis les postes. */
  pick(ray: Raycaster, snap: Snapshot | null, standPads: Object3D[]): Pick | null {
    if (!snap) return null;
    const objs: Object3D[] = [];
    for (const e of this.vehicles.values()) { objs.push(e.view.group); for (const c of e.view.carts ?? []) objs.push(c.group); }
    for (const e of this.aircraft.values()) objs.push(e.view.group);
    const hits = ray.intersectObjects(objs, true).filter((h) => !(h.object as any).isSprite);
    for (const hit of hits) {
      let o: Object3D | null = hit.object;
      while (o && !o.userData.pick) o = o.parent;
      if (!o) continue;
      const p = o.userData.pick as { kind: "aircraft" | "vehicle"; id: string };
      if (p.kind === "vehicle") return { kind: "vehicle", id: p.id };
      return { kind: "aircraft", id: p.id, rot: snap.rotations.find((r) => r.aircraft === p.id)?.id ?? null };
    }
    const pad = ray.intersectObjects(standPads, false)[0];
    if (pad) return { kind: "stand", id: pad.object.userData.stand };
    return null;
  }
}
