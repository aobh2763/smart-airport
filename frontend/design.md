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
| Outillage | **Vite** | 8.3.8 | Serveur de dev instantané, build statique simple. |
| Interface 2D | DOM + CSS natifs | — | Quelques panneaux seulement : pas besoin de React. Moins de dépendances à expliquer. |
| Tests | **Vitest** | 5.1.0 | Tests des fonctions pures (conversion de repère, interpolation, couleurs). |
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

Modèles détaillés construits en code, aux proportions réelles (`src/scene/vehicles.ts`) : roues,
cabine vitrée, gyrophare orange, phares, feux arrière et feux de recul. Les pièces fixes de chaque
véhicule sont fusionnées par matériau (`merge.ts`) pour limiter les appels de dessin.

| Type | Livrée | Modèle et pièces animées |
|---|---|---|
| `fuel` | citerne blanche, cabine rouge `#B8322A` | camion-citerne 3 essieux ; **tuyau** déroulé vers l'aile pendant l'avitaillement |
| `baggage` | tracteur bleu `#2F6FA8` | tracteur à bagages et **3 chariots remorqués** chargés de valises, qui suivent l'attelage |
| `catering` | caisson blanc, cabine verte `#3D7A4E` | camion à nacelle ; le caisson **monte sur ciseaux** jusqu'à la porte arrière |
| `cleaning` | fourgon blanc, bande sarcelle `#2A8F86` | fourgon |
| `maintenance` | fourgon blanc, bande orange `#D9642B` | fourgon avec échelle sur le toit |
| `tractor` | gris ardoise `#4A5866` | tracteur de repoussage bas ; accroché au train avant pendant le repoussage |

| État | Rendu |
|---|---|
| `IDLE` | Garé au dépôt, couleur atténuée. |
| `MOVING` | Roule, gyrophare orange animé. |
| `WORKING` | Garé contre l'avion, petite barre de progression du job au-dessus. |
| `BROKEN` | Gris, icône d'avertissement rouge, immobilisé. |

**Mouvement réaliste, sans glissement** : dans le simulateur factice, chaque véhicule est conduit
(`src/mock/drive.ts`) le long d'un vrai réseau : route de tête de poste à double sens (circulation
à droite), voies de service entre postes, dépôt. Le suivi de trajet a un rayon de braquage
minimal, accélère, freine, ralentit dans les virages et **recule** pour se dégager de l'avion
avant de repartir. Le snapshot transmet le cap réel (`heading`), si bien que le véhicule avance
toujours dans son axe (un test vérifie qu'aucun déplacement n'a de composante latérale notable).
Pour le backend Python, qui n'envoie pas encore de cap, le front garde un repli (cap déduit du
déplacement).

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

## 6 bis. Thème : couleurs de la vie réelle et moment de la journée

**Principe : aucune couleur « décorative ».** La scène 3D reprend les couleurs réelles d'un
aéroport. L'interface suit la palette **D « Nuit et vert balise »**, choisie parmi quatre propositions.

| Élément | Référence réelle | Couleur |
|---|---|---|
| Panneaux, barre du haut, dock, fiches | Console de tour de contrôle, vert-noir | `#141A17` à `#1D2420`, texte `#E6EDE8` |
| Accent (bouton actif, sélection, liens) | Feux verts d'axe de taxiway | `#3FBF87`, texte sur accent `#0B1A12` |
| Rouge et ambre | Uniquement des données : risque IA, alerte, hors délai | `#E5605A`, `#E3A04A` |
| Marquages au sol | Peinture de piste (blanc), de voie et de poste (jaune), limite de sécurité (rouge) | `#E8E7E1`, `#D9AD2A`, `#B3261E` |
| Sol | Herbe sèche, béton en dalles, enrobé | `#6D7848`, `#AAA79E`, `#3A3B3D` |
| Terminal | Mur-rideau en verre teinté vert-gris, meneaux aluminium | `#5F8277` à 34 % d'opacité |
| Balisage la nuit | Bord de piste (blanc chaud), seuil (vert), extrémité (rouge), bords de voie (bleu), sodium | — |

Pas de bleu ni de blanc dans l'interface, aucun bouton rouge ou jaune. Les panneaux restent sombres
toute la journée et varient légèrement de teinte avec le moment (`data-phase`).

