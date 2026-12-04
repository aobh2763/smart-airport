# Guide des techniques utilisées — base pour le rapport

Ce document reprend, **milestone par milestone**, ce que demande le sujet *AI Smart Airport* (INSAT,
projet STR) et explique, pour chaque exigence : la technique choisie, pourquoi, où elle se trouve dans
le code, et la mesure qui la justifie. Chaque section peut être reprise presque telle quelle dans le
rapport ; les chiffres viennent des fichiers de `docs/` (régénérables avec les commandes indiquées).

Sommaire :
0. Problématique retenue et vue d'ensemble
1. Milestone 1 — cadrage, données, architecture
2. Milestone 2 — modèle d'IA
3. Milestone 3 — modélisation temps réel et threads
4. Milestone 4 — sémaphores, moniteurs, accès concurrents
5. Milestone 5 — ordonnancement RM / DM / EDF
6. Milestone 6 — ordonnancement intelligent
7. Milestone 7 — distribution et communication
8. Milestone 8 — intégration complète et charge
9. Réponses préparées aux questions du jury
10. Limites (à discuter honnêtement)
11. Annexe — commandes et fichiers

---

## 0. Problématique retenue et vue d'ensemble

Le sujet laisse chaque groupe choisir sa problématique. Nous avons retenu **l'allocation intelligente des
ressources au sol et des portes**, en gardant le scénario de référence TU701 du sujet :

> Une **rotation** est le séjour d'un avion au sol entre deux vols. Elle est faite de **jobs** dépendants
> (débarquement → nettoyage, catering, carburant, contrôle, bagages → embarquement → repoussage) qui ont
> besoin de **véhicules rares** (2 à 5 par type). L'échéance est l'**off-block** : l'avion doit avoir
> quitté son poste. **Question** : quelle demande servir en premier pour rater le moins de départs, sans
> jamais retarder la sécurité ?

Deux niveaux d'ordonnancement coexistent et ne doivent pas être confondus :

