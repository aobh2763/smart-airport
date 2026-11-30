// Véhicules d'assistance au sol, modélisés en code avec des proportions réelles.
// Nez vers +X, droite vers +Z. Les roues tournent avec la vitesse, certaines pièces s'animent :
// nacelle du camion catering, tuyau du camion-citerne, chariots du tracteur à bagages.
import {
  AdditiveBlending, BoxGeometry, CatmullRomCurve3, Color, CylinderGeometry, Group, Mesh, MeshBasicMaterial,
  MeshStandardMaterial, Sprite, SpriteMaterial, Texture, TubeGeometry, Vector3,
} from "three";
import type { VehicleType } from "../types";
import { flatten, mergeChildren } from "./merge";

/** Couleur dominante de chaque type, reprise dans l'interface (légende, fiches). */
export const VEHICLE_COLOR: Record<VehicleType, string> = {
  fuel: "#b8322a",        // camion-citerne : cabine rouge, citerne blanche
  baggage: "#2f6fa8",     // tracteur à bagages bleu + chariots
  catering: "#3d7a4e",    // camion à nacelle : cabine verte, caisson blanc
  cleaning: "#2a8f86",    // fourgon blanc à bande sarcelle
  maintenance: "#d9642b", // fourgon blanc à bande orange
  tractor: "#4a5866",     // tracteur de repoussage gris ardoise
};
export const VEHICLE_LABEL: Record<VehicleType, string> = {
  fuel: "Camion-citerne", baggage: "Tracteur à bagages", catering: "Camion catering", cleaning: "Fourgon de nettoyage",
  maintenance: "Fourgon de maintenance", tractor: "Tracteur de repoussage",
};
export const VEHICLE_SHORT: Record<VehicleType, string> = {
  fuel: "Carburant", baggage: "Bagages", catering: "Catering", cleaning: "Nettoyage", maintenance: "Maintenance", tractor: "Repoussage",
};

const std = (color: string, rough = 0.55, metal = 0.12) => new MeshStandardMaterial({ color, roughness: rough, metalness: metal });
const M = {
  chassis: std("#25272a", 0.8), rubber: std("#151617", 0.9), hub: std("#a8acb0", 0.4, 0.6), glass: std("#1b242c", 0.15, 0.6),
  white: std("#ebe9e3", 0.45), steel: std("#b9bdc1", 0.35, 0.7), cart: std("#7d8287", 0.6, 0.4), seat: std("#202225", 0.8),
  stripe: std("#d9dcd8", 0.4), hose: std("#1c1c1c", 0.7),
};
export const brokenMat = std("#6a6c6e", 0.9);
const BAG_COLORS = ["#2b3a55", "#1f1f22", "#7a2b2b", "#4b5563", "#8a6d3b", "#2f5d50", "#5b3a66"].map((c) => std(c, 0.7));

function bx(w: number, h: number, d: number, m: MeshStandardMaterial, x: number, y: number, z = 0, shadow = true): Mesh {
  const b = new Mesh(new BoxGeometry(w, h, d), m);
  b.position.set(x, y, z);
  b.castShadow = shadow;
  b.receiveShadow = true;
  return b;
}
function wheel(r: number, w: number, x: number, z: number): Group {
  const g = new Group();
  const tyre = new Mesh(new CylinderGeometry(r, r, w, 12).rotateX(Math.PI / 2), M.rubber);
  const hub = new Mesh(new CylinderGeometry(r * 0.5, r * 0.5, w + 0.02, 8).rotateX(Math.PI / 2), M.hub);
  g.add(tyre, hub);
  g.position.set(x, r, z);
  return g;
}
function sprite(glow: Texture, color: string, s: number): Sprite {
  const sp = new Sprite(new SpriteMaterial({ map: glow, color: new Color(color), blending: AdditiveBlending, depthWrite: false, transparent: true }));
  sp.scale.setScalar(s);
  return sp;
}

export interface Cart { group: Group; len: number }
export interface VehicleView {
  group: Group;
  paint: Mesh[];               // pièces de couleur (grises en panne)
  wheels: Group[];
  wheelR: number;
  beacon: Sprite;
  heads: Sprite[];
  tails: Sprite[];
  reverse: Sprite[];
  type: VehicleType;
  length: number;
  lift?: { box: Group; arms: Mesh[]; platform: Mesh; h: number };
  hose?: Mesh;
  carts?: Cart[];              // chariots remorqués (objets indépendants, suivent l'attelage)
  hitchBack: number;           // distance du centre au point d'attelage arrière
}

