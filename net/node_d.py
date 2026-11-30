"""
Nœud D (port 9004) -- dispatcher. LOGIQUE STUB (faux dispatch, pas les vraies politiques).

Architecture : les handlers réseau ne font qu'EMPILER dans une file de priorité ; un unique
thread de décision dépile. Priorité 0 = SAFETY_ALERT (passe avant tout, jamais réordonnée),
priorité 1 = le reste, FIFO. Chaque décision coûte ~2 ms simulées (calcul), ce qui fait
monter une file d'attente pendant la rafale et rend la priorité de la sécurité visible.

Pour chaque décision on journalise : type d'origine, latence événement->décision (ms, depuis
le ts de l'événement d'origine), temps passé en file (ms).
Phase 2 : remplacer decide() par dispatch.policies.prioritize + dispatch.admission.
"""
import queue
import threading
import time

from net.bus import BusNode, node_args, run_node, origin_of

SERVICE_S = 0.002
VEHICLES = {"fuel": ["FUEL1", "FUEL2"], "catering": ["CAT1", "CAT2"], "tractor": ["TRK1", "TRK2"],
            "cleaning": ["CLN1", "CLN2"], "maintenance": ["MNT1", "MNT2"],
            "baggage": ["BAG1", "BAG2", "BAG3"]}


def main(argv=None):
    args = node_args(argv)
    n = BusNode("D", log_dir=args.log_dir)
    q: "queue.PriorityQueue" = queue.PriorityQueue()
    seq = iter(range(1, 10**9))
    risk = {}
    broken = set()
    stop = threading.Event()

    def enqueue(msg):
        prio = 0 if msg["type"] == "SAFETY_ALERT" else 1
        q.put((prio, next(seq), msg, time.time()))

    for t in ("SAFETY_ALERT", "RISK_UPDATED", "VEHICLE_BREAKDOWN", "STAND_UNAVAILABLE",
              "RESOURCE_REQUEST", "JOB_LATE"):
        n.on(t, enqueue)

    def pick_vehicle(res):
        for v in VEHICLES.get(res, []):
            if v not in broken:
                return v
        return None

    def decide(prio, msg, t_recv):
        t0 = time.time()
        q_ms = (t0 - t_recv) * 1e3
        time.sleep(SERVICE_S / 2 if prio == 0 else SERVICE_S)        # calcul simulé
        decision_ts = time.time()
        origin = origin_of(msg)
        d, t = msg["data"], msg["type"]
        order, decision, granted = None, None, None
        if t == "SAFETY_ALERT":
            decision = "STOP_ZONE"
            order = {"action": "STOP_ZONE", "zone": d.get("zone")}
        elif t == "RISK_UPDATED":
            risk[d.get("rotation")] = d.get("risk", 0)
            ranking = sorted(risk, key=lambda r: -risk[r])
            decision = "RERANK"
            order = {"action": "PRIORITIZE", "ranking": ranking}
        elif t == "VEHICLE_BREAKDOWN":
            broken.add(d.get("vehicle"))
            decision = "REASSIGN_VEHICLE"
            spare = "FUEL2" if d.get("vehicle") == "FUEL1" else None
            order = {"action": "REPLACE_VEHICLE", "broken": d.get("vehicle"), "spare": spare}
        elif t == "STAND_UNAVAILABLE":
            decision = "MOVE_ROTATION"
            order = {"action": "MOVE_STAND", "from": d.get("stand"), "to": "S6"}
        elif t == "RESOURCE_REQUEST":
            veh = pick_vehicle(d.get("resource"))
            decision = "GRANT" if veh else "DENY"
            if veh:
                order = {"action": "SERVE", "rotation": d.get("rotation"), "vehicle": veh,
                         "resource": d.get("resource")}
                granted = {"rotation": d.get("rotation"), "resource": d.get("resource"),
                           "vehicle": veh}
        elif t == "JOB_LATE":
            decision = "ESCALATE"
        n.log("decision", decision=decision, origin_type=origin["type"], origin_id=origin["id"],
              latency_ms=round((decision_ts - origin["ts"]) * 1e3, 3), queue_ms=round(q_ms, 3),
              prio=prio, queue_depth=q.qsize())
        if order:
            n.emit("DISPATCH_ORDER", ["E"], {**order, "origin": origin})
        if granted:
            n.emit("RESOURCE_GRANTED", ["B"], {**granted, "origin": origin})
        n.emit("DISPATCH_DECISION", ["B", "A"], {"decision": decision, "origin": origin})

    def worker():
        while not stop.is_set():
            try:
                prio, _, msg, t_recv = q.get(timeout=0.1)
            except queue.Empty:
                continue
            try:
                decide(prio, msg, t_recv)
            except Exception as e:
                n.log("decide_error", error=repr(e))

    threading.Thread(target=worker, daemon=True, name="D-decide").start()
    run_node(n, args)
    stop.set()


if __name__ == "__main__":
    main()
