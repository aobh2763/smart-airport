# Ordonnancement RM / DM / EDF — calculs manuels

Simulateur : `rt/sched_sim.py` (pas de 1 ms, préemptif, monoprocesseur).
Sortie complète (Gantt) : `docs/sched_resultats.txt`. Images : `docs/img/gantt_*.png`.
Notation : Cᵢ pire temps d'exécution, Tᵢ période (ou écart minimal pour une tâche sporadique),
Dᵢ échéance relative, Rᵢ temps de réponse pire cas. Unités : ms.

## 1. Formules

| Quantité | Formule | Rôle |
|---|---|---|
| Utilisation | U = Σ Cᵢ / Tᵢ | U > 1 ⇒ aucune politique ne réussit |
| Densité | Σ Cᵢ / min(Dᵢ, Tᵢ) | majorant de la charge quand D < T |
| Borne de Liu-Layland (RM, D = T) | U ≤ n (2^(1/n) − 1) | **suffisante** : n=2 → 0,8284 ; n=3 → 0,7798 ; n→∞ → ln 2 ≈ 0,693 |
| Priorités RM / DM | RM : plus petit T ; DM : plus petit D | priorités fixes |
| Analyse des temps de réponse (RM/DM) | Rᵢ = Cᵢ + Σ_{j ∈ hp(i)} ⌈Rᵢ / Tⱼ⌉ Cⱼ | point fixe, départ Rᵢ⁰ = Cᵢ ; ordonnançable si Rᵢ ≤ Dᵢ |
| EDF, D = T | U ≤ 1 | nécessaire et suffisante |
| EDF, D < T | ∀t : dbf(t) = Σ max(0, ⌊(t − Dᵢ)/Tᵢ⌋ + 1) Cᵢ ≤ t | demande processeur, testée sur les échéances ≤ H |
| Hyperpériode | H = ppcm(Tᵢ) | durée de simulation par défaut |

Tâche sporadique : on la modélise par son pire cas (arrivées espacées de T exactement) pour U,
RTA et dbf ; la simulation, elle, rejoue des arrivées explicites (écart ≥ T, vérifié).

## 2. Exemple (a) — RM échoue, EDF réussit

T1 (C=20, T=50), T2 (C=40, T=70). D = T.

- U = 20/50 + 40/70 = 0,400 + 0,571 = **0,9714**.
- Borne RM n=2 : 2(√2 − 1) = 0,8284. U > borne ⇒ le test suffisant est **non concluant**.
- RM : T1 (T=50) est plus prioritaire.
  - R₁ = 20 ≤ 50 ✓.
  - R₂ : R⁰ = 40 → 40 + ⌈40/50⌉·20 = 60 → 40 + ⌈60/50⌉·20 = 80 → 40 + ⌈80/50⌉·20 = 80 (point fixe).
    **R₂ = 80 > D₂ = 70 ✗** : T2 rate sa première échéance (visible au Gantt : T1 0-20, T2 20-50,
    T1 50-70, T2 70-80).
- DM = RM ici (D = T).
- EDF : U = 0,9714 ≤ 1 ⇒ **faisable**. Simulation sur H = 350 ms : 0 deadline manquée,
  temps de réponse max observés T1 = 40, T2 = 60.

