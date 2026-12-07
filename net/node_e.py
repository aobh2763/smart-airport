"""
Nœud E (port 9005) -- TERRAIN : jumeau numérique. Héberge le vrai moteur `sim.engine.Airport`.

Tâche périodique (sim/runner.py) : toutes les 100 ms réelles, le moteur avance de 100 ms × time_scale.
Après chaque pas, E :
  * publie les événements du moteur (jobs, départs, pannes, véhicules attribués) vers B ;
  * publie ses files de véhicules en attente vers D (RESOURCE_REQUEST, un lot par type) et ses
    demandes de porte (resource="stand"), puis applique le DISPATCH_ORDER reçu ;
    ÉCHÉANCE 200 ms : sans réponse de D, E décide seul en MARGIN (mode dégradé, journalisé) ;
  * envoie la table de suivi à B (2 Hz), l'horloge simulée à A (1 Hz), l'état complet à G (10 Hz).
Événements reçus de A : appliqués localement et immédiatement (Edge). SAFETY_ALERT : l'arrêt du
stand est appliqué ici sans attendre D (échéance 50 ms mesurée).
"""
import threading
import time

from common.config import default_config
from net.bus import BusNode, node_args, run_node, origin_of
from sim.runner import EngineRunner

TO_B = ("JOB_STARTED", "JOB_COMPLETED", "FLIGHT_DEPARTED", "FLIGHT_MISSED", "JOB_LATE",
        "RESOURCE_GRANTED", "VEHICLE_BREAKDOWN")
ECHO = ("FLIGHT_DELAY", "STAND_UNAVAILABLE", "SAFETY_ALERT", "MAINTENANCE_ALERT", "SECURITY_QUEUE", "FLIGHT_ADDED")
FROM_A = ECHO + ("VEHICLE_BREAKDOWN",)


