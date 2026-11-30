// Personnes et voitures (décor vivant, piloté par l'état de la simulation) :
//  - équipes au sol en gilet haute visibilité autour des avions au contact (nombre = jobs en cours),
//  - placeur avec bâtons lumineux quand un avion rejoint son poste,
//  - passagers (certains avec valise) entre le parking et les portes du terminal,
//  - voitures garées sur le parking et voitures qui déposent à l'aérogare.
// Rendu en InstancedMesh : quelques appels de dessin pour plusieurs centaines de personnes.
import {
  BoxGeometry, Color, Group, InstancedMesh, Matrix4, Mesh, MeshBasicMaterial, MeshStandardMaterial, Object3D, Quaternion,
  Scene, SphereGeometry, Vector3, Euler,
} from "three";
import type { Snapshot } from "../types";
import type { AirportGeometry } from "../geometry";
import { DIMS } from "./aircraft";

interface Agent {
  x: number; y: number; tx: number; ty: number; h: number; v: number; wait: number; phase: number;
  kind: "crew" | "pax" | "inside"; stand?: string; leaving: boolean; bag: boolean; alive: boolean; ci: number; z: number;
}
interface Car { x: number; y: number; h: number; v: number; dir: number; stop: number; ci: number; lane: number }

const MAX_PEOPLE = 480;
const INSIDE_LEVEL = 6.45;   // dessus de la dalle de l'étage (voir airport.ts)
const HIVIS = ["#ff7a1a", "#c6e03a"];
const CLOTHES = ["#2b3a55", "#5b5f66", "#7a2b2b", "#d8d4c8", "#2f5d50", "#3c3c42", "#8a6d3b", "#1f2a36", "#a14f3a", "#6f7f8f"];
const SKIN = ["#f1c6a5", "#d9a37f", "#b5835a", "#8d5b3c", "#5f3a24"];
const CAR_COLORS = ["#e9e9e6", "#bfc3c7", "#1d1e20", "#6c7178", "#1f3550", "#8f1f1f", "#cbbf9f", "#3d4d3a"];

export class People {
  private legsL: InstancedMesh; private legsR: InstancedMesh; private torso: InstancedMesh; private head: InstancedMesh; private bags: InstancedMesh;
  private agents: Agent[] = [];
  private carsMoving: Car[] = [];
  private movingMesh: InstancedMesh; private movingCab: InstancedMesh;
  private marshallers: Group[] = [];
  private started = false;
  private m = new Matrix4(); private o = new Object3D(); private q = new Quaternion(); private e = new Euler();

