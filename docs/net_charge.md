# Effet d'un doublement des événements

Scénario `final`, politique AI, ×60.0, 35.0 s réelles, TCP local (localhost). Généré par `python -m net.launcher --compare-load`.

| Flux | Normal : moy / p95 / max (ms) | ×2 : moy / p95 / max (ms) | Échéance (ms) | Respectée (normal / ×2) |
|---|---|---|---:|---|
| SAFETY_ALERT A → E (Edge) | 0.30 / 0.30 / 0.30 (n=1) | 0.54 / 0.61 / 0.61 (n=2) | 50 | oui / oui |
| SAFETY_ALERT A → D (STOP_ZONE) | 1.87 / 1.87 / 1.87 (n=1) | 6.97 / 12.83 / 12.83 (n=2) | 50 | oui / oui |
| FLIGHT_DELAY A → B → C → D | 49.23 / 49.23 / 49.23 (n=1) | 10.97 / 21.17 / 21.17 (n=2) | 200 | oui / oui |
| SECURITY_QUEUE A → B → C → D | 3.37 / 4.67 / 4.67 (n=10) | 3.61 / 5.39 / 5.39 (n=20) | 200 | oui / oui |
| STAND_UNAVAILABLE A → B → C → D | 1.88 / 1.88 / 1.88 (n=1) | 1.18 / 1.18 / 1.18 (n=1) | 200 | oui / oui |
| Files véhicules E → D → E | 5.47 / 40.80 / 40.80 (n=19) | 4.48 / 8.94 / 8.94 (n=19) | 200 | oui / oui |
| Inférence C | 0.01 / 0.03 / 0.06 (n=126) | 0.01 / 0.04 / 0.07 (n=132) | 200 | oui / oui |

Événements émis par A : 4 (normal) contre 8 (×2). Messages envoyés sur le bus : 607 contre 627. Replis locaux : 0 contre 0.

## Run ×2 (détail)

```
Temps de réponse par flux (ms réelles) et échéances (data/system.json) :
  SAFETY_ALERT A -> E appliqué (Edge)        n=   2  moy=   0.54  médiane=   0.54  p95=   0.61  max=   0.61 ms  | échéance 50 ms : RESPECTÉE
  SAFETY_ALERT A -> D décision STOP_ZONE     n=   2  moy=   6.97  médiane=   6.97  p95=  12.83  max=  12.83 ms  | échéance 50 ms : RESPECTÉE
  FLIGHT_DELAY       A -> B -> C -> D (risque)  n=   2  moy=  10.97  médiane=  10.97  p95=  21.17  max=  21.17 ms  | échéance 200 ms : RESPECTÉE
  SECURITY_QUEUE     A -> B -> C -> D (risque)  n=  20  moy=   3.61  médiane=   3.44  p95=   5.39  max=   5.39 ms  | échéance 200 ms : RESPECTÉE
  STAND_UNAVAILABLE  A -> B -> C -> D (risque)  n=   1  moy=   1.18  médiane=   1.18  p95=   1.18  max=   1.18 ms  | échéance 200 ms : RESPECTÉE
  Rafraîchissement B -> C -> D (risque)       n= 109  moy=   3.18  médiane=   1.07  p95=  23.80  max=  24.28 ms
  Files véhicules E -> D (décision)           n=  19  moy=   4.31  médiane=   3.80  p95=   8.61  max=   8.61 ms
  Files véhicules E -> D -> E (aller-retour)  n=  19  moy=   4.48  médiane=   4.15  p95=   8.94  max=   8.94 ms  | échéance 200 ms : RESPECTÉE
  Calcul d'une décision dans D               n=  19  moy=   0.05  médiane=   0.04  p95=   0.30  max=   0.30 ms
  Inférence du modèle dans C                 n= 132  moy=   0.01  médiane=   0.01  p95=   0.04  max=   0.07 ms  | échéance 200 ms : RESPECTÉE
  FLIGHT_DELAY       A -> E appliqué          n=   2  moy=   5.58  médiane=   5.58  p95=  10.86  max=  10.86 ms
  SECURITY_QUEUE     A -> E appliqué          n=   2  moy=   0.29  médiane=   0.29  p95=   0.42  max=   0.42 ms
  STAND_UNAVAILABLE  A -> E appliqué          n=   2  moy=   0.23  médiane=   0.23  p95=   0.36  max=   0.36 ms
  Replis locaux (D sans réponse en 200 ms) : 0
  Décisions AI utilisant le risque de C : 19 / 19
  Portes (GateBoard, réservation sous sémaphore + verrou) :
    R9 -> S1  par D-gate_0  (40.9 ms, conflits évités : 0)
  Tâche périodique de E (période 100 ms) : 347 réveils, 0 dépassements, gigue moy 0.464 / p95 0.888 / max 1.512 ms, exécution moy 2.144 / max 9.039 ms
  Fin (t sim 2082 s, politique AI) : à l'heure 3, ratés 0, retard cumulé 0.0 min, décisions {'local': 38, 'remote': 14, 'degraded': 0}
```
