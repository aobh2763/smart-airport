// Données partagées avec le backend Python : le front lit les MÊMES fichiers JSON que le moteur
// (dossier data/ à la racine du projet, et ai/model.json). Aucune donnée métier n'est recopiée ici.
import airportJson from "../../data/airport.json";
import operationsJson from "../../data/operations.json";
import flightsJson from "../../data/flights.json";
import scenariosJson from "../../data/scenarios.json";
import modelJson from "../../ai/model.json";
import type { AircraftModel, Layout, VehicleType } from "./types";

const hhmm = (s: string) => { const [h, m] = s.split(":").map(Number); return h * 3600 + m * 60; };

export const CLOCK_ORIGIN_S = hhmm(airportJson.clock_origin);

export const LAYOUT: Layout = {
  stands: Object.fromEntries(airportJson.stands.map((s) => [s.id, { x: s.x, y: s.y, heading: airportJson.stand_heading }])),
  depot: airportJson.depot,
  runway: airportJson.runway,
  holding: airportJson.holding,
};

export const GATE_LABELS: Record<string, string> = Object.fromEntries(airportJson.stands.map((s) => [s.id, s.gate]));

export const SERVICE = airportJson.service_points as unknown as Record<VehicleType, { dx: number; dy: number; h: number }>;

export interface JobSpec { name: string; base: number; pre: string[]; res: VehicleType | null }
export const JOB_SPECS: JobSpec[] = operationsJson.jobs.map((j) => ({
  name: j.name, base: j.base_min, pre: j.prereqs, res: j.resource as VehicleType | null,
}));

const dis = operationsJson.disruptions;
export const TIMING = {
  turnaroundS: operationsJson.random_fleet.turnaround_min * 60,
  safetyHoldS: dis.safety_hold_s,
  repairS: dis.breakdown_repair_min * 60,
  standUnavailableS: dis.stand_unavailable_min * 60,
  durationFactor: operationsJson.duration_factor_range as [number, number],
  largePenalty: operationsJson.large_penalty,
  modelWeights: operationsJson.random_fleet.model_weights as Record<AircraftModel, number>,
};

// Scénario de démonstration du mock = scénario « tu701 » du backend (flotte et programme de vols).
const tu701 = scenariosJson.scenarios.find((s) => s.id === "tu701")!;
export const RESOURCES = (tu701.resources ?? airportJson.fleet) as Record<VehicleType, number>;
const schedule = flightsJson.schedules.find((s) => s.id === tu701.fleet)!;
export const INITIAL_FLIGHTS = schedule.flights.map((f) => ({
  flight: f.id, model: f.model as AircraftModel, stand: f.stand,
  arrival: hhmm(f.arrival) - CLOCK_ORIGIN_S, offblock: hhmm(f.departure) - CLOCK_ORIGIN_S,
}));
export const WARMUP_S = CLOCK_ORIGIN_S - hhmm(tu701.start ?? airportJson.clock_origin);

// Régression logistique apprise (ai/model.json)
export const MODEL = { mean: modelJson.mean, std: modelJson.std, w: modelJson.weights, b: modelJson.bias };
