# Validation : déroulé de la démo (≈ 10 min)

## Avant (5 min avant de passer)

```bash
cd smart-airport
python -m net.launcher --duration 0 --gateway --scenario tu701   # terminal 1 : 5 nœuds + passerelle
cd frontend && npm run dev                                        # terminal 2
```

Ouvrir **http://localhost:5173/?live** (sans `?live` : simulateur interne, utile si le réseau plante).
Fermer l'aide si elle s'ouvre (H). Plein écran du navigateur (F11).

## Déroulé

| # | Action | Ce qu'on montre / dit | Étape du sujet |
|---|---|---|---|
| 1 | Vue générale (1), survol du terminal, Départs + Journal ouverts | 5 nœuds A–E + passerelle G ; E = jumeau numérique ; tout vient de `data/*.json` | 1 |
| 2 | Cliquer un avion → fiche | 9 jobs et leurs dépendances, **marge**, **risque IA** (anneau vert / ambre / rouge) | 1, 2 |
| 3 | Cliquer un véhicule → fiche | véhicule affecté, file d'attente ordonnée par le dispatcher | 4, 6 |
| 4 | **T** : scénario TU701 | retard +25 min → risque monte (C) ; G12 fermée → réaffectation de porte (moniteur `GateBoard`, D) ; alerte sécurité → arrêt local en < 50 ms (E) | 6, 7 |
| 5 | Journal : un message | trajet A→E→B→C→D, latence en ms, raison de la décision | 7 |
| 6 | **P** puis clic sur un véhicule en mission | job remis en file, autre véhicule attribué (sémaphore du pool) | 4 |
| 7 | **N** puis clic sur une porte | nouveau vol, arrive dès que la porte est libre ; événement `FLIGHT_ADDED` A→E | 8 |
| 8 | Barre du haut : FCFS ↔ MARGIN ↔ AI | même fonction de décision que les études ; AI encadrée par l'admission + mode dégradé | 6 |
| 9 | **O** : Ordonnancement → jeu « Sujet », Comparer | RTA 5 / 15 / 40 ms, U = 0,65 < 0,780 : RM garanti | 5 |
| 10 | Jeu « (b) D < T » | RM rate 3 fois l'alerte (priorité par période), DM la tient → c'est la règle du nœud D (sécurité = priorité 0) | 5 |
| 11 | Jeu « (a) » | U = 0,971 > borne ; RM rate T2, EDF réussit | 5 |
| 12 | Modifier un C dans le tableau | tout est recalculé : simulation + analyse | 5 |
| 13 | **U** (HUD masqué), flèches pour se déplacer | vue dégagée de l'aéroport, jour/nuit selon l'heure simulée | — |

## Chiffres à avoir en tête

- Inférence IA : **3,3 µs** ; AUC **0,959** (heuristique 0,938).
- Politiques sur 50 graines : départs ratés FCFS **21,7 %**, MARGIN **14,3 %**, AI **16,7 %** (AI ≈ MARGIN car la marge domine le modèle).
- Boucle 100 ms : **347 activations, 0 dépassement**.
- Condition de course sans verrou : **9 997 / 10 000** doubles attributions ; 0 avec `Lock` ou `Semaphore(1)`.
- GIL : appel C long en fond → l'alerte rate **3 / 18** échéances ⇒ un processus par nœud.
- Toutes les échéances respectées, y compris événements ×2. Tests : **94 Python, 17 front**.

## Si quelque chose casse

- Le front ne se connecte pas → recharger sans `?live` (simulateur interne, mêmes outils).
- Un nœud tombe → Ctrl+C puis relancer la commande du terminal 1.
- Questions « et si l'IA est lente ? » → mode dégradé MARGIN après 200 ms, journalisé.
