# Mesures des tâches du système (threads Python)

Python 3.13.18, GIL activé : True. Durée par phase : 10 s (0,5 s d'échauffement exclu), graine 1. C = temps CPU du thread (time.thread_time) ; R = temps de réponse (fin − arrivée nominale). **Limites : voir docs/limites_gil.md.**

## Phase « base »

| Tâche | Type | Jobs | C moy (ms) | C max (ms) | T (ms) | D (ms) | R moy | R p99 | R max (ms) | Deadlines manquées |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| ALERTE | sporadic | 18 | 0.076 | 0.268 | 200 | 50 | 0.42 | 0.81 | 0.81 | 0/18 |
| ACQ | periodic | 95 | 0.233 | 0.623 | 100 | 100 | 0.43 | 0.72 | 0.97 | 0/95 |
| RESA | sporadic | 53 | 0.041 | 0.086 | 100 | 100 | 0.45 | 0.78 | 1.50 | 0/53 |
| INFER | sporadic | 33 | 0.081 | 0.119 | 200 | 200 | 0.52 | 1.42 | 1.42 | 0/33 |
| SUIVI | periodic | 19 | 0.089 | 0.131 | 500 | 500 | 0.46 | 0.66 | 0.66 | 0/19 |

## Phase « retrain-py »

| Tâche | Type | Jobs | C moy (ms) | C max (ms) | T (ms) | D (ms) | R moy | R p99 | R max (ms) | Deadlines manquées |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| ALERTE | sporadic | 18 | 0.068 | 0.095 | 200 | 50 | 2.06 | 15.81 | 15.81 | 0/18 |
| ACQ | periodic | 95 | 0.226 | 0.402 | 100 | 100 | 0.51 | 1.35 | 5.50 | 0/95 |
| RESA | sporadic | 53 | 0.042 | 0.093 | 100 | 100 | 0.85 | 5.40 | 7.25 | 0/53 |
| INFER | sporadic | 33 | 0.078 | 0.120 | 200 | 200 | 0.51 | 2.68 | 2.68 | 0/33 |
| SUIVI | periodic | 19 | 0.082 | 0.114 | 500 | 500 | 0.41 | 0.64 | 0.64 | 0/19 |
| RETRAIN | aperiodic | 5 | 50.267 | 63.123 | - | - | 51.46 | 64.46 | 64.46 | - |

## Phase « retrain-c »

| Tâche | Type | Jobs | C moy (ms) | C max (ms) | T (ms) | D (ms) | R moy | R p99 | R max (ms) | Deadlines manquées |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| ALERTE | sporadic | 18 | 0.073 | 0.142 | 200 | 50 | 22.24 | 140.29 | 140.29 | 3/18 |
| ACQ | periodic | 95 | 0.201 | 0.291 | 100 | 100 | 3.80 | 84.44 | 88.80 | 0/95 |
| RESA | sporadic | 53 | 0.042 | 0.125 | 100 | 100 | 5.83 | 119.52 | 126.41 | 2/53 |
| INFER | sporadic | 33 | 0.084 | 0.238 | 200 | 200 | 6.10 | 137.35 | 137.35 | 0/33 |
| SUIVI | periodic | 19 | 0.078 | 0.101 | 500 | 500 | 8.89 | 84.63 | 84.63 | 0/19 |
| RETRAIN | aperiodic | 5 | 140.878 | 171.356 | - | - | 143.68 | 173.50 | 173.50 | - |

## Analyse RM/DM/EDF avec les C mesurés (phase base)

```
C max CPU arrondis à 1 ms : ALERTE=1, ACQ=1, RESA=1, INFER=1, SUIVI=1
U = 0.032
RM RTA : ACQ: R=1, RESA: R=2, ALERTE: R=3, INFER: R=4, SUIVI: R=5
DM RTA : ALERTE: R=1, ACQ: R=2, RESA: R=3, INFER: R=4, SUIVI: R=5
EDF : faisable (dbf(t) <= t pour toutes les échéances <= 1000)
```

Les C mesurés (quelques centaines de µs) sont ≪ 1 ms ; arrondis à 1 ms ils donnent une utilisation très faible : le système est ordonnançable avec une grande marge dans le modèle. Ce qui menace les échéances n'est pas la charge CPU nominale mais l'interférence du GIL (phases retrain-*).
