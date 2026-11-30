// Repère de la simulation (x, y au sol, en mètres ; cap en degrés, 90 = vers +y)
// -> repère three.js (Y vers le haut). Voir frontend/design.md §5.
import { Vector3 } from "three";

export function simToWorld(x: number, y: number, z = 0, out = new Vector3()): Vector3 {
  return out.set(x, z, -y);
}

/** Cap du moteur (degrés) -> rotation.y d'un objet dont le nez est vers +X au repos. */
export function headingToYaw(headingDeg: number): number {
  return (headingDeg * Math.PI) / 180;
}

/** Interpolation d'angle (degrés) par le plus court chemin. */
export function lerpAngleDeg(a: number, b: number, k: number): number {
  const d = ((((b - a) % 360) + 540) % 360) - 180;
  return a + d * k;
}

/** Décalage dans le repère d'un avion : f vers l'avant, r vers la droite. */
export function offsetLocal(x: number, y: number, headingDeg: number, f: number, r: number): { x: number; y: number } {
  const h = (headingDeg * Math.PI) / 180;
  const cx = Math.cos(h), cy = Math.sin(h);
  return { x: x + f * cx + r * cy, y: y + f * cy - r * cx };
}
