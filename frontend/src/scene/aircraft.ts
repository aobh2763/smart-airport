// Avion de ligne construit en code (pas de modèle téléchargé) : fuselage, ailes en flèche,
// empennages, réacteurs, train, feux de navigation. Nez vers +X, haut +Y, aile droite vers +Z.
import {
  AdditiveBlending, BoxGeometry, CircleGeometry, Color, CylinderGeometry, ExtrudeGeometry, Group, Mesh,
  MeshBasicMaterial, MeshStandardMaterial, Shape, SphereGeometry, Sprite, SpriteMaterial, Texture,
} from "three";
import type { AircraftModel } from "../types";
import { mergeChildren } from "./merge";

interface Dims { L: number; r: number; span: number; cr: number; ct: number; sweep: number; finH: number; stab: number; rE: number }
export const DIMS: Record<AircraftModel, Dims> = {
  small: { L: 30, r: 1.55, span: 28, cr: 5.2, ct: 1.4, sweep: 6, finH: 6.5, stab: 10, rE: 0.9 },
  medium: { L: 40, r: 2.0, span: 36, cr: 7, ct: 1.7, sweep: 8.5, finH: 8.5, stab: 13, rE: 1.15 },
  large: { L: 58, r: 2.9, span: 52, cr: 10, ct: 2.4, sweep: 13, finH: 12, stab: 19, rE: 1.6 },
};

// Couleurs de queue inspirées de livrées réelles (compagnies fictives)
const LIVERIES = ["#b3261e", "#1d3f6e", "#1f6f5c", "#c46b12", "#2b2d31", "#7a1f2b"];

const white = new MeshStandardMaterial({ color: "#f1f0eb", roughness: 0.45, metalness: 0.1 });
const wingMat = new MeshStandardMaterial({ color: "#c3c6ca", roughness: 0.55, metalness: 0.25 });
const darkMat = new MeshStandardMaterial({ color: "#1d2126", roughness: 0.3, metalness: 0.3 });
const engineMat = new MeshStandardMaterial({ color: "#d3d5d7", roughness: 0.4, metalness: 0.35 });
const tyreMat = new MeshStandardMaterial({ color: "#1b1b1c", roughness: 0.9 });
const strutMat = new MeshStandardMaterial({ color: "#9ea1a4", roughness: 0.5, metalness: 0.6 });
const liveryMats = LIVERIES.map((c) => new MeshStandardMaterial({ color: c, roughness: 0.5, metalness: 0.1 }));

function planform(xRootLE: number, cr: number, ct: number, sweep: number, span: number): Shape {
  const s = new Shape();
  const h = span / 2;
  s.moveTo(xRootLE, 0);
  s.lineTo(xRootLE - sweep, h);
  s.lineTo(xRootLE - sweep - ct, h);
  s.lineTo(xRootLE - cr, 0);
  s.lineTo(xRootLE - sweep - ct, -h);
  s.lineTo(xRootLE - sweep, -h);
  s.closePath();
  return s;
}

function flat(shape: Shape, thick: number, material: MeshStandardMaterial): Mesh {
  const g = new ExtrudeGeometry(shape, { depth: thick, bevelEnabled: false });
  g.rotateX(-Math.PI / 2);       // plan (x, y) -> plan horizontal (x, -z), épaisseur vers +Y
  const m = new Mesh(g, material);
  m.castShadow = true;
  return m;
}

export interface AircraftView {
  group: Group;            // position / cap
  body: Group;             // tangage
  gear: Group;
  dims: Dims;
  beacons: Sprite[];
  strobes: Sprite[];
  nav: Sprite[];
  landing: Sprite;
}

