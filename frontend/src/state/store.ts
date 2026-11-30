// État côté front : dernier hello, deux derniers snapshots (pour l'interpolation), journal d'événements.
import type { BusEvent, Hello, ServerMessage, Snapshot } from "../types";

export class Store {
  hello: Hello | null = null;
  prev: Snapshot | null = null;
  cur: Snapshot | null = null;
  private prevAt = 0;
  private curAt = 0;
  events: BusEvent[] = [];
  private eventFns: ((e: BusEvent) => void)[] = [];
  private helloFns: ((h: Hello) => void)[] = [];

  push(m: ServerMessage) {
    if (m.kind === "hello") { this.hello = m; this.helloFns.forEach((f) => f(m)); return; }
    if (m.kind === "snapshot") {
      this.prev = this.cur; this.prevAt = this.curAt;
      this.cur = m; this.curAt = performance.now();
      return;
    }
    if (m.kind === "event") {
      this.events.push(m);
      if (this.events.length > 600) this.events.splice(0, this.events.length - 600);
      this.eventFns.forEach((f) => f(m));
    }
  }

  onEvent(f: (e: BusEvent) => void) { this.eventFns.push(f); }
  onHello(f: (h: Hello) => void) { this.helloFns.push(f); if (this.hello) f(this.hello); }

  /** Avancement entre les deux derniers snapshots (0..1) : la scène est rendue un snapshot en retard. */
  alpha(now = performance.now()): number {
    const span = this.curAt - this.prevAt;
    if (!this.prev || span <= 0) return 1;
    return Math.max(0, Math.min(1, (now - this.curAt) / span));
  }

  /** Heure de simulation interpolée (s). */
  simTime(now = performance.now()): number {
    if (!this.cur) return 0;
    if (!this.prev) return this.cur.t;
    return this.prev.t + (this.cur.t - this.prev.t) * this.alpha(now);
  }

  clockSeconds(now = performance.now()): number {
    return (this.hello?.clock_origin_s ?? 0) + this.simTime(now);
  }
}
