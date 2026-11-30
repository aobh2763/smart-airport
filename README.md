# AI Smart Airport

Projet pédagogique INSAT en systèmes temps réel : simuler les opérations au sol d’un
aéroport, puis comparer des règles d’attribution des véhicules afin de réduire le nombre
de départs en retard sans sacrifier la sécurité.

Le dépôt contient le moteur de simulation et plusieurs études expérimentales. Il ne s’agit
pas d’un système connecté à des données réelles : le modèle de risque est appris sur des
données **simulées** par notre moteur, et les nœuds réseau A, B, D et E restent simplifiés.

## Comprendre le problème

Une **rotation** représente le temps passé au sol par un avion entre deux vols. Elle a une
heure limite appelée **off-block** : l’avion doit avoir terminé ses opérations et quitter
son stand avant cette échéance. Plusieurs rotations se déroulent en même temps et se
partagent un nombre limité de véhicules et d’équipes.

Les opérations sont des **jobs** liés par des dépendances. Par exemple, il faut débarquer
les passagers avant de nettoyer ou de ravitailler; l’embarquement attend la fin du nettoyage,
du catering et du chargement des bagages; le pushback attend l’embarquement, le carburant et
le contrôle.

Le problème métier est donc : **quelle demande doit recevoir une ressource rare en premier
pour réduire le nombre de départs manqués ?** La sécurité reste prioritaire : une alerte de
sécurité arrête les opérations de son stand et n’est pas réordonnée par la politique IA.

### Deux niveaux d’ordonnancement

1. **Tâches logicielles** : les traitements du programme (alerte, acquisition, inférence,
   suivi, etc.). Le module `rt/` compare les politiques temps réel RM, DM et EDF.
2. **Jobs aéroportuaires** : les opérations des avions, avec dépendances, échéances et
   ressources partagées. Le module `dispatch/` compare FCFS, MARGIN et AI.

Ce sont deux problèmes distincts. RM/DM/EDF n’attribuent pas directement les véhicules aux
avions; FCFS/MARGIN/AI ne sont pas les politiques d’ordonnancement des threads.

## Modèle de simulation

Le moteur dans `sim/` simule six rotations et leurs avions, stands, jobs et véhicules.
La configuration est centralisée dans `common/config.py` et peut être modifiée.

- Les durées de job sont en **secondes simulées**. La durée de base est donnée en minutes;
  le moteur applique un facteur aléatoire uniforme entre 0,8 et 1,4, reproductible avec la
  même graine. Les jobs d’un avion large durent 20 % de plus.
- Les véhicules se déplacent à environ 8 m/s simulés. Les avions suivent des trajectoires
  interpolées vers leur stand puis vers la piste.
- Le scénario par défaut espace les arrivées de cinq minutes. Le temps au sol par défaut est
  actuellement de **75 minutes** (et non 60), afin de placer FCFS dans la plage de ratés
  visée pour la comparaison.
- `FLIGHT_DELAY` décale l’arrivée, mais pas l’off-block. Des pannes, indisponibilités de
  stand, alertes de sécurité et alertes de maintenance peuvent également être injectées.
- `snapshot()` retourne l’état sous forme de dictionnaires sérialisables en JSON.
  `metrics()` fournit les départs à l’heure, ratés, retard cumulé, temps de réponse du
  dispatcher et disponibilité des ressources.

Les jobs et leurs ressources principales :

| Job | Durée de base (min) | Prérequis | Ressource |
|---|---:|---|---|
| deboard | 8 | — | — |
| unload_bags | 12 | deboard | baggage |
| clean | 10 | deboard | cleaning |
| catering | 12 | deboard | catering |
| fuel | 15 | deboard | fuel |
| check | 10 | deboard | maintenance |
| load_bags | 12 | unload_bags | baggage |
| board | 15 | clean, catering, load_bags | — |
| pushback | 5 | board, fuel, check | tractor |

Capacités configurées : 2 fuel, 2 catering, 2 tractors, 2 cleaning, 2 maintenance et
3 baggage.

## Politiques d’attribution des ressources