**Polices : B612 et B612 Mono.** Conçues par Intactile et l'ENAC pour les écrans de cockpit
Airbus, pour rester lisibles dans les conditions d'un poste de pilotage ; libres (Google Fonts).
Elles n'existent qu'en deux graisses (400 et 700). Les heures (`hh:mm`) utilisent B612 avec
chiffres à largeur fixe (`tabular-nums`), car le deux-points de la version mono laisse de grands
blancs. Les numéros de porte peints au sol et sur la façade sont dessinés en B612 une fois la
police chargée (`document.fonts.load`).

### Ambiance selon l'heure (`src/daylight.ts`)

L'heure vient de l'horloge simulée (`clock_origin_s + t`). Quatre ambiances de référence, relevées
sur des photos de ciel réelles, sont interpolées en continu ; le sélecteur « Ciel » permet aussi de
forcer un moment pendant la démo.

| Moment | Heures | Soleil | Ciel (zénith → horizon) | Balisage | Panneaux 2D |
|---|---|---|---|---|---|
| Aube | 5 h – 8 h | bas à l'est, orangé `#FFB47C` | `#4F7099` → pêche `#E8B38D` | 35 % | vert-noir chaud |
| Midi | 8 h – 17 h 30 | haut au sud, blanc `#FFF4E3` | `#3F78BD` → `#BCD3E6` | éteint | vert-noir |
| Crépuscule | 17 h 30 – 20 h | bas à l'ouest, `#FF8D4D` | `#23395B` → orange `#D9834F` | 65 % | vert-noir plus sombre |
| Nuit | 20 h – 5 h | lune bleutée `#A9BDDB` | `#05080F` → `#172030`, étoiles | 100 % | presque noir |

Ce qui change avec l'heure : direction, couleur et intensité du soleil (ombres portées), lumière
d'ambiance, couleur du brouillard, vitres du terminal et de la tour éclairées, lampes des mâts,
feux de piste et de voies, feux de navigation et phares. Les panneaux HTML suivent par
`<html data-phase="dawn|noon|dusk|night">` et des variables CSS.

---

## 7. L'interface 2D (version « jeu »)

```
┌────────────────────────────────────────────────────────────────────────────────────┐
│ ✈ Smart Airport      10:24:05 │ ❚❚ ×1 ×10 ×60 ×300 │ FCFS MARGIN AI │ ☀ Auto ▾      ? │
├──────────────┬────────────────────────────────────────────────────┬────────────────┤
│ Départs   ‹  │                                                    │ Journal     ›  │
│ TU701 G12 …  │                    Vue 3D                          │ 10:05 A→B …    │
│ ▬▬▬ 87 %     │          (survol = infobulle, clic = fiche)        │ (clic = aller  │
│ ■■■□□□□□□    │                                                    │  à l'objet)    │
│ …            │   ┌──────────── fiche de l'objet ────────────┐     │ ─ vue réseau ─ │
│              │   └──────────────────────────────────────────┘     │  G A E B C D   │
│              │   [Sélection | Retarder Fermer Alerte Panne Maint. | Scénario]      │
├──────────────┴────────────────────────────────────────────────────┴────────────────┤
│ Personnes 206 · À l'heure 3 · Ratés 1 · Retard 3,1 min · Décision 0,05 ms │ jauges  │
└────────────────────────────────────────────────────────────────────────────────────┘
```

- **Panneaux repliables** : « Départs » et « Journal » se replient (bouton ‹ / ›) et laissent un
  onglet sur le bord de l'écran ; l'état est mémorisé dans le navigateur. Sous 1000 px de large,
  ils sont repliés par défaut.
