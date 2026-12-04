"""
Nœud D (port 9004) -- DÉCISION : dispatcher des véhicules, portes, sécurité.

Architecture :
  * Les handlers réseau ne font qu'EMPILER dans une file de priorité ; UN thread de décision
    dépile. Priorité 0 = SAFETY_ALERT (passe devant tout, jamais réordonnée par l'IA),
    priorité 1 = files de véhicules de E, priorité 2 = escalades (JOB_LATE, pannes).
  * Décision véhicules = `dispatch.decide.order_requests` : la MÊME fonction que le moteur en
    mode local (politique FCFS / MARGIN / AI, puis contrôle d'admission). Les rotations arrivent
    sérialisées dans le RESOURCE_REQUEST de E.
  * Politique AI : risque fourni par C (RISK_UPDATED), s'il a moins de `risk_max_age_s` ;
    sinon la décision passe en MARGIN (mode dégradé, raison journalisée).
  * Portes : `gate_workers` threads traitent les demandes en parallèle ; la réservation est
    protégée par le moniteur `dispatch.gates.GateBoard` (sémaphore + verrou).
Chaque décision est journalisée avec sa latence depuis l'événement d'origine.
"""
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from common.config import POLICIES, default_config
from common.models import Rotation
from dispatch import decide
from dispatch.gates import GateBoard
from dispatch.risk import risk as risk_fn
from net.bus import BusNode, node_args, run_node, origin_of


