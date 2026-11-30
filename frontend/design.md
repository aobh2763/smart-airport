# Front 3D « Smart Airport » : document de conception

Ce document fixe ce que le front doit montrer, avec quelles technologies, et comment il parle au
backend. Il sert de référence pendant le développement : une décision qui s'en écarte doit être
reportée ici. Le plan général et l'ordre des tâches sont dans
[`docs/plan_travail.md`](../docs/plan_travail.md).

---

## 1. Objectif

Montrer au jury, sur un seul écran projeté, **ce que fait le système temps réel et pourquoi** :

- les avions qui arrivent, restent au stand puis repartent vers la piste ;
- les véhicules (carburant, bagages, catering…) attribués par le dispatcher qui roulent vers les stands ;
- le risque prédit par l'IA pour chaque rotation et l'effet de la politique choisie (FCFS / MARGIN / AI) ;
- les événements (retard, stand indisponible, alerte sécurité, panne) et le temps de réaction ;
- les messages qui circulent entre les nœuds A à E.

### Principes

1. **Le front observe, il ne décide pas.** Toute décision vient du backend. Le front envoie
   seulement des commandes de scénario (les mêmes que celles que le professeur déclencherait).
2. **Non critique pour le temps réel.** Un navigateur lent ou fermé ne doit jamais ralentir le bus.
   C'est la gateway qui garantit cette isolation (voir §4.4) ; le front accepte de sauter des images.
3. **Lisible de loin.** Projection en salle : fond sombre, textes ≥ 14 px, couleurs doublées d'un
   chiffre ou d'une icône (jamais la couleur seule).
4. **La démo ne doit pas dépendre du réseau.** Un mode replay rejoue un enregistrement si le
   backend ne démarre pas.

---

## 2. Technologies

| Rôle | Choix | Version | Pourquoi |
|---|---|---|---|
| Rendu 3D | **three.js** | 0.187.0 | Référence WebGL, pas de moteur lourd. On reste sur l'API de base, sans framework 3D au-dessus. |
| Contrôles caméra | `three/addons/controls/OrbitControls.js` | (inclus) | Orbite, zoom, panoramique à la souris. |
| Étiquettes | `three/addons/renderers/CSS2DRenderer.js` | (inclus) | Textes HTML nets au-dessus des avions, faciles à styliser. |
| Langage | **TypeScript** | 7.0.2 | Typer le protocole (snapshot, événements) évite les erreurs de champs. |
| Outillage | **Vite** | 8.4.0 | Serveur de dev instantané, build statique simple. |
| Interface 2D | DOM + CSS natifs | — | Quelques panneaux seulement : pas besoin de React. Moins de dépendances à expliquer. |
| Tests | **Vitest** | 5.1.2 | Tests des fonctions pures (conversion de repère, interpolation, couleurs). |
| Gateway (côté Python) | `websockets` | 17.4 | Serveur WebSocket asyncio, seule dépendance Python ajoutée au projet. |

Pas de modèles 3D téléchargés : avions, véhicules et bâtiments sont **construits en code** à partir
de formes simples (low-poly). Cela évite les questions de licence et garde le dépôt léger.

---

## 3. Architecture du front

```
Backend (bus TCP) ──► G · Gateway ──WebSocket──► ws.ts ──► store.ts ──┬──► scene/*  (three.js, 60 i/s)
                                       ▲                              └──► ui/*     (DOM, 4 i/s)
                                       └──────── commandes ◄── ui/controls.ts
```

- **`net/ws.ts`** : connexion, reconnexion automatique (attente 0,5 s puis 1, 2, 4 s, au plus 5 s), envoi de commandes,
  attente des `ack`.
- **`state/store.ts`** : garde les deux derniers snapshots et la liste des événements. Il fournit
  l'état **interpolé** à un instant donné et prévient les abonnés quand quelque chose change.