- **FCFS** : la demande en attente depuis le plus longtemps passe d’abord.
- **MARGIN** : priorité à la rotation dont la marge estimée est la plus faible.
  `marge = off-block − temps actuel − durée restante estimée`.
- **AI** : score combinant le risque estimé et la marge normalisée :
  `0,5 × risque + 0,5 × (1 − marge normalisée)`. Le risque vient d’une **régression
  logistique apprise** (`ai/model.json`, voir `docs/ai_resultats.md`). Si le fichier est
  absent, `dispatch/risk.py` retombe sur l’ancienne sigmoïde heuristique.

Un mécanisme d’admission compare l’ordre proposé à FCFS et peut refuser un ordre qui, selon
son estimation, ferait perdre une échéance précédemment tenable. Dans le moteur, cette
estimation tient maintenant compte de la position et du temps de déplacement des véhicules
disponibles, ainsi que des durées tirées pour les jobs. Elle ne modélise toutefois pas les
arrivées futures ni toutes les files des autres ressources : c’est une **approximation**, pas
une preuve formelle qu’aucune deadline ne sera compromise.
Si le calcul du risque dépasse 200 ms ou échoue, le dispatcher retombe sur MARGIN. Les
décisions sont journalisées avec leur raison.

## Ce qui a été réalisé

### Moteur et CLI (`common/`, `sim/`, `dispatch/`, `cli/`)

- Modèles dataclass et sérialisation JSON, paramètres configurables, enveloppes de messages.
- Simulation des jobs et de leurs dépendances, pools de véhicules, déplacements, retards,
  pannes, alertes et stands indisponibles.
- API `Airport`: `step`, `inject`, `set_policy`, `snapshot`, `metrics`, `is_finished`.
- CLI pour afficher une chronologie et les métriques finales.
- Comparaison FCFS/MARGIN/AI sur plusieurs graines avec export CSV des résultats par run.

### Étude de l’ordonnancement temps réel (`rt/`)

- Simulateur préemptif à pas de 1 ms pour RM, DM et EDF, tâches périodiques ou sporadiques.
- Gantt texte, échéances manquées, utilisation, temps de réponse, analyse RTA et test EDF.
- Exemples documentés où RM manque une échéance et où DM traite une alerte à échéance courte
  mieux que RM; montée en charge pour observer les seuils de rupture.
- Mesures de tâches Python en threads et comparaison avec/sans charge de réentraînement.
  Les résultats sont dans `docs/rt_resultats.md` et `docs/limites_gil.md`.

### Modèle IA (`ai/`)

- `ai/dataset.py` génère environ 37 000 situations simulées (200 graines, FCFS et MARGIN,
  temps au sol 60 à 90 min, retards, pannes et alertes aléatoires). Chaque ligne décrit une
  rotation au stand (marge, retard, jobs en attente, jobs restants) avec son étiquette
  « départ raté / à l’heure ».
- `ai/train.py` entraîne une régression logistique en Python pur, avec un découpage
  train/test par graine. Sur le jeu de test : AUC 0,956, accuracy 0,891, F1 0,863, contre
  AUC 0,938 et F1 0,829 pour l’heuristique. Inférence ≈ 1 µs, loin du budget de 200 ms.
- Le modèle est appelé par le moteur (politique AI) et par le nœud réseau C.

### Synchronisation (`sync/`)

- Démonstration de doubles réservations avec et sans protection, puis avec `Lock` ou
  `Semaphore`, plus sémaphore compteur pour des ressources limitées.
- Le moteur utilise des verrous pour ses états partagés, des sémaphores pour les pools de
  véhicules et une Condition pour attendre la fin d’un job.

### Réseau (`net/`)

- Bus TCP local transportant un message JSON par ligne, tests de framing et reconnexion.
- Nœuds A à E lancés en processus séparés, scénario de démonstration et mesures de latence.
- Le nœud C appelle le vrai modèle de risque appris (temps d’inférence mesuré). Les nœuds
  A, B, D et E restent simplifiés : ils démontrent le transport et les échanges, mais ne
  pilotent pas le véritable moteur de simulation.

## Résultats observés

