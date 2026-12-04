# Plan de travail : finition du backend, gateway et front 3D

> **État (décembre 2026) : phases 1 et 2 réalisées.**
> B1 contrat unique (`common/messages.py`, nœud G, `STATE_SNAPSHOT`, `CONTROL`, `SECURITY_QUEUE`) ·
> B2 dispatch externe (`Airport(dispatch_mode="remote")`, repli MARGIN) · B3 E héberge le moteur
> (`sim/runner.py`, tâche périodique 100 ms) · B4 D utilise `dispatch.decide` (politiques + admission) et
> le moniteur de portes `GateBoard` · B5 B suit l'état réel de E · B6 scénarios TU701 / final / gates
> dans `data/scenarios.json` · B7 mesures de bout en bout et ×2 (`python -m net.launcher --compare-load`,
> `docs/net_charge.md`) · B8 tests d'intégration (`tests/test_integration.py`) · G1–G5 gateway
> (`gateway/server.py` : WebSocket sans dépendance, isolation, enregistrement, mode `--standalone`,
> API REST JSON). Toutes les données sont dans `data/*.json` (aucune donnée métier en dur dans le code).
> Guide des techniques pour le rapport : [`docs/guide_techniques.md`](guide_techniques.md).

Document de suivi pour la suite du projet. Il décrit l'état actuel des nœuds A à E, l'architecture
visée, puis la liste ordonnée des tâches avec leurs critères de fin. Le front 3D est décrit en détail
dans [`frontend/design.md`](../frontend/design.md).

> Échéance du sujet : **1er décembre 2026**. Les tâches sont classées P0 (indispensable pour la
> démo), P1 (attendu par le sujet), P2 (confort). Si le temps manque, on livre P0 + P1 et on garde
> le mode replay du front comme filet de sécurité.

---

## 1. Les modules A à E

### 1.1 Rôle de chaque nœud

| Nœud | Port | Rôle | Aujourd'hui | Cible |
|---|---:|---|---|---|
| **A · Vols** | 9001 | Source des événements « opérations vols » : retards, stand indisponible, alertes. | Script fixe (5 événements). | Scénario TU701 + relais des commandes envoyées depuis le front. |
| **B · Suivi** | 9002 | Tient l'état cohérent des rotations, détecte les situations à analyser, demande une prédiction. | Table approximative (marge estimée). | Table alimentée par les événements de E ; vraies `features_for` envoyées à C. |
| **C · IA** | 9003 | Inférence du risque de départ raté (Edge, quelques µs). | **Fait** : régression logistique apprise (`dispatch.risk`). | Inchangé ; rechargement du modèle quand le Cloud en publie un nouveau. |
| **D · Décision** | 9004 | Dispatcher : ordonne les demandes de véhicules, sécurité d'abord. | File prioritaire OK, décisions factices. | `dispatch.policies.prioritize` + `dispatch.admission` ; mode dégradé si le risque manque. |
| **E · Terrain** | 9005 | Exécution sur le terrain : véhicules, jobs, avions. | Simule des jobs de 10 ms. | **Héberge `sim.engine.Airport`** (jumeau numérique), applique les ordres de D, publie l'état. |
| **G · Gateway** | 9006 / ws 8765 | Pont entre le bus TCP et le navigateur. | N'existe pas. | Abonné au bus, diffuse l'état au front, relaie ses commandes vers A et D. |
| *Cloud simulé* | — | Entraînement hors ligne (`ai/dataset.py`, `ai/train.py`). | **Fait**. | Inchangé (justifié : minutes de calcul, aucune contrainte temps réel). |

### 1.2 Diagramme de l'architecture cible

```mermaid
flowchart LR
    subgraph Visualisation["Visualisation (non critique)"]
        F["Front 3D<br/>three.js"]
        G["G · Gateway<br/>WebSocket :8765"]
    end
    subgraph Bus["Bus TCP temps réel (JSON par ligne)"]
        A["A · Vols<br/>scénario, commandes"]
        E["E · Terrain<br/>moteur Airport"]
        B["B · Suivi<br/>rotations"]
        C["C · IA<br/>risque appris"]
        D["D · Décision<br/>politiques + admission"]
    end
    Cloud["Cloud simulé<br/>ai/train.py"]

    F <-->|"commandes / état"| G
    G -->|CONTROL| A
    G -->|"CONTROL (politique)"| D
    A -->|"FLIGHT_DELAY, STAND_UNAVAILABLE,<br/>MAINTENANCE_ALERT"| E
    A -->|"SAFETY_ALERT (≤ 50 ms)"| D
    A -->|SAFETY_ALERT| E
    E -->|"JOB_*, FLIGHT_DEPARTED/MISSED,<br/>VEHICLE_BREAKDOWN"| B
    E -->|RESOURCE_REQUEST| D
    B -->|PREDICT_REQUEST| C
    C -->|RISK_UPDATED| D
    C -->|RISK_UPDATED| B
    D -->|"DISPATCH_ORDER (classement)"| E
    D -->|DISPATCH_DECISION| B
    E -->|"STATE_SNAPSHOT (10 Hz)"| G
    B & C & D -->|"copie des messages"| G
    Cloud -.->|"ai/model.json"| C
```

