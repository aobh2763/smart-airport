"""
Nœud B (port 9002) -- SUIVI des rotations (et de la file passagers).

* Table des rotations alimentée par E (STATE_SNAPSHOT « table », 2 Hz) : les vraies variables du
  modèle IA (`dispatch.risk.features_for` calculées par le moteur), l'état et la porte.
* Détecte les situations à analyser et demande une prédiction à C (PREDICT_REQUEST) :
    - tout de suite sur un événement de A (retard, maintenance, file de sécurité, porte fermée),
      avec les variables corrigées de l'effet attendu de l'événement ;
    - quand la marge a changé de plus de `predict_margin_change_s`, ou que le nombre de jobs restants
      ou en attente a changé, et au moins toutes les `predict_refresh_s` (risque jamais périmé chez D).
* Suit les jobs (E) et escalade vers D les jobs en retard (JOB_LATE).
Paramètres : data/system.json (realtime) et data/operations.json (security_queue).
"""
import threading
import time

from common.config import default_config
from net.bus import BusNode, node_args, run_node, origin_of


def main(argv=None):
    args = node_args(argv)
    cfg = default_config()
    rt = cfg.realtime
    n = BusNode("B", log_dir=args.log_dir, mirror=None if args.no_mirror else "G")
    lock = threading.Lock()
    table = {}            # rotation -> ligne de E
    last = {}             # rotation -> {"t", "margin", "rem", "wait"} de la dernière prédiction
    risk = {}

    def request(rot, feats, origin, why):
        with lock:
            last[rot] = {"t": time.time(), "margin": feats.get("margin_s", 0.0),
                         "rem": feats.get("remaining_jobs"), "wait": feats.get("waiting_jobs")}
        data = {"rotation": rot, "features": feats, "why": why}
        if origin:
            data["origin"] = origin
        n.emit("PREDICT_REQUEST", ["C"], data)

    def on_table(msg):
        rows = msg["data"].get("table", {})
        todo = []
        now = time.time()
        with lock:
            table.clear()
            table.update(rows)
            for rot, row in rows.items():
                f = row["features"]
                p = last.get(rot)
                if p and now - p["t"] < rt["predict_min_interval_s"]:
                    continue
                why = None
                if p is None:
                    why = "nouvelle rotation"
                elif abs(f["margin_s"] - p["margin"]) >= rt["predict_margin_change_s"]:
                    why = "marge modifiée"
                elif f["remaining_jobs"] != p["rem"] or f["waiting_jobs"] != p["wait"]:
                    why = "avancement des jobs"
                elif now - p["t"] >= rt["predict_refresh_s"]:
                    why = "rafraîchissement"
                if why:
                    todo.append((rot, dict(f), why))
        for rot, f, why in todo:
            request(rot, f, None, why)

    n.on("STATE_SNAPSHOT", on_table)

    def adjusted(rot, delta_margin_s=0.0, delta_delay_min=0.0):
        with lock:
            row = table.get(rot)
            if row is None:
                return None
            f = dict(row["features"])
        f["margin_s"] -= delta_margin_s
        f["delay_min"] += delta_delay_min
        return f

    def on_event(msg):
        d, typ = msg["data"], msg["type"]
        origin = origin_of(msg)
        if typ == "FLIGHT_DELAY":
            m = float(d.get("minutes", d.get("delay_min", 0)))
            f = adjusted(d.get("rotation"), m * 60.0, m)
            if f:
                request(d["rotation"], f, origin, f"retard +{m:g} min")
        elif typ == "MAINTENANCE_ALERT":
            f = adjusted(d.get("rotation"), float(d.get("extra_min", cfg.maintenance_extra_min)) * 60.0)
            if f:
                request(d["rotation"], f, origin, "maintenance")
        elif typ == "SECURITY_QUEUE":
            extra = max(0.0, d.get("persons", 0) - cfg.security_nominal_persons) / cfg.security_throughput_per_min * 60.0
            with lock:
                rots = [r for r, row in table.items() if row["state"] in ("ARRIVING", "AT_STAND")]
            for rot in rots:
                f = adjusted(rot, extra)
                if f:
                    request(rot, f, origin, f"file de sécurité {d.get('persons')} pers.")
        elif typ == "STAND_UNAVAILABLE":
            with lock:
                rots = [r for r, row in table.items() if row["stand"] == d.get("stand") and row["state"] == "ARRIVING"]
            for rot in rots:
                f = adjusted(rot)
                if f:
                    request(rot, f, origin, "porte indisponible")

    for t in ("FLIGHT_DELAY", "MAINTENANCE_ALERT", "SECURITY_QUEUE", "STAND_UNAVAILABLE"):
        n.on(t, on_event)

    def on_risk(msg):
        with lock:
            risk[msg["data"].get("rotation")] = msg["data"].get("risk")

    n.on("RISK_UPDATED", on_risk)

    def on_job_late(msg):
        d = msg["data"]
        n.emit("JOB_LATE", ["D"], {"rotation": d.get("rotation"), "job": d.get("job"),
                                   "jobs": d.get("jobs"), "origin": origin_of(msg)})

    n.on("JOB_LATE", on_job_late)

    def on_departed(msg):
        rot = msg["data"].get("rotation")
        with lock:
            table.pop(rot, None)
            last.pop(rot, None)
        n.log("departure", rotation=rot, type=msg["type"], late_min=msg["data"].get("late_min"))

    n.on("FLIGHT_DEPARTED", on_departed)
    n.on("FLIGHT_MISSED", on_departed)

    def on_control(msg):
        if msg["data"].get("action") == "reset":
            with lock:
                table.clear()
                last.clear()
                risk.clear()

    n.on("CONTROL", on_control)
    for t in ("JOB_STARTED", "JOB_COMPLETED", "RESOURCE_GRANTED", "VEHICLE_BREAKDOWN", "DISPATCH_DECISION"):
        n.on(t, lambda m: None)            # reçus et journalisés

    def final():
        with lock:
            n.log("table_final", rotations=len(table), risks=dict(risk))

    run_node(n, args, [(max(0.0, args.duration - 0.2), final)] if args.duration > 0 else ())


if __name__ == "__main__":
    main()
