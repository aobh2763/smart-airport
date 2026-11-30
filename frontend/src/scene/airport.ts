// Décor statique : herbe, piste, taxiways, aire de trafic, routes de service, terminal, passerelles,
// tour de contrôle, dépôt et hangar, côté ville (dépose minute, parking), mâts d'éclairage, balisage.
// Tout est dérivé du layout (et de geometry.ts), si bien que le décor suit la taille de l'aéroport.
import {
  AdditiveBlending, BoxGeometry, BufferAttribute, BufferGeometry, CanvasTexture, Color, ConeGeometry, CylinderGeometry,
  Group, InstancedMesh, Mesh, MeshBasicMaterial, MeshStandardMaterial, Object3D, PlaneGeometry, PointLight,
  Points, PointsMaterial, RepeatWrapping, Shape, ShapeGeometry, SRGBColorSpace, Texture, Vector3,
} from "three";
import { mergeGeometries } from "three/addons/utils/BufferGeometryUtils.js";
import type { Layout, Snapshot } from "../types";
import { airportGeometry, type AirportGeometry } from "../geometry";

const C = {
  grass: "#6d7848", concrete: "#aaa79e", asphalt: "#3a3b3d", asphaltTaxi: "#444547", road: "#4a4b4d",
  white: "#e8e7e1", yellow: "#d9ad2a", red: "#b3261e", facade: "#cfc9bc", roof: "#8e8a83",
  glass: "#34424c", column: "#b8b2a6", bridge: "#d3d0c8", hangar: "#9aa1a6", tree: "#4f5b34", trunk: "#5a4632",
};
const mat = (color: string, o: Partial<MeshStandardMaterial> = {}) => new MeshStandardMaterial({ color, roughness: 0.95, metalness: 0, ...o });

function canvasTex(w: number, h: number, draw: (g: CanvasRenderingContext2D) => void, repeat?: [number, number]): Texture {
  const c = document.createElement("canvas");
  c.width = w; c.height = h;
  draw(c.getContext("2d")!);
  const t = new CanvasTexture(c);
  t.colorSpace = SRGBColorSpace;
  t.anisotropy = 8;
  if (repeat) { t.wrapS = t.wrapT = RepeatWrapping; t.repeat.set(...repeat); }
  return t;
}

/** Disque lumineux pour le balisage (décroissance de la lumière d'un feu réel). */
export function glowTexture(): Texture {
  return canvasTex(64, 64, (g) => {
    const r = g.createRadialGradient(32, 32, 0, 32, 32, 32);
    r.addColorStop(0, "rgba(255,255,255,1)");
    r.addColorStop(0.18, "rgba(255,255,255,0.85)");
    r.addColorStop(0.45, "rgba(255,255,255,0.18)");
    r.addColorStop(1, "rgba(255,255,255,0)");
    g.fillStyle = r; g.fillRect(0, 0, 64, 64);
  });
}

const W = (x: number, y: number, h = 0) => new Vector3(x, h, -y);

function strip(x1: number, y1: number, x2: number, y2: number, width: number, material: MeshStandardMaterial, h: number): Mesh {
  const len = Math.hypot(x2 - x1, y2 - y1);
  const m = new Mesh(new PlaneGeometry(len, width), material);
  m.rotation.x = -Math.PI / 2;
  m.rotation.z = Math.atan2(y2 - y1, x2 - x1);
  m.position.copy(W((x1 + x2) / 2, (y1 + y2) / 2, h));
  m.receiveShadow = true;
  m.userData.merge = true;
  return m;
}
function dashed(g: Group, x1: number, y1: number, x2: number, y2: number, width: number, m: MeshStandardMaterial, h: number, on = 3, off = 3) {
  const len = Math.hypot(x2 - x1, y2 - y1);
  for (let s = 0; s < len; s += on + off) {
    const a = s / len, b = Math.min(1, (s + on) / len);
    g.add(strip(x1 + (x2 - x1) * a, y1 + (y2 - y1) * a, x1 + (x2 - x1) * b, y1 + (y2 - y1) * b, width, m, h));
  }
}
function rect(x1: number, y1: number, x2: number, y2: number, material: MeshStandardMaterial, h: number, uvScale?: [number, number]): Mesh {
  const s = new Shape([{ x: x1, y: y1 }, { x: x2, y: y1 }, { x: x2, y: y2 }, { x: x1, y: y2 }] as any);
  const g = new ShapeGeometry(s);
  g.rotateX(-Math.PI / 2);
  if (uvScale) {
    const uv = g.getAttribute("uv") as BufferAttribute;
    for (let i = 0; i < uv.count; i++) uv.setXY(i, (uv.getX(i) - x1) / uvScale[0], (uv.getY(i) - y1) / uvScale[1]);
  }
  const m = new Mesh(g, material);
  m.position.y = h;
  m.receiveShadow = true;
  if (!uvScale) m.userData.merge = true;
  return m;
}
function paintedText(text: string, color: string, wPx = 256, hPx = 128, font = "700 78px 'B612', Arial"): Texture {
  return canvasTex(wPx, hPx, (g) => {
    g.fillStyle = color; g.font = font; g.textAlign = "center"; g.textBaseline = "middle";
    g.fillText(text, wPx / 2, hPx / 2 + 4);
  });
}
function box(w: number, h: number, d: number, m: MeshStandardMaterial, x: number, y: number, z: number, shadow = true): Mesh {
  const b = new Mesh(new BoxGeometry(w, h, d), m);
  b.position.set(x, z, -y);
  b.castShadow = shadow; b.receiveShadow = true;
  return b;
}