### 1.3 Scénario de référence sur cette architecture (TU701)

1. Le professeur clique sur « Retard TU701 +25 min » dans le front → `CONTROL` vers A via G.
2. A émet `FLIGHT_DELAY` vers E (le moteur décale l'arrivée) et vers B.
3. B met à jour la rotation et envoie `PREDICT_REQUEST` à C avec les vraies variables.
4. C renvoie `RISK_UPDATED` (par exemple 0,87) à D et B.
5. E publie ses demandes de véhicules en attente (`RESOURCE_REQUEST`). D les classe avec la
   politique active (AI : le risque de TU701 le fait passer devant) et le contrôle d'admission,
   puis renvoie `DISPATCH_ORDER`.
6. E applique le classement au tick suivant. Le front voit le véhicule partir vers le stand de TU701.
7. G journalise la chaîne complète. Le front affiche le temps « événement → décision » (origine
   propagée dans `data.origin`, déjà implémenté dans `net/bus.py`).

### 1.4 Contraintes temps réel de l'architecture

| Flux | Échéance | Mécanisme | Si l'échéance est manquée |
|---|---:|---|---|
| `SAFETY_ALERT` → arrêt du stand | 50 ms | A envoie directement à E **et** à D ; E applique l'arrêt localement (Edge), sans attendre D. Priorité 0 dans la file de D. | Aucun repli acceptable : c'est mesuré et doit tenir. |
| Classement des demandes E → D → E | 200 ms réelles (= 6 s simulées) | E garde le dernier classement reçu ; D traite en file prioritaire. | E applique localement MARGIN (mode dégradé, journalisé). |
| Inférence C | 200 ms (`risk_timeout_s`) | Régression logistique ≈ 1 µs. | D retombe sur MARGIN. |
| Boucle du moteur (E) | Période 100 ms réelles | Tick périodique, `step(3 s sim)` à ×30. | Retard journalisé (gigue mesurée). |
| Diffusion vers le front | Aucune (best effort) | G ne garde que le dernier snapshot par client. | Le front saute des images ; le bus n'est jamais ralenti. |

---

## 2. Organisation des tâches

Chaque tâche indique ses dépendances et ce qui permet de la déclarer terminée. L'ordre est celui
dans lequel je les réalise.

### Phase 1 : finition du backend

| # | Prio | Tâche | Dépend de | Fichiers | Terminé quand |
|---|---|---|---|---|---|
| B1 | P0 | **Harmoniser le contrat** : ajouter les types `STATE_SNAPSHOT` et `CONTROL`, le nœud `G` (port 9006). Fusionner les deux listes de types (`common/messages.py` et `net/bus.py`) en une seule. Aligner les identifiants de véhicules : E utilise `CAT1`, `TRK1`… alors que le moteur utilise `CATERING1`, `TRACTOR1`. | — | `common/`, `net/bus.py` | Tests existants verts ; un seul endroit définit types, nœuds et ports. |
| B2 | P0 | **Dispatch externe dans le moteur** : `Airport(dispatcher=...)` ou un mode `remote`. Le moteur expose les demandes en attente et accepte un classement venu de l'extérieur, avec MARGIN en repli après expiration. Par défaut, le comportement reste identique. | B1 | `sim/engine.py` | Mêmes résultats qu'avant pour `cli.compare` (déterminisme) ; nouveau test du repli. |
| B3 | P0 | **E héberge le moteur** : boucle périodique de 100 ms, application des injections reçues, publication des événements du moteur sur le bus, `STATE_SNAPSHOT` vers G à 10 Hz. | B1, B2 | `net/node_e.py` | Le launcher montre de vrais `JOB_STARTED/COMPLETED` et `FLIGHT_DEPARTED`. |
| B4 | P0 | **D utilise les vraies politiques** : `prioritize` + `admission` sur les `RESOURCE_REQUEST` de E, risques reçus de C, sécurité en priorité 0, changement de politique par `CONTROL`. | B2, B3 | `net/node_d.py` | Les raisons de décision (`reason`) sont celles du moteur ; la sécurité reste ≤ 50 ms pendant la rafale. |
| B5 | P1 | **B suit l'état réel** : table mise à jour par les événements de E, `PREDICT_REQUEST` avec `features_for` lorsque la marge ou l'état change significativement. | B3 | `net/node_b.py` | Le risque affiché par B égale celui que calcule le moteur pour la même rotation (à l'arrondi). |
| B6 | P1 | **Scénario TU701** : noms de vols (`TU701`…) et de portes (`G12`, `G15`, `G18`…) en libellés d'affichage. A rejoue le scénario du sujet (retard +20 min, G12 indisponible, file de 120 passagers) et accepte les `CONTROL`. | B1 | `common/config.py`, `net/node_a.py`, `sim/engine.py` | `python -m net.launcher --scenario tu701` affiche la chronologie du sujet et la décision finale. |
| B7 | P1 | **Mesures de bout en bout et charge** : temps événement → décision par type, puis la même mesure avec deux fois plus d'événements (question du jury). | B3–B6 | `net/launcher.py`, `docs/net_resultats.md` | Tableau normal vs ×2 dans la doc, avec les échéances respectées ou non. |
| B8 | P1 | **Tests d'intégration** : le launcher en mode réel dans un test (durée courte), plus la vérification des invariants du moteur côté E. | B3–B5 | `net/test_*.py` | `pytest` vert en moins de 30 s. |

### Phase 2 : gateway (pont vers le navigateur)

| # | Prio | Tâche | Dépend de | Terminé quand |
|---|---|---|---|---|
| G1 | P0 | `gateway/server.py` : nœud de bus `G` (thread) + serveur WebSocket asyncio (`websockets` 17.4). Pont threads → asyncio par `loop.call_soon_threadsafe`. | B1, B3 | Un client `websocat` reçoit `hello`, puis des `snapshot` à 10 Hz. |
| G2 | P0 | Protocole (défini dans `frontend/design.md` §4) : `hello`, `snapshot`, `event`, `ack` ; commandes `inject`, `set_policy`, `pause`, `resume`, `reset`, `set_speed`. Validation des commandes. | G1 | Une commande invalide renvoie `ack {ok:false, error}` sans rien casser. |
| G3 | P0 | Isolation temps réel : par client, file bornée qui ne garde que le dernier snapshot ; les événements passent par une file bornée qui jette les plus anciens. Le bus ne bloque jamais sur un client lent. | G1 | Test avec un client volontairement lent : la latence du bus ne bouge pas. |
| G4 | P1 | Enregistrement : `--record runs/demo.jsonl` écrit tous les messages envoyés au front, pour le mode replay. | G2 | Fichier rejouable par le front sans backend. |
| G5 | P2 | Mode autonome `--standalone` : la gateway fait tourner `Airport` elle-même, sans les 5 nœuds, pour développer le front sans tout lancer. | G2 | Le front fonctionne avec une seule commande Python. |

### Phase 3 : front 3D (détail dans `frontend/design.md`)

| # | Prio | Tâche | Dépend de |
|---|---|---|---|
| F1 | P0 | Squelette Vite + TypeScript + three.js, client WebSocket, store, panneau d'état de connexion. | G2 (ou G5) |
| F2 | P0 | Scène statique : sol, piste, voies, stands, terminal, dépôt, à partir de `layout`. | F1 |
| F3 | P0 | Avions et véhicules procéduraux animés (interpolation entre snapshots). | F2 |
| F4 | P0 | Codes visuels : risque, état des stands, alertes sécurité, pannes, étiquettes. | F3 |
| F5 | P0 | Interface : barre du haut, liste des rotations et jobs, chronologie des événements, métriques et ressources. | F1 |
| F6 | P1 | Panneau « scénario » du professeur (commandes) et sélecteur de politique. | F5, G2 |
| F7 | P1 | Vue réseau A–E : messages animés entre les nœuds, latences. | F5 |
| F8 | P1 | Mode replay (fichier de G4) et mode démo hors ligne. | G4 |
| F9 | P2 | Finitions : caméras prédéfinies, suivi d'un avion au clic, captures pour le rapport. | F4 |

### Phase 4 : validation et livrables

| # | Prio | Tâche |
|---|---|---|
| V1 | P0 | Script de démonstration pas à pas (`docs/demo.md`) qui suit l'exemple final du sujet : retard 25 min, G12 indisponible, file de 150 personnes. |
| V2 | P0 | Réponses préparées aux questions du jury : tâche critique, deadline, ressource protégée, temps de réponse, effet d'un doublement des événements. |
| V3 | P1 | Exécution des tests et mesures sous Python 3.11 (version cible annoncée). |
| V4 | P1 | Rapport technique (le livrable n'est pas encore commencé) avec captures du front. |

### Chemin critique

```mermaid
flowchart LR
    B1 --> B2 --> B3 --> B4 --> B7
    B3 --> B5
    B1 --> B6 --> B7
    B3 --> G1 --> G2 --> F1 --> F2 --> F3 --> F4 --> V1
    G2 --> F5 --> F6
    G2 --> G4 --> F8
    B7 --> V2
```

B1 → B2 → B3 est le passage obligé. Le front peut démarrer dès G5 (gateway autonome) en parallèle
de B4 à B7, ce qui évite d'attendre la fin du backend distribué.