| Niveau | Ce qu'on ordonnance | Politiques étudiées | Où |
|---|---|---|---|
| Logiciel (temps réel) | les **tâches du programme** (alerte, acquisition, inférence, suivi...) sur le processeur | RM, DM, EDF | `rt/` |
| Métier (opérations) | les **jobs des avions** sur les véhicules partagés | FCFS, MARGIN, AI (+ contrôle d'admission) | `dispatch/`, `sim/` |

Le système complet :

```mermaid
flowchart LR
    subgraph Visu["Visualisation (non critique)"]
        F["Front 3D three.js"]
        G["G · Gateway<br/>WebSocket + API JSON :8765"]
    end
    subgraph Bus["Bus TCP temps réel (JSON par ligne)"]
        A["A · Vols<br/>événements, scénarios"]
        E["E · Terrain<br/>jumeau numérique (moteur)"]
        B["B · Suivi<br/>rotations, passagers"]
        C["C · IA (Edge)<br/>inférence du risque"]
        D["D · Décision<br/>dispatcher, portes, sécurité"]
    end
    Cloud["Cloud simulé<br/>ai/dataset.py + ai/train.py"]
    DATA[("data/*.json")]
    F <-->|"commandes / état"| G
    G -->|CONTROL| A & D & E
    A -->|"FLIGHT_DELAY, STAND_UNAVAILABLE,<br/>SECURITY_QUEUE, MAINTENANCE_ALERT"| E & B
    A -->|"SAFETY_ALERT (≤ 50 ms)"| E & D
    E -->|"JOB_*, FLIGHT_*, table de suivi"| B
    E -->|"RESOURCE_REQUEST (files, portes)"| D
    B -->|PREDICT_REQUEST| C
    C -->|RISK_UPDATED| D & B
    D -->|"DISPATCH_ORDER (≤ 200 ms)"| E
    E -->|"CONTROL horloge (1 Hz)"| A
    E -->|"STATE_SNAPSHOT (10 Hz)"| G
    Cloud -.->|ai/model.json| C
    DATA -.-> A & B & C & D & E & G & F
```

---

## 1. Milestone 1 — cadrage, scénario et architecture

**Ce que demande le sujet** : entités, événements, ressources, entrées/sorties, architecture, ce qui est
immédiat ou différé, un scénario simulé simple.

### 1.1 Entités et données (toutes dans `data/`, aucune donnée en dur dans le code)

| Fichier | Contenu | Exemple |
|---|---|---|
| `data/airport.json` | carte : 10 postes (S1..S10 = portes G10..G19), dépôt, piste, trajets, points de service des véhicules, flotte | `{"id": "S3", "gate": "G12", "x": -175, "y": 0}` |
| `data/operations.json` | les 9 jobs et leurs dépendances, durées, aléas, file de sécurité, générateurs | `{"name": "board", "base_min": 15, "prereqs": ["clean", "catering", "load_bags"]}` |
| `data/flights.json` | programme de vols (vague du matin) | `TU701 : large, 240 pax, G12, 10:20 → 11:50, 35 correspondances à 11:15` |
| `data/scenarios.json` | scénarios datés (`tu701`, `final`, `gates`, `demo`, `default`) et scripts du front | `{"at": "10:05", "type": "FLIGHT_DELAY", "flight": "TU701", "data": {"minutes": 20}}` |
| `data/system.json` | ports des nœuds, routage des événements, **échéances temps réel**, poids de la politique AI | `"safety_deadline_ms": 50` |
| `data/rt_tasks.json` | jeux de tâches RM/DM/EDF et paramètres des threads mesurés | `{"name": "ALERTE", "C": 10, "T": 200, "D": 50}` |

Technique : **configuration déclarative**. `common/data.py` charge les fichiers, `common/config.py`
construit l'objet `Config` à partir d'eux, `common/scenarios.py` traduit vols et portes (`TU701`, `G12`)
en identifiants internes (`R9`, `S3`). Le front 3D importe **les mêmes fichiers** (`frontend/src/data.ts`)
et la gateway les sert en REST (`GET /api/flights/TU701`). Un test (`tests/test_common.py`) vérifie que
remplacer le dossier (`SMART_AIRPORT_DATA`) change bien la configuration.

### 1.2 Événements

| Événement | Origine | Effet | Traitement |
|---|---|---|---|
| `FLIGHT_DELAY` | A (vols) | décale l'arrivée, pas l'off-block : la marge diminue | immédiat (Edge) + prédiction |
| `STAND_UNAVAILABLE` | A | porte fermée : réaffectation | immédiat, décision de porte par D |
| `SECURITY_QUEUE` | A | file de contrôle longue : l'embarquement s'allonge | immédiat + prédiction pour toutes les rotations |
| `SAFETY_ALERT` | A | arrêt des opérations du poste | **critique, ≤ 50 ms**, jamais réordonné |
| `MAINTENANCE_ALERT` | A | contrôle technique rallongé | immédiat + prédiction |
| `VEHICLE_BREAKDOWN` | A → E | véhicule indisponible, job remis en file | immédiat |
| `RESOURCE_REQUEST` / `DISPATCH_ORDER` | E ↔ D | files de véhicules et demandes de porte | ≤ 200 ms |
| `PREDICT_REQUEST` / `RISK_UPDATED` | B → C → D | risque de départ raté | ≤ 200 ms |
| `JOB_*`, `FLIGHT_DEPARTED/MISSED` | E → B | suivi | différable |

### 1.3 Immédiat ou différé

| Immédiat (Edge, échéance courte) | Différé (Cloud simulé, sans échéance) |
|---|---|
| arrêt sécurité (50 ms), application d'un événement, ordre de dispatch (200 ms), inférence (200 ms), boucle du jumeau numérique (100 ms) | génération des données d'apprentissage, entraînement du modèle (minutes), comparaisons sur 50 graines, rapports |

---

## 2. Milestone 2 — données et modèle d'IA

**Question posée au modèle** : *« cette rotation, dans l'état où elle est maintenant, va-t-elle rater son
off-block ? »* Sortie : une probabilité (risque) entre 0 et 1.

| Élément | Choix | Où |
|---|---|---|
| Données | **simulées** par notre moteur, 200 graines, politiques FCFS et MARGIN, charge et perturbations aléatoires (paramètres : `data/operations.json` → `risk_dataset`) ; une ligne = une rotation photographiée toutes les 240 s sim ; étiquette connue en fin de run | `ai/dataset.py` → `ai/data/risk_dataset.csv` |
| Découpage | par **graine** (25 % des graines en test) : aucune fuite entre apprentissage et test | `ai/train.py` |
| Variables d'entrée | `margin_s` (off-block − maintenant − durée restante du chemin critique), `delay_min`, `waiting_jobs`, `remaining_jobs` | `dispatch/risk.py::features_for` |
| Modèle | **régression logistique** (entrées standardisées, descente de gradient, pénalité L2, pondération des classes), Python pur | `ai/train.py` → `ai/model.json` |
| Référence | sigmoïde écrite à la main (heuristique) | `dispatch/risk.py::heuristic_risk` |

**Performances (jeu de test)** — voir `docs/ai_resultats.md` :

| Modèle | Accuracy | Précision | Rappel | F1 | AUC |
|---|---:|---:|---:|---:|---:|
| Régression logistique apprise | 0,884 | 0,906 | 0,857 | **0,881** | **0,959** |
| Heuristique (sigmoïde manuelle) | 0,830 | 0,948 | 0,699 | 0,805 | 0,938 |

Jeu de données : 38 720 situations simulées (53,7 % de départs ratés). Poids appris (entrées
standardisées) : marge −4,15, retard −0,17, jobs en attente +0,34, jobs restants +0,89.

**Temps d'inférence** : 3,3 µs en moyenne, p99 = 5,2 µs (10 000 appels) ; dans le nœud C, mesuré en conditions réelles : 0,01 ms en moyenne, 0,07 ms au pire — très loin de l'échéance de 200 ms. C'est ce qui justifie de placer
l'inférence en **Edge** (nœud C) et l'apprentissage en **Cloud simulé** (hors ligne, minutes de calcul,
aucune contrainte temporelle).

**Pourquoi une régression logistique** plutôt qu'un réseau de neurones : 4 variables, relation quasi
monotone (moins de marge ⇒ plus de risque), besoin d'un temps d'inférence **borné et prévisible**
(quelques multiplications), modèle interprétable (les poids se lisent : la marge domine). Un modèle
plus lourd n'apporterait pas de gain mesurable et rendrait le pire temps d'exécution moins prévisible.

**Comment la prédiction intervient dans la décision** : elle n'est jamais une garantie. Elle sert de
**priorité** dans la politique AI (section 6) ; le contrôle d'admission et la priorité sécurité restent
déterministes.

---

## 3. Milestone 3 — modélisation temps réel et threads

**Ce que demande le sujet** : représenter les fonctions par des tâches/threads, donner pour chacune rôle,
C, T, D, criticité, et distinguer périodique / sporadique / apériodique.

### 3.1 Les tâches du système réel

| Tâche (thread) | Où | Type | T | D | C mesuré | Criticité |
|---|---|---|---:|---:|---:|---|
| Application d'une alerte sécurité (Edge, nœud E) | `net/node_e.py::from_a` | sporadique | — | **50 ms** | 0,3–0,6 ms (événement → appliqué) | critique |
| Décision sécurité STOP_ZONE (nœud D, priorité 0) | `net/node_d.py` | sporadique | — | **50 ms** | < 1 ms | critique |
| Boucle du jumeau numérique (nœud E) | `sim/runner.py` | **périodique** | 100 ms | 100 ms | 2,1 ms moy, 9 ms max | haute |
| Décision d'une file de véhicules (D) | `dispatch/decide.py` | sporadique | — | 200 ms (aller-retour E→D→E) | 0,05 ms moy, 0,3 ms max | haute |
| Réservation de porte (D, 2 threads) | `dispatch/gates.py` | sporadique | — | 200 ms | < 1 ms (+5 ms de recherche simulée) | haute |
| Inférence du risque (nœud C) | `net/node_c.py` | sporadique | — | 200 ms | 0,01 ms moy, 0,07 ms max | moyenne |
| Suivi des rotations (nœud B) | `net/node_b.py` | périodique | 500 ms | 500 ms | < 1 ms | moyenne |
| Synchronisation d'horloge E → A | `net/node_e.py` | périodique | 1 s | 1 s | négligeable | basse |
| Diffusion vers le front (gateway) | `gateway/server.py` | périodique, *best effort* | 100 ms | aucune | — | non critique |
| Réentraînement du modèle (Cloud) | `ai/train.py` | apériodique, hors ligne | — | aucune | minutes | non critique |

Les tâches de l'étude de threads (`rt/tasks.py`, paramètres dans `data/rt_tasks.json`) reprennent ce
modèle sur un seul processus : ALERTE (sporadique, T=200, D=50), ACQ (périodique 100/100), RESA
(sporadique 100/100), INFER (sporadique 200/200), SUIVI (périodique 500/500), RETRAIN (apériodique).
Mesures (`docs/rt_resultats.md`, `python -m rt.measure`) : C ≤ 0,7 ms pour toutes les tâches, **0
échéance manquée** sans charge de fond.

### 3.2 Technique : tâche périodique sans dérive

La boucle de E (`sim/runner.py`) calcule la prochaine activation sur une **horloge absolue**
(`next = next + T`) et non `sleep(T)` après le travail : le retard d'une activation ne s'accumule pas.
On mesure à chaque réveil la **gigue** (retard du réveil) et les **dépassements de période** :
sur 347 activations (scénario `final`, 35 s), **0 dépassement**, gigue moyenne 0,46 ms, p95 0,89 ms, maximum 1,5 ms ; exécution moyenne 2,1 ms (9 ms au pire) pour une période de 100 ms.

### 3.3 Threads POSIX et Python

Les threads Python (`threading`) sont de vrais threads de l'OS (pthreads sous Linux). Mais le **GIL**
n'en laisse qu'un exécuter du Python à la fois, et Python ne permet pas de fixer des priorités : on ne
peut pas *imposer* RM/DM/EDF aux threads. Conséquences assumées (voir `docs/limites_gil.md`) :

- l'étude RM/DM/EDF est faite dans un **simulateur exact** (section 5) ;
- les mesures de threads servent à obtenir des C réalistes et à montrer l'effet du GIL : un appel C long
  en arrière-plan fait monter le temps de réponse de l'alerte à 140 ms (3 échéances de 50 ms
  manquées sur 18). C'est la justification expérimentale de la séparation **Edge / Cloud** : le
  réentraînement ne doit jamais tourner dans le processus qui porte une échéance de 50 ms ;
