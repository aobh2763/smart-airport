// Conduite réaliste pour le simulateur factice : suivi de trajet « pure pursuit » avec rayon de
// braquage minimal, accélération / freinage, ralentissement dans les virages et marche arrière.
// Un véhicule ne glisse jamais de côté : il avance toujours dans l'axe de son cap.

export type Pt = [number, number];
export interface Leg { pts: Pt[]; reverse: boolean; vmax: number; finalHeading?: number }

export interface Driver {
  x: number; y: number;
  heading: number;      // degrés, 0 = +x, 90 = +y
  speed: number;        // m/s, toujours >= 0 (le sens est donné par la jambe)
  legs: Leg[];
  leg: number;
  pi: number;           // index du prochain sommet visé dans la jambe courante
  near?: number;        // temps passé à tourner autour du dernier point (anti-orbite)
}

const wrap = (a: number) => ((((a + 180) % 360) + 360) % 360) - 180;
const rad = (d: number) => (d * Math.PI) / 180;

export interface DriveParams { rMin: number; accel: number; decel: number; lookahead: number }
export const CAR: DriveParams = { rMin: 6.5, accel: 1.6, decel: 2.8, lookahead: 4 };
export const PLANE: DriveParams = { rMin: 28, accel: 0.8, decel: 1.2, lookahead: 22 };

/** Dédoublonne les points trop proches et renvoie la jambe. */
export function leg(pts: Pt[], reverse = false, vmax = 8, finalHeading?: number): Leg {
  const out: Pt[] = [];
  for (const p of pts) {
    const q = out[out.length - 1];
    if (!q || Math.hypot(p[0] - q[0], p[1] - q[1]) > 0.8) out.push([p[0], p[1]]);
  }
  return { pts: out, reverse, vmax, finalHeading };
}

function remaining(d: Driver, l: Leg): number {
  let s = 0, px = d.x, py = d.y;
  for (let i = d.pi; i < l.pts.length; i++) { s += Math.hypot(l.pts[i][0] - px, l.pts[i][1] - py); px = l.pts[i][0]; py = l.pts[i][1]; }
  return s;
}

/** Avance le conducteur de dt secondes. Renvoie true quand la dernière jambe est terminée. */
export function drive(d: Driver, dt: number, p: DriveParams): boolean {
  let t = dt;
  while (t > 1e-6) {
    const h = Math.min(0.2, t);
    t -= h;
    const l = d.legs[d.leg];
    if (!l) { d.speed = 0; return true; }
    if (d.pi === 0) d.pi = 1;
    if (l.pts.length < 2) { d.leg++; d.pi = 0; continue; }
    const look = p.lookahead + 0.9 * d.speed;
    while (d.pi < l.pts.length - 1 && Math.hypot(l.pts[d.pi][0] - d.x, l.pts[d.pi][1] - d.y) < look) d.pi++;
    const [tx, ty] = l.pts[d.pi];
    const dist = Math.hypot(tx - d.x, ty - d.y);
    const last = d.pi === l.pts.length - 1;
    if (last && dist < 3 * p.rMin) d.near = (d.near ?? 0) + h; else d.near = 0;
    // rayon de braquage insuffisant pour atteindre le point : on le rejoint au pas, en pivotant
    if (last && (d.near ?? 0) > 12 + (6 * p.rMin) / Math.max(1, l.vmax)) { d.heading = (Math.atan2(ty - d.y, tx - d.x) * 180) / Math.PI + (l.reverse ? 180 : 0); d.near = 0; }
    if (last && dist < 1.2) {
      d.x = tx; d.y = ty; d.speed = 0;
      if (l.finalHeading !== undefined) d.heading = l.finalHeading;
      d.leg++; d.pi = 0;
      if (d.leg >= d.legs.length) return true;
      continue;
    }
    let desired = (Math.atan2(ty - d.y, tx - d.x) * 180) / Math.PI;
    if (l.reverse) desired += 180;
    const err = wrap(desired - d.heading);
    const rem = remaining(d, l);
    let vt = Math.min(l.vmax, Math.sqrt(2 * p.decel * 0.8 * rem) + 0.25);
    if (Math.abs(err) > 35) vt = Math.min(vt, Math.max(1.5, l.vmax * 0.35));
    if (l.reverse) vt = Math.min(vt, 2);
    d.speed += Math.max(-p.decel * h, Math.min(p.accel * h, vt - d.speed));
    d.speed = Math.max(0, d.speed);
    const yawRate = (Math.max(d.speed, 0.6) / p.rMin) * (180 / Math.PI);
    d.heading = wrap(d.heading + Math.max(-yawRate * h, Math.min(yawRate * h, err)));
    // près du but on vise directement le point (évite de tourner autour)
    const step = Math.min(d.speed * h, last ? dist : Infinity);
    const sgn = l.reverse ? -1 : 1;
    d.x += sgn * Math.cos(rad(d.heading)) * step;
    d.y += sgn * Math.sin(rad(d.heading)) * step;
  }
  return d.leg >= d.legs.length;
}
