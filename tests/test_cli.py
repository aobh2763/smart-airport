import csv

from cli import compare as C
from cli import run_sim
from common.config import default_config


def test_run_sim_cli_runs(capsys):
    assert run_sim.main(["--seed", "2", "--quiet", "--dt", "5"]) == 0
    out = capsys.readouterr().out
    assert "=== Métriques ===" in out and "à l'heure=" in out


def test_compare_same_seeds_and_csv(tmp_path):
    out = tmp_path / "c.csv"
    assert C.main(["--seeds", "4", "--out", str(out)]) == 0
    rows = list(csv.DictReader(open(out)))
    assert len(rows) == 4 * 3
    assert {r["policy"] for r in rows} == {"FCFS", "MARGIN", "AI"}
    for r in rows:
        assert int(r["on_time"]) + int(r["missed"]) == 6


def test_default_calibration_in_target_range():
    rows = C.compare(20, "default", default_config(), 5.0, policies=("FCFS",))
    s = C.summarize(rows, 6)
    assert 15.0 <= s["FCFS"]["missed_pct"] <= 40.0