- dans l'architecture distribuée, chaque nœud est un **processus** séparé : le GIL d'un nœud ne bloque
  pas les autres.

---

## 4. Milestone 4 — sémaphores, moniteurs et accès concurrents

**Ce que demande le sujet** : identifier les accès simultanés, protéger avec sémaphores ou moniteurs,
**montrer le problème sans synchronisation puis le comportement correct**.

### 4.1 Les mécanismes et ce qu'ils protègent

| Ressource partagée | Mécanisme | Pourquoi ce mécanisme | Où |
|---|---|---|---|
| Pool de véhicules d'un type (ex. 2 camions carburant) | **sémaphore compteur** (valeur = véhicules libres) + verrou du pool | le sémaphore répond en O(1) « reste-t-il un véhicule ? » sans entrer en section critique ; invariant vérifié : permis == véhicules libres | `sim/resources.py::VehiclePool` |
| Table des portes côté décision (TU701 et TU702 en même temps) | **moniteur** `GateBoard` : sémaphore (portes réservables) + verrou (lecture-décision-écriture atomique) | c'est exactement l'exemple G12/G15/G18 du sujet, sur la vraie architecture, avec 2 threads de décision | `dispatch/gates.py`, `net/node_d.py` |
| État des rotations (lu par l'affichage, écrit par le moteur et les injections) | **verrou lecteurs/rédacteurs** (Lock + Condition, priorité aux rédacteurs) | beaucoup de lectures (snapshots 10 Hz, suivi) pour peu d'écritures | `sim/sync.py::RWLock` |
| Occupation d'un poste | un **verrou par poste** | granularité fine | `sim/engine.py` |
| Attente de la fin d'un job par un thread externe | **variable de condition** (`Condition.wait/notify_all`) | attente passive, pas d'attente active | `Airport.wait_job_done` |
| Files entre threads (décisions de D, envois réseau, diffusion au front) | **files producteur/consommateur** : `PriorityQueue` (D), `Queue` par destinataire (`BusNode.post`), files bornées qui jettent les plus anciens (gateway, miroir) | découpler les threads réseau des traitements ; une file **bornée** empêche un consommateur lent de bloquer le producteur temps réel | `net/node_d.py`, `net/bus.py`, `gateway/server.py` |

**Prévention de l'interblocage** : un **ordre global d'acquisition** des verrous est imposé et documenté
(`sim/sync.py`) : RW des rotations → verrou de poste → verrou de pool → verrou de véhicule. Un verrou
n'est jamais pris si un verrou de rang supérieur est déjà tenu. Un bug d'ordre (Condition prise avant
le RWLock) a été trouvé et corrigé ; un test de régression couvre cet entrelacement
(`tests/test_threads.py`).

### 4.2 La preuve expérimentale demandée

**(a) Démonstration isolée** (`python -m sync.race_demo`, `docs/sync_resultats.md`) : deux threads
réservent le même poste, 10 000 essais par variante.

| Variante | Doubles attributions |
|---|---:|
| sans protection, fenêtre de conflit forcée | **9 997 / 10 000** |
| avec `Lock` | 0 |
| avec `Semaphore(1)` | 0 |
| sémaphore compteur 5 bus / 12 vols : sans → 12 bus simultanés (capacité violée) ; avec → 5 au maximum | |

**(b) Dans le système distribué** (`python -m net.launcher --scenario gates`) : G12 et G17 ferment en
même temps ; TU701 et TU702 demandent une porte **simultanément** alors qu'une seule est libre. Deux
threads de D (`D-gate_0`, `D-gate_1`) cherchent en parallèle ; le moniteur donne la porte à l'un et
répond `HOLD` à l'autre, qui obtient la porte suivante quand elle se libère :

```
D  DÉCISION HOLD        R10 -> None (D-gate_1, candidats ['S1'])   TU702 : porte déjà réservée
D  DÉCISION MOVE_STAND  R9  -> S1   (D-gate_0, candidats ['S1'])   TU701 obtient G10
D  DÉCISION MOVE_STAND  R10 -> S4   (D-gate_1, candidats ['S4'])   TU702 obtient G13 ensuite
   conflits évités par le moniteur : 1 ; aucune double attribution
```

---

## 5. Milestone 5 — ordonnancement RM, DM et EDF

**Ce que demande le sujet** : un exemple analysable à la main, reproduit par programme, diagramme
temporel, deadlines, puis montée en charge.

Technique : **simulateur d'ordonnancement préemptif monoprocesseur, pas de 1 ms** (`rt/sched_sim.py`),
plus les **analyses théoriques** : utilisation U = Σ C/T, borne de Liu-Layland U ≤ n(2^(1/n) − 1),
**analyse des temps de réponse** (RTA) pour RM/DM : R = C + Σ⌈R/Tj⌉·Cj (itération jusqu'au point fixe),
**test de la demande processeur** (dbf) pour EDF. Calculs détaillés : `docs/ordonnancement_calculs.md` ;
diagrammes de Gantt : `docs/img/gantt_*.png`.

| Exemple (`data/rt_tasks.json`) | Tâches | U | Résultat |
|---|---|---:|---|
| **sujet** | SURV (C=5, T=20), PAX (10, 50), IA (20, 100) | 0,65 | sous la borne RM (0,78) : les trois politiques réussissent ; R = 5 / 15 / 40 ms |
| (a) | T1 (20, 50), T2 (40, 70) | 0,971 | **RM rate** T2 (au-dessus de la borne, RTA > D) ; **EDF réussit** (U ≤ 1) |
| (b) D < T | ALERTE (C=10, T=200, **D=50**), ACQ (45, 100), SUIVI (60, 500) | 0,62 | **RM rate l'alerte** (priorité à la période la plus courte, ACQ) alors que U < borne ; **DM** (priorité à l'échéance la plus courte) **la tient** |
| (c) montée en charge | jeu c1 (T = 50/70/110), tous les C multipliés | 0,5 → 1,1 | rupture RM à U ≈ 0,87 (au-dessus de la borne 0,78, qui n'est que suffisante), EDF à U ≈ 1,01 |

Messages à retenir pour le rapport :
- la borne de Liu-Layland est **suffisante, pas nécessaire** : seule la RTA tranche pour RM/DM ;
- avec des échéances plus courtes que les périodes (alerte sécurité), **DM est optimale parmi les
  priorités fixes**, RM ne l'est plus ;
- EDF est optimale (U ≤ 1 si D = T) mais, une fois en surcharge, elle peut faire rater **plusieurs**
  tâches en cascade, alors que les priorités fixes protègent les tâches les plus prioritaires.

Commande : `python -m rt.sched_sim --example all --plot docs/img` (ou `--example sujet`).

---

## 6. Milestone 6 — ordonnancement intelligent basé sur l'IA

**Ce que demande le sujet** : utiliser la prédiction pour adapter les décisions, comparer priorités
fixes et priorités informées par l'IA, mesurer, **sans confondre priorité intelligente et garantie**.

### 6.1 Les trois politiques (même fonction pour le moteur et le nœud D : `dispatch/decide.py`)

| Politique | Règle | Type |
|---|---|---|
| FCFS | la demande la plus ancienne d'abord | priorité fixe (référence) |
| MARGIN | la plus petite marge d'abord : marge = off-block − maintenant − durée restante du chemin critique | heuristique déterministe |
| **AI** | score = 0,5 × **risque prédit** + 0,5 × (1 − marge normalisée) ; le plus haut d'abord | priorité **informée par l'IA** |

### 6.2 Ce qui reste déterministe (la garantie)

1. **Sécurité d'abord** : une alerte passe en priorité 0 dans la file de D et n'est jamais réordonnée ;
   l'arrêt du poste est appliqué localement par E sans attendre D.
2. **Contrôle d'admission** (`dispatch/admission.py`) : si l'ordre proposé par l'IA diffère de FCFS, on
   simule les deux ordres (positions et trajets des véhicules compris) ; si l'ordre IA ferait perdre
   une échéance que FCFS tenait, **il est refusé** et FCFS est appliqué. L'IA propose, l'admission
   dispose.
3. **Mode dégradé** : si le risque n'arrive pas à temps (inférence > 200 ms, risque de C absent ou plus
   vieux que 5 s), la décision bascule en MARGIN, avec la raison journalisée. Si D lui-même ne répond
   pas en 200 ms, E décide seul en MARGIN.

### 6.3 Résultats (`python -m cli.compare --seeds 50`, `results/compare.csv`)

| Politique | Départs à l'heure (sur 6) | Départs ratés | Retard total moyen |
|---|---:|---:|---:|
| FCFS | 4,70 | 21,7 % | 8,2 min |
| MARGIN | 5,14 | **14,3 %** | **4,2 min** |
| AI (modèle appris) | 5,00 | 16,7 % | 5,1 min |

Comparaison appariée (mêmes graines) : AI fait mieux que FCFS dans 16 runs, moins bien dans 4,
pareil dans 30 ; MARGIN : 19 mieux, 3 pire, 28 égal. Temps de décision du dispatcher : 0,1–0,2 ms.

Lecture honnête : MARGIN et AI réduisent les départs ratés par rapport à FCFS. AI ne bat pas MARGIN :
la marge est déjà la variable la plus prédictive du modèle (poids −4,1 sur entrées standardisées). Le
gain de l'IA est donc surtout de **rendre la priorité probabiliste et explicable** (raison journalisée
pour chaque attribution) ; la garantie, elle, vient de l'admission et de la priorité sécurité.

