# AI Smart Airport

Projet pédagogique INSAT en systèmes temps réel : simuler les opérations au sol d’un
aéroport, puis comparer des règles d’attribution des véhicules afin de réduire le nombre
de départs en retard sans sacrifier la sécurité.

Le dépôt contient le moteur de simulation (jumeau numérique), le système distribué complet
(nœuds A à E + gateway G vers le front 3D) et plusieurs études expérimentales. Il ne s’agit pas
d’un système connecté à des données réelles : toutes les données (carte, flotte, vols, scénarios,
échéances) sont dans `data/*.json`, et le modèle de risque est appris sur des données
**simulées** par notre moteur.

**Guide des techniques pour le rapport (milestone par milestone) : [`docs/guide_techniques.md`](docs/guide_techniques.md).**

## Démarrage rapide

```bash
python -m pip install pytest                 # seule dépendance Python (tests)
python -m pytest -q                          # tous les tests

# Démonstration complète : 5 nœuds + gateway, puis le front 3D
python -m net.launcher --duration 0          # A..E + G (Ctrl+C pour arrêter)
cd frontend && npm install && npm run dev    # ouvrir http://127.0.0.1:5173/?live

# Front sans les nœuds (la gateway fait tourner le moteur elle-même)
python -m gateway.server --standalone --scenario tu701

# Mesures du système distribué (scénario « final » du sujet) et effet d'un doublement des événements
python -m net.launcher
python -m net.launcher --compare-load
```

## Données (`data/`)

| Fichier | Contenu |
|---|---|
| `airport.json` | 10 postes S1..S10 (portes G10..G19), dépôt, piste, trajets, points de service, flotte |
| `operations.json` | jobs et dépendances, durées, aléas, file de sécurité, générateurs (études, jeu de données IA) |
| `flights.json` | programme de vols « morning_wave » (TU701 : 240 pax, G12, 10:20, 35 correspondances) |
| `scenarios.json` | scénarios `default`, `demo`, `tu701`, `final`, `gates` et scripts du front |
| `system.json` | ports des nœuds, routage des événements, échéances temps réel, poids de la politique AI |
| `rt_tasks.json` | jeux de tâches RM/DM/EDF et tâches mesurées en threads |

Le code Python (`common/data.py`, `common/config.py`, `common/scenarios.py`) et le front
(`frontend/src/data.ts`) lisent ces mêmes fichiers. La gateway les sert aussi en REST, à la
manière de json-server : `GET http://127.0.0.1:8765/api/flights/TU701`, `/api/scenarios`,
`/api/doc/system`, et l’état live `/api/state`, `/api/metrics`, `/api/events`. La variable
d’environnement `SMART_AIRPORT_DATA` permet de pointer vers une autre copie des données.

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

Le moteur dans `sim/` simule les rotations d’un scénario et leurs avions, postes, jobs et
véhicules. Les valeurs viennent de `data/` ; `common/config.py` en fait un objet `Config`
modifiable (`cfg.copy_with(...)`).

- Les durées de job sont en **secondes simulées**. La durée de base est donnée en minutes;
  le moteur applique un facteur aléatoire uniforme entre 0,8 et 1,4, reproductible avec la
  même graine. Les jobs d’un avion large durent 20 % de plus.
- Les véhicules se déplacent à environ 8 m/s simulés par la route de service jusqu’à leur
  point de travail autour de l’avion. Les avions atterrissent, roulent vers leur poste,
  sont repoussés puis décollent.
- Le scénario d’étude (`default`) tire six avions au hasard, espacés de cinq minutes, avec un
  temps au sol de **78 minutes** : ce réglage place FCFS autour de 20 % de départs ratés sur la
  carte à 10 postes, la plage visée pour la comparaison.
- Les scénarios `tu701`, `final` et `gates` reprennent le scénario du sujet : vague du matin de
  dix vols, TU701 retardé, G12 fermée, file de sécurité de 120 ou 150 personnes
  (`SECURITY_QUEUE` allonge l’embarquement).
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

Capacités (`data/airport.json`) : 2 fuel, 2 catering, 2 tractors, 2 cleaning, 2 maintenance et
3 baggage ; les scénarios TU701 utilisent une flotte plus grande (`data/scenarios.json`).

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
Si le calcul du risque dépasse 200 ms ou échoue (ou, en mode distribué, si le risque du nœud C
manque ou a plus de 5 s), le dispatcher retombe sur MARGIN. Les décisions sont journalisées avec
leur raison. La même fonction de décision (`dispatch/decide.py`) sert au moteur en mode local
et au nœud D en mode distribué.

## Ce qui a été réalisé

### Moteur et CLI (`common/`, `sim/`, `dispatch/`, `cli/`)

- Modèles dataclass et sérialisation JSON, paramètres configurables, enveloppes de messages.
- Simulation des jobs et de leurs dépendances, pools de véhicules, déplacements, retards,
  pannes, alertes et stands indisponibles.
- API `Airport`: `step`, `inject`, `set_policy`, `snapshot`, `metrics`, `is_finished`,
  plus le mode `dispatch_mode="remote"` (`remote_requests`, `apply_remote_order`,
  `remote_fallback`) utilisé par le nœud E.
- `sim/runner.py` : tâche périodique temps réel (100 ms, horloge absolue, gigue mesurée),
  préchauffage des scénarios, pause / vitesse / reset.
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
- Le nœud D réserve les portes avec un moniteur (`dispatch/gates.py::GateBoard`, sémaphore +
  verrou) partagé par deux threads : scénario `gates`, où TU701 et TU702 demandent une porte au
  même instant.