- **Survol** : un anneau clair sous l'objet et une infobulle (nom, état, risque).
- **Clic** : un anneau bleu et la **fiche** de l'objet, mise à jour en direct :
  - *avion* : vol, modèle, porte, départ prévu, risque IA, marge, retard, les 9 opérations au sol
    avec leur véhicule (lien cliquable) et leur avancement ; actions *Suivre*, *Alerte maintenance*,
    *Alerte sécurité* ;
  - *véhicule* : identifiant, type, état (« En route vers G15 pour TU701 », « Recule, se dégage de
    l'avion »…), vitesse, mission, temps d'arrivée, nombre de services, avion servi et **vols qui
    attendent ce type de véhicule** (la file que le dispatcher ordonne) ; actions *Suivre*,
    *Déclarer une panne* ;
  - *porte* : état (libre, occupée, fermée, arrêt sécurité), avion, prochain vol, véhicules
    affectés ; actions *Fermer 20 min*, *Alerte sécurité*.
- **Suivre** attache la caméra à l'objet (on peut toujours tourner autour).
- **Dock d'outils** (touches V R F A P M T) : on choisit un outil puis on clique la cible dans la
  scène, comme dans un jeu de gestion. Un bandeau indique quoi faire, *Échap* annule, le curseur
  devient une croix et seules les cibles valides réagissent au survol. *Retarder* ouvre la liste
  des vols attendus avec +10 / +20 / +30 min. *Scénario* lance le scénario TU701 du sujet.
- **Journal** : chaque ligne qui concerne un vol, un véhicule ou une porte est cliquable.
- **Barre du haut** en trois zones : marque à gauche, commandes **centrées** (horloge, pause et
  vitesse, politique, menu ☀ du ciel), aide à droite. Le menu du ciel remplace les cinq boutons.
- **Aide** (touche H, ou ?) : un manuel en 13 chapitres illustrés par des captures de
  l'application (`public/help/`), avec navigation Précédent / Suivant et flèches du clavier.
  Affiché à la première visite.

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

---

## 13. État de l'implémentation (données factices)

Le front tourne aujourd'hui sur un **simulateur factice** écrit en TypeScript (`src/mock/sim.ts`).
Il reprend les règles du moteur Python (jobs et dépendances, pools de véhicules, FCFS / MARGIN / AI,
marge sur le chemin critique, régression logistique de `ai/model.json`) et émet exactement les
messages `hello` / `snapshot` / `event` / `ack` de la gateway. Pour passer au vrai backend, il
suffira d'ouvrir `?live=ws://127.0.0.1:8765` : `LiveSource` remplace `MockSource`.

```bash
cd frontend
npm install
npm run dev          # http://127.0.0.1:5173
npm test             # Vitest
npm run build
```

Fichiers ajoutés par rapport à l'arborescence du §3.1 : `src/mock/sim.ts` (simulateur factice), `src/daylight.ts` (ambiances), `src/scene/traffic.ts` (avions et véhicules animés, halos, étiquettes), `src/ui/format.ts`, `src/ui/panels.ts` et `src/ui/scenario.ts` (panneaux regroupés).

Écarts avec le protocole des §4, à reporter dans la gateway (tâche G2) :

| Ajout | Pourquoi |
|---|---|
| `hello.clock_origin_s` | Heure réelle de `t = 0` : pilote l'horloge et l'ambiance jour / nuit. |
| `rotation.flight` | Numéro de vol affiché (les rotations apparaissent en continu, `hello.labels` ne suffit pas). |
| `aircraft.model`, `aircraft.z` | Taille de l'avion ; altitude pendant l'approche et le décollage (0 si absent). |
| `stand.hold_until` | Durée de l'arrêt sécurité, pour l'effet 3D. |
| Commande `{"kind": "scenario", "name": "tu701"}` | Le scénario du sujet en un clic. |
| Cap au poste = **270°** (nez vers le terminal) | Le moteur met 90° (nez vers les pistes). Le front et le mock utilisent 270° pour que les passerelles se branchent sur la porte avant gauche ; à aligner dans `common/config.py`. |
| Événement `FLIGHT_APPROACH` | Mock seulement, pour le journal. |

Vitesses proposées : ×1, ×10 (défaut du mock), ×60, ×300. À ×300, une journée complète passe en
moins de 5 minutes, ce qui permet de montrer l'aube, le midi, le crépuscule et la nuit en continu.

---

## 14. Itération 2 : aéroport agrandi, véhicules détaillés, personnes, interface « jeu »

| Demande | Réalisation |
|---|---|
| Aéroport plus grand | 10 portes (G10–G19), piste de 1,5 km, taxiway parallèle avec 4 liaisons, sortie rapide, voie avions sur l'aire, route de service à double sens, dépôt latéral et hangar de maintenance, côté ville (dépose minute, parking de ~940 voitures). 19 véhicules. Toute la géométrie dérive du layout (`src/geometry.ts`). |
| Panneaux repliables | Départs et Journal se replient comme le scénario, avec onglets de bord. |
| Véhicules réalistes et interactifs | Modèles détaillés + pièces animées (§6.3) ; survol, sélection, fiche complète, suivi caméra. |
| Mouvement réaliste | Conduite avec rayon de braquage, freinage, marche arrière ; chariots remorqués ; avions sur les taxiways avec attente au point d'arrêt si la piste est occupée. |
| Des personnes | Équipes au sol en gilet haute visibilité autour de chaque avion (effectif = 2 + jobs en cours), placeur avec bâtons quand un avion entre au poste, passagers avec valises entre parking et portes, voitures en dépose minute (`src/scene/people.ts`, InstancedMesh). |
| Palette sans rouge ni jaune | Console ardoise + accent bleu (§6 bis). |
| Plus interactif et intuitif | Dock d'outils façon jeu, infobulles, fiches, liens cliquables partout, aide au premier lancement. |

Champs ajoutés au snapshot (mock) : `vehicle.heading`, `speed`, `job`, `served`, `reversing` ;
`rotation.model` ; `job.requested_at` ; `stand.available_at`. Ils sont optionnels côté front.

---

## 15. Itération 3

| Demande | Réalisation |
|---|---|
| Le bouton Panne ne marchait pas | La fiche était reconstruite 4 fois par seconde (`innerHTML`) : pour un véhicule en mouvement, le bouton changeait entre l'appui et le relâchement de la souris, et le clic était perdu. La fiche a maintenant trois zones mises à jour séparément ; les boutons ne sont reconstruits que s'ils changent. Vérifié par un vrai clic, ainsi que l'outil *Panne* du dock. |
| Couleurs bleu / blanc | Palette D « Nuit et vert balise » (§6 bis). |
| Barre du haut chargée | Trois zones, commandes centrées, menu ☀ pour le ciel, plus de « Données factices » (la puce n'apparaît qu'en mode direct, pour l'état de connexion). |
| Aide | Manuel illustré (`src/ui/help.ts`). Les captures 3D sont produites par la page elle-même via un point d'entrée de développement (`/__shot`, plugin Vite, absent du build) ; les captures d'interface sont recadrées depuis des captures d'écran. |
| Onglets Journal / Départs | Même orientation de texte et même hauteur des deux côtés. |
| Vitres | Terminal en mur-rideau transparent : meneaux et traverses, deux niveaux, poteaux, banques d'enregistrement, commerces, salles d'embarquement avec sièges, plafonniers allumés la nuit, ~150 passagers à l'intérieur. Bandeau vitré éclairé sur les passerelles. |

## 16. Itération 4 : police

Barlow Semi Condensed et IBM Plex Mono remplacées par **B612 / B612 Mono**, les polices des écrans
de cockpit Airbus (§6 bis). Les captures d'interface du manuel (`public/help/`) ont été refaites
avec la nouvelle police.

## 17. Itération 5 : interface masquable

Touche **U** : masque toute l'interface (barre du haut, panneaux et onglets, dock, fiche, indicateurs,
boutons de vue, étiquettes des avions, halos de risque et anneaux de sélection). La scène 3D occupe
alors tout l'écran ; seules les notifications restent visibles. **U** de nouveau réaffiche tout.
Utile pour la démonstration ou pour faire des captures. Documenté dans l'aide (chapitres 2 et 13).

## 18. Branchement sur le backend réel

- `?live` (sans valeur) se connecte à `ws://<hôte>:8765/` ; `?live=ws://…` reste possible.
  Lancer `python -m net.launcher --duration 0` (5 nœuds + gateway) ou
  `python -m gateway.server --standalone` (moteur seul).
- Le mode factice et le backend lisent les **mêmes données** : `src/data.ts` importe
  `data/airport.json`, `operations.json`, `flights.json`, `scenarios.json` et `ai/model.json`
  (Vite : `server.fs.allow: [".."]`, TypeScript : `resolveJsonModule`). Plus aucune carte, flotte,
  liste de vols ou poids de modèle recopié dans le code du front.
- Nouveaux champs du moteur réel : `aircraft[].z` (approche et décollage), `vehicles[].heading`,
  `stands[].hold_until / available_at / gate`, `rotations[].flight / model`, `snapshot.engine`
  (gigue de la tâche périodique), `metrics.dispatch` (décisions locales, de D, dégradées).
- Nouvel événement `SECURITY_QUEUE` (file de contrôle) affiché dans le journal.
