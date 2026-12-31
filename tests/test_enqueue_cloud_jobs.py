from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "enqueue_cloud_jobs.py"


def _load():
    spec = importlib.util.spec_from_file_location("enqueue_cloud_jobs", SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_synthetic_jobs_are_fictional_and_alternate_pass_fail():
    mod = _load()
    jobs = mod.synthetic_jobs(4)
    assert [j["job_id"] for j in jobs] == ["synth-001", "synth-002", "synth-003", "synth-004"]
    assert all(j["project_id"] == "synth-cache-lab" for j in jobs)
    assert [j["expected_pass"] for j in jobs] == [True, False, True, False]
    blob = str(jobs)
    assert "kevin" not in blob.lower()
    assert "@" not in blob


def test_synthetic_jobs_match_python_claim_verifier():
    mod = _load()
    for job in mod.synthetic_jobs(6):
        assert mod.check_against_python_verifier(job) is job["expected_pass"]


def test_dry_run_does_not_need_emulator(capsys):
    mod = _load()
    assert mod.main(["--count", "2", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "synth-001" in out
    assert "synth-cache-lab" in out
