# Réseau : bus TCP et 5 nœuds (étape 3) — résultats

Commandes (racine du repo) :
```bash
python -m net.launcher --duration 5     # 5 processus A..E, scénario demo, chronologie + latences
python -m net.bench --out docs          # RTT 1000 messages + latence à 10/100/1000 msg/s
python -m pytest net -q                 # tests du bus (framing, reconnexion, lignes invalides)
```
Fichiers produits : `net_chronologie.txt`, `net_scenario_latences.csv`, `net_logs/node_*.jsonl`,
`net_latence.csv`, `net_latence.txt`.

## 1. Scénario demo (5 processus, TCP local ; C utilise le modèle IA appris)

Retard de vol 25 min, panne de véhicule, stand indisponible, alerte maintenance, rafale de
40 demandes de ressources, et une alerte sécurité qui arrive PENDANT la rafale.
Temps événement -> décision de D (ms), un run de 5 s :

| Événement d'origine | n | Décision (ms) | Remarque |
|---|---:|---:|---|
| SAFETY_ALERT | 1 | 2,5 | file de 1,2 ms ; passe devant la rafale |
| STAND_UNAVAILABLE | 1 | 3,9 | A -> D direct |
| VEHICLE_BREAKDOWN | 1 | 4,9 | A -> E -> D |
| FLIGHT_DELAY | 1 | 9,7 | A -> B -> C (régression logistique, inférence ≈ 0,04 ms mesurée) -> D ; risque 0,992 |
| MAINTENANCE_ALERT | 1 | 2,7 | idem ; risque 0,637 |
| RESOURCE_REQUEST (rafale) | 40 | moy 38,7 / max 71,8 | D traite ~2 ms par décision : la file monte à 29 |

Le premier événement (FLIGHT_DELAY) est plus lent car il ouvre les connexions B -> C et C -> D.

Preuve de la priorité sécurité : l'alerte est décidée en 2,5 ms alors que 33 demandes de la
rafale sont décidées après elle. Sans priorité (FIFO), elle aurait attendu derrière la file
(~29 demandes × ~2 ms ≈ 60 ms : estimation par calcul, non mesurée).
Aucune ligne invalide, aucune reconnexion, aucun échec d'envoi dans ce run (voir fin de
`net_chronologie.txt`). Les valeurs varient de quelques ms d'un run à l'autre.

## 2. Latence du bus (client et écho dans deux processus)

RTT = envoi -> écho -> réception, charge utile ~200 octets.

| Test | Perdus | moy | médiane | p95 | p99 | max (ms) |
|---|---:|---:|---:|---:|---:|---:|
| Ping-pong, 1000 messages | 0 | 0,102 | 0,092 | 0,143 | 0,206 | 0,935 |
| 10 msg/s (100 msg) | 0 | 0,737 | 0,617 | 1,668 | 2,671 | 3,015 |
| 100 msg/s (500 msg) | 0 | 0,399 | 0,380 | 0,549 | 0,932 | 1,741 |
| 1000 msg/s (3000 msg), 5 essais | 0 | 0,30-0,38 | 0,27-0,28 | 0,43-0,47 | 0,89-2,48 | 3,1-18,4 |

Débit maximal soutenu (sans cadence) : ~40 000 msg/s aller-retour sur cette machine.

Lecture : le RTT sous charge à 10 msg/s est PLUS grand qu'en ping-pong (0,7 ms contre 0,1 ms) car
entre deux messages le processeur se met au repos et les threads doivent être réveillés ; à
1000 msg/s tout reste « chaud » et la latence moyenne retombe à ~0,3 ms. La queue de distribution
(max de 3 à 18 ms) vient de l'ordonnanceur de l'OS et du GIL, pas du réseau.

## 3. Leçon de mesure (à garder pour le rapport)

Une première version du banc faisait de l'attente active entre deux envois. Ce spin gardait le
GIL et affamait le thread qui lit les réponses : latences de 100 à 1800 ms à 1000 msg/s alors que
le bus supportait 25 000 msg/s. Un banc de mesure Python peut fausser le résultat qu'il mesure ;
corrigé en cédant le GIL (`sleep(0)`) entre les envois. Même mécanisme que dans
`docs/limites_gil.md`.

## 4. Hypothèses que j'ai prises (le SPEC ne les fixe pas)

À confirmer avec toi / Claude 1 ; aucune ne modifie les champs de l'enveloppe.
- `ts` des messages réseau = horloge murale réelle (`time.time()`), pas le temps de simulation
  (qui voyagerait dans `data["sim_t"]`).
- `id` = 1 000 000 × rang du nœud (A=1..E=5) + compteur : unique entre processus.
- Flux : B demande `RESOURCE_REQUEST` à D ; D répond `RESOURCE_GRANTED` à B et `DISPATCH_ORDER`
  (action SERVE) à E ; E renvoie `JOB_STARTED`/`JOB_COMPLETED` à B ; `DISPATCH_DECISION` va à B et A.
- La traçabilité événement -> décision passe par `data["origin"] = {id, type, ts}` propagé de
  nœud en nœud (champ libre dans `data`).
- Livraison « au moins une fois » : après reconnexion un message peut être dupliqué. Sans
  acquittement applicatif, un message écrit dans une connexion déjà coupée par le pair peut être
  perdu (limite de TCP) ; le test de reconnexion envoie donc une série de messages.

## 5. Limites

- C appelle le vrai modèle de risque (`dispatch.risk`, régression logistique apprise). La
  logique de A, B, D et E reste simplifiée (table de rotations approximative dans B, faux
  dispatch dans D, ordres sans effet réel dans E) : on mesure surtout le transport et
  l'architecture. Reste à brancher `sim.engine.Airport` dans B et `dispatch.policies/admission`
  dans D.
- Tous les processus sont sur la même machine (localhost) : pas de dérive d'horloge entre nœuds,
  mais aucune latence réseau réelle non plus.
