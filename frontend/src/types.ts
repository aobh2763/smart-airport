// Types du protocole gateway <-> front (frontend/design.md §4).
// Les noms et les valeurs reprennent ceux du moteur Python (sim/engine.py, common/models.py).

export type NodeId = "A" | "B" | "C" | "D" | "E" | "G";
export type Policy = "FCFS" | "MARGIN" | "AI";
export type AircraftModel = "small" | "medium" | "large";
export type VehicleType = "fuel" | "catering" | "tractor" | "cleaning" | "baggage" | "maintenance";
export type RotationState = "ARRIVING" | "AT_STAND" | "PUSHBACK" | "TAXI_OUT" | "DEPARTED";
export type VehicleState = "IDLE" | "MOVING" | "WORKING" | "BROKEN";
export type JobStatus = "PENDING" | "WAITING_RESOURCE" | "RUNNING" | "DONE" | "LATE";

export interface XY { x: number; y: number }

export interface Layout {
  stands: Record<string, XY & { heading: number }>;
  depot: XY;
  runway: { x1: number; y1: number; x2: number; y2: number };
  holding: XY;
}

export interface Hello {
  kind: "hello";
  mode: "mock" | "live" | "standalone" | "replay";
  layout: Layout;
  aircraft_models: Record<string, AircraftModel>;
  labels: Record<string, string>;          // "R1" -> "TU701", "S2" -> "G12"
  policies: Policy[];
  nodes: NodeId[];
  time_scale: number;
  clock_origin_s: number;                  // t = 0 correspond à cette heure (s depuis minuit)
}

export interface Job {
  name: string;
  status: JobStatus;
  progress: number;
  resource: VehicleType | null;
  vehicle: string | null;
  requested_at?: number | null;
}

export interface Rotation {
  id: string;
  flight?: string;        // numéro de vol affiché (TU701…)
  aircraft: string;
  stand: string;
  offblock: number;
  state: RotationState;
  jobs: Job[];
  risk: number;
  margin: number;
  arrival: number;
  delay_min: number;
  departed_at: number | null;
  on_time: boolean | null;
  model?: AircraftModel;
}

export interface AircraftPos {
  id: string;
  x: number;
  y: number;
  z?: number;          // altitude (m) : fourni par le mock pour l'approche et le décollage
  heading: number;
  state: RotationState;
  model?: AircraftModel;
}

export interface Vehicle {
  id: string;
  type: VehicleType;
  x: number;
  y: number;
  state: VehicleState;
  target: string | null;
  rotation: string | null;
  heading?: number;      // fourni par le mock : cap réel (pas de glissement latéral)
  speed?: number;        // m/s
  job?: string | null;
  served?: number;       // jobs terminés depuis le début
  reversing?: boolean;
}

export interface Stand {
  id: string;
  x: number;
  y: number;
  heading: number;
  available: boolean;
  occupied_by: string | null;
  hold_until?: number | null;
  available_at?: number | null;
}

export interface ResourceMetric { free: number; total: number; queue: number }

export interface Metrics {
  on_time: number;
  missed: number;
  total_delay_min: number;
  avg_response_ms: number;
  resources: Record<VehicleType, ResourceMetric>;
}

export interface Snapshot {
  kind: "snapshot";
  t: number;
  policy: Policy;
  speed: number;
  paused?: boolean;
  wall_ts: number;
  rotations: Rotation[];
  vehicles: Vehicle[];
  aircraft: AircraftPos[];
  stands: Stand[];
  metrics: Metrics;
}

export interface BusEvent {
  kind: "event";
  id: number;
  type: string;
  src: NodeId;
  dst: NodeId;
  ts: number;            // temps simulé (s)
  latency_ms?: number;
  data: Record<string, unknown>;
}

export interface Ack { kind: "ack"; req: number; ok: boolean; error?: string }

export type ServerMessage = Hello | Snapshot | BusEvent | Ack;

export type InjectName =
  | "FLIGHT_DELAY" | "STAND_UNAVAILABLE" | "SAFETY_ALERT" | "VEHICLE_BREAKDOWN" | "MAINTENANCE_ALERT" | "SECURITY_QUEUE" | "FLIGHT_ADDED";

export type Command =
  | { kind: "inject"; name: InjectName; data: Record<string, unknown> }
  | { kind: "set_policy"; policy: Policy }
  | { kind: "pause" }
  | { kind: "resume" }
  | { kind: "set_speed"; time_scale: number }
  | { kind: "reset"; seed?: number; scenario?: string }
  | { kind: "scenario"; name: "tu701" };

export const VEHICLE_TYPES: VehicleType[] = ["fuel", "baggage", "catering", "cleaning", "maintenance", "tractor"];