Résultat qualitatif du scénario TU701 : après +20 min de retard et la fermeture de G12, TU701 part en
retard **quelle que soit la politique**. Son chemin critique passe par l'embarquement, qui n'a pas besoin
de véhicule mais que la file de sécurité allonge : **aucune priorité sur les véhicules ne peut compenser
un retard sur un chemin critique sans ressource**. Ce qui aide TU701, c'est la réaffectation rapide de
porte (section 4) — une observation intéressante à discuter dans le rapport.

---

## 7. Milestone 7 — distribution et communication entre nœuds

### 7.1 Choix techniques

| Choix | Détail | Justification |
|---|---|---|
| 5 nœuds métier en **processus séparés** + gateway | A vols, B suivi, C IA, D décision, E terrain ; G vers le navigateur | répartition des traitements, isolation du GIL, rôles du sujet |
| **TCP**, un message JSON par ligne | `net/bus.py` ; framing par `\n`, une ligne invalide est ignorée sans couper la connexion | fiabilité et ordre par connexion ; JSON lisible et journalisable |
| Enveloppe commune | `{"id", "type", "src", "ts", "data"}` + `data.origin` (événement d'origine) | exigence du sujet (identifiant, type, origine, horodatage) ; `origin` permet de mesurer *événement → décision* de bout en bout |
| Identifiants uniques entre processus | `id = 1 000 000 × rang du nœud + compteur` | pas de coordination nécessaire |
| Reconnexion automatique | attente croissante (50 ms × 1,5, plafond 0,5 s) | un nœud redémarré ne casse pas le système ; livraison « au moins une fois » |
| Envoi non bloquant pour les tâches temps réel | `BusNode.post` : une file et un thread par destinataire | la boucle 100 ms de E n'attend jamais le réseau |
| Visualisation isolée | copie de chaque message vers G par une file **bornée** qui jette les plus anciens | un navigateur lent ne peut pas ralentir le système |
| **Edge / Cloud** | Edge : E (arrêt sécurité local), C (inférence en µs), D ; Cloud simulé : entraînement | justifié par les **échéances** (50 / 200 ms contre des minutes d'entraînement), pas par la technologie |

### 7.2 État cohérent

E est la **seule source de vérité** de l'état du terrain (jumeau numérique) ; B reconstruit sa table à
partir des envois de E (2 Hz) ; D est sans état métier (il reçoit dans chaque `RESOURCE_REQUEST` les
rotations concernées, sérialisées) ; A suit l'horloge simulée de E (synchronisation 1 Hz +
extrapolation). Un `reset` est diffusé à tous les nœuds.

### 7.3 Mesures (localhost)

Bus seul (`python -m net.bench`, `docs/net_latence.txt`) : aller-retour 0,10 ms en médiane, 0,31 ms de
moyenne à 1 000 msg/s, débit soutenu ≈ 40 000 msg/s.

Système complet, scénario `final` (`python -m net.launcher`, `docs/net_chronologie.txt`) :

| Flux | Moyenne | Max | Échéance | Respectée |
|---|---:|---:|---:|---|
| SAFETY_ALERT A → E appliqué (Edge) | 0,30 ms | 0,30 ms | 50 ms | oui |
| SAFETY_ALERT A → D décision STOP_ZONE | 1,9 ms | 1,9 ms | 50 ms | oui |
| FLIGHT_DELAY A → B → C → D (risque reçu) | 49 ms* | 49 ms | 200 ms | oui |
| SECURITY_QUEUE A → B → C → D (10 rotations) | 3,4 ms | 4,7 ms | 200 ms | oui |
| Files de véhicules E → D → E (aller-retour) | 5,5 ms | 40,8 ms | 200 ms | oui (0 repli) |
| Inférence dans C | 0,01 ms | 0,06 ms | 200 ms | oui |

\* premier message du run : il ouvre les connexions B → C et C → D. Toutes les décisions AI (19/19)
ont utilisé le risque calculé par C.

---

## 8. Milestone 8 — intégration complète et scénarios de charge

### 8.1 La démonstration de bout en bout

Scénario `final` de `data/scenarios.json` (celui de la démonstration du sujet) : 10:05 TU701 +25 min,
10:06 G12 indisponible, 10:07 file de sécurité à 150 personnes, 10:30 alerte sécurité en G13.

Chaîne observée (`docs/net_chronologie.txt`) : A émet → E applique localement (Edge) et B reçoit → B
demande une prédiction avec les variables corrigées → C infère → D reçoit le risque → les files de
véhicules de E sont ordonnées par D (politique AI + admission) → E applique l'ordre au pas suivant ;
quand une porte se libère, D la réserve dans le moniteur et E déplace TU701. Le front affiche chaque
message (vue réseau) avec son temps *événement → décision*.

Lancement : `python -m net.launcher --duration 0` puis `cd frontend && npm run dev` et ouvrir
`http://127.0.0.1:5173/?live`.

### 8.2 Que se passe-t-il si le nombre d'événements double ?

`python -m net.launcher --compare-load` exécute le même scénario deux fois, la seconde avec deux fois plus
d'événements de A (copies sur d'autres vols et portes) ; résultat dans `docs/net_charge.md` :