  constructor(scene: Scene, private geo: AirportGeometry, private stands: Record<string, { x: number; y: number }>) {
    const mat = () => new MeshStandardMaterial({ roughness: 0.85 });
    const leg = new BoxGeometry(0.16, 0.85, 0.2).translate(0, -0.42, 0);
    this.legsL = new InstancedMesh(leg, new MeshStandardMaterial({ color: "#23262b", roughness: 0.9 }), MAX_PEOPLE);
    this.legsR = new InstancedMesh(leg, new MeshStandardMaterial({ color: "#23262b", roughness: 0.9 }), MAX_PEOPLE);
    this.torso = new InstancedMesh(new BoxGeometry(0.28, 0.66, 0.44), mat(), MAX_PEOPLE);
    this.head = new InstancedMesh(new SphereGeometry(0.13, 10, 8), mat(), MAX_PEOPLE);
    this.bags = new InstancedMesh(new BoxGeometry(0.42, 0.55, 0.26), new MeshStandardMaterial({ color: "#2a2d33", roughness: 0.6 }), MAX_PEOPLE);
    for (const im of [this.legsL, this.legsR, this.torso, this.head, this.bags]) { im.castShadow = true; im.count = 0; im.frustumCulled = false; scene.add(im); }

    // passagers côté ville
    for (let i = 0; i < 170; i++) this.agents.push(this.newPax(true));
    // passagers à l'intérieur du terminal (visibles à travers les vitres), sur les deux niveaux
    for (let i = 0; i < 150; i++) { const a = this.newInside(); a.wait = Math.random() * 6; this.agents.push(a); }
    // voitures garées
    const P = geo.parking;
    const spots: [number, number][] = [];
    let seed = 17;
    const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
    for (let y = P.y1 - 7; y > P.y2 + 4; y -= 17) for (let x = P.x1 + 1.5; x < P.x2 - 1; x += 2.17) if (rnd() < 0.55) spots.push([x, y]);
    const carBody = new InstancedMesh(new BoxGeometry(4.4, 0.75, 1.8), new MeshStandardMaterial({ roughness: 0.35, metalness: 0.4 }), spots.length);
    const carCab = new InstancedMesh(new BoxGeometry(2.3, 0.6, 1.62), new MeshStandardMaterial({ color: "#1c2329", roughness: 0.2, metalness: 0.5 }), spots.length);
    spots.forEach(([x, y], i) => {
      const h = Math.PI / 2 + (rnd() < 0.5 ? 0 : Math.PI);
      this.o.position.set(x, 0.62, -y); this.o.rotation.set(0, h, 0); this.o.updateMatrix(); carBody.setMatrixAt(i, this.o.matrix);
      this.o.position.y = 1.28; this.o.updateMatrix(); carCab.setMatrixAt(i, this.o.matrix);
      carBody.setColorAt(i, new Color(CAR_COLORS[Math.floor(rnd() * CAR_COLORS.length)]));
    });
    carBody.castShadow = true;
    scene.add(carBody, carCab);
    // voitures qui circulent devant l'aérogare
    const n = 16;
    this.movingMesh = new InstancedMesh(new BoxGeometry(4.4, 0.75, 1.8), new MeshStandardMaterial({ roughness: 0.35, metalness: 0.4 }), n);
    this.movingCab = new InstancedMesh(new BoxGeometry(2.3, 0.6, 1.62), new MeshStandardMaterial({ color: "#1c2329", roughness: 0.2, metalness: 0.5 }), n);
    this.movingMesh.castShadow = true;
    this.movingMesh.frustumCulled = this.movingCab.frustumCulled = false;
    for (let i = 0; i < n; i++) {
      const dir = i % 2 ? 1 : -1;
      const car: Car = { x: geo.terminal.x1 - 60 + rnd() * (geo.terminal.x2 - geo.terminal.x1 + 120), y: geo.curbY + (dir > 0 ? -2.8 : 2.8), h: dir > 0 ? 0 : 180, v: 9, dir, stop: 0, ci: i, lane: dir };
      this.carsMoving.push(car);
      this.movingMesh.setColorAt(i, new Color(CAR_COLORS[i % CAR_COLORS.length]));
    }
    scene.add(this.movingMesh, this.movingCab);

    // placeurs (bâtons lumineux orange)
    for (let i = 0; i < 4; i++) {
      const g = new Group();
      const body = new Mesh(new BoxGeometry(0.3, 0.7, 0.46), new MeshStandardMaterial({ color: HIVIS[0], roughness: 0.8 }));
      body.position.y = 1.15;
      const legs = new Mesh(new BoxGeometry(0.2, 0.85, 0.4), new MeshStandardMaterial({ color: "#23262b" }));
      legs.position.y = 0.42;
      const head = new Mesh(new SphereGeometry(0.14, 10, 8), new MeshStandardMaterial({ color: SKIN[1] }));
      head.position.y = 1.64;
      g.add(body, legs, head);
      for (const s of [-1, 1]) {
        const arm = new Group();
        arm.position.set(0, 1.42, s * 0.28);
        const wand = new Mesh(new BoxGeometry(0.06, 0.75, 0.06), new MeshBasicMaterial({ color: "#ff8a1f" }));
        wand.position.y = 0.55;
        const sleeve = new Mesh(new BoxGeometry(0.1, 0.4, 0.1), new MeshStandardMaterial({ color: HIVIS[0] }));
        sleeve.position.y = 0.18;
        arm.add(sleeve, wand);
        arm.userData.side = s;
        g.add(arm);
      }
      g.visible = false;
      scene.add(g);
      this.marshallers.push(g);
    }
  }

  private insidePoint(): [number, number] {
    const T = this.geo.terminal;
    return [T.x1 + 6 + Math.random() * (T.x2 - T.x1 - 12), T.yBack + 4 + Math.random() * (T.yFront - T.yBack - 8)];
  }

  private newInside(): Agent {
    const [x, y] = this.insidePoint();
    const [tx, ty] = this.insidePoint();
    return { x, y, tx, ty: ty, h: 0, v: 0.9 + Math.random() * 0.5, wait: 0, phase: Math.random() * 6, kind: "inside", leaving: false,
      bag: Math.random() < 0.5, alive: true, ci: Math.floor(Math.random() * 1000), z: Math.random() < 0.6 ? INSIDE_LEVEL : 0.3 };
  }

  private newPax(randomStart: boolean): Agent {
    const P = this.geo.parking, T = this.geo.terminal;
    const door = this.geo.doors[Math.floor(Math.random() * this.geo.doors.length)] + (Math.random() - 0.5) * 8;
    const lot: [number, number] = [P.x1 + Math.random() * (P.x2 - P.x1), P.y1 - Math.random() * (P.y1 - P.y2)];
    const inbound = Math.random() < 0.5;
    const from: [number, number] = inbound ? lot : [door, T.yBack - 1.5];
    const to: [number, number] = inbound ? [door, T.yBack - 1.5] : lot;
    const k = randomStart ? Math.random() : 0;
    return {
      x: from[0] + (to[0] - from[0]) * k, y: from[1] + (to[1] - from[1]) * k, tx: to[0], ty: to[1], h: 0, v: 1.15 + Math.random() * 0.4,
      wait: 0, phase: Math.random() * 6, kind: "pax", leaving: false, bag: Math.random() < 0.6, alive: true, ci: Math.floor(Math.random() * 1000), z: 0,
    };
  }