def main(argv=None):
    args = node_args(argv)
    cfg = default_config()
    rt = cfg.realtime
    n = BusNode("E", log_dir=args.log_dir, mirror=None if args.no_mirror else "G")
    deadline_s = rt["dispatch_deadline_ms"] / 1000.0
    lock = threading.Lock()
    outstanding = {}                 # (kind, key) -> {"batch", "sent", "sig", "msg"}
    answered = {}                    # (kind, key) -> signature déjà traitée (HOLD de D)
    batch_ids = iter(range(1, 10**9))
    state = {"last_track": 0.0, "last_clock": 0.0}

    def publish(runner, events):
        now = time.time()
        ap = runner.ap
        for ev in events:
            typ, d = ev["type"], dict(ev["data"])
            if typ in ECHO:
                continue                                       # déjà diffusé par A
            if typ == "DISPATCH_DECISION":
                if d.get("decision") == "MOVE_STAND" and "DÉGRADÉ" in d.get("reason", ""):
                    n.post_emit("DISPATCH_DECISION", ["A", "B"], {**d, "sim_t": ev["ts"], "src_decision": "E"})
                continue
            if typ in TO_B:
                dsts = ["B", "D"] if typ == "VEHICLE_BREAKDOWN" else ["B"]
                n.post_emit(typ, dsts, {**d, "sim_t": ev["ts"]})
        # --- files en attente -> D (un lot par file, renvoyé si la file change) ---------------
        reqs = ap.remote_requests()
        live = set()
        for kind, items in reqs.items():
            for key, payload in items.items():
                live.add((kind, key))
                if kind == "vehicles":
                    sig = tuple(sorted((r["rotation"], r["job"]) for r in payload["requests"]))
                else:
                    sig = (payload["from"], tuple(payload["candidates"]))
                with lock:
                    out = outstanding.get((kind, key))
                    if out and out["sig"] == sig:
                        if now - out["sent"] > deadline_s:          # échéance dépassée : repli local
                            runner.ap.remote_fallback(kind, key)
                            n.log("dispatch_fallback", kind=kind, key=key, batch=out["batch"],
                                  waited_ms=round((now - out["sent"]) * 1e3, 1))
                            del outstanding[(kind, key)]
                        continue
                    if answered.get((kind, key)) == sig:
                        continue
                    batch = next(batch_ids)
                    data = {"kind": kind, "key": key, "batch": batch, "sim_t": runner.t, **payload}
                    if kind == "gates":
                        data["resource"] = "stand"
                    else:
                        data["rotation"] = payload["requests"][0]["rotation"]
                    msg = n.post_emit("RESOURCE_REQUEST", ["D"], data)
                    outstanding[(kind, key)] = {"batch": batch, "sent": now, "sig": sig, "msg_ts": msg["ts"]}
        with lock:
            for k in [k for k in outstanding if k not in live]:
                del outstanding[k]
            for k in [k for k in answered if k not in live]:
                del answered[k]
        # --- état -> G (10 Hz), suivi -> B (2 Hz), horloge -> A (1 Hz) --------------------------
        snap = runner.snapshot()
        snap["meta"] = runner.hello("live")
        n.to_gateway(n_msg("STATE_SNAPSHOT", {"snapshot": snap}))
        if now - state["last_track"] >= 1.0 / rt["tracking_hz"]:
            state["last_track"] = now
            n.post_emit("STATE_SNAPSHOT", ["B"], {"table": ap.tracking_table(), "sim_t": runner.t})
        if now - state["last_clock"] >= rt["clock_sync_s"]:
            state["last_clock"] = now
            n.post_emit("CONTROL", ["A"], {"action": "clock", "sim_t": runner.t,
                                           "time_scale": runner.time_scale, "paused": runner.paused})

    def n_msg(typ, data):
        from net.bus import make_msg
        return make_msg(typ, "E", data)

    def on_reset(runner):
        with lock:
            outstanding.clear()
            answered.clear()
        state["last_clock"] = 0.0

    runner = EngineRunner(seed=args.seed, scenario=args.scenario, policy=args.policy,
                          dispatch_mode="remote", scripted_events=False, config=cfg,
                          on_tick=publish, on_reset=on_reset, time_scale=args.speed)

    # --- événements de A : appliqués localement (Edge) ------------------------------------------
    def from_a(msg):
        t_recv = time.time()
        ok, err = runner.command({"kind": "inject", "name": msg["type"], "data": msg["data"]})
        applied = time.time()
        n.log("applied", type=msg["type"], ok=ok, error=err, origin_id=msg["id"],
              latency_ms=round((applied - msg["ts"]) * 1e3, 3),
              apply_ms=round((applied - t_recv) * 1e3, 3),
              deadline_ms=rt["safety_deadline_ms"] if msg["type"] == "SAFETY_ALERT" else None)

    for t in FROM_A:
        n.on(t, lambda m: from_a(m) if m["src"] == "A" else None)

    # --- ordres de D ------------------------------------------------------------------------------
    def on_order(msg):
        d = msg["data"]
        o = origin_of(msg)
        action = d.get("action")
        lat = round((time.time() - o["ts"]) * 1e3, 3)
        if action == "STOP_ZONE":
            n.log("order_received", action=action, origin_type=o["type"], origin_id=o["id"], latency_ms=lat)
            return
        kind = "gates" if action in ("MOVE_STAND", "HOLD") else "vehicles"
        key = d.get("key")
        with lock:
            out = outstanding.get((kind, key))
            if not out or out["batch"] != d.get("batch"):
                n.log("order_stale", action=action, key=key, batch=d.get("batch"))
                return
            del outstanding[(kind, key)]
            if action == "HOLD":
                answered[(kind, key)] = out["sig"]
        if action == "ORDER":
            runner.ap.apply_remote_order("vehicles", key, {"order": d.get("order", []), "reason": d.get("reason", ""),
                                                           "policy_used": d.get("policy_used")})
        elif action == "MOVE_STAND":
            runner.ap.apply_remote_order("gates", key, {"stand": d["to"]})
        n.log("order_received", action=action, origin_type=o["type"], origin_id=o["id"], latency_ms=lat,
              key=key, deadline_ms=rt["dispatch_deadline_ms"])

    n.on("DISPATCH_ORDER", on_order)

    # --- commandes de la gateway ------------------------------------------------------------------
    def on_control(msg):
        d = msg["data"]
        cmd = {"kind": d.get("action"), **{k: v for k, v in d.items() if k != "action"}}
        ok, err = runner.command(cmd)
        n.log("control", action=d.get("action"), ok=ok, error=err)
        if d.get("action") in ("set_speed", "pause", "resume", "reset"):
            state["last_clock"] = 0.0                       # A recale son horloge tout de suite

    n.on("CONTROL", on_control)

    def final():
        n.log("engine_timing", **runner.timing())
        n.log("final_metrics", metrics=runner.ap.metrics(), sim_t=runner.t,
              scenario=runner.ap.scenario, policy=runner.ap.policy)

    try:
        schedule = [(0.0, runner.start)]                  # la tâche périodique démarre à t0
        if args.duration > 0:
            schedule.append((max(0.0, args.duration - 0.3), final))
        run_node(n, args, schedule=schedule)
    finally:
        runner.stop()


if __name__ == "__main__":
    main()