export function buildAircraft(model: AircraftModel, liveryKey: string, glow: Texture): AircraftView {
  const d = DIMS[model];
  const group = new Group();
  const body = new Group();
  group.add(body);
  const livery = liveryMats[Math.abs([...liveryKey].reduce((a, c) => a * 31 + c.charCodeAt(0), 7)) % liveryMats.length];
  const yC = d.r + 1.6 * (d.L / 40);
  body.position.y = yC;

  const Lb = d.L * 0.7, x0 = d.L * 0.02, noseLen = d.L * 0.12, tailLen = d.L * 0.17;
  const fus = new Mesh(new CylinderGeometry(d.r, d.r, Lb, 24).rotateZ(Math.PI / 2), white);
  fus.position.x = x0;
  const nose = new Mesh(new SphereGeometry(d.r, 24, 14), white);
  nose.scale.set(noseLen / d.r, 1, 1);
  nose.position.x = x0 + Lb / 2;
  const tail = new Mesh(new CylinderGeometry(d.r * 0.22, d.r, tailLen, 24).rotateZ(Math.PI / 2), white);
  tail.position.set(x0 - Lb / 2 - tailLen / 2, d.r * 0.22, 0);
  const cheat = new Mesh(new BoxGeometry(Lb * 0.98, d.r * 0.16, d.r * 2 + 0.06), livery);
  cheat.position.set(x0, -d.r * 0.08, 0);
  const windows = new Mesh(new BoxGeometry(Lb * 0.86, d.r * 0.12, d.r * 2 + 0.04), darkMat);
  windows.position.set(x0 + Lb * 0.02, d.r * 0.3, 0);
  const cockpit = new Mesh(new BoxGeometry(noseLen * 0.32, d.r * 0.24, d.r * 1.35), darkMat);
  cockpit.position.set(x0 + Lb / 2 + noseLen * 0.38, d.r * 0.42, 0);
  for (const m of [fus, nose, tail, cheat]) m.castShadow = true;
  body.add(fus, nose, tail, cheat, windows, cockpit);

  // ailes basses en flèche
  const xw = x0 + d.L * 0.12;
  const wing = flat(planform(xw, d.cr, d.ct, d.sweep, d.span), 0.45 * (d.L / 40), wingMat);
  wing.position.y = -d.r * 0.55;
  const stab = flat(planform(x0 - Lb / 2 - tailLen * 0.35, d.cr * 0.42, d.ct * 0.8, d.sweep * 0.55, d.stab), 0.3, wingMat);
  stab.position.y = d.r * 0.3;
  body.add(wing, stab);

  // dérive aux couleurs de la compagnie
  const fs = new Shape();
  const xf = x0 - Lb / 2 + d.cr * 0.15, crF = d.cr * 0.8, ctF = d.cr * 0.38, sweepF = d.finH * 0.85, y0 = d.r * 0.55;
  fs.moveTo(xf, y0); fs.lineTo(xf - sweepF, y0 + d.finH); fs.lineTo(xf - sweepF - ctF, y0 + d.finH); fs.lineTo(xf - crF, y0); fs.closePath();
  const fin = new Mesh(new ExtrudeGeometry(fs, { depth: 0.45, bevelEnabled: false }).translate(0, 0, -0.225), livery);
  fin.castShadow = true;
  body.add(fin);

  // réacteurs sous voilure
  for (const side of [-1, 1]) {
    const zE = side * d.span * 0.17;
    const lenE = d.rE * 3.4;
    const sweepAt = d.sweep * 0.34;
    const nac = new Mesh(new CylinderGeometry(d.rE * 0.78, d.rE, lenE, 18).rotateZ(Math.PI / 2), engineMat);
    nac.position.set(xw - sweepAt + lenE * 0.35, -d.r * 0.55 - d.rE * 0.95, zE);
    nac.castShadow = true;
    const intake = new Mesh(new CircleGeometry(d.rE * 0.86, 18).rotateY(Math.PI / 2), darkMat);
    intake.position.set(nac.position.x + lenE / 2 + 0.02, nac.position.y, zE);
    const pylon = new Mesh(new BoxGeometry(lenE * 0.6, d.rE * 0.7, 0.25), wingMat);
    pylon.position.set(nac.position.x - lenE * 0.1, -d.r * 0.55 - d.rE * 0.25, zE);
    body.add(nac, intake, pylon);
  }

  // train d'atterrissage
  const gear = new Group();
  const legH = yC - d.r;
  const wheel = (x: number, z: number) => {
    const leg = new Mesh(new CylinderGeometry(0.12, 0.12, legH, 6), strutMat);
    leg.position.set(x, -d.r - legH / 2 + 0.2, z);
    const tyre = new Mesh(new CylinderGeometry(0.55 * (d.L / 40), 0.55 * (d.L / 40), 0.5, 12).rotateX(Math.PI / 2), tyreMat);
    tyre.position.set(x, -yC + 0.55 * (d.L / 40), z);
    gear.add(leg, tyre);
  };
  wheel(x0 + Lb / 2 - d.L * 0.04, 0);
  for (const s of [-1, 1]) wheel(xw - d.cr * 0.55, s * d.r * 1.1);
  body.add(gear);

  // feux : navigation (rouge à gauche, vert à droite, blanc en queue), anticollision, éclats, phare
  const sprite = (color: string, size: number) => {
    const s = new Sprite(new SpriteMaterial({ map: glow, color: new Color(color), blending: AdditiveBlending, depthWrite: false, transparent: true }));
    s.scale.setScalar(size);
    return s;
  };
  const tipX = xw - d.sweep - d.ct * 0.3, tipY = -d.r * 0.55 + 0.4;
  const left = sprite("#ff2a22", 2.6); left.position.set(tipX, tipY, -d.span / 2);
  const right = sprite("#33ff77", 2.6); right.position.set(tipX, tipY, d.span / 2);
  const tailL = sprite("#ffffff", 2.2); tailL.position.set(x0 - Lb / 2 - tailLen, d.r * 0.3, 0);
  const beaconTop = sprite("#ff3018", 3.2); beaconTop.position.set(x0, d.r + 0.25, 0);
  const beaconBot = sprite("#ff3018", 3.2); beaconBot.position.set(x0 - d.L * 0.05, -d.r - 0.2, 0);
  const strobeL = sprite("#ffffff", 4.5); strobeL.position.copy(left.position);
  const strobeR = sprite("#ffffff", 4.5); strobeR.position.copy(right.position);
  const landing = sprite("#fff6e0", 7); landing.position.set(x0 + Lb / 2 - d.L * 0.03, -d.r - 0.5, 0);
  body.add(left, right, tailL, beaconTop, beaconBot, strobeL, strobeR, landing);
  for (const m of [left, right, tailL]) { const f = new Mesh(new SphereGeometry(0.18, 6, 4), new MeshBasicMaterial({ color: (m.material as SpriteMaterial).color })); f.position.copy(m.position); body.add(f); }

  mergeChildren(body);
  mergeChildren(gear);
  return { group, body, gear, dims: d, beacons: [beaconTop, beaconBot], strobes: [strobeL, strobeR], nav: [left, right, tailL], landing };
}
