import json

from conftest import needs_clones

from ares_loop import cli
from ares_loop.eval_harness import build_claim_benchmark, run_eval
from ares_loop.seed import DEFAULT_CLONES, PACKAGE_ROOT


@needs_clones
def test_cli_seed_career_eval(tmp_path, capsys):
    db = tmp_path / "reg.db"
    assert cli.main(["seed", "--db", str(db), "--json", str(tmp_path / "reg.json")]) == 0
    assert cli.main(["career", "--db", str(db), "--out", str(tmp_path / "career")]) == 0
    assert (
        cli.main(
            [
                "ship",
                "--repo",
                str(DEFAULT_CLONES / "beacon-new-york-city-plus"),
                "--db",
                str(db),
                "--out",
                str(tmp_path / "ship"),
            ]
        )
        == 0
    )
    assert cli.main(["eval", "--out", str(tmp_path / "evals")]) == 0
    out = capsys.readouterr().out
    assert "claim verifier" in out
    report = json.loads((tmp_path / "evals" / "eval_report.json").read_text())
    assert report["claim_verifier"]["precision"] == 1.0
    assert report["latency_and_reproducibility"]["reproducible"] is True


@needs_clones
def test_claim_benchmark_has_real_and_fabricated_cases():
    cases = build_claim_benchmark(DEFAULT_CLONES)
    kinds = {c["kind"] for c in cases}
    assert {"real", "altered_value", "excluded_term", "missing_evidence_file"} <= kinds
    assert sum(c["expected_pass"] for c in cases) == 17


@needs_clones
def test_eval_matching_reports_baseline(tmp_path):
    report = run_eval(out_dir=tmp_path)
    assert report["matching"]["jobs"] == 12
    assert 0 <= report["matching"]["model"]["precision_at_3"] <= 1
    assert (PACKAGE_ROOT / "evals" / "jd_relevance_labels.json").exists()
