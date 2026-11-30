"""
Nœud C (port 9003) -- IA. PREDICT_REQUEST -> RISK_UPDATED.

Appelle le vrai modèle de risque (`dispatch.risk.risk` : régression logistique apprise,
ai/model.json, ou l'heuristique en repli). Le temps d'inférence journalisé est mesuré, pas simulé.
"""
import time

from dispatch.risk import model_name, risk as risk_fn
from net.bus import BusNode, node_args, run_node


def main(argv=None):
    args = node_args(argv)
    n = BusNode("C", log_dir=args.log_dir)
    n.log("model_loaded", model=model_name())

    def predict(msg):
        d = msg["data"]
        f = d.get("features", {})
        t0 = time.perf_counter()
        risk = float(risk_fn(f))
        infer_ms = (time.perf_counter() - t0) * 1e3
        n.emit("RISK_UPDATED", ["D", "B"], {"rotation": d.get("rotation"), "risk": round(risk, 3),
                                            "infer_ms": round(infer_ms, 4), "model": model_name(),
                                            "origin": d.get("origin")})

    n.on("PREDICT_REQUEST", predict)
    run_node(n, args)


if __name__ == "__main__":
    main()
