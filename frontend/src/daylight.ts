// Heure de la journée -> ambiance (ciel, soleil, éclairage, brouillard, balisage lumineux).
// Les couleurs sont relevées sur des photos de ciel réelles : pas de violet de synthèse.

import { Color } from "three";

export type PhaseName = "dawn" | "noon" | "dusk" | "night";
export const PHASES: PhaseName[] = ["dawn", "noon", "dusk", "night"];
export const PHASE_LABEL: Record<PhaseName, string> = { dawn: "Aube", noon: "Midi", dusk: "Crépuscule", night: "Nuit" };

export interface Ambience {
  zenith: Color;
  horizon: Color;
  sun: Color;
  sunIntensity: number;
  sunElevation: number;   // degrés
  sunAzimuth: number;     // degrés depuis le nord, sens horaire (90 = est = +x)
  hemiSky: Color;
  hemiGround: Color;
  hemiIntensity: number;
  fog: Color;
  lights: number;         // 0 = balisage éteint (plein jour), 1 = nuit noire
  stars: number;
}

interface Key { h: number; a: Omit<Ambience, "zenith" | "horizon" | "sun" | "hemiSky" | "hemiGround" | "fog"> & { zenith: string; horizon: string; sun: string; hemiSky: string; hemiGround: string; fog: string } }

const NIGHT = { zenith: "#05080f", horizon: "#172030", sun: "#a9bddb", sunIntensity: 0.32, sunElevation: 42, sunAzimuth: 200, hemiSky: "#2a3650", hemiGround: "#0b0c0e", hemiIntensity: 0.42, fog: "#0e131c", lights: 1, stars: 1 };
const DAWN = { zenith: "#4f7099", horizon: "#e8b38d", sun: "#ffb47c", sunIntensity: 1.7, sunElevation: 8, sunAzimuth: 82, hemiSky: "#a9b7c6", hemiGround: "#4b4339", hemiIntensity: 0.75, fog: "#cbb09b", lights: 0.35, stars: 0.05 };
const NOON = { zenith: "#3f78bd", horizon: "#bcd3e6", sun: "#fff4e3", sunIntensity: 3.1, sunElevation: 58, sunAzimuth: 165, hemiSky: "#cfe0ef", hemiGround: "#6e6650", hemiIntensity: 1.05, fog: "#c3d3df", lights: 0, stars: 0 };
const DUSK = { zenith: "#23395b", horizon: "#d9834f", sun: "#ff8d4d", sunIntensity: 1.35, sunElevation: 6, sunAzimuth: 282, hemiSky: "#7c899d", hemiGround: "#3d342c", hemiIntensity: 0.58, fog: "#a98270", lights: 0.65, stars: 0.1 };

export const PRESETS: Record<PhaseName, Key["a"]> = { dawn: DAWN, noon: NOON, dusk: DUSK, night: NIGHT };

const KEYS: Key[] = [
  { h: 0, a: NIGHT }, { h: 5.2, a: NIGHT }, { h: 6.6, a: DAWN }, { h: 8.8, a: NOON },
  { h: 16.6, a: NOON }, { h: 18.6, a: DUSK }, { h: 20.1, a: NIGHT }, { h: 24, a: NIGHT },
];

const toAmb = (a: Key["a"]): Ambience => ({
  ...a,
  zenith: new Color(a.zenith), horizon: new Color(a.horizon), sun: new Color(a.sun),
  hemiSky: new Color(a.hemiSky), hemiGround: new Color(a.hemiGround), fog: new Color(a.fog),
});

export function lerpAmbience(a: Ambience, b: Ambience, k: number, out?: Ambience): Ambience {
  const o = out ?? toAmb(NOON);
  const num = (x: number, y: number) => x + (y - x) * k;
  for (const key of ["zenith", "horizon", "sun", "hemiSky", "hemiGround", "fog"] as const) o[key].copy(a[key]).lerp(b[key], k);
  o.sunIntensity = num(a.sunIntensity, b.sunIntensity);
  o.sunElevation = num(a.sunElevation, b.sunElevation);
  o.sunAzimuth = num(a.sunAzimuth, b.sunAzimuth);
  o.hemiIntensity = num(a.hemiIntensity, b.hemiIntensity);
  o.lights = num(a.lights, b.lights);
  o.stars = num(a.stars, b.stars);
  return o;
}

/** Ambiance continue pour une heure décimale (0..24). */
export function ambienceAt(hour: number): Ambience {
  const h = ((hour % 24) + 24) % 24;
  for (let i = 1; i < KEYS.length; i++) {
    if (h <= KEYS[i].h) {
      const k = (h - KEYS[i - 1].h) / (KEYS[i].h - KEYS[i - 1].h);
      return lerpAmbience(toAmb(KEYS[i - 1].a), toAmb(KEYS[i].a), k * k * (3 - 2 * k));
    }
  }
  return toAmb(NIGHT);
}

export function presetAmbience(p: PhaseName): Ambience { return toAmb(PRESETS[p]); }

/** Moment de la journée affiché par l'interface pour une heure donnée. */
export function phaseAt(hour: number): PhaseName {
  const h = ((hour % 24) + 24) % 24;
  if (h >= 5 && h < 8) return "dawn";
  if (h >= 8 && h < 17.5) return "noon";
  if (h >= 17.5 && h < 20) return "dusk";
  return "night";
}

/** Heure représentative d'un moment (utilisée quand on force le moment à la main). */
export const PHASE_HOUR: Record<PhaseName, number> = { dawn: 6.6, noon: 12.5, dusk: 18.6, night: 23 };

export function clockText(seconds: number): string {
  const s = ((Math.floor(seconds) % 86400) + 86400) % 86400;
  const hh = Math.floor(s / 3600), mm = Math.floor((s % 3600) / 60), ss = s % 60;
  return `${String(hh).padStart(2, "0")}:${String(mm).padStart(2, "0")}:${String(ss).padStart(2, "0")}`;
}
