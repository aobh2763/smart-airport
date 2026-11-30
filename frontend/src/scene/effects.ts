// Effets liés aux événements : arrêt sécurité, poste indisponible, lignes d'attribution du dispatcher.
import {
  BufferGeometry, CanvasTexture, CylinderGeometry, DoubleSide, Group, Line, LineBasicMaterial,
  Mesh, MeshBasicMaterial, MeshStandardMaterial, PlaneGeometry, RepeatWrapping, Scene, SRGBColorSpace, Vector3, BoxGeometry,
} from "three";
import type { Layout, Snapshot } from "../types";
import { simToWorld } from "./coords";
import { VEHICLE_COLOR } from "./vehicles";
import type { VehicleType } from "../types";

function hatch(): CanvasTexture {
  const c = document.createElement("canvas");
  c.width = c.height = 64;
  const g = c.getContext("2d")!;
  g.fillStyle = "#f2efe8"; g.fillRect(0, 0, 64, 64);
  g.fillStyle = "#c8201a";
  for (let i = -64; i < 128; i += 32) { g.beginPath(); g.moveTo(i, 0); g.lineTo(i + 16, 0); g.lineTo(i + 80, 64); g.lineTo(i + 64, 64); g.fill(); }
  const t = new CanvasTexture(c);
  t.colorSpace = SRGBColorSpace;
  t.wrapS = t.wrapT = RepeatWrapping;
  t.repeat.set(8, 1);
  return t;
}

interface StandFx { safety: Mesh; closed: Group }
interface Beam { line: Line; born: number }

export class Effects {
  private stands = new Map<string, StandFx>();
  private beams: Beam[] = [];
  private root = new Group();

  constructor(scene: Scene, private layout: Layout) {
    scene.add(this.root);
    const barrierTex = hatch();
    const barrierMat = new MeshStandardMaterial({ map: barrierTex, roughness: 0.7 });
    const legMat = new MeshStandardMaterial({ color: "#3b3c3e" });
    for (const [id, s] of Object.entries(layout.stands)) {
      const safety = new Mesh(
        new CylinderGeometry(30, 30, 26, 48, 1, true),
        new MeshBasicMaterial({ color: "#d4271f", transparent: true, opacity: 0.18, side: DoubleSide, depthWrite: false }),
      );
      safety.position.copy(simToWorld(s.x, s.y + 3, 13));
      safety.visible = false;
      const closed = new Group();
      // barrières rouge et blanc en travers de l'entrée du poste
      for (const off of [-16, 0, 16]) {
        const b = new Mesh(new PlaneGeometry(14, 1.0), barrierMat);
        b.position.copy(simToWorld(s.x + off, 40, 1.1));
        b.castShadow = true;
        const back = b.clone(); back.rotation.y = Math.PI;
        closed.add(b, back);
        for (const lx of [-6, 6]) { const leg = new Mesh(new BoxGeometry(0.15, 1.1, 0.8), legMat); leg.position.copy(simToWorld(s.x + off + lx, 40, 0.55)); closed.add(leg); }
      }
      // croix peinte au sol (poste fermé)
      const crossMat = new MeshBasicMaterial({ color: "#c8201a", transparent: true, opacity: 0.85, depthWrite: false, polygonOffset: true, polygonOffsetFactor: -3 });
      for (const a of [Math.PI / 4, -Math.PI / 4]) {
        const bar = new Mesh(new PlaneGeometry(52, 3), crossMat);
        bar.rotation.x = -Math.PI / 2; bar.rotation.z = a;
        bar.position.copy(simToWorld(s.x, 4, 0.09));
        closed.add(bar);
      }
      closed.visible = false;
      this.root.add(safety, closed);
      this.stands.set(id, { safety, closed });
    }
  }

  /** Ligne lumineuse du véhicule vers le poste, au moment de l'attribution. */
  beam(from: Vector3, standId: string, type: VehicleType, now: number) {
    const s = this.layout.stands[standId];
    if (!s) return;
    const to = simToWorld(s.x, s.y, 2);
    const mid = from.clone().add(to).multiplyScalar(0.5);
    mid.y += Math.min(40, from.distanceTo(to) * 0.25);
    const pts: Vector3[] = [];
    for (let i = 0; i <= 24; i++) {
      const t = i / 24, u = 1 - t;
      pts.push(new Vector3(u * u * from.x + 2 * u * t * mid.x + t * t * to.x, u * u * from.y + 2 * u * t * mid.y + t * t * to.y, u * u * from.z + 2 * u * t * mid.z + t * t * to.z));
    }
    const line = new Line(new BufferGeometry().setFromPoints(pts), new LineBasicMaterial({ color: VEHICLE_COLOR[type], transparent: true, opacity: 1, depthWrite: false }));
    this.root.add(line);
    this.beams.push({ line, born: now });
  }

  update(snap: Snapshot | null, time: number) {
    if (snap) {
      for (const st of snap.stands) {
        const fx = this.stands.get(st.id);
        if (!fx) continue;
        const held = st.hold_until !== null && st.hold_until !== undefined && st.hold_until > snap.t;
        fx.safety.visible = held;
        if (held) (fx.safety.material as MeshBasicMaterial).opacity = 0.12 + 0.12 * (0.5 + 0.5 * Math.sin(time * 5));
        fx.closed.visible = !st.available;
      }
    }
    this.beams = this.beams.filter((b) => {
      const age = time - b.born;
      (b.line.material as LineBasicMaterial).opacity = Math.max(0, 1 - age / 1.6);
      if (age > 1.6) { this.root.remove(b.line); b.line.geometry.dispose(); return false; }
      return true;
    });
  }
}