def main(argv=None):
    args = node_args(argv)
    cfg = default_config()
    rt = cfg.realtime
    n = BusNode("D", log_dir=args.log_dir, mirror=None if args.no_mirror else "G")
    q: "queue.PriorityQueue" = queue.PriorityQueue()
    seq = iter(range(1, 10**9))
    lock = threading.Lock()
    st = {"policy": args.policy or cfg.default_policy}
    risks = {}                                     # rotation -> (risque, horodatage mural)
    gates = GateBoard(cfg.stands)
    gate_pool = ThreadPoolExecutor(max_workers=max(1, cfg.gate_workers), thread_name_prefix="D-gate")
    stop = threading.Event()
    cost_s = rt.get("decision_cost_ms", 0.0) / 1000.0

    def log_decision(decision, msg, prio, t_recv, **extra):
        origin = origin_of(msg)
        now = time.time()
        n.log("decision", decision=decision, origin_type=origin["type"], origin_id=origin["id"],
              latency_ms=round((now - origin["ts"]) * 1e3, 3), queue_ms=round((now - t_recv) * 1e3, 3),
              prio=prio, queue_depth=q.qsize(), **extra)

    # --- réception -------------------------------------------------------------------------------
    def on_request(msg):
        if msg["data"].get("kind") == "gates":
            gate_pool.submit(decide_gate, msg, time.time())
        else:
            q.put((1, next(seq), msg, time.time()))

    n.on("RESOURCE_REQUEST", on_request)
    n.on("SAFETY_ALERT", lambda m: q.put((0, next(seq), m, time.time())))
    n.on("JOB_LATE", lambda m: q.put((2, next(seq), m, time.time())))
    n.on("VEHICLE_BREAKDOWN", lambda m: q.put((2, next(seq), m, time.time())))

    def on_risk(msg):
        d = msg["data"]
        with lock:
            risks[d.get("rotation")] = (float(d.get("risk", 0.0)), time.time())
        o = origin_of(msg)
        n.log("risk_received", rotation=d.get("rotation"), risk=d.get("risk"), origin_type=o["type"],
              latency_ms=round((time.time() - o["ts"]) * 1e3, 3), infer_ms=d.get("infer_ms"))

    n.on("RISK_UPDATED", on_risk)

    def on_control(msg):
        d = msg["data"]
        if d.get("action") == "set_policy" and d.get("policy") in POLICIES:
            st["policy"] = d["policy"]
            n.emit("DISPATCH_DECISION", ["A", "B"], {"decision": "SET_POLICY", "policy": d["policy"],
                                                     "origin": origin_of(msg)})
        elif d.get("action") == "reset":
            with lock:
                risks.clear()
            gates.reset()

    n.on("CONTROL", on_control)

    # --- décisions -------------------------------------------------------------------------------
    def decide_vehicles(msg, t_recv):
        d = msg["data"]
        rotations = {rid: Rotation.from_dict(r) for rid, r in d["rotations"].items()}
        policy = st["policy"]
        override = None
        if policy == "AI":
            now = time.time()
            with lock:
                override = {r: v for r, (v, ts) in risks.items()
                            if r in rotations and now - ts <= cfg.risk_max_age_s}
        t0 = time.perf_counter()
        ordered, reason = decide.order_requests(
            d["resource"], d["requests"], rotations, d["sim_t"], policy, risk_fn, cfg,
            free=d["free"], busy_remaining=d["busy_remaining"], aircraft_models=d["models"],
            vehicle_slots=[tuple(s) for s in d.get("vehicle_slots", [])], risk_override=override)
        decide_ms = (time.perf_counter() - t0) * 1e3
        used = ordered[0].get("policy_used", policy) if ordered else policy
        n.emit("DISPATCH_ORDER", ["E"], {
            "action": "ORDER", "kind": "vehicles", "key": d["key"], "batch": d["batch"],
            "resource": d["resource"], "order": [[r["rotation"], r["job"]] for r in ordered],
            "reason": reason, "policy_used": used, "origin": origin_of(msg), "quiet": True})
        log_decision("ORDER", msg, 1, t_recv, resource=d["resource"], policy=policy, policy_used=used,
                     n_requests=len(d["requests"]), decide_ms=round(decide_ms, 4),
                     risk_from_c=bool(override))

    def decide_gate(msg, t_recv):
        d = msg["data"]
        rot = d["rotation"]
        gate = gates.reserve(rot, d["from"], d["candidates"], work_s=0.005)
        origin = origin_of(msg)
        if gate:
            n.emit("DISPATCH_ORDER", ["E"], {"action": "MOVE_STAND", "kind": "gates", "key": rot,
                                             "batch": d["batch"], "rotation": rot, "from": d["from"],
                                             "to": gate, "origin": origin})
            n.emit("DISPATCH_DECISION", ["A", "B"], {"decision": "MOVE_STAND", "rotation": rot,
                                                     "from": d["from"], "to": gate, "origin": origin,
                                                     "reason": "réservation atomique (GateBoard)"})
        else:
            n.emit("DISPATCH_ORDER", ["E"], {"action": "HOLD", "kind": "gates", "key": rot,
                                             "batch": d["batch"], "rotation": rot, "origin": origin,
                                             "quiet": True})
        log_decision("MOVE_STAND" if gate else "HOLD", msg, 1, t_recv, rotation=rot, gate=gate,
                     candidates=d["candidates"], thread=threading.current_thread().name,
                     conflicts_avoided=gates.conflicts_avoided)

    def decide_one(prio, msg, t_recv):
        if cost_s:
            time.sleep(cost_s)                                   # coût de calcul (étude de charge)
        t, d = msg["type"], msg["data"]
        if t == "SAFETY_ALERT":
            stand = d.get("stand")
            n.emit("DISPATCH_ORDER", ["E"], {"action": "STOP_ZONE", "stand": stand, "origin": origin_of(msg)})
            n.emit("DISPATCH_DECISION", ["A", "B"], {"decision": "STOP_ZONE", "stand": stand,
                                                     "origin": origin_of(msg)})
            log_decision("STOP_ZONE", msg, prio, t_recv, stand=stand,
                         deadline_ms=rt["safety_deadline_ms"])
        elif t == "RESOURCE_REQUEST":
            decide_vehicles(msg, t_recv)
        elif t == "JOB_LATE":
            log_decision("ESCALATE", msg, prio, t_recv, rotation=d.get("rotation"))
        elif t == "VEHICLE_BREAKDOWN":
            log_decision("REQUEUE", msg, prio, t_recv, vehicle=d.get("vehicle"),
                         interrupted=d.get("interrupted_job"))

    def worker():
        while not stop.is_set():
            try:
                prio, _, msg, t_recv = q.get(timeout=0.1)
            except queue.Empty:
                continue
            try:
                decide_one(prio, msg, t_recv)
            except Exception as e:
                n.log("decide_error", error=repr(e), type=msg["type"])

    threading.Thread(target=worker, daemon=True, name="D-decide").start()
    try:
        run_node(n, args)
    finally:
        stop.set()
        gate_pool.shutdown(wait=False)


if __name__ == "__main__":
    main()