| Flux | Normal (moy / max) | ×2 (moy / max) | Échéance |
|---|---:|---:|---:|
| SAFETY_ALERT A → E (Edge) | 0,30 / 0,30 ms | 0,54 / 0,61 ms | 50 ms |
| SAFETY_ALERT A → D (STOP_ZONE) | 1,9 / 1,9 ms | 7,0 / 12,8 ms | 50 ms |
| SECURITY_QUEUE A → B → C → D | 3,4 / 4,7 ms | 3,6 / 5,4 ms | 200 ms |
| Files de véhicules E → D → E | 5,5 / 40,8 ms | 4,5 / 8,9 ms | 200 ms |
| Inférence C | 0,01 / 0,06 ms | 0,01 / 0,07 ms | 200 ms |

Toutes les échéances restent respectées, 0 repli local. Le seul effet net est sur la décision de
sécurité de D (1,9 → 12,8 ms au pire) : plus d'événements en file, mais la priorité 0 la garde loin
des 50 ms. À cette échelle (localhost, quelques centaines de messages), doubler les événements ne
sature pas le système ; la gigue des mesures (un seul run) est du même ordre que l'effet.

---

## 9. Réponses préparées aux questions du jury

| Question | Réponse |
|---|---|
| **Quelle tâche était critique ?** | L'alerte sécurité : son application locale par E (Edge) et la décision STOP_ZONE de D. Elle est en priorité 0 dans D et n'est jamais réordonnée par l'IA. |
| **Quelle était sa deadline ?** | 50 ms (`data/system.json`, `safety_deadline_ms`). Mesuré : 0,3 ms pour l'arrêt local par E, 1,9 ms pour la décision de D (12,8 ms au pire avec deux fois plus d'événements). |
| **Pourquoi cette tâche a-t-elle été exécutée avant une autre ?** | File de priorité de D (sécurité = 0, files de véhicules = 1, escalades = 2) ; en RM/DM, DM donne la priorité à l'échéance la plus courte (50 ms) alors que RM l'aurait donnée à la période la plus courte (exemple b) ; pour les véhicules, la politique AI classe par risque prédit et marge, sous contrôle d'admission. |
| **Quelle ressource était protégée par le sémaphore ?** | Les véhicules de chaque type (sémaphore compteur = véhicules libres, `VehiclePool`) et les portes (moniteur `GateBoard` de D : sémaphore + verrou, deux threads de réservation). |
| **Quel a été le temps de réponse ?** | Événement → décision : voir 7.3 (chaîne A → B → C → D en quelques ms ; aller-retour des files E → D → E bien sous 200 ms ; inférence en dizaines de µs). |
| **Que se passe-t-il si le nombre d'événements double ?** | Voir 8.2 : les latences augmentent mais restent sous les échéances ; la priorité sécurité reste intacte. Si D décrochait, E basculerait en MARGIN local au bout de 200 ms (mode dégradé journalisé) : le système se dégrade, il ne s'arrête pas. |
| **L'IA garantit-elle les deadlines ?** | Non. Elle propose un ordre (probabiliste) ; les garanties viennent de la priorité sécurité, du contrôle d'admission et du mode dégradé (déterministes). |