- **`scene/*`** : un module par famille d'objets 3D. Chaque module a une fonction
  `update(state, dt)` appelée à chaque image.
- **`ui/*`** : panneaux HTML, rafraîchis au plus 4 fois par seconde (les textes n'ont pas besoin de 60 i/s).

### 3.1 Arborescence

```
frontend/
├── design.md                 ← ce document
├── index.html
├── package.json              (three, vite, typescript, vitest : versions exactes du §2)
├── tsconfig.json
├── vite.config.ts
├── public/
│   └── replays/demo.jsonl    ← enregistrement de secours (mode replay)
└── src/
    ├── main.ts               ← démarrage, boucle requestAnimationFrame
    ├── config.ts             ← URL WebSocket, couleurs, échelles
    ├── types.ts              ← types du protocole (Snapshot, BusEvent, Command…)
    ├── net/
    │   ├── ws.ts             ← client WebSocket live
    │   └── replay.ts         ← lecteur de fichier JSONL (même interface que ws.ts)
    ├── state/
    │   ├── store.ts
    │   └── interpolate.ts
    ├── scene/
    │   ├── world.ts          ← renderer, caméra, lumières, OrbitControls, CSS2DRenderer
    │   ├── airport.ts        ← sol, piste, voies, stands, terminal, dépôt
    │   ├── aircraft.ts       ← construction et animation des avions
    │   ├── vehicles.ts       ← véhicules au sol
    │   ├── effects.ts        ← halos de risque, zones d'alerte, traces
    │   └── coords.ts         ← conversion repère simulation → repère three.js
    ├── ui/
    │   ├── topbar.ts         ← horloge, politique, vitesse, connexion
    │   ├── rotations.ts      ← liste des rotations et de leurs jobs
    │   ├── timeline.ts       ← chronologie des événements et latences
    │   ├── resources.ts      ← véhicules libres / total / file d'attente
    │   ├── controls.ts       ← panneau « scénario » du professeur
    │   └── network.ts        ← vue des nœuds A–E et des messages
    ├── styles.css
    └── tests/                ← tests Vitest
```

---

## 4. Protocole WebSocket (gateway ↔ front)

Adresse par défaut : `ws://127.0.0.1:8765` (`Config.ws_port`). Un message = un objet JSON :
`{"kind": "...", ...}`.

### 4.1 Messages serveur → front

| `kind` | Quand | Contenu |
|---|---|---|
| `hello` | À la connexion | `layout` (stands, dépôt, piste, point d'attente), `aircraft_models` (`{"A1": "medium", …}`), `labels` (vols et portes : `{"R1": "TU701", "S2": "G12"}`), `policies`, `nodes`, `time_scale`, `mode` (`live` ou `standalone`). |
| `snapshot` | 10 Hz | Le `Airport.snapshot()` du moteur **sans** `layout` (déjà envoyé) : `t`, `policy`, `rotations`, `vehicles`, `aircraft`, `stands`, `metrics`, plus `wall_ts` (horloge de la gateway). |
| `event` | À chaque message du bus | L'enveloppe du bus telle quelle : `{id, type, src, dst, ts, data}`. Le front en tire la chronologie et la vue réseau. |
| `ack` | Réponse à une commande | `{"kind":"ack", "req": <id de la commande>, "ok": true}` ou `ok:false` avec `error`. |

Ajouts nécessaires au snapshot du moteur (tâche G2) : `model` de chaque avion, `hold_until` sur
les stands en arrêt sécurité, `flight` / libellé de porte si le scénario TU701 les définit.

### 4.2 Commandes front → serveur

```json
{"kind": "inject",     "req": 7, "name": "FLIGHT_DELAY",      "data": {"rotation": "R1", "minutes": 25}}
{"kind": "inject",     "req": 8, "name": "STAND_UNAVAILABLE", "data": {"stand": "S2", "minutes": 20}}
{"kind": "inject",     "req": 9, "name": "SAFETY_ALERT",      "data": {"stand": "S3"}}
{"kind": "inject",     "req": 10, "name": "VEHICLE_BREAKDOWN", "data": {"vehicle": "FUEL1"}}
{"kind": "inject",     "req": 11, "name": "MAINTENANCE_ALERT", "data": {"rotation": "R5", "extra_min": 8}}
{"kind": "set_policy", "req": 12, "policy": "AI"}
{"kind": "pause",      "req": 13}
{"kind": "resume",     "req": 16}
{"kind": "set_speed",  "req": 14, "time_scale": 60}
{"kind": "reset",      "req": 15, "seed": 3, "scenario": "tu701"}
```

Les noms et champs de `inject` sont exactement ceux de `Airport.inject` (`common/messages.INJECTABLE`).
La gateway les transforme en messages `CONTROL` vers A (événements) ou vers D (politique).

### 4.3 Exemple de snapshot (abrégé)

```json
{"kind": "snapshot", "t": 1800.0, "policy": "AI", "wall_ts": 1764500000.12,
 "aircraft": [{"id": "A1", "x": -150.0, "y": 0.0, "heading": 90.0, "state": "AT_STAND"}],
 "vehicles": [{"id": "FUEL1", "type": "fuel", "x": -30.0, "y": -40.0, "state": "MOVING",
               "target": "S3", "rotation": "R3"}],
 "stands":   [{"id": "S1", "x": -150.0, "y": 0.0, "available": true, "occupied_by": "R1"}],
 "rotations": [{"id": "R1", "aircraft": "A1", "stand": "S1", "offblock": 4500.0, "state": "AT_STAND",
                "risk": 0.02, "margin": 1338.8, "delay_min": 0.0,
                "jobs": [{"name": "fuel", "status": "RUNNING", "progress": 0.42, "vehicle": "FUEL1"}]}],
 "metrics": {"on_time": 0, "missed": 0, "total_delay_min": 0.0,
             "resources": {"fuel": {"free": 0, "total": 2, "queue": 1}}}}
```

Un snapshot complet pèse environ 19 Ko. À 10 Hz, cela fait 190 Ko/s en local, ce qui ne pose pas de problème.

### 4.4 Règles d'isolation (côté gateway)

- Chaque client a une boîte « dernier snapshot » d'une seule place : un nouveau snapshot remplace
  l'ancien s'il n'a pas encore été envoyé.
- Les événements passent par une file bornée (500 éléments) qui jette les plus anciens. Le front
  le signale par un indicateur « événements perdus : n ».
- Le thread du bus ne fait que déposer dans ces files. Il n'attend jamais un client.

---

## 5. Repère et échelle

Le moteur travaille en **mètres** dans un plan `(x, y)`. La piste est à `y = 200`, les stands à
`y = 0` (x de −150 à 150), le dépôt à `(0, −120)`. Le cap vaut 90° quand le nez pointe vers +y.

three.js a l'axe Y vers le haut. La conversion, regroupée dans `scene/coords.ts` et testée :

```ts
// simulation (x, y, heading°) -> three.js (X, Y, Z, rotation.y)
X = x;            Z = -y;            Y = 0;      // sol au niveau 0
rotation.y = heading * Math.PI / 180;            // le modèle 3D a le nez vers +X au repos
```

Avec ce choix, une rotation de θ autour de +Y envoie +X vers (cos θ, sin θ) dans le plan de la
simulation, donc le cap du moteur s'applique sans correction. **1 unité three.js = 1 mètre.**

Caméra par défaut : perspective 45°, placée à `(0, 220, 260)` et visant `(0, 0, -60)`, ce qui
cadre stands, dépôt et piste. Trois vues prédéfinies, sur les touches `1`, `2` et `3` : vue
générale, vue des stands, vue de la piste.

---

## 6. La scène 3D

### 6.1 Décor (construit une fois à partir de `layout`)

| Élément | Construction | Position |
|---|---|---|
| Sol | `PlaneGeometry` 700 × 500, gris foncé mat | centré sur (0, 0, −60) |
| Piste | Bande 500 × 45 m, marquages centraux en tirets (petites boîtes blanches) | de `runway.x1` à `runway.x2`, y = 200 |
| Voie de circulation | Bande de 20 m de large, ligne axiale jaune | du point d'atterrissage → `holding` → devant chaque stand |
| Stands | Dalle 50 × 45 m, numéro peint au sol (texture canvas), ligne de guidage | `layout.stands` |
| Terminal | Long bloc vitré (boîte + bande émissive bleutée), passerelles vers chaque stand | derrière les stands (y ≈ −45) |
| Dépôt véhicules | Hangar bas, ouvert, emplacements tracés | `layout.depot` |
| Ciel | Couleur de fond unie et brouillard léger (`scene.fog`) pour la profondeur | — |

Éclairage : une `HemisphereLight` (ciel et sol) plus une `DirectionalLight` avec ombres
(carte 2048, cadrée sur la zone des stands). Pas d'autre lumière dynamique.

### 6.2 Avions

Construits en code (`scene/aircraft.ts`) dans un `Group` :

- fuselage : `CapsuleGeometry` couchée ;
- ailes et empennage horizontal : `BoxGeometry` aplatis et légèrement en flèche ;
- dérive : boîte verticale ;
- deux réacteurs : `CylinderGeometry`.

Taille selon le modèle (`aircraft_models` du `hello`) :

| Modèle | Longueur | Envergure | Facteur |
|---|---:|---:|---:|
| `small` | 30 m | 28 m | 0,75 |
| `medium` | 40 m | 36 m | 1,0 |
| `large` | 55 m | 48 m | 1,35 |

Les stands sont espacés de 60 m : même un gros porteur n'empiète pas sur le stand voisin.

Selon l'état de la rotation :

| État | Rendu |
|---|---|
| `ARRIVING` | Roule depuis la piste ; feux de navigation clignotants. |
| `AT_STAND` | Immobile ; anneau de progression des jobs au sol (nombre de jobs `DONE` sur 9). |
| `PUSHBACK` | Recule lentement, tracteur accroché devant le nez. |
| `TAXI_OUT` | Roule vers la piste ; trace au sol qui s'estompe. |
| `DEPARTED` | Accélère sur la piste, monte puis disparaît en fondu (2 s). |

### 6.3 Véhicules

Une petite boîte (cabine et plateau) par véhicule, avec une couleur par type et un marqueur :

| Type | Couleur | Silhouette |
|---|---|---|
| `fuel` | ambre `#EF9F27` | citerne (cylindre couché) |
| `baggage` | bleu `#378ADD` | plateau et chariots |
| `catering` | violet `#7F77DD` | caisson surélevé |
| `cleaning` | sarcelle `#1D9E75` | fourgon |
| `maintenance` | gris clair `#B4B2A9` | fourgon et gyrophare |
| `tractor` | jaune `#FAC775` | tracteur bas |

| État | Rendu |
|---|---|
| `IDLE` | Garé au dépôt, couleur atténuée. |
| `MOVING` | Roule, gyrophare orange animé. |
| `WORKING` | Garé contre l'avion, petite barre de progression du job au-dessus. |
| `BROKEN` | Gris, icône d'avertissement rouge, immobilisé. |

Le moteur déplace les véhicules en ligne droite. Le front interpole simplement entre deux positions
et oriente le véhicule dans le sens du mouvement.

### 6.4 Codes visuels du temps réel et de l'IA

| Information | Rendu 3D | Rendu 2D |
|---|---|---|
| **Risque IA** de la rotation | Halo au sol sous l'avion : vert `< 0,3`, ambre `0,3–0,7`, rouge `≥ 0,7`, avec une pulsation lente au-delà de 0,7. | Valeur chiffrée et barre dans la liste des rotations. |
| Marge (s) | — | `+12 min` ou `−3 min`, rouge si négative. |
| Stand indisponible | Dalle hachurée rouge, barrières. | Badge « indisponible jusqu'à T+… ». |
| **Alerte sécurité** | Cylindre rouge translucide qui pulse sur le stand, véhicules figés. | Bandeau rouge en haut, compte à rebours `hold_until`. |
| Job en retard (`LATE`) | Le véhicule concerné clignote. | Job marqué en rouge. |
| Décision du dispatcher | Fine ligne lumineuse du véhicule vers le stand, pendant 1,5 s à l'attribution (`RESOURCE_GRANTED`). | Ligne dans la chronologie avec la raison (`reason`). |
| Départ raté | L'étiquette de l'avion passe en rouge, mention `RATÉ +x min`. | Compteur des départs ratés. |

L'étiquette (CSS2D) au-dessus de chaque avion affiche par exemple :
`TU701 · G15 · risque 0,87 · marge −3 min`. Elle est réduite à `TU701` quand la caméra est loin.

---

## 7. L'interface 2D

```
┌──────────────────────────────────────────────────────────────────────────────────┐
│ AI Smart Airport   T+01:12:40  ×30   Politique [FCFS|MARGIN|AI]   ● live  ⏸ ⟲      │ barre du haut
├───────────────┬──────────────────────────────────────────────────┬───────────────┤
│ Rotations     │                                                  │ Chronologie   │
│ TU701  G15    │                                                  │ +00:05 A Retard│
│ ▓▓▓▓░░ 0,87   │                  Vue 3D                          │  TU701 +25 min │
│ marge −3 min  │                                                  │ +00:05 C risque│
│ ■■■□□□□□□     │                                                  │  0,87 (0,02 ms)│
│ TU702  G16    │                                                  │ +00:05 D ordre │
│ ...           │                                                  │  FUEL2 → G15   │
│               │                                                  │  9,7 ms        │
├───────────────┴──────────────────────────────────────────────────┴───────────────┤
│ À l'heure 3 · Ratés 1 · Retard total 3,1 min │ fuel 0/2 (file 1) · baggage 1/3 … │ bas
└──────────────────────────────────────────────────────────────────────────────────┘
   [Scénario ▸]  tiroir à droite : commandes du professeur       [Réseau ▸] vue A–E
```

- **Barre du haut** : horloge de simulation, facteur de temps, politique active (cliquable),
  état de la connexion (`live`, `replay`, `déconnecté`), pause et remise à zéro.
- **Rotations** (gauche) : une carte par vol, triée par risque décroissant, avec ses 9 jobs
  en pastilles (gris en attente, ambre en attente de ressource, bleu en cours, vert fini, rouge en retard).
  Un clic centre la caméra sur l'avion.
- **Chronologie** (droite) : événements du bus avec l'heure de simulation, le nœud source et,
  pour les décisions, la latence événement → décision. On peut filtrer par type.
- **Bas** : métriques du moteur et jauges de ressources (`free / total`, longueur de file).
- **Tiroir « Scénario »** : boutons prêts à l'emploi (« Retard TU701 +25 min »,
  « G12 indisponible », « Alerte sécurité G15 », « Panne FUEL1 », « Doubler les événements »)
  et formulaire libre (rotation, minutes…). Chaque bouton envoie une commande `inject` et affiche
  l'`ack`.
- **Vue « Réseau »** : schéma 2D (SVG) des nœuds A–E et G. Chaque message reçu en `event` est
  une petite pastille qui glisse de la source à la destination. Sous chaque lien : nombre de
  messages par seconde et latence moyenne. C'est la vue qui rend la distribution visible.

Thème sombre par défaut (projection) et thème clair disponible, avec des couleurs définies par
variables CSS.

---

## 8. Temps, animation et performances

### 8.1 Interpolation

Le front rend la scène **150 ms en retard** sur le dernier snapshot reçu. Il dispose ainsi presque
toujours de deux snapshots qui encadrent l'instant affiché, et interpole linéairement les positions
et les caps (en prenant le plus court chemin angulaire). Si aucun snapshot ne
suit (pause ou déconnexion), les objets restent à leur dernière position, sans extrapolation.

### 8.2 Budgets

| Mesure | Objectif |
|---|---|
| Images par seconde | 60 sur un portable récent, au moins 30 en projection |
| Appels de dessin | < 150 (environ 6 avions, 13 véhicules, décor fusionné) |
| Géométries | Décor statique fusionné (`BufferGeometryUtils.mergeGeometries`) ; matériaux partagés par type |
| Mémoire | Aucune allocation par image dans la boucle (vecteurs réutilisés) |
| Rafraîchissement DOM | Au plus 4 fois par seconde, mises à jour ciblées (pas de reconstruction complète des listes) |

Un compteur d'images par seconde (et le délai de réception des snapshots) s'affiche avec la touche `F`.

---

## 9. Modes de fonctionnement

| Mode | Lancement | Usage |
|---|---|---|
| **Live** | 5 nœuds + gateway, puis `npm run dev` | Démonstration complète distribuée. |
| **Standalone** | `python -m gateway.server --standalone` + `npm run dev` | Développement du front sans lancer les 5 nœuds. |
| **Replay** | `?replay=replays/demo.jsonl` dans l'URL | Secours si le backend ne démarre pas ; rejoue un enregistrement réel (tâche G4). |

`net/ws.ts` et `net/replay.ts` exposent la même interface (`onMessage`, `send`), si bien que le
reste du front ne sait pas d'où viennent les données. En replay, les commandes sont désactivées
et l'interface l'indique.

---

## 10. Tests et vérification

- **Vitest** : `coords.ts` (repère et cap), `interpolate.ts` (bornes, angle le plus court),
  couleur de risque (seuils), parsing et validation des messages du protocole.
- **Contrat** : un test Python vérifie que les champs du snapshot attendus par `types.ts` existent
  (évite qu'un changement du moteur casse le front sans qu'on le voie).
- **Vérification visuelle** : lancer le mode standalone et contrôler dans le navigateur le
  scénario TU701 de bout en bout, en mode clair et sombre, puis à 375 px de large (les panneaux
  se replient).

---

## 11. Étapes de réalisation

| Étape | Contenu | Terminé quand |
|---|---|---|
| F1 | Squelette Vite/TS, `ws.ts`, `store.ts`, `types.ts`, indicateur de connexion | Les snapshots arrivent et l'horloge avance. |
| F2 | `world.ts` + `airport.ts` : décor complet à partir du `layout` | Le décor est fidèle aux coordonnées du moteur. |
| F3 | `aircraft.ts` + `vehicles.ts` + interpolation | Les mouvements sont fluides, et les avions et véhicules sont aux positions du moteur. |
| F4 | `effects.ts` + étiquettes : risque, alertes, pannes, indisponibilités | Chaque événement injecté produit un effet visible. |
| F5 | Panneaux rotations, chronologie, ressources, barre du haut | Les chiffres affichés correspondent à `metrics()`. |
| F6 | Tiroir « Scénario » + sélecteur de politique | Le scénario TU701 se déclenche entièrement depuis le front. |
| F7 | Vue réseau A–E | Les messages et les latences apparaissent en direct. |
| F8 | Mode replay + enregistrement de démo dans `public/replays/` | La démo tourne sans backend. |
| F9 | Finitions : vues caméra, suivi au clic, captures pour le rapport | — |

## 12. Hors périmètre

- Pas de photo-réalisme ni de modèles 3D externes.
- Pas d'authentification : le front et la gateway tournent en local (`127.0.0.1`).
- Le front n'implémente aucune règle d'ordonnancement : il affiche celles du backend.