### Réseau (`net/`)

- Bus TCP local transportant un message JSON par ligne, tests de framing et reconnexion ;
  envoi non bloquant (`post`) et copie best-effort vers la gateway.
- **A** joue les scénarios à l’heure simulée et relaie les commandes du front ; **B** suit
  l’état réel envoyé par E et demande les prédictions ; **C** infère avec le modèle appris ;
  **D** décide (sécurité en priorité 0, politiques + admission, portes) ; **E** héberge le
  moteur (jumeau numérique) et applique les ordres de D, avec repli MARGIN au-delà de 200 ms.
- `net/launcher.py` lance les processus, reconstitue la chronologie et compare chaque flux à
  son échéance ; `--compare-load` mesure l’effet d’un doublement des événements.

### Gateway et front (`gateway/`, `frontend/`)

- `gateway/server.py` : nœud G du bus, WebSocket (implémentation standard, sans dépendance)
  vers le front, commandes (`inject`, `set_policy`, `pause`, `set_speed`, `reset`, `scenario`)
  validées et relayées, isolation temps réel (dernier snapshot + file bornée par client),
  enregistrement `--record`, mode `--standalone`, API REST JSON.
- Le front 3D (`frontend/`) se connecte avec `?live` ; son mode factice lit les mêmes
  fichiers `data/*.json`.

## Résultats observés

Comparaison sur 50 graines (`python -m cli.compare --seeds 50`), six avions, 78 min au sol :

| Politique | Départs ratés moyens | Proportion de départs ratés | Retard total moyen |
|---|---:|---:|---:|
| FCFS | 1,30 / 6 | 21,7 % | 8,2 min |
| MARGIN | 0,86 / 6 | 14,3 % | 4,2 min |
| AI (modèle appris) | 1,00 / 6 | 16,7 % | 5,1 min |

En comparaison appariée, AI fait mieux que FCFS dans 16 runs, moins bien dans 4 et pareil dans
30. AI n'est pas meilleur que MARGIN : la marge est déjà la variable la plus prédictive du
modèle. Modèle réentraîné sur la nouvelle carte : AUC 0,959, F1 0,881, inférence ≈ 3 µs.

Système distribué (`python -m net.launcher`, scénario `final`, localhost) : alerte sécurité
appliquée par E en 0,3 ms et décidée par D en 1,9 ms (échéance 50 ms) ; aller-retour des files
de véhicules E → D → E en 5,5 ms en moyenne (40,8 ms au pire, échéance 200 ms) ; tâche
périodique de E : 0 dépassement de période. Avec deux fois plus d'événements, toutes les
échéances restent tenues (`docs/net_charge.md`). Détails : `docs/guide_techniques.md`.

## Installation et commandes

Depuis le dossier `smart-airport/`, avec Python 3.11 ou plus récent :

```bash
# Installer pytest dans l’environnement Python utilisé
python -m pip install pytest

# Exécuter tous les tests
python -m pytest -q

# Simuler une rotation complète et afficher les résultats
python -m cli.run_sim --seed 3 --policy FCFS --dt 5

# Scénario de démonstration avec événements injectés ; scénario du sujet
python -m cli.run_sim --scenario demo --quiet
python -m cli.run_sim --scenario final --policy AI --quiet

# Comparer les politiques sur 50 graines (écrit results/compare.csv)
python -m cli.compare --seeds 50

# Générer les données simulées puis entraîner le modèle IA (écrit ai/model.json)
python -m ai.dataset --seeds 200 --every 240
python -m ai.train

# Exécuter l’étude RM/DM/EDF (dont l’exemple du sujet : --example sujet)
python -m rt.sched_sim --example all

# Démonstration des verrous et sémaphores (10 000 essais par variante)
python -m sync.race_demo --trials 10000 --out docs

# Système distribué : 5 nœuds, scénario « final », mesures comparées aux échéances
python -m net.launcher
python -m net.launcher --scenario gates          # concurrence sur les portes
python -m net.launcher --compare-load            # normal vs deux fois plus d’événements
python -m net.launcher --duration 0              # démo live avec la gateway (front : ?live)

# Gateway seule (moteur intégré) et client de test
python -m gateway.server --standalone
python -m gateway.client --seconds 3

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
- **Réseau** : toutes les mesures sont faites en localhost ; un réseau réel ajouterait de la
  latence et des pertes. Les décisions de D sont appliquées au pas suivant de E (100 ms).
- **IA** : le modèle est appris sur des données simulées par notre propre moteur. Il ne
  vaut que pour ce simulateur et n’apporte pas de gain net sur MARGIN.
- **Temps réel Python** : les échéances sont mesurées et respectées en pratique, mais Python
  (GIL, pas de priorités de threads) ne les garantit pas au sens du temps réel strict
  (`docs/limites_gil.md`).
- **Mode replay du front** : la gateway sait enregistrer (`--record`), le lecteur côté front
  reste à écrire.
- **Validation** : exécuter les tests et mesures sur la version cible Python 3.11.

Les détails et sorties expérimentales se trouvent dans `docs/`, `rt/README.md`,
`net/README.md` et `sync/README.md`.

## Docker

```bash
docker compose up --build        # 5 nœuds + passerelle + visualisation 3D
```

Ouvrir http://localhost:5173 (connecté au système réel ; `?sim` pour le simulateur interne).
Scénario et politique : variables `SCENARIO` et `POLICY` dans `docker-compose.yml`.
Les ports 5173 et 8765 doivent être libres (arrêter `npm run dev` et `net.launcher` locaux).