---

## 10. Limites (à discuter honnêtement)

- **Données simulées** : le modèle est appris sur notre propre moteur ; il ne vaut que pour lui.
- **Admission** : estimation à horizon court (pas d'arrivées futures, pas d'interactions entre types de
  véhicules) : ce n'est pas une preuve formelle.
- **Python et GIL** : pas de priorités de threads, gigue non bornée ; les échéances sont **mesurées et
  respectées en pratique**, pas garanties au sens du temps réel strict (il faudrait un RTOS ou
  `SCHED_FIFO` en C).
- **Réseau** : toutes les mesures sont faites en localhost ; un réseau réel ajouterait de la latence et
  des pertes.
- **Moteur à pas de temps** : les décisions de D sont appliquées au pas suivant de E (100 ms réelles).

---

## 11. Annexe — commandes et fichiers

```bash
python -m pytest -q                                  # tous les tests Python
python -m net.launcher                               # système distribué + mesures (docs/net_chronologie.txt)
python -m net.launcher --scenario gates              # concurrence sur les portes
python -m net.launcher --compare-load                # normal vs ×2 (docs/net_charge.md)
python -m net.launcher --duration 0                  # démo live (front : http://127.0.0.1:5173/?live)
python -m gateway.server --standalone                # front sans les 5 nœuds
python -m rt.sched_sim --example all --plot docs/img # RM / DM / EDF
python -m rt.measure --duration 10 --out docs        # threads Python, GIL
python -m sync.race_demo --trials 10000 --out docs   # race condition, Lock, Semaphore
python -m ai.dataset --seeds 200 --every 240 && python -m ai.train   # Cloud : données + modèle
python -m cli.compare --seeds 50                     # FCFS / MARGIN / AI
```

| Dossier | Rôle |
|---|---|
| `data/` | toutes les données (JSON) |
| `common/` | contrat : config, messages, modèles, scénarios, chargement des données |
| `sim/` | moteur (jumeau numérique), tâche périodique, verrous, pools |
| `dispatch/` | politiques, admission, risque, décision, portes |
| `ai/` | génération des données et entraînement (Cloud simulé) |
| `rt/` | RM / DM / EDF, mesures de threads |
| `sync/` | démonstration race condition / sémaphores |
| `net/` | bus TCP, nœuds A..E, lanceur et mesures |
| `gateway/` | WebSocket + API JSON vers le front |
| `frontend/` | visualisation 3D |
| `docs/` | résultats et ce guide |