export function buildVehicle(type: VehicleType, glow: Texture): VehicleView {
  const g = new Group();
  const paint: Mesh[] = [];
  const wheels: Group[] = [];
  const col = std(VEHICLE_COLOR[type], 0.5);
  let L = 6, Wd = 2.3, roof = 2.6, wr = 0.48;
  const v: Partial<VehicleView> = {};
  const addWheels = (xs: number[], z: number, r = wr, w = 0.4) => { for (const x of xs) for (const s of [-1, 1]) { const wh = wheel(r, w, x, s * z); wheels.push(wh); g.add(wh); } };
  const cabin = (x: number, len: number, h: number, y0: number, w: number, m: MeshStandardMaterial) => {
    const c = bx(len, h, w, m, x, y0 + h / 2);
    paint.push(c);
    g.add(c);
    g.add(bx(0.06, h * 0.42, w - 0.25, M.glass, x + len / 2 + 0.02, y0 + h * 0.68, 0, false));               // pare-brise
    for (const s of [-1, 1]) g.add(bx(len * 0.6, h * 0.36, 0.05, M.glass, x + len * 0.12, y0 + h * 0.68, s * (w / 2 + 0.01), false));
  };

  switch (type) {
    case "fuel": {
      L = 9.6; Wd = 2.5; wr = 0.52;
      g.add(bx(9.2, 0.45, 2.1, M.chassis, 0, 0.95));
      cabin(3.6, 2.3, 2.3, 1.0, 2.5, col);
      const tank = new Mesh(new CylinderGeometry(1.2, 1.2, 5.8, 20).rotateZ(Math.PI / 2), M.white);
      tank.scale.z = 1.04;
      tank.position.set(-1.0, 2.35, 0);
      tank.castShadow = true;
      g.add(tank);
      for (const x of [-3.95, 1.95]) { const cap = new Mesh(new CylinderGeometry(1.15, 1.15, 0.12, 20).rotateZ(Math.PI / 2), M.steel); cap.position.set(x, 2.35, 0); g.add(cap); }
      g.add(bx(5.7, 0.18, 2.52, col, -1.0, 1.75));                                                          // bande rouge sur la citerne
      const reel = new Mesh(new CylinderGeometry(0.55, 0.55, 1.6, 14).rotateX(Math.PI / 2), M.steel);
      reel.position.set(-4.3, 1.6, 0);
      g.add(reel);
      g.add(bx(0.6, 0.15, 2.2, M.steel, -2, 3.6));                                                          // passerelle sur la citerne
      addWheels([3.3, -1.6, -3.2], 1.12);
      roof = 3.3;
      const curve = new CatmullRomCurve3([new Vector3(-4.3, 1.6, 0.9), new Vector3(-2.5, 0.4, 2.6), new Vector3(1.5, 1.2, 4.5), new Vector3(4.0, 2.7, 5.2)]);
      v.hose = new Mesh(new TubeGeometry(curve, 24, 0.07, 6), M.hose);
      v.hose.visible = false;
      g.add(v.hose);
      break;
    }
    case "catering": {
      L = 8.6; Wd = 2.5;
      g.add(bx(8.2, 0.45, 2.2, M.chassis, 0, 0.95));
      cabin(3.2, 2.0, 2.2, 1.0, 2.45, col);
      const lift = new Group();
      const boxBody = bx(5.4, 2.7, 2.5, M.white, 0, 1.35);
      lift.add(boxBody);
      const stripe = bx(5.42, 0.35, 2.52, col, 0, 0.55);
      paint.push(stripe);
      lift.add(stripe);
      const platform = bx(0.1, 0.12, 2.3, M.steel, 2.75, 0.06);
      lift.add(platform);
      lift.position.set(-1.2, 1.25, 0);
      g.add(lift);
      const arms: Mesh[] = [];
      for (const s of [-1, 1]) for (const k of [-1, 1]) { const a = bx(4.6, 0.14, 0.12, M.steel, -1.2, 1.3, s * 1.0); a.userData.k = k; arms.push(a); g.add(a); }
      addWheels([3.0, -2.4], 1.12);
      roof = 4.2;
      v.lift = { box: lift, arms, platform, h: 0 };
      break;
    }
    case "baggage": {
      L = 3.2; Wd = 1.6; wr = 0.36;
      const body = bx(3.0, 0.75, 1.55, col, 0, 0.75);
      paint.push(body);
      g.add(body, bx(0.7, 0.55, 1.2, M.seat, -0.4, 1.35));
      for (const x of [-0.95, 0.65]) for (const s of [-1, 1]) g.add(bx(0.07, 1.3, 0.07, M.chassis, x, 1.75, s * 0.7));
      g.add(bx(1.8, 0.07, 1.55, col, -0.15, 2.42));
      addWheels([0.95, -0.95], 0.72, wr, 0.3);
      roof = 2.5;
      v.carts = [0, 1, 2].map(() => {
        const cg = new Group();
        cg.add(bx(2.6, 0.18, 1.4, M.cart, 0, 0.62));
        for (const s of [-1, 1]) cg.add(bx(2.6, 0.5, 0.05, M.cart, 0, 0.95, s * 0.68));
        cg.add(bx(0.9, 0.06, 0.06, M.chassis, 1.75, 0.5));                                                 // timon
        for (const x of [0.9, -0.9]) for (const s of [-1, 1]) { const wh = wheel(0.25, 0.18, x, s * 0.6); cg.add(wh); }
        for (let b = 0; b < 4; b++) {
          const bag = bx(0.55 + (b % 2) * 0.1, 0.38 + (b % 3) * 0.08, 0.38, BAG_COLORS[(b * 3 + cg.id) % BAG_COLORS.length], -0.9 + b * 0.6, 0.92, ((b % 2) - 0.5) * 0.5);
          cg.add(bag);
        }
        return { group: cg, len: 2.6 };
      });
      break;
    }
    case "cleaning": {
      L = 5.6; Wd = 2.1;
      const body = bx(5.4, 2.2, 2.1, M.white, 0, 1.55);
      g.add(body);
      const band = bx(5.42, 0.4, 2.12, col, 0, 1.0);
      paint.push(band);
      g.add(band, bx(0.06, 0.85, 1.85, M.glass, 2.72, 2.05, 0, false));
      for (const s of [-1, 1]) g.add(bx(1.2, 0.7, 0.04, M.glass, 1.9, 2.1, s * 1.06, false));
      g.add(bx(1.4, 0.05, 2.0, M.chassis, -0.3, 2.68));
      addWheels([1.8, -1.8], 0.92);
      roof = 2.75;
      break;
    }
    case "maintenance": {
      L = 5.4; Wd = 2.1;
      g.add(bx(5.2, 2.0, 2.1, M.white, 0, 1.45));
      const band = bx(5.22, 0.5, 2.12, col, 0, 1.1);
      paint.push(band);
      g.add(band, bx(0.06, 0.8, 1.85, M.glass, 2.62, 1.95, 0, false));
      for (const s of [-1, 1]) g.add(bx(1.1, 0.65, 0.04, M.glass, 1.85, 1.95, s * 1.06, false));
      for (const s of [-1, 1]) g.add(bx(3.6, 0.08, 0.08, M.steel, -0.4, 2.62, s * 0.55));                    // échelle sur le toit
      for (let k = 0; k < 7; k++) g.add(bx(0.06, 0.06, 1.1, M.steel, -2.1 + k * 0.55, 2.62));
      addWheels([1.7, -1.7], 0.92);
      roof = 2.75;
      break;
    }
    case "tractor": {
      L = 6.4; Wd = 3.0; wr = 0.55;
      const body = bx(6.2, 1.05, 3.0, col, 0, 1.0);
      paint.push(body);
      g.add(body);
      for (const s of [-1, 1]) g.add(bx(6.22, 0.12, 3.02, M.stripe, 0, 0.62 + (s > 0 ? 0.7 : 0)));
      g.add(bx(1.3, 1.0, 1.1, M.glass, -2.3, 2.0, -0.85));
      g.add(bx(1.4, 0.08, 1.2, col, -2.3, 2.55, -0.85));
      g.add(bx(1.1, 0.25, 1.6, M.chassis, 2.6, 0.5));                                                       // berceau de la roue avant de l'avion
      addWheels([2.0, -2.0], 1.35, wr, 0.5);
      roof = 2.7;
      break;
    }
  }
  for (const p of paint) if (!p.parent) g.add(p);
  // fusion des pièces fixes : les pièces peintes (qui virent au gris en panne) forment un seul maillage
  flatten(g, (o) => o === v.lift?.box);
  wheels.length = 0;
  const merged = mergeChildren(g, (o) => o === v.hose || (v.lift?.arms.includes(o as Mesh) ?? false));
  const paintMerged = [...new Set(paint.map((p) => merged.get(p.material as MeshStandardMaterial) ?? p))].filter((p) => p.parent === g || p.parent?.parent);
  paint.length = 0;
  paint.push(...paintMerged);
  if (v.lift) mergeChildren(v.lift.box, (o) => o === v.lift!.platform);
  for (const c of v.carts ?? []) { flatten(c.group); mergeChildren(c.group); }

  const beacon = sprite(glow, "#ffa21a", 2.1);
  beacon.position.set(type === "tractor" ? -2.3 : L * 0.3, roof + 0.25, type === "tractor" ? -0.85 : 0);
  const beaconLens = new Mesh(new CylinderGeometry(0.12, 0.12, 0.2, 8), new MeshBasicMaterial({ color: "#ff9a1a" }));
  beaconLens.position.copy(beacon.position).setY(roof + 0.1);
  const heads = [-1, 1].map((s) => { const h = sprite(glow, "#fff2d6", 2.0); h.position.set(L / 2 + 0.05, 1.0, s * (Wd / 2 - 0.3)); return h; });
  const tails = [-1, 1].map((s) => { const h = sprite(glow, "#ff2a1a", 0.9); h.position.set(-L / 2 - 0.05, 1.0, s * (Wd / 2 - 0.25)); return h; });
  const reverse = [-1, 1].map((s) => { const h = sprite(glow, "#ffffff", 1.3); h.position.set(-L / 2 - 0.05, 1.15, s * (Wd / 2 - 0.5)); h.visible = false; return h; });
  g.add(beacon, beaconLens, ...heads, ...tails, ...reverse);

  return { group: g, paint, wheels, wheelR: wr, beacon, heads, tails, reverse, type, length: L, hitchBack: L / 2 + 0.3, ...v } as VehicleView;
}
