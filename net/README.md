# net/ — bus TCP et nœuds A..E

```bash
# depuis la racine smart-airport/
python -m net.launcher                         # A..E en 5 processus, scénario « final », mesures vs échéances
python -m net.launcher --scenario gates        # TU701 et TU702 demandent une porte en même temps (GateBoard)
python -m net.launcher --compare-load          # normal puis deux fois plus d'événements -> docs/net_charge.md
python -m net.launcher --duration 0            # démo live avec la gateway (front : http://127.0.0.1:5173/?live)
python -m net.bench --out docs                 # RTT 1000 messages, latence à 10/100/1000 msg/s, débit max
python -m pytest net -q                        # tests du bus
```

| Fichier | Rôle |
|---|---|
| `bus.py` | Enveloppe commune (`common/messages.py`), `BusNode` : écoute, `send` (bloquant, reconnexion), `post` (file par destinataire, jamais bloquant), miroir best-effort vers la gateway G, journal JSONL. |
| `node_a.py` | **Vols** : joue les événements du scénario à l'heure simulée (horloge envoyée par E), relaie les commandes du front, `--load k` pour la charge. |
| `node_b.py` | **Suivi** : table des rotations alimentée par E, demande les prédictions à C (sur événement, sur changement, rafraîchissement). |
| `node_c.py` | **IA (Edge)** : inférence de la régression logistique apprise (`ai/model.json`), temps mesuré. |
| `node_d.py` | **Décision** : file de priorité (sécurité = 0), politiques + contrôle d'admission (`dispatch/decide.py`), portes réservées par le moniteur `GateBoard` (2 threads). |
| `node_e.py` | **Terrain** : jumeau numérique (`sim.engine.Airport` en mode `remote`), tâche périodique 100 ms (`sim/runner.py`), applique les ordres de D, repli MARGIN si D ne répond pas en 200 ms. |
| `launcher.py` | Lance les processus, fusionne les journaux, chronologie et temps de réponse par flux comparés aux échéances de `data/system.json`. |
| `bench.py` | Mesures de latence brute du bus. |

Ports, routes des événements et échéances : `data/system.json`. Résultats : `docs/net_resultats.md`,
`docs/net_chronologie.txt`, `docs/net_charge.md`.
