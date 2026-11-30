# Limites des threads Python et du GIL — pourquoi l'étude RM/DM/EDF se fait dans le simulateur

Les tâches du système (`rt/tasks.py`) tournent en threads Python via `rt/runtime.py`. Ces threads
**ne donnent pas de garanties temps réel strictes**. L'étude des politiques RM/DM/EDF (priorités,
préemption, seuils de rupture) est donc faite dans le simulateur de l'étape 1 (`rt/sched_sim.py`),
où l'ordonnancement est exact et déterministe. Les mesures de `rt/measure.py` servent à
(1) obtenir des C réalistes et (2) quantifier l'écart entre le modèle et un vrai programme Python.

## Ce qui empêche les garanties

| Limite | Conséquence |
|---|---|
| **GIL** : un seul thread exécute du bytecode Python à la fois (ici : GIL activé, 2 cœurs) | pas de vrai parallélisme ; un thread prêt doit attendre le GIL |
| Pas de priorités de threads en Python | RM/DM/EDF ne peuvent pas être imposés au niveau des threads ; c'est l'OS qui décide, sans notion d'échéance |
| Changement de thread seulement toutes les 5 ms (`sys.getswitchinterval`) | une tâche courte réveillée pendant qu'un autre thread calcule attend jusqu'à ~5 ms |
| Appels C longs non interruptibles (tri, gros `sum`, certaines extensions) | **le GIL n'est pas rendu pendant tout l'appel** : blocage de toutes les autres tâches |
| Ordonnanceur de l'OS non temps réel, ramasse-miettes, sommeil `time.sleep` imprécis | gigue de réveil de l'ordre de 0,1 à quelques ms, sans borne garantie |

## Ce que les mesures montrent (`docs/rt_resultats.md`, `docs/rt_tableau_ctd.csv`, 10 s par phase)

| Phase | Alerte sécurité (D = 50 ms) : R max | Échéances manquées (alerte) |
|---|---:|---:|
| base (aucune charge de fond) | 0,81 ms | 0/18 |
| retrain-py (calcul Python pur en fond) | 15,8 ms | 0/18 |
| retrain-c (appel C long de ~140 ms en fond) | 140,3 ms | **3/18** |

- Les **C mesurés sont minuscules** (alerte : 0,27 ms au pire, ACQ : 0,6 ms) : avec ces C, le modèle
  RM/DM/EDF dit que tout est ordonnançable avec une énorme marge (U ≈ 0,03 une fois arrondi à 1 ms).
- **Le C n'explique pas les retards** : en phase retrain-c, le C CPU de l'alerte reste ≈ 0,1 ms alors
  que son temps de réponse monte à 140 ms. Le temps perdu est de l'**attente du GIL**
  (temps de blocage), que l'analyse classique RTA ne contient pas.
- Modèle corrigé : en priorités fixes, R = C + B + interférence, où B = durée de la plus longue
  section non préemptible d'une tâche moins prioritaire. Ici B ≈ 100–150 ms (le tri : le C total de
  RETRAIN vaut ~140 ms dont ~25–30 ms de Python pur, préemptible), donc R(alerte) ≈ 100–150 ms
  > D = 50 ms : le modèle avec blocage est cohérent avec l'échec observé (R max 140 ms).
- Règle de conception retenue : **aucune tâche de fond ne doit faire d'appel C long** dans le même
  processus que les tâches à échéance courte. Le réentraînement doit tourner dans un autre processus
  (`multiprocessing`) ou être découpé en tranches < ~5 ms (alors R max observé ≈ 16 ms, phase retrain-py).

## Limites de ces mesures

- Machine de test partagée (2 cœurs, conteneur) : les valeurs absolues varient d'un run à l'autre ;
  seul l'ordre de grandeur et la comparaison entre phases sont fiables.
- 10 s par phase = 18 alertes seulement : le p99 est confondu avec le max, aucune conclusion statistique
  fine. Augmenter `--duration` pour plus d'échantillons.
- C est le temps CPU du thread (`time.thread_time`), pas un WCET prouvé : c'est un maximum observé.
- Le réentraînement (apériodique) n'a pas d'échéance : il est exclu de l'analyse RM/DM/EDF.
