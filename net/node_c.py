"""
Nœud C (port 9003) -- IA (Edge). PREDICT_REQUEST -> RISK_UPDATED (vers D et B).

Appelle le vrai modèle de risque (`dispatch.risk.risk` : régression logistique apprise, poids dans
ai/model.json, ou l'heuristique en repli). Le temps d'inférence journalisé est mesuré, pas simulé.
Échéance de l'inférence : data/system.json realtime.inference_deadline_ms (200 ms).
Le modèle est entraîné hors ligne (« Cloud » simulé : ai/dataset.py, ai/train.py) : C ne fait que
de l'inférence, quelques microsecondes, ce qui justifie de la placer en Edge.
"""
import time

from common.config import default_config
from dispatch.risk import model_name, risk as risk_fn
from net.bus import BusNode, node_args, run_node, origin_of


def main(argv=None):
    args = node_args(argv)
    cfg = default_config()
    deadline_ms = cfg.realtime["inference_deadline_ms"]
    n = BusNode("C", log_dir=args.log_dir, mirror=None if args.no_mirror else "G")
    n.log("model_loaded", model=model_name())

    def predict(msg):
        d = msg["data"]
        f = d.get("features", {})
        t0 = time.perf_counter()
        risk = float(risk_fn(f))
        infer_ms = (time.perf_counter() - t0) * 1e3
        n.log("inference", rotation=d.get("rotation"), infer_ms=round(infer_ms, 4),
              missed=infer_ms > deadline_ms)
        n.emit("RISK_UPDATED", ["D", "B"], {"rotation": d.get("rotation"), "risk": round(risk, 4),
                                            "margin_s": round(f.get("margin_s", 0.0), 1),
                                            "infer_ms": round(infer_ms, 4), "model": model_name(),
                                            "why": d.get("why"), "origin": origin_of(msg),
                                            "quiet": d.get("why") in ("rafraîchissement", "avancement des jobs")})

    n.on("PREDICT_REQUEST", predict)
    run_node(n, args)


if __name__ == "__main__":
    main()