Résultats simulés : RM 1 manquée (T2#0), DM 1 manquée, EDF 0.

## 3. Exemple (b) — D < T, alerte sécurité : DM ≠ RM

| Tâche | C | T | D | Type |
|---|---|---|---|---|
| ALERTE | 10 | 200 | 50 | sporadique, arrivées 0, 300, 600 |
| ACQ | 45 | 100 | 100 | périodique |
| SUIVI | 60 | 500 | 500 | périodique |

U = 10/200 + 45/100 + 60/500 = 0,05 + 0,45 + 0,12 = **0,62** ; densité = 10/50 + 0,45 + 0,12 = 0,77.

Remarque : U = 0,62 est sous la borne RM n=3 (0,7798), et pourtant RM échoue. C'est normal :
la borne n'est valable que pour D = T ; ici D(ALERTE) = 50 < T = 200.

**RM** (ordre ACQ T=100 > ALERTE T=200 > SUIVI T=500) :
- R(ACQ) = 45 ✓
- R(ALERTE) = 10 + ⌈R/100⌉·45 : 10 → 55 → 10 + ⌈55/100⌉·45 = 55. **R = 55 > 50 ✗**
- R(SUIVI) : 60 → 115 → 160 → 60 + 2·45 + 1·10 = 160 ✓ (160 ≤ 500)

**DM** (ordre ALERTE D=50 > ACQ D=100 > SUIVI D=500) :
- R(ALERTE) = 10 ✓
- R(ACQ) = 45 + ⌈R/200⌉·10 : 45 → 55 → 55 ✓ (≤ 100)
- R(SUIVI) = 160 ✓

**EDF** : U < 1 ; test dbf sur les échéances ≤ 1000, par ex. dbf(100) = 10 + 45 = 55 ≤ 100,
dbf(500) = 3·10 + 5·45 + 60 = 315 ≤ 500, dbf(1000) = 5·10 + 10·45 + 2·60 = 620 ≤ 1000 ⇒ faisable.

Résultats simulés : RM **3 manquées** (l'alerte, à chaque arrivée, R = 55), DM 0, EDF 0.
Conséquence de conception : une alerte à échéance courte doit avoir la priorité la plus haute
(DM ou priorité fixe dédiée), quelle que soit sa période.

## 4. Exemple (c) — montée en charge et seuil de rupture

Méthode : tous les Cᵢ sont multipliés par un même facteur (arrondi à la ms, min 1 ms) pour viser un
U donné, T et D fixes ; on simule sur l'hyperpériode et on relève le nombre de deadlines manquées.
Le seuil est la **première rupture rencontrée en montant U** (pas de 0,005). Les Cᵢ étant entiers,
les U atteints forment une suite discrète : on donne donc « dernier U sans échec / première
rupture ».

**c1 — D = T, T = 50/70/110** (borne RM n=3 = 0,7798, H = 3850 ms)

| Politique | Dernier U sans échec | Première rupture |
|---|---|---|
| RM | 0,858 | 0,873 |
| DM (= RM, D=T) | 0,858 | 0,873 |
| EDF | 0,988 | 1,012 |

- RM tient **au-dessus** de la borne de Liu-Layland (0,78) : la borne est pessimiste (suffisante),
  le seuil réel dépend des périodes (ici 0,858 – 0,873).
- EDF casse dès que U > 1 (théorie : seuil exactement 1) ; après la rupture, EDF produit un effet
  domino (69 → 160 manquées) alors que RM n'abandonne que la tâche la moins prioritaire (35 manquées,
  toutes T3) : **EDF dégrade moins bien en surcharge**, RM protège les tâches prioritaires.

**c2 — jeu (b), D < T**

| Politique | Dernier U sans échec | Première rupture |
|---|---|---|
| RM | 0,565 | 0,577 |
| DM | 1,016 | 1,018 |
| EDF | 1,016 | 1,018 |

- RM rompt très tôt (0,577) à cause de l'alerte ; DM et EDF tiennent jusqu'à ~1.
- Subtilité : U est calculé avec le pire cas sporadique (une alerte toutes les 200 ms) ; la simulation
  n'envoie que 3 alertes sur 1000 ms, donc la charge réelle est plus faible et DM/EDF passent
  légèrement au-dessus de U = 1 nominal. L'analyse théorique (RTA, dbf) reste, elle, à U ≤ 1.

## 5. Ce qui est vérifié par tests (`pytest rt/test_sched_sim.py`)

- (a) RM : 1 manquée ; EDF : 0 ; RTA : R(T2) = 80.
- (b) RM : 3 manquées (toutes ALERTE) ; DM et EDF : 0.
- Le R_max simulé coïncide avec la RTA à l'instant critique (arrivées simultanées).
- EDF : 0 manquée si U ≤ 1 ; surcharge détectée aussi par le test théorique.
- c1 : seuil EDF > 1, seuil RM < seuil EDF, seuil RM > borne de Liu-Layland.

## 6. Limites du simulateur

- Monoprocesseur, coût de préemption et de changement de contexte nul, pas de partage de ressources
  (pas d'inversion de priorité), pas de gigue de release.
- Une instance qui rate son échéance continue de s'exécuter (option `abort_on_miss=True` pour l'abandonner).
- Les valeurs de C sont des données d'entrée (pire cas) ; la mesure des C réels du programme se fait
  à l'étape 4 (`rt/measure.py`).