Sur la comparaison enregistrée de 50 graines, avec six avions et 75 minutes de temps au sol :

| Politique | Départs ratés moyens | Proportion de départs ratés | Retard total moyen |
|---|---:|---:|---:|
| FCFS | 1,38 / 6 | 23,0 % | 8,0 min |
| MARGIN | 1,08 / 6 | 18,0 % | 5,3 min |
| AI (modèle appris) | 1,10 / 6 | 18,3 % | 5,7 min |

En comparaison appariée sur les mêmes graines, AI fait mieux que FCFS dans 16 runs, moins bien
dans 5 et pareil dans 29. MARGIN et AI réduisent tous deux les départs ratés par rapport à
FCFS, mais AI n’est pas meilleur que MARGIN : la marge est déjà la variable la plus
prédictive du modèle. Le gain reste modeste et ne prouve pas une supériorité statistique. Les résultats dépendent du scénario,
de la graine et des hypothèses de durée.

Les mesures réseau disponibles concernent localhost; elles ne représentent pas les délais
d’un réseau d’aéroport réel. Les mesures des tâches ont été enregistrées avec Python 3.13,
et ne certifient pas encore l’exécution sur Python 3.11.

## Installation et commandes

Depuis le dossier `smart-airport/`, avec Python 3.11 ou plus récent :

```bash
# Installer pytest dans l’environnement Python utilisé
python -m pip install pytest

# Exécuter tous les tests
python -m pytest -q

# Simuler une rotation complète et afficher les résultats
python -m cli.run_sim --seed 3 --policy FCFS --dt 5

# Scénario de démonstration avec événements injectés
python -m cli.run_sim --scenario demo --quiet

# Comparer les politiques sur 50 graines (écrit results/compare.csv)
python -m cli.compare --seeds 50

# Générer les données simulées puis entraîner le modèle IA (écrit ai/model.json)
python -m ai.dataset --seeds 200 --every 240
python -m ai.train

# Exécuter l’étude RM/DM/EDF
python -m rt.sched_sim --example all

# Démonstration des verrous et sémaphores (10 000 essais par variante)
python -m sync.race_demo --trials 10000 --out docs

# Lancer les cinq nœuds réseau de démonstration
python -m net.launcher --duration 5 --docs docs

# Mesurer le bus TCP local
python -m net.bench --out docs

# Mesurer les tâches Python et l’effet du GIL
python -m rt.measure --duration 10 --out docs
```

Le simulateur du moteur accélère le temps : **1 seconde réelle correspond à 30 secondes
simulées** dans sa configuration. Le paramètre `--dt` est un pas de temps simulé.

Exemple d’utilisation de l’API :

```python
from sim.engine import Airport

airport = Airport(seed=1, policy="AI", scenario="default")
events = airport.step(5.0)  # avance de 5 secondes simulées
state = airport.snapshot()  # dictionnaire sérialisable en JSON
metrics = airport.metrics()
```

## Limites et prochaines étapes

- **Sécurité** : l’admission utilise des durées et un modèle simplifiés. Le principe
  « ne jamais dégrader une deadline qui était tenable » doit être renforcé et validé avant
  d’être présenté comme une garantie.
- **Synchronisation** : l’ordre des verrous entre l’attente de fin de job et la notification
  de complétion a été corrigé et un test de régression couvre cet entrelacement.
- **Réseau réel** : connecter B à l’état du moteur, D aux politiques et au contrôle
  d’admission, et E à l’exécution réelle des ordres (C utilise déjà le modèle appris).
- **IA** : le modèle est appris sur des données simulées par notre propre moteur. Il ne
  vaut que pour ce simulateur et n’apporte pas de gain net sur MARGIN.
- **Front 3D** : créer `gateway/` avec un serveur WebSocket diffusant snapshots, ticks,
  événements et métriques, puis le front three.js. Conception : `frontend/design.md` ;
  ordre des tâches : `docs/plan_travail.md`.
- **Validation** : exécuter les tests et mesures sur la version cible Python 3.11.

Les détails et sorties expérimentales se trouvent dans `docs/`, `rt/README.md`,
`net/README.md` et `sync/README.md`.
