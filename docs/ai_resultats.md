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

- apprentissage : 27527 lignes (11914 positives, 43.3 %)
- test : 9334 lignes (3747 positives, 40.1 %)
- découpage par graine (25 % des graines en test) : aucune ligne d'un même run des deux côtés.

## Modèle

Régression logistique, entrées standardisées, descente de gradient avec pénalité L2 et
pondération des classes (Python pur, sans numpy). Coefficients appris :

| Variable | Moyenne | Écart-type | Poids |
|---|---:|---:|---:|
| margin_s | 260.38 | 821.33 | -4.059 |
| delay_min | 2.37 | 7.76 | -0.070 |
| waiting_jobs | 0.33 | 0.88 | +0.268 |
| remaining_jobs | 4.99 | 2.76 | +0.812 |
| *(biais)* | | | -0.341 |

## Performances sur le jeu de test (seuil 0,5)

| Modèle | Accuracy | Précision | Rappel | F1 | AUC | Log-loss |
|---|---:|---:|---:|---:|---:|---:|
| Régression logistique apprise | 0.891 | 0.875 | 0.851 | 0.863 | 0.956 | 0.264 |
| Heuristique (sigmoïde manuelle) | 0.875 | 0.924 | 0.751 | 0.829 | 0.938 | 0.383 |

Matrice de confusion du modèle appris : TP=3188, FP=456,
FN=559, TN=5131.

## Temps d'inférence

0.87 µs en moyenne, p99 = 1.11 µs (10 000 appels, Python 3.14.10).
C'est très inférieur au budget de 200 ms (`risk_timeout_s`) au-delà duquel le dispatcher
retombe sur MARGIN.

## Limites

Les données sont simulées par notre propre moteur : le modèle apprend les régularités de ce
simulateur, pas celles d'un aéroport réel. La probabilité aide à **ordonner** ; elle ne
garantit aucune deadline.
