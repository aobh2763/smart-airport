// Source de données : même interface pour le mock (données factices), le WebSocket live
// (gateway, plus tard) et le replay. Le reste du front ne sait pas d'où viennent les messages.
import type { Ack, Command, ServerMessage } from "../types";
import { MockAirport } from "../mock/sim";

export interface Source {
  readonly kind: "mock" | "live" | "replay";
  onMessage(fn: (m: ServerMessage) => void): void;
  send(cmd: Command): Promise<Ack>;
  start(): void;
}

let req = 1;

export class MockSource implements Source {
  readonly kind = "mock" as const;
  private sim = new MockAirport();
  private fn: ((m: ServerMessage) => void) | null = null;
  onMessage(fn: (m: ServerMessage) => void) { this.fn = fn; }
  start() { this.sim.on((m) => this.fn?.(m)); this.sim.start(); }
  async send(cmd: Command): Promise<Ack> {
    const r = this.sim.command(cmd);
    return { kind: "ack", req: req++, ok: r.ok, error: r.error };
  }
}

export class LiveSource implements Source {
  readonly kind = "live" as const;
  private ws: WebSocket | null = null;
  private fn: ((m: ServerMessage) => void) | null = null;
  private pending = new Map<number, (a: Ack) => void>();
  private delay = 500;
  constructor(private url: string, private onStatus: (s: "connecting" | "open" | "closed") => void) {}
  onMessage(fn: (m: ServerMessage) => void) { this.fn = fn; }
  start() {
    this.onStatus("connecting");
    const ws = new WebSocket(this.url);
    this.ws = ws;
    ws.onopen = () => { this.delay = 500; this.onStatus("open"); };
    ws.onmessage = (e) => {
      const m = JSON.parse(e.data) as ServerMessage;
      if (m.kind === "ack") { this.pending.get(m.req)?.(m); this.pending.delete(m.req); return; }
      this.fn?.(m);
    };
    ws.onclose = () => {
      this.onStatus("closed");
      setTimeout(() => this.start(), this.delay);
      this.delay = Math.min(5000, this.delay * 2);
    };
  }
  send(cmd: Command): Promise<Ack> {
    const id = req++;
    return new Promise((resolve) => {
      if (!this.ws || this.ws.readyState !== WebSocket.OPEN) return resolve({ kind: "ack", req: id, ok: false, error: "non connecté" });
      this.pending.set(id, resolve);
      this.ws.send(JSON.stringify({ ...cmd, req: id }));
      setTimeout(() => { if (this.pending.has(id)) { this.pending.delete(id); resolve({ kind: "ack", req: id, ok: false, error: "pas de réponse" }); } }, 3000);
    });
  }
}