  update(snap: Snapshot | null, dt: number, time: number) {
    if (!snap) return;
    const T = this.geo.terminal;
    // ------------------------------------------------ équipes au sol : effectif selon les jobs en cours
    const want = new Map<string, number>();
    const aircraftAt = new Map<string, { L: number; span: number }>();
    const acById = new Map(snap.aircraft.map((a) => [a.id, a]));
    for (const r of snap.rotations) {
      if (r.state !== "AT_STAND" && r.state !== "PUSHBACK") continue;
      const running = r.jobs.filter((j) => j.status === "RUNNING").length;
      want.set(r.stand, Math.min(7, 2 + running));
      const a = acById.get(r.aircraft);
      const d = DIMS[a?.model ?? r.model ?? "medium"];
      aircraftAt.set(r.stand, { L: d.L, span: d.span });
    }
    const crewCount = new Map<string, number>();
    for (const a of this.agents) if (a.kind === "crew" && !a.leaving) crewCount.set(a.stand!, (crewCount.get(a.stand!) ?? 0) + 1);
    for (const [stand, n] of want) {
      const have = crewCount.get(stand) ?? 0;
      const s = this.stands[stand];
      for (let i = have; i < n && this.agents.length < MAX_PEOPLE; i++) {
        const dx = s.x + 16 + (Math.random() - 0.5) * 4;
        // au premier affichage, les équipes sont déjà au travail autour de l'avion
        const sx = this.started ? dx : s.x + (Math.random() - 0.5) * 36, sy = this.started ? T.yFront + 0.5 : -20 + Math.random() * 40;
        this.agents.push({ x: sx, y: sy, tx: sx, ty: sy + 0.1, h: 90, v: 1.3 + Math.random() * 0.3, wait: Math.random() * 2, phase: Math.random() * 6, kind: "crew", stand, leaving: false, bag: false, alive: true, ci: Math.floor(Math.random() * 1000), z: 0 });
      }
      if (have > n) {
        let extra = have - n;
        for (const a of this.agents) if (extra > 0 && a.kind === "crew" && a.stand === stand && !a.leaving) { a.leaving = true; a.tx = s.x + 16; a.ty = T.yFront + 0.5; a.wait = 0; extra--; }
      }
    }
    for (const a of this.agents) if (a.kind === "crew" && !a.leaving && !want.has(a.stand!)) { a.leaving = true; a.tx = this.stands[a.stand!].x + 16; a.ty = T.yFront + 0.5; a.wait = 0; }

    this.started = true;
    // véhicules au travail par poste (pour que les équipes s'en approchent)
    const workAt = new Map<string, [number, number][]>();
    for (const v of snap.vehicles) if (v.state === "WORKING" && v.target) {
      if (!workAt.has(v.target)) workAt.set(v.target, []);
      workAt.get(v.target)!.push([v.x, v.y]);
    }

    // ------------------------------------------------ déplacement
    let n = 0;
    for (const a of this.agents) {
      if (!a.alive) continue;
      const dx = a.tx - a.x, dy = a.ty - a.y, d = Math.hypot(dx, dy);
      let walking = false;
      if (d > 0.3) {
        if (a.wait > 0) a.wait -= dt;
        else {
          const step = Math.min(d, a.v * dt);
          a.x += (dx / d) * step; a.y += (dy / d) * step;
          const th = (Math.atan2(dy, dx) * 180) / Math.PI;
          a.h += ((((th - a.h + 540) % 360) - 180)) * Math.min(1, dt * 6);
          walking = true;
        }
      } else if (a.kind === "pax") {
        Object.assign(a, this.newPax(false));
        continue;
      } else if (a.kind === "inside") {
        [a.tx, a.ty] = this.insidePoint();
        a.wait = 1 + Math.random() * 8;
      } else if (a.leaving) {
        a.alive = false;
        continue;
      } else {
        // nouvelle cible autour de l'avion : un véhicule au travail, le nez, un bout d'aile, la queue
        a.wait = 2 + Math.random() * 7;
        const s = this.stands[a.stand!];
        const ac = aircraftAt.get(a.stand!) ?? { L: 40, span: 36 };
        const pts: [number, number][] = [[s.x, -ac.L / 2 - 6], [s.x - ac.span / 2 + 2, 3], [s.x + ac.span / 2 - 2, 3], [s.x + 4, ac.L / 2 + 3], [s.x - 5, -9], [s.x + 5, -9]];
        for (const [vx, vy] of workAt.get(a.stand!) ?? []) pts.push([vx + (Math.random() - 0.5) * 6, vy + (Math.random() - 0.5) * 6]);
        const [px, py] = pts[Math.floor(Math.random() * pts.length)];
        a.tx = px + (Math.random() - 0.5) * 3; a.ty = py + (Math.random() - 0.5) * 3;
      }
      if (n >= MAX_PEOPLE) continue;
      a.phase += dt * (walking ? 7.5 * a.v : 0);
      const swing = walking ? Math.sin(a.phase) * 0.45 : 0;
      const bob = walking ? Math.abs(Math.sin(a.phase)) * 0.04 : 0;
      const yaw = (a.h * Math.PI) / 180;
      const pos = new Vector3(a.x, a.z, -a.y);
      const put = (im: InstancedMesh, ox: number, oy: number, oz: number, rx = 0, rz = 0) => {
        this.e.set(rx, yaw, rz, "YXZ"); this.q.setFromEuler(this.e);
        const off = new Vector3(ox, oy, oz).applyQuaternion(new Quaternion().setFromEuler(new Euler(0, yaw, 0)));
        this.m.compose(pos.clone().add(off), this.q, new Vector3(1, 1, 1));
        im.setMatrixAt(n, this.m);
      };
      put(this.legsL, 0, 0.88 + bob, -0.1, 0, swing);
      put(this.legsR, 0, 0.88 + bob, 0.1, 0, -swing);
      put(this.torso, 0, 1.2 + bob, 0);
      put(this.head, 0, 1.66 + bob, 0);
      if (a.bag) put(this.bags, -0.55, 0.3, 0.32); else { this.m.makeScale(0, 0, 0); this.bags.setMatrixAt(n, this.m); }
      const c = a.kind === "crew" ? HIVIS[a.ci % 2] : CLOTHES[a.ci % CLOTHES.length];
      this.torso.setColorAt(n, new Color(c));
      this.head.setColorAt(n, new Color(SKIN[a.ci % SKIN.length]));
      n++;
    }
    this.agents = this.agents.filter((a) => a.alive);
    for (const im of [this.legsL, this.legsR, this.torso, this.head, this.bags]) { im.count = n; im.instanceMatrix.needsUpdate = true; if (im.instanceColor) im.instanceColor.needsUpdate = true; }

    // ------------------------------------------------ placeurs : un par avion qui entre au poste
    let mi = 0;
    for (const r of snap.rotations) {
      if (r.state !== "ARRIVING" || mi >= this.marshallers.length) continue;
      const a = acById.get(r.aircraft);
      const s = this.stands[r.stand];
      if (!a || !s || Math.abs(a.x - s.x) > 3 || a.y > 90 || a.y < 0.5) continue;
      const L = DIMS[a.model ?? "medium"].L;
      const g = this.marshallers[mi++];
      g.visible = true;
      g.position.set(s.x, 0, L / 2 + 12);
      g.rotation.y = Math.PI / 2;
      for (const arm of g.children.slice(3)) arm.rotation.x = arm.userData.side * (2.4 + 0.5 * Math.sin(time * 4));
    }
    for (; mi < this.marshallers.length; mi++) this.marshallers[mi].visible = false;

    // ------------------------------------------------ voitures devant l'aérogare
    const xMin = T.x1 - 70, xMax = T.x2 + 70;
    this.carsMoving.forEach((c, i) => {
      if (c.stop > 0) c.stop -= dt;
      else {
        c.x += c.dir * c.v * dt;
        if (Math.random() < dt * 0.02) c.stop = 4 + Math.random() * 6;   // dépose minute
      }
      if (c.x > xMax) c.x = xMin; if (c.x < xMin) c.x = xMax;
      this.o.position.set(c.x, 0.62, -c.y); this.o.rotation.set(0, c.dir > 0 ? 0 : Math.PI, 0); this.o.updateMatrix();
      this.movingMesh.setMatrixAt(i, this.o.matrix);
      this.o.position.y = 1.28; this.o.updateMatrix();
      this.movingCab.setMatrixAt(i, this.o.matrix);
    });
    this.movingMesh.instanceMatrix.needsUpdate = true;
    this.movingCab.instanceMatrix.needsUpdate = true;
    void time;
  }

  /** Nombre de personnes visibles (affiché dans l'interface). */
  get count(): { crew: number; pax: number } {
    let crew = 0, pax = 0;
    for (const a of this.agents) if (a.kind === "crew") crew++; else pax++;
    return { crew, pax };
  }
}
