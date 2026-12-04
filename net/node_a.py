"""
Nœud A (port 9001) -- OPÉRATIONS VOLS : source des événements opérationnels.

* Joue les événements du scénario (data/scenarios.json) à leur heure SIMULÉE. A ne fait pas tourner
  de simulation : il suit l'horloge que E lui envoie (CONTROL clock, 1 Hz) et l'extrapole entre
  deux synchronisations (t_sim = t_sync + (maintenant - réception) × time_scale).
* Relaie les commandes du front reçues de la gateway : `inject` (événement immédiat) et `script`
  (bouton « Scénario TU701 » : séquence relative à l'instant du clic, $next_arrival = prochain vol).
* Destinataires de chaque type d'événement : data/system.json, network.event_routes.
* --load k : chaque événement du scénario est émis k fois (copies sur d'autres vols/portes),
  pour mesurer l'effet d'un doublement du nombre d'événements (question du jury).
"""
import random
import threading
import time

from common.config import default_config, system_settings
from common.scenarios import expand_script, resolve
from net.bus import BusNode, node_args, run_node

ROUTES = system_settings()["network"]["event_routes"]


def main(argv=None):
    args = node_args(argv)
    cfg = default_config()
    n = BusNode("A", log_dir=args.log_dir, mirror=None if args.no_mirror else "G")
    lock = threading.Lock()
    st = {"plan": resolve(cfg, args.scenario, random.Random(args.seed)), "queue": [],
          "sync_sim": None, "sync_wall": 0.0, "scale": args.speed or cfg.time_scale, "paused": False,
          "load": max(1, args.load)}

    def reload(scenario, seed):
        plan = resolve(cfg, scenario, random.Random(seed))
        with lock:
            st["plan"] = plan
            st["queue"] = [(t, typ, d, "scenario") for t, typ, d in plan.events]
            st["sync_sim"] = None
        n.log("scenario", scenario=scenario, events=len(plan.events))

    reload(args.scenario, args.seed)

    def sim_now():
        if st["sync_sim"] is None:
            return None
        if st["paused"]:
            return st["sync_sim"]
        return st["sync_sim"] + (time.time() - st["sync_wall"]) * st["scale"]

    def fire(typ, data, why):
        dsts = ROUTES.get(typ, ["E"])
        msg = n.emit(typ, dsts, {**data, "sim_t": sim_now()})
        n.log("event", id=msg["id"], type=typ, msg_ts=msg["ts"], why=why, data=data)

    def copies(typ, data, k):
        """k-1 copies « voisines » d'un événement (mesure de charge)."""
        plan = st["plan"]
        rots = [f.rotation for f in plan.flights]
        stands = list(cfg.stands)
        out = []
        for i in range(1, k):
            d = dict(data)
            if "rotation" in d:
                d["rotation"] = rots[(rots.index(d["rotation"]) + i) % len(rots)]
                if typ == "FLIGHT_DELAY":
                    d["minutes"] = 1
                if typ == "MAINTENANCE_ALERT":
                    d["extra_min"] = 1
            if "stand" in d:
                d["stand"] = stands[(stands.index(d["stand"]) + i) % len(stands)]
                if typ == "STAND_UNAVAILABLE":
                    d["minutes"] = 1
                if typ == "SAFETY_ALERT":
                    d["seconds"] = 5
            out.append(d)
        return out

    def ticker():
        while True:
            time.sleep(0.005)
            now = sim_now()
            if now is None:
                continue
            due = []
            with lock:
                while st["queue"] and st["queue"][0][0] <= now:
                    due.append(st["queue"].pop(0))
            for _, typ, data, why in due:
                fire(typ, data, why)
                for extra in copies(typ, data, st["load"]):
                    fire(typ, extra, why + "+charge")

    # --- horloge de E ------------------------------------------------------------------------------
    def on_control(msg):
        d = msg["data"]
        act = d.get("action")
        if act == "clock" and msg["src"] == "E":
            with lock:
                st["sync_sim"], st["sync_wall"] = float(d["sim_t"]), time.time()
                st["scale"], st["paused"] = float(d["time_scale"]), bool(d.get("paused"))
                # événements déjà passés (préchauffage) : abandonnés, pas rejoués en rafale
                if st["queue"] and st["queue"][0][3] == "scenario" and not st.get("started"):
                    st["queue"] = [e for e in st["queue"] if e[0] > st["sync_sim"] - 1e-6]
                st["started"] = True
        elif act == "inject":
            fire(d["name"], dict(d.get("data") or {}), "front")
        elif act == "script":
            run_script(d.get("name", "tu701"))
        elif act == "reset":
            st["started"] = False
            reload(d.get("scenario", st["plan"].id), int(d.get("seed", args.seed)))

    def run_script(name):
        now = sim_now()
        if now is None or name not in cfg.scripts:
            n.log("script_refused", name=name)
            return
        events = expand_script(cfg, st["plan"], name, now)
        with lock:
            st["queue"].extend((t, typ, d, f"script:{name}") for t, typ, d in events)
            st["queue"].sort(key=lambda e: e[0])
        n.log("script", name=name, events=len(events))

    n.on("CONTROL", on_control)
    n.on("DISPATCH_DECISION", lambda m: n.log(
        "decision_seen", id=m["id"], decision=m["data"].get("decision"),
        origin_type=(m["data"].get("origin") or {}).get("type")))

    threading.Thread(target=ticker, daemon=True, name="A-ticker").start()
    run_node(n, args)


if __name__ == "__main__":
    main()