export interface AirportDecor {
  group: Group;
  geo: AirportGeometry;
  /** Surfaces cliquables des postes (pour la sélection et les outils) */
  standPads: Map<string, Mesh>;
  update(night: number, time: number, snap: Snapshot | null, aircraftLen: (rot: string) => number): void;
}

export function buildAirport(layout: Layout, gateLabels: Record<string, string>): AirportDecor {
  const g = new Group();
  const geo = airportGeometry(layout);
  const glow = glowTexture();
  const T = geo.terminal;

  // ------------------------------------------------ sol
  const grassTex = canvasTex(512, 512, (c) => {
    c.fillStyle = C.grass; c.fillRect(0, 0, 512, 512);
    for (let i = 0; i < 2600; i++) {
      const x = Math.random() * 512, y = Math.random() * 512, r = 4 + Math.random() * 22;
      c.fillStyle = Math.random() < 0.5 ? "rgba(133,127,88,0.10)" : "rgba(70,84,48,0.10)";
      c.beginPath(); c.arc(x, y, r, 0, Math.PI * 2); c.fill();
    }
  }, [40, 40]);
  const ground = new Mesh(new PlaneGeometry(14000, 14000), new MeshStandardMaterial({ map: grassTex, roughness: 1 }));
  ground.rotation.x = -Math.PI / 2;
  ground.receiveShadow = true;
  g.add(ground);

  const slabs = canvasTex(256, 256, (c) => {
    c.fillStyle = C.concrete; c.fillRect(0, 0, 256, 256);
    for (let i = 0; i < 900; i++) { c.fillStyle = `rgba(${Math.random() < 0.5 ? "90,88,82" : "205,202,192"},0.05)`; c.fillRect(Math.random() * 256, Math.random() * 256, 6, 6); }
    c.strokeStyle = "rgba(70,68,63,0.32)"; c.lineWidth = 2;
    for (let k = 0; k <= 256; k += 64) { c.beginPath(); c.moveTo(k, 0); c.lineTo(k, 256); c.stroke(); c.beginPath(); c.moveTo(0, k); c.lineTo(256, k); c.stroke(); }
  }, [1, 1]);
  const A = geo.apron;
  slabs.repeat.set((A.x2 - A.x1) / 30, (A.y2 - A.y1) / 30);
  g.add(rect(A.x1, A.y1, A.x2, A.y2, new MeshStandardMaterial({ map: slabs, roughness: 0.92 }), 0.02, [A.x2 - A.x1, A.y2 - A.y1]));

  const asphalt = mat(C.asphalt, { roughness: 0.88 });
  const taxi = mat(C.asphaltTaxi, { roughness: 0.9 });
  const road = mat(C.road, { roughness: 0.9 });
  const paint = (color: string) => mat(color, { roughness: 0.7, polygonOffset: true, polygonOffsetFactor: -2 });
  const pWhite = paint(C.white), pYellow = paint(C.yellow), pRed = paint(C.red);

  // ------------------------------------------------ piste 09/27
  const { x1, x2, y1: ry } = layout.runway;
  const RX1 = x1 - 40, RX2 = x2 + 40;
  g.add(strip(RX1 - 60, ry, RX2 + 60, ry, 64, mat("#77714f"), 0.01));
  g.add(strip(RX1, ry, RX2, ry, 45, asphalt, 0.03));
  for (let x = RX1 + 70; x < RX2 - 70; x += 50) g.add(strip(x, ry, x + 30, ry, 0.9, pWhite, 0.05));
  for (const s of [-1, 1]) g.add(strip(RX1, ry + s * 21.5, RX2, ry + s * 21.5, 0.9, pWhite, 0.05));
  for (const [xa, dir] of [[RX1, 1], [RX2, -1]] as const) {
    for (let k = 0; k < 8; k++) {
      const off = 3 + k * 2.4;
      for (const s of [-1, 1]) g.add(strip(xa + dir * 6, ry + s * off, xa + dir * 36, ry + s * off, 1.6, pWhite, 0.05));
    }
    for (const s of [-1, 1]) g.add(strip(xa + dir * 300, ry + s * 9, xa + dir * 345, ry + s * 9, 7, pWhite, 0.05));
    for (const off of [150, 450]) for (const s of [-1, 1]) for (const k of [0, 1, 2]) g.add(strip(xa + dir * (off + k * 8), ry + s * 10, xa + dir * (off + k * 8 + 22), ry + s * 10, 1.8, pWhite, 0.05));
    const num = new Mesh(new PlaneGeometry(18, 9), new MeshStandardMaterial({ map: paintedText(dir > 0 ? "09" : "27", C.white), transparent: true, roughness: 0.8, polygonOffset: true, polygonOffsetFactor: -2 }));
    num.rotation.x = -Math.PI / 2;
    num.rotation.z = dir > 0 ? -Math.PI / 2 : Math.PI / 2;
    num.position.copy(W(xa + dir * 58, ry, 0.06));
    g.add(num);
  }

  // ------------------------------------------------ taxiways (parallèle, liaisons, sortie rapide, entrée de piste)
  const taxiways: [number, number, number, number][] = [];
  const addTaxi = (a: number, b: number, c: number, d: number, w = 23) => {
    taxiways.push([a, b, c, d]);
    g.add(strip(a, b, c, d, w, taxi, 0.025));
    g.add(strip(a, b, c, d, 0.35, pYellow, 0.06));
  };
  addTaxi(geo.runwayEntry[0][0] - 10, geo.parallelY, geo.runwayExit[1][0] + 20, geo.parallelY);
  for (const cx of geo.connectors) addTaxi(cx, geo.taxilaneY + 22, cx, geo.parallelY);
  addTaxi(geo.runwayExit[0][0], ry, geo.runwayExit[1][0], geo.runwayExit[1][1]);
  addTaxi(geo.runwayEntry[0][0], geo.runwayEntry[0][1], geo.runwayEntry[1][0], ry - 45);
  addTaxi(geo.runwayEntry[1][0], ry - 45, geo.runwayEntry[1][0], ry);
  for (const [hx, hy] of [[geo.runwayEntry[1][0], ry - 40]] as const)
    for (let j = 0; j < 4; j++) {
      const yy = hy - j * 0.9;
      if (j < 2) g.add(strip(hx - 11, yy, hx + 11, yy, 0.3, pYellow, 0.065));
      else dashed(g, hx - 11, yy, hx + 11, yy, 0.3, pYellow, 0.065, 1.2, 1);
    }

  // ------------------------------------------------ aire de trafic : voie avions, postes, voies de service
  g.add(strip(A.x1, geo.taxilaneY, A.x2, geo.taxilaneY, 0.35, pYellow, 0.06));
  for (const [id, s] of Object.entries(layout.stands)) {
    g.add(strip(s.x, geo.taxilaneY, s.x, -24, 0.3, pYellow, 0.06));
    g.add(strip(s.x - 2.5, -26, s.x + 2.5, -26, 0.6, pYellow, 0.06));
    for (const [a, b, c2, d] of [[-30, -33, 30, -33], [30, -33, 30, 38], [30, 38, -30, 38], [-30, 38, -30, -33]] as const)
      dashed(g, s.x + a, b, s.x + c2, d, 0.3, pRed, 0.06, 2.5, 2);
    const t = new Mesh(new PlaneGeometry(12, 6), new MeshStandardMaterial({ map: paintedText(gateLabels[id] ?? id, C.yellow), transparent: true, roughness: 0.8, polygonOffset: true, polygonOffsetFactor: -2 }));
    t.rotation.x = -Math.PI / 2;
    t.rotation.z = Math.PI;
    t.position.copy(W(s.x, 48, 0.07));
    g.add(t);
  }
  for (let i = 0; i <= geo.standXs.length; i++) {
    const cx = i === 0 ? geo.standXs[0] - geo.interLaneDx : geo.standXs[i - 1] + geo.interLaneDx;
    for (const s of [-1, 1]) dashed(g, cx + s * 3.2, -36, cx + s * 3.2, 80, 0.25, pWhite, 0.06, 2, 2);
  }
  g.add(strip(geo.roadX1, geo.serviceRoadY, geo.depot.x + geo.depot.w / 2, geo.serviceRoadY, 11, road, 0.03));
  dashed(g, geo.roadX1, geo.serviceRoadY, geo.roadX2, geo.serviceRoadY, 0.25, pWhite, 0.065, 4, 4);
  for (const s of [-1, 1]) g.add(strip(geo.roadX1, geo.serviceRoadY + s * 5.3, geo.roadX2, geo.serviceRoadY + s * 5.3, 0.25, pWhite, 0.065));

  // ------------------------------------------------ dépôt des véhicules + hangar de maintenance
  const D = geo.depot;
  g.add(rect(D.x - D.w / 2, D.y - D.d / 2, D.x + D.w / 2, D.y + D.d / 2, asphalt, 0.025));
  for (let row = 0; row < 2; row++) {
    const yy = D.y - 6 - row * 16;
    for (let k = 0; k <= 10; k++) g.add(strip(D.x - 53.25 + k * 10.5, yy - 5, D.x - 53.25 + k * 10.5, yy + 5, 0.2, pWhite, 0.065));
  }
  const hangarMat = mat(C.hangar, { metalness: 0.35, roughness: 0.6 });
  const hangar = new Group();
  const hb = new Mesh(new BoxGeometry(70, 16, 60), hangarMat);
  hb.position.y = 8; hb.castShadow = hb.receiveShadow = true;
  const vault = new Mesh(new CylinderGeometry(35, 35, 60, 24, 1, false, -Math.PI / 2, Math.PI).rotateX(Math.PI / 2), hangarMat);
  vault.scale.set(1, 0.3, 1);
  vault.position.set(0, 16, 0);
  vault.castShadow = true;
  const door = new Mesh(new PlaneGeometry(56, 14), mat("#5d6366", { metalness: 0.5 }));
  door.position.set(0, 7, 30.05);
  hangar.add(hb, vault, door);
  hangar.position.copy(W(D.x + D.w / 2 + 55, D.y - 5));
  hangar.rotation.y = Math.PI / 2;
  g.add(hangar);

  // ------------------------------------------------ terminal vitré : façades en mur-rideau, intérieur visible
  const tw = T.x2 - T.x1, td = T.yFront - T.yBack, cx = (T.x1 + T.x2) / 2, cy = (T.yFront + T.yBack) / 2;
  const LV = 6.2;                                                     // niveau des salles d'embarquement
  const concrete = mat(C.facade, { roughness: 0.85 });
  const floorMat = mat("#cdc8bd", { roughness: 0.55 });
  const interior = new Group();
  // sols, dalle intermédiaire, toiture, pignons
  interior.add(box(tw - 1, 0.3, td - 1, floorMat, cx, cy, 0.15, false));
  interior.add(box(tw - 1, 0.5, td - 1, floorMat, cx, cy, LV - 0.25));
  interior.add(box(tw + 8, 1.2, td + 8, mat(C.roof, { roughness: 0.7, metalness: 0.2 }), cx, cy, T.h + 0.6));
  interior.add(box(tw, 0.6, td, concrete, cx, cy, T.h - 0.3));
  for (const x of [T.x1 + 0.6, T.x2 - 0.6]) interior.add(box(1.2, T.h, td, concrete, x, cy, T.h / 2));
  // noyaux de circulation (escaliers, ascenseurs) tous les 150 m
  for (let x = T.x1 + 75; x < T.x2 - 40; x += 150) interior.add(box(12, T.h - 0.6, 10, concrete, x, cy, (T.h - 0.6) / 2));
  // banques d'enregistrement au rez-de-chaussée, côté ville
  const counterMat = mat("#5a6b63", { roughness: 0.5 });
  for (let x = T.x1 + 20; x < T.x2 - 20; x += 24) if (Math.abs(((x - T.x1 - 75) % 150 + 150) % 150) > 14) interior.add(box(14, 1.1, 1.4, counterMat, x, T.yBack + 9, 0.85));
  // commerces au rez-de-chaussée, côté pistes
  const shopMat = mat("#8a7e6c", { roughness: 0.7 });
  for (let x = T.x1 + 40; x < T.x2 - 40; x += 90) interior.add(box(18, 4.5, 6, shopMat, x, T.yFront - 6, 2.4));
  g.add(interior);
  // poteaux intérieurs
  const colGeo = new CylinderGeometry(0.45, 0.45, T.h, 10);
  const nCols = Math.floor(tw / 15) * 2;
  const cols = new InstancedMesh(colGeo, mat("#bdb7aa"), nCols);
  const o2 = new Object3D();
  let ci = 0;
  for (let x = T.x1 + 7.5; x < T.x2 - 5 && ci < nCols - 1; x += 15) for (const y of [T.yFront - 12, T.yBack + 12]) {
    o2.position.set(x, T.h / 2, -y); o2.updateMatrix(); cols.setMatrixAt(ci++, o2.matrix);
  }
  cols.count = ci;
  g.add(cols);
  // rangées de sièges des salles d'embarquement (étage, côté pistes)
  const seatGeo = new BoxGeometry(2.4, 0.45, 0.55);
  const seatSpots: [number, number][] = [];
  for (const sx of geo.standXs) for (let r = 0; r < 4; r++) for (let k = -2; k <= 2; k++) seatSpots.push([sx + k * 3.2, T.yFront - 5 - r * 1.6]);
  const seats = new InstancedMesh(seatGeo, mat("#2f4a40", { roughness: 0.6 }), seatSpots.length);
  seatSpots.forEach(([x, y], i) => { o2.position.set(x, LV + 0.45, -y); o2.updateMatrix(); seats.setMatrixAt(i, o2.matrix); });
  g.add(seats);
  // éclairage intérieur : panneaux lumineux sous les dalles (plus visibles la nuit)
  const ceilingMat = new MeshStandardMaterial({ color: "#f4eedf", emissive: new Color("#ffe9c4"), emissiveIntensity: 0.35, roughness: 0.6 });
  for (const lvl of [LV - 0.52, T.h - 0.62]) {
    const nLamp = Math.floor(tw / 12);
    const lamps = new InstancedMesh(new BoxGeometry(6, 0.06, 2.2), ceilingMat, nLamp * 2);
    let li = 0;
    for (let k = 0; k < nLamp; k++) for (const y of [T.yFront - 8, T.yBack + 10]) { o2.position.set(T.x1 + 6 + k * 12, lvl, -y); o2.updateMatrix(); lamps.setMatrixAt(li++, o2.matrix); }
    g.add(lamps);
  }
  // murs-rideaux : verre teinté vert-gris, transparent, avec meneaux et traverses en aluminium
  const glassMat = new MeshStandardMaterial({ color: "#5f8277", transparent: true, opacity: 0.34, roughness: 0.04, metalness: 0.65, depthWrite: false });
  for (const [yy, rotY] of [[T.yFront, Math.PI], [T.yBack, 0]] as const) {
    const f = new Mesh(new PlaneGeometry(tw - 1.2, T.h - 0.6), glassMat);
    f.rotation.y = rotY;
    f.position.copy(W(cx, yy, (T.h - 0.6) / 2));
    f.renderOrder = 5;
    g.add(f);
  }
  const alu = mat("#7c8580", { roughness: 0.35, metalness: 0.7 });
  const nMul = Math.floor(tw / 3) * 2;
  const mullions = new InstancedMesh(new BoxGeometry(0.14, T.h - 0.6, 0.22), alu, nMul);
  let mi = 0;
  for (let x = T.x1 + 1.5; x < T.x2 - 1 && mi < nMul - 1; x += 3) for (const y of [T.yFront, T.yBack]) { o2.position.set(x, (T.h - 0.6) / 2, -y); o2.updateMatrix(); mullions.setMatrixAt(mi++, o2.matrix); }
  mullions.count = mi;
  g.add(mullions);
  for (const y of [T.yFront, T.yBack]) for (const z of [0.4, LV, LV + 5.2, T.h - 0.7]) g.add(box(tw - 1.2, z === LV ? 0.55 : 0.18, 0.26, alu, cx, y, z, false));
  // auvent côté ville
  g.add(box(tw - 30, 0.6, 12, mat("#d9d6ce", { metalness: 0.3, roughness: 0.5 }), cx, T.yBack - 6, 6.5));
  for (let x = T.x1 + 25; x < T.x2 - 20; x += 30) g.add(box(0.5, 6.5, 0.5, mat(C.column), x, T.yBack - 11.5, 3.25));
  for (const [id, s] of Object.entries(layout.stands)) {
    const sign = new Mesh(new PlaneGeometry(8, 3.2), new MeshBasicMaterial({
      map: canvasTex(256, 102, (c) => {
        c.fillStyle = "#18221d"; c.fillRect(0, 0, 256, 102);
        c.fillStyle = "#e6ede8"; c.font = "700 56px 'B612', Arial"; c.textAlign = "center"; c.textBaseline = "middle";
        c.fillText(gateLabels[id] ?? id, 128, 54);
      }),
    }));
    sign.rotation.y = Math.PI;
    sign.position.copy(W(s.x + 12, T.yFront - 0.4, T.h - 2.0));
    g.add(sign);
  }

  // ------------------------------------------------ passerelles télescopiques
  interface Bridge { tunnel: Mesh; leg: Mesh; root: Vector3; ext: number; stand: string }
  const bridges: Bridge[] = [];
  const bridgeMat = mat(C.bridge, { roughness: 0.6, metalness: 0.25 });
  const bridgeGlass = new MeshStandardMaterial({ color: "#2f403a", roughness: 0.08, metalness: 0.7, emissive: new Color("#ffe2b0"), emissiveIntensity: 0 });
  for (const [id, s] of Object.entries(layout.stands)) {
    const root = W(s.x + 10, T.yFront + 2.6, 0);
    const rot = new Mesh(new CylinderGeometry(2.6, 2.6, 4.2, 16), bridgeMat);
    rot.position.set(root.x, 6.6, root.z);
    rot.castShadow = true;
    const stem = new Mesh(new CylinderGeometry(0.6, 0.6, 4.5, 8), mat("#6a6d70"));
    stem.position.set(root.x, 2.25, root.z);
    const tunnel = new Mesh(new BoxGeometry(1, 3.1, 3.2), bridgeMat);
    tunnel.castShadow = true;
    const band = new Mesh(new BoxGeometry(1, 1.0, 3.26), bridgeGlass);
    band.position.y = 0.35;
    tunnel.add(band);
    const leg = new Mesh(new BoxGeometry(0.7, 1, 0.7), mat("#5f6265", { metalness: 0.4 }));
    g.add(rot, stem, tunnel, leg);
    bridges.push({ tunnel, leg, root, ext: 0, stand: id });
  }

  // ------------------------------------------------ tour de contrôle
  const tower = new Group();
  const shaft = new Mesh(new CylinderGeometry(3.6, 4.8, 52, 20), mat("#cfc9bc"));
  shaft.position.y = 26;
  const cab = new Mesh(new CylinderGeometry(8.5, 6.8, 6, 20), new MeshStandardMaterial({ color: "#2c3a44", roughness: 0.2, metalness: 0.6, emissive: new Color("#9fd0e0"), emissiveIntensity: 0 }));
  cab.position.y = 55;
  const cabRoof = new Mesh(new CylinderGeometry(9.2, 9.2, 1.4, 20), mat(C.roof));
  cabRoof.position.y = 58.8;
  for (const m of [shaft, cab, cabRoof]) m.castShadow = true;
  tower.add(shaft, cab, cabRoof);
  const towerPos = W(T.x1 - 70, -70);
  tower.position.copy(towerPos);
  g.add(tower);

  // ------------------------------------------------ côté ville : dépose minute, trottoir, parking
  g.add(rect(T.x1 - 40, T.yBack - 14, T.x2 + 40, T.yBack - 2, mat("#b7b3aa"), 0.04));
  g.add(strip(T.x1 - 60, geo.curbY, T.x2 + 60, geo.curbY, 12, road, 0.03));
  dashed(g, T.x1 - 60, geo.curbY, T.x2 + 60, geo.curbY, 0.25, pWhite, 0.065, 4, 4);
  const P = geo.parking;
  const bays = canvasTex(128, 128, (c) => {
    c.fillStyle = "#3f4042"; c.fillRect(0, 0, 128, 128);
    c.fillStyle = "rgba(232,231,225,0.85)";
    for (let k = 0; k < 128; k += 21) c.fillRect(k, 0, 1.6, 52);
    for (let k = 0; k < 128; k += 21) c.fillRect(k, 76, 1.6, 52);
  }, [1, 1]);
  bays.repeat.set((P.x2 - P.x1) / 13, (P.y1 - P.y2) / 34);
  g.add(rect(P.x1, P.y2, P.x2, P.y1, new MeshStandardMaterial({ map: bays, roughness: 0.9 }), 0.025, [P.x2 - P.x1, P.y1 - P.y2]));
  for (const x of [P.x1 - 8, P.x2 + 8]) g.add(strip(x, geo.curbY, x, P.y2, 9, road, 0.028));

  // ------------------------------------------------ arbres et bâtiments au loin
  const far = mat("#b7b1a4");
  for (const [x, y, w, d, h] of [[-1000, -160, 120, 60, 20], [900, -210, 140, 70, 24], [-1250, -60, 70, 50, 15], [1150, 60, 90, 60, 18], [-380, -420, 90, 40, 12], [420, -440, 110, 40, 14]] as const)
    g.add(box(w, h, d, far, x, y, h / 2));
  const nTrees = 700;
  const trees = new InstancedMesh(new ConeGeometry(3.4, 9, 7), mat(C.tree), nTrees);
  const trunks = new InstancedMesh(new CylinderGeometry(0.4, 0.5, 2.4, 6), mat(C.trunk), nTrees);
  const o = new Object3D();
  let seed = 3, ti = 0;
  const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
  while (ti < nTrees) {
    const x = (rnd() - 0.5) * 2600, y = P.y2 - 20 - rnd() * 500;
    const s = 0.7 + rnd() * 0.8;
    o.position.set(x, 2.4 * s + 4.5 * s, -y); o.scale.setScalar(s); o.rotation.y = rnd() * 6; o.updateMatrix();
    trees.setMatrixAt(ti, o.matrix);
    o.position.y = 1.2 * s; o.updateMatrix();
    trunks.setMatrixAt(ti, o.matrix);
    ti++;
  }
  trees.castShadow = true;
  g.add(trees, trunks);

  // ------------------------------------------------ mâts d'éclairage (sodium)
  const floods: PointLight[] = [];
  const lampMat = new MeshStandardMaterial({ color: "#d8d2c4", emissive: new Color("#ffc27a"), emissiveIntensity: 0 });
  const poleMat = mat("#8a8d90", { metalness: 0.5 });
  for (let x = A.x1 + 40; x <= A.x2 - 30; x += 135) {
    const pole = new Mesh(new CylinderGeometry(0.35, 0.5, 30, 8), poleMat);
    pole.position.copy(W(x, geo.taxilaneY + 26, 15));
    pole.castShadow = true;
    const head = new Mesh(new BoxGeometry(5, 1, 2.4), lampMat);
    head.position.copy(W(x, geo.taxilaneY + 26, 30.4));
    g.add(pole, head);
  }
  const nFlood = 6;
  for (let i = 0; i < nFlood; i++) {
    const x = A.x1 + ((i + 0.5) * (A.x2 - A.x1)) / nFlood;
    const l = new PointLight("#ffbf78", 0, 230, 1.6);
    l.position.copy(W(x, 30, 34));
    floods.push(l);
    g.add(l);
  }

  // ------------------------------------------------ balisage lumineux
  const pts = (positions: Vector3[], color: string, size: number) => {
    const bg = new BufferGeometry();
    bg.setAttribute("position", new BufferAttribute(new Float32Array(positions.flatMap((p) => [p.x, p.y, p.z])), 3));
    return new Points(bg, new PointsMaterial({ color, size, map: glow, transparent: true, depthWrite: false, blending: AdditiveBlending, sizeAttenuation: true, opacity: 0 }));
  };
  const edge: Vector3[] = [], green: Vector3[] = [], redL: Vector3[] = [], blue: Vector3[] = [], obst: Vector3[] = [];
  for (let x = RX1; x <= RX2; x += 30) for (const s of [-1, 1]) edge.push(W(x, ry + s * 23.5, 0.6));
  for (let k = -21; k <= 21; k += 3.5) { green.push(W(RX1 - 1.5, ry + k, 0.6)); redL.push(W(RX2 + 1.5, ry + k, 0.6)); }
  for (const [a, b, c2, d] of taxiways) {
    const n = Math.hypot(c2 - a, d - b), steps = Math.floor(n / 24);
    const nx = -(d - b) / n, ny = (c2 - a) / n;
    for (let i = 1; i < steps; i++) for (const s of [-1, 1]) blue.push(W(a + ((c2 - a) * i) / steps + nx * 12.5 * s, b + ((d - b) * i) / steps + ny * 12.5 * s, 0.5));
  }
  obst.push(new Vector3(towerPos.x, 61, towerPos.z));
  const lightSets = [pts(edge, "#fff3dc", 8), pts(green, "#4dff8a", 9), pts(redL, "#ff3b30", 9), pts(blue, "#3f8cff", 7)];
  const obstacle = pts(obst, "#ff2a1a", 10);
  g.add(...lightSets, obstacle);

  // ------------------------------------------------ zones cliquables des postes (invisibles)
  const standPads = new Map<string, Mesh>();
  const padMat = new MeshBasicMaterial({ visible: false });
  for (const [id, s] of Object.entries(layout.stands)) {
    const pad = new Mesh(new BoxGeometry(60, 1, 70), padMat);
    pad.position.copy(W(s.x, 2, 0.5));
    pad.userData.stand = id;
    standPads.set(id, pad);
    g.add(pad);
  }

  mergeStatic(g);

  return {
    group: g, geo, standPads,
    update(night, time, snap, aircraftLen) {
      ceilingMat.emissiveIntensity = 0.35 + 1.4 * night;
      (cab.material as MeshStandardMaterial).emissiveIntensity = 0.55 * night;
      lampMat.emissiveIntensity = 2.5 * night;
      bridgeGlass.emissiveIntensity = 0.6 * night;
      for (const l of floods) l.intensity = 210 * Math.max(0, night - 0.3) / 0.7;
      for (const p of lightSets) (p.material as PointsMaterial).opacity = Math.min(1, night * 1.3);
      (obstacle.material as PointsMaterial).opacity = (Math.sin(time * 3.2) > 0 ? 1 : 0.15) * Math.max(0.35, night);

      const docked = new Map<string, number>();
      if (snap) {
        const byAc = new Map(snap.aircraft.map((a) => [a.id, a]));
        for (const r of snap.rotations) {
          if (r.state !== "AT_STAND") continue;
          const a = byAc.get(r.aircraft);
          const s = layout.stands[r.stand];
          if (a && s && Math.hypot(a.x - s.x, a.y - s.y) < 2) docked.set(r.stand, aircraftLen(r.id));
        }
      }
      for (const b of bridges) {
        const s = layout.stands[b.stand];
        const L = docked.get(b.stand);
        b.ext += ((L ? 1 : 0) - b.ext) * 0.04;
        const doorPt = W(s.x + (L ? L * 0.06 + 2.6 : 4), -(L ? L * 0.33 : 30), 0);
        const start = new Vector3(b.root.x, 0, b.root.z - 2.4);
        const end = new Vector3().lerpVectors(new Vector3(b.root.x, 0, b.root.z - 6), doorPt, b.ext);
        const len = Math.max(2, start.distanceTo(end));
        b.tunnel.scale.set(len, 1, 1);
        b.tunnel.position.set((start.x + end.x) / 2, 5.6, (start.z + end.z) / 2);
        b.tunnel.rotation.y = -Math.atan2(end.z - start.z, end.x - start.x);
        b.leg.scale.y = 4;
        b.leg.position.set(start.x + (end.x - start.x) * 0.72, 2, start.z + (end.z - start.z) * 0.72);
      }
    },
  };
}

/** Fusionne les surfaces plates statiques par matériau (quelques appels de dessin au lieu de milliers). */
function mergeStatic(g: Group) {
  const byMat = new Map<string, Mesh[]>();
  for (const c of [...g.children]) {
    if (!(c instanceof Mesh) || !c.userData.merge) continue;
    const k = (c.material as MeshStandardMaterial).uuid;
    if (!byMat.has(k)) byMat.set(k, []);
    byMat.get(k)!.push(c);
  }
  for (const meshes of byMat.values()) {
    if (meshes.length < 2) continue;
    const geos = meshes.map((m) => { m.updateMatrix(); return m.geometry.clone().applyMatrix4(m.matrix); });
    const merged = new Mesh(mergeGeometries(geos), meshes[0].material);
    merged.receiveShadow = true;
    for (const m of meshes) { g.remove(m); m.geometry.dispose(); }
    g.add(merged);
  }
}
