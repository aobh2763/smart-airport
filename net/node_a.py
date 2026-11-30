"""
Nœud A (port 9001) -- opérations vols. LOGIQUE STUB : génère les événements du scénario demo.
Phase 2 : à brancher sur de vrais événements (inject du moteur).

Scénario (offsets en secondes réelles depuis t0) :
  0.5 FLIGHT_DELAY   R3 +25 min          -> B   (B -> C -> D : chaîne avec inférence)
  1.0 VEHICLE_BREAKDOWN FUEL1            -> E   (E le déclare à D et B)
  1.5 STAND_UNAVAILABLE S4 (30 min)      -> B, D
  2.0 MAINTENANCE_ALERT R5               -> B
  3.02 SAFETY_ALERT zone S2              -> D   (arrive pendant la rafale de demandes de B)
"""
from net.bus import BusNode, node_args, run_node


def main(argv=None):
    args = node_args(argv)
    n = BusNode("A", log_dir=args.log_dir)

    # A reçoit les décisions (retour d'information aux opérations vols)
    n.on("DISPATCH_DECISION", lambda m: n.log(
        "decision_seen", id=m["id"], decision=m["data"].get("decision"),
        origin_type=m["data"].get("origin", {}).get("type")))

    def event(type, dsts, data):
        def fire():
            msg = n.emit(type, dsts, data)
            n.log("event", id=msg["id"], type=type, msg_ts=msg["ts"])
        return fire

    schedule = [
        (0.5, event("FLIGHT_DELAY", ["B"], {"rotation": "R3", "delay_min": 25})),
        (1.0, event("VEHICLE_BREAKDOWN", ["E"], {"vehicle": "FUEL1"})),
        (1.5, event("STAND_UNAVAILABLE", ["B", "D"], {"stand": "S4", "duration_min": 30})),
        (2.0, event("MAINTENANCE_ALERT", ["B"], {"rotation": "R5", "severity": 2})),
        (3.02, event("SAFETY_ALERT", ["D", "E"], {"zone": "S2", "kind": "fuel_spill"})),
    ]
    run_node(n, args, schedule)


if __name__ == "__main__":
    main()
