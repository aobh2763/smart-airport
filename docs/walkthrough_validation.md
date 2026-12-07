# Validation : déroulé de la démo (≈ 10 min)

## Avant (5 min avant de passer)

**Option A, Docker (recommandée)** : une seule commande, depuis `smart-airport/`.

```bash
docker compose up --build
```

Ouvrir **http://localhost:5173** (connecté au système réel d'office).

**Option B, sans Docker** : deux terminaux.

```bash
python -m net.launcher --duration 0 --gateway --scenario tu701
```

```bash
cd frontend && npm run dev
```

Ouvrir **http://localhost:5173/?live**.

Dans les deux cas : vérifier que le **badge en haut à gauche** affiche **Live** (vert). S'il affiche *Simulateur* (ambre), la page n'est pas connectée aux nœuds. Fermer l'aide si elle s'ouvre (H). Plein écran du navigateur (F11).
Les ports 5173, 8765 et 9001–9005 doivent être libres : ne pas lancer A et B en même temps.

**Lancer juste avant de passer** : l'horloge simulée avance vite (1 s réelle ≈ 1 min simulée). Si le système tourne depuis longtemps (nuit, tous les vols *Partis*), repartir de zéro : `docker compose restart` (option A) ou Ctrl+C puis relancer (option B). Les avions arrivent à partir de 9 h 10 ; TU701 est attendu à 10 h 20.

## Déroulé

| # | Action | Ce qu'on montre / dit | Étape du sujet |
|---|---|---|---|
| 1 | Vue générale (1), survol du terminal, Départs + Journal ouverts, montrer le badge **Live** | 5 nœuds A–E + passerelle G ; E = jumeau numérique ; tout vient de `data/*.json` | 1 |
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
- Toutes les échéances respectées, y compris événements ×2. Tests : **94 Python, 17 front**. Tout le système tourne dans **un conteneur Docker**.

## Si quelque chose casse

- Badge *Live · déconnecté* → le système n'est pas lancé ou est tombé : relancer la commande (Docker : `docker compose up`).
- Plan de secours : ajouter `?sim` à l'adresse (Docker) ou retirer `?live` (option B) → simulateur interne, mêmes outils, badge *Simulateur*.
- Docker refuse de démarrer (« address already in use ») → un `npm run dev` ou `net.launcher` local tourne encore : l'arrêter.

## Questions probables

- **« Et si l'IA est lente ou absente ? »** → mode dégradé : bascule sur MARGIN si l'inférence dépasse 200 ms, si le risque de C a plus de 5 s, ou si D ne répond pas en 200 ms (E décide seul). Chaque bascule est journalisée.
- **« Une porte fermée bloque-t-elle l'avion qui y est ? »** → non : fermer une porte empêche d'y *mettre* un avion (les avions en approche sont réaffectés par D, sinon ils attendent sur la voie). Celui qui y est finit ses opérations et part. Ce qui *arrête* un poste, c'est l'**alerte sécurité**.
- **« Les outils du dock changent-ils le diagramme RM/DM/EDF ? »** → non, deux niveaux distincts : le dock agit sur l'ordonnancement **des opérations au sol** (quel avion reçoit un véhicule : FCFS / MARGIN / AI) ; la fenêtre Ordonnancement étudie l'ordonnancement **des tâches sur le processeur** (jeux fixes de `data/rt_tasks.json`, modifiables dans le tableau). Le lien : l'alerte a la plus petite échéance (50 ms), RM la rate, DM la tient → D sert toujours la sécurité en premier.
- **« L'IA fait-elle mieux que MARGIN ? »** → non (16,7 % contre 14,3 %) : la marge est déjà la variable dominante du modèle. L'IA rend la priorité explicable et extensible ; la **garantie** vient de l'admission et de la priorité sécurité, pas du modèle.
- **« Pourquoi Python avec le GIL ? »** → on l'a mesuré : un appel C long bloque l'alerte (3 / 18 ratées). D'où un **processus par nœud** et l'étude RM/DM/EDF dans un simulateur exact.
- **« Ce qu'on voit est-il le vrai système ? »** → oui, badge **Live** : la scène vient de E, le risque de C, les décisions de D, les latences du journal sont mesurées sur le bus. *Simulateur* n'est qu'un plan de secours.
