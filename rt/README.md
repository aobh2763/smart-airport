# rt/ — ordonnancement temps réel (C2)

Étape 1 : simulateur RM / DM / EDF au pas de 1 ms.

```bash
# depuis la racine smart-airport/
python -m rt.sched_sim --example all                      # (a) (b) (c)
python -m rt.sched_sim --example a --plot docs/img        # + PNG matplotlib (optionnel)
python -m rt.sched_sim --example all --out docs/sched_resultats.txt
python -m pytest rt/test_sched_sim.py -q                  # tests
```

Utilisation en code :

```python
from rt.sched_sim import Task, simulate, gantt_text, rta
ts = [Task("T1", 20, 50), Task("T2", 40, 70), Task("ALERTE", 10, 200, 50, arrivals=(0, 300))]
res = simulate(ts, "EDF")          # "RM" | "DM" | "EDF"
print(gantt_text(res, 0, 350), res.miss_count(), res.stats())
```

Calculs manuels : `docs/ordonnancement_calculs.md`.

## Étape 4 : tâches du système en threads + mesures

```bash
python -m rt.measure --duration 10 --out docs     # 3 phases (base, retrain-py, retrain-c), ~35 s
python -m pytest rt -q
```
`tasks.py` (les 6 tâches), `runtime.py` (exécutif en threads, mesure C/réponse/deadlines),
`measure.py` (CSV + tableau C/T/D). Résultats : `docs/rt_resultats.md`, `docs/rt_tableau_ctd.csv`,
`docs/rt_jobs.csv`. **Limites du GIL : `docs/limites_gil.md`.**
