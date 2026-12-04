# Modèle IA : risque de départ raté

Question posée au modèle : *« cette rotation, dans l'état où elle est maintenant, va-t-elle
rater son off-block ? »* La sortie est une probabilité, utilisée par la politique `AI` du
dispatcher pour ordonner les demandes de véhicules. Elle ne remplace ni les alertes sécurité ni
le contrôle d'admission.

## Données (simulées)

Générées par `python -m ai.dataset` : moteur `sim/` sur 200 graines,
politiques FCFS et MARGIN, temps au sol tiré entre 60 et 90 min, retards de vol, pannes et
alertes maintenance aléatoires. Une ligne = une rotation au stand, photographiée à intervalle
régulier (`--every`, 240 s simulées) ; étiquette = départ raté (1) ou à l'heure (0) en fin de run.

- apprentissage : 28978 lignes (15932 positives, 55.0 %)
- test : 9742 lignes (4873 positives, 50.0 %)
- découpage par graine (25 % des graines en test) : aucune ligne d'un même run des deux côtés.

## Modèle

Régression logistique, entrées standardisées, descente de gradient avec pénalité L2 et
pondération des classes (Python pur, sans numpy). Coefficients appris :

| Variable | Moyenne | Écart-type | Poids |
|---|---:|---:|---:|
| margin_s | 169.11 | 838.89 | -4.154 |
| delay_min | 2.32 | 7.68 | -0.172 |
| waiting_jobs | 0.39 | 0.97 | +0.339 |
| remaining_jobs | 4.96 | 2.77 | +0.891 |
| *(biais)* | | | +0.387 |

## Performances sur le jeu de test (seuil 0,5)

| Modèle | Accuracy | Précision | Rappel | F1 | AUC | Log-loss |
|---|---:|---:|---:|---:|---:|---:|
| Régression logistique apprise | 0.884 | 0.906 | 0.857 | 0.881 | 0.959 | 0.264 |
| Heuristique (sigmoïde manuelle) | 0.830 | 0.948 | 0.699 | 0.805 | 0.938 | 0.410 |

Matrice de confusion du modèle appris : TP=4175, FP=433,
FN=698, TN=4436.

## Temps d'inférence

3.34 µs en moyenne, p99 = 5.20 µs (10 000 appels, Python 3.13.7).
C'est très inférieur au budget de 200 ms (`risk_timeout_s`) au-delà duquel le dispatcher
retombe sur MARGIN.

## Limites

Les données sont simulées par notre propre moteur : le modèle apprend les régularités de ce
simulateur, pas celles d'un aéroport réel. La probabilité aide à **ordonner** ; elle ne
garantit aucune deadline.
