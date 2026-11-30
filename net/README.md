# net/ — bus TCP et 5 nœuds (C2)

```bash
# depuis la racine smart-airport/
python -m net.launcher --duration 5     # lance A..E (5 processus), scénario demo, chronologie + latences
python -m net.bench --out docs          # RTT 1000 messages, latence à 10/100/1000 msg/s, débit max
python -m pytest net -q                 # tests du bus
python -m net.node_d --t0 <epoch>       # un nœud seul (normalement lancé par le launcher)
```

- `bus.py` : enveloppe SPEC (validation), `BusNode` (écoute, envoi, reconnexion, journal JSONL).
- `node_a..e.py` : A ops vols, B suivi, C IA (vrai modèle appris, `dispatch.risk`), D dispatcher, E véhicules. A, B, D et E restent simplifiés.
- `launcher.py` : lance les 5 processus, fusionne les journaux, calcule événement -> décision.
- `bench.py` : mesures de latence.

Résultats et hypothèses : `docs/net_resultats.md`.
