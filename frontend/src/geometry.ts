// Géométrie dérivée du layout, partagée par le simulateur factice (trajets) et le décor 3D (dessin).
// Tout est en coordonnées de simulation (x est, y nord, mètres).
import type { Layout } from "./types";

export interface AirportGeometry {
  standXs: number[];
  terminal: { x1: number; x2: number; yFront: number; yBack: number; h: number };
  serviceRoadY: number;          // route de tête de poste (entre les nez et le terminal)
  laneOffset: number;            // circulation à droite : décalage de chaque voie
  interLaneDx: number;           // voie de service entre deux postes (stand.x ± interLaneDx)
  taxilaneY: number;             // voie de circulation avions sur l'aire de trafic
  parallelY: number;             // taxiway parallèle à la piste
  connectors: number[];          // liaisons voie d'aire <-> parallèle
  apron: { x1: number; x2: number; y1: number; y2: number };
  roadX1: number;                // bout ouest de la route de service
  roadX2: number;                // bout est (entrée du dépôt)
  depot: { x: number; y: number; w: number; d: number };
  curbY: number;                 // route côté ville (dépose minute)
  parking: { x1: number; x2: number; y1: number; y2: number };
  doors: number[];               // portes côté ville (x)
  runwayExit: [number, number][];   // sortie rapide piste -> parallèle
  runwayEntry: [number, number][];  // parallèle -> seuil de décollage
}

export function airportGeometry(layout: Layout): AirportGeometry {
  const standXs = Object.values(layout.stands).map((s) => s.x).sort((a, b) => a - b);
  const xMin = standXs[0], xMax = standXs[standXs.length - 1];
  const { x1, x2, y1: ry } = layout.runway;
  const terminal = { x1: xMin - 45, x2: xMax + 45, yFront: -56, yBack: -98, h: 17 };
  const taxilaneY = 110;
  const parallelY = Math.max(taxilaneY + 70, ry - 120);
  const span = xMax - xMin;
  const connectors = [xMin - 30, (xMin + xMax) / 2, xMax + 30];
  if (span > 500) connectors.splice(1, 1, xMin + span / 3, xMin + (2 * span) / 3);
  const depot = { x: layout.depot.x, y: layout.depot.y, w: 120, d: 80 };
  const doorCount = Math.max(3, Math.round((terminal.x2 - terminal.x1) / 110));
  const doors = Array.from({ length: doorCount }, (_, i) => terminal.x1 + ((i + 0.5) * (terminal.x2 - terminal.x1)) / doorCount);
  return {
    standXs, terminal, serviceRoadY: -42, laneOffset: 2.6, interLaneDx: 35, taxilaneY, parallelY, connectors,
    apron: { x1: Math.min(xMin - 60, depot.x - depot.w / 2 - 20), x2: Math.max(xMax + 60, depot.x + depot.w / 2 + 10), y1: terminal.yFront, y2: taxilaneY + 22 },
    roadX1: terminal.x1 - 15, roadX2: depot.x - depot.w / 2 + 4,
    depot,
    curbY: terminal.yBack - 16,
    parking: { x1: terminal.x1 + 40, x2: terminal.x2 - 40, y1: terminal.yBack - 40, y2: terminal.yBack - 150 },
    doors,
    runwayExit: [[x2 - 500, ry], [x2 - 380, parallelY]],
    runwayEntry: [[x1 + 70, parallelY], [x1 + 20, ry]],
  };
}
