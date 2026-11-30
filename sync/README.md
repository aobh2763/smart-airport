# sync/ — race condition et sémaphore (C2)

```bash
# depuis la racine smart-airport/
python -m sync.race_demo --trials 10000 --out docs   # tableau + sémaphore 5 bus (~20 s)
python -m pytest sync -q
```

Résultats : `docs/sync_resultats.md`, `docs/race_results.csv`.
