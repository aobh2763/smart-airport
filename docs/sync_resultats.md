# Synchronisation : résultats

## Race condition (réservation de stand)

| Variante | Essais | Doubles attributions | % | Durée (s) |
|---|---:|---:|---:|---:|
| SANS protection, sans sleep | 10000 | 0 | 0.00 | 2.4 |
| SANS protection, avec sleep | 10000 | 9997 | 99.97 | 6.1 |
| AVEC Lock | 10000 | 0 | 0.00 | 6.5 |
| AVEC Semaphore(1) | 10000 | 0 | 0.00 | 6.4 |

## Sémaphore compteur (5 bus)

```
SANS sémaphore : 12 vols, capacité 5 bus -> max simultanés = 12 (capacité VIOLÉE)

AVEC Semaphore(5) : 12 vols, capacité 5 bus -> max simultanés = 5 (capacité respectée)
  vol   bus  attente(ms)  début(ms)  fin(ms)
  V01   B1         0.0        0.2     50.4
  V02   B2         0.0        0.2     50.5
  V03   B3         0.0        0.3     50.7
  V04   B4         0.0        0.4     50.6
  V05   B5         0.0        0.5     50.8
  V06   B1        50.2       50.8    101.0
  V10   B2        50.0       50.8    101.2
  V07   B4        50.2       50.8    101.3
  V08   B3        50.2       50.8    101.4
  V09   B5        50.1       50.9    101.3
  V11   B1       100.5      101.4    151.6
  V12   B2       100.5      101.4    151.7
```
