"""
Nœud B (port 9002) -- suivi des rotations. Table simplifiée (pas encore le moteur).
Tient la table des rotations (6 rotations, off-block en minutes sim), met à jour les retards,
demande une prédiction à C, reçoit le risque, suit les jobs (JOB_STARTED/COMPLETED -> JOB_LATE).
Génère aussi la « rafale de demandes » de ressources (40 RESOURCE_REQUEST en ~20 ms) à t0+3.0.
Phase 2 : la table viendra du moteur Airport.snapshot().
"""
import threading

from net.bus import BusNode, node_args, run_node, origin_of

RESOURCES = ["fuel", "catering", "tractor", "cleaning", "maintenance", "baggage"]


def main(argv=None):
    args = node_args(argv)
    n = BusNode("B", log_dir=args.log_dir)
    lock = threading.Lock()
    # margin_s : marge estimée (s) = off-block - fin prévue des jobs. 15 min au départ, puis
    # réduite par les retards et les rallongements de maintenance (estimation de la table stub).
    table = {f"R{i}": {"stand": f"S{i}", "offblock_min": 60 + 5 * (i - 1), "risk": 0.2,
                       "state": "AT_STAND", "jobs_done": 0, "margin_s": 900.0,
                       "delay_min": 0.0} for i in range(1, 7)}

    def predict(msg):
        """Met à jour la table puis demande une prédiction de risque à C."""
        d = msg["data"]
        rot = d.get("rotation")
        with lock:
            row = table.get(rot)
            if row is None:
                return
            if msg["type"] == "FLIGHT_DELAY":
                # l'off-block ne bouge pas : un retard d'arrivée consomme la marge
                row["delay_min"] += d.get("delay_min", 0)
                row["margin_s"] -= 60.0 * d.get("delay_min", 0)
            elif msg["type"] == "MAINTENANCE_ALERT":
                row["margin_s"] -= 300.0 * d.get("severity", 1)     # ~5 min de contrôle en plus par niveau
            # mêmes variables que dispatch.risk.features_for (entrées du modèle appris)
            feats = {"margin_s": row["margin_s"], "delay_min": row["delay_min"], "waiting_jobs": 0,
                     "remaining_jobs": max(0, 9 - row["jobs_done"]), "queue_len": 0}
        n.emit("PREDICT_REQUEST", ["C"], {"rotation": rot, "features": feats,
                                          "origin": origin_of(msg)})

    n.on("FLIGHT_DELAY", predict)
    n.on("MAINTENANCE_ALERT", predict)

    def on_risk(msg):
        with lock:
            row = table.get(msg["data"].get("rotation"))
            if row:
                row["risk"] = msg["data"]["risk"]

    n.on("RISK_UPDATED", on_risk)

    def on_job_completed(msg):
        d = msg["data"]
        with lock:
            row = table.get(d.get("rotation"))
            if row:
                row["jobs_done"] += 1
        if d.get("late"):
            n.emit("JOB_LATE", ["D"], {"rotation": d.get("rotation"), "job": d.get("job"),
                                       "origin": origin_of(msg)})

    n.on("JOB_COMPLETED", on_job_completed)
    n.on("JOB_STARTED", lambda m: n.log("job_started", rotation=m["data"].get("rotation")))
    for t in ("STAND_UNAVAILABLE", "DISPATCH_DECISION", "RESOURCE_GRANTED", "VEHICLE_BREAKDOWN"):
        n.on(t, lambda m: None)          # reçus, enregistrés par le journal

    def burst():
        """Rafale : 40 demandes de ressources sur 6 rotations, espacées d'environ 0,5 ms."""
        import time
        for k in range(40):
            n.emit("RESOURCE_REQUEST", ["D"], {"rotation": f"R{1 + k % 6}",
                                               "resource": RESOURCES[k % 6],
                                               "since": time.time(), "burst_k": k})
            time.sleep(0.0005)
        n.log("burst_done", count=40)

    def final():
        with lock:
            n.log("table_final", table=table)

    run_node(n, args, [(3.0, burst), (args.duration - 0.1, final)])


if __name__ == "__main__":
    main()
