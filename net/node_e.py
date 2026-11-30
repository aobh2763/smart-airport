"""
Nœud E (port 9005) -- véhicules. LOGIQUE STUB : exécute les ordres, simule le terrain.
  * VEHICLE_BREAKDOWN reçu de A -> véhicule BROKEN, déclaré à D et B (origine propagée)
  * DISPATCH_ORDER SERVE -> JOB_STARTED, puis JOB_COMPLETED après ~10 ms (pool de 4 threads)
  * DISPATCH_ORDER STOP_ZONE -> arrêt de la zone (journalisé)
Journalise la latence événement->ordre reçu (kind=order_received).
Phase 2 : brancher sim.engine.Airport (inject / step / snapshot).
"""
import time
import zlib
from concurrent.futures import ThreadPoolExecutor

from net.bus import BusNode, node_args, run_node, origin_of


def main(argv=None):
    args = node_args(argv)
    n = BusNode("E", log_dir=args.log_dir)
    pool = ThreadPoolExecutor(max_workers=4)
    vehicles = {v: "IDLE" for v in
                ["FUEL1", "FUEL2", "CAT1", "CAT2", "TRK1", "TRK2", "CLN1", "CLN2",
                 "MNT1", "MNT2", "BAG1", "BAG2", "BAG3"]}

    def breakdown(msg):
        v = msg["data"].get("vehicle")
        vehicles[v] = "BROKEN"
        n.emit("VEHICLE_BREAKDOWN", ["D", "B"], {"vehicle": v, "origin": origin_of(msg)})

    def safety(msg):
        n.log("zone_stopped_local", zone=msg["data"].get("zone"))

    def serve(order_msg):
        d = order_msg["data"]
        n.emit("JOB_STARTED", ["B"], {"rotation": d.get("rotation"), "vehicle": d.get("vehicle"),
                                      "job": d.get("resource"), "origin": origin_of(order_msg)})
        time.sleep(0.010)                                   # exécution simulée
        late = zlib.crc32((d.get("rotation", "") + str(d.get("resource"))).encode()) % 10 == 0
        n.emit("JOB_COMPLETED", ["B"], {"rotation": d.get("rotation"), "vehicle": d.get("vehicle"),
                                        "job": d.get("resource"), "late": late,
                                        "origin": origin_of(order_msg)})

    def on_order(msg):
        o = origin_of(msg)
        n.log("order_received", action=msg["data"].get("action"), origin_type=o["type"],
              origin_id=o["id"], latency_ms=round((time.time() - o["ts"]) * 1e3, 3))
        if msg["data"].get("action") == "SERVE":
            pool.submit(serve, msg)

    n.on("VEHICLE_BREAKDOWN", lambda m: breakdown(m) if m["src"] == "A" else None)
    n.on("SAFETY_ALERT", safety)
    n.on("DISPATCH_ORDER", on_order)
    run_node(n, args)
    pool.shutdown(wait=False)


if __name__ == "__main__":
    main()
