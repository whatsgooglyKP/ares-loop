import json
from pathlib import Path

from conftest import needs_clones

from ares_loop.exclusions import scan
from ares_loop.seed import DEFAULT_CLONES, PACKAGE_ROOT
from ares_loop.workflow1_shipper import ship
from ares_loop.workflow2_career import (
    detect_gaps,
    load_jobs,
    naive_static_ranking,
    rank_projects,
    run_career,
)

JOBS = PACKAGE_ROOT / "data" / "target_jobs.json"


@needs_clones
def test_shipper_generates_artifacts_and_gates(seeded, tmp_path):
    reg, _ = seeded
    card = reg.get("starpulse-qnx")
    res = ship(DEFAULT_CLONES / "starpulse-qnx", card, tmp_path / "ship", registry=reg)
    assert res.workflow_state == "APPROVAL_REQUIRED"
    assert res.registered
    assert res.inspection["is_git_repo"] and res.inspection["has_readme"]
    assert isinstance(res.inspection["has_ci"], bool)
    plan = json.loads(Path(res.artifacts["edit_plan"]).read_text())
    assert plan["audio"]["integrated_loudness_lufs"] == -14
    assert plan["captions"]["burned_in"] is True
    assert plan["footage_policy"]["real_footage_only"] is True
    assert plan["toolchain"] == ["Remotion", "GSAP", "FFmpeg"]
    assert {g.action_type for g in res.gates} == {"submit_hackathon", "publish_media"}
    assert all(g.status == "PENDING_HUMAN_APPROVAL" for g in res.gates)
    assert scan(Path(res.artifacts["submission_draft"]).read_text()) == []


@needs_clones
def test_shipper_blocks_fabricated_metric(seeded, tmp_path):
    from dataclasses import replace

    from ares_loop.schema import VerifiedMetric

    reg, _ = seeded
    card = reg.get("gemma-pii-shield")
    fake = replace(
        card,
        metrics=card.metrics
        + [
            VerifiedMetric(
                "Strict span F1", 0.95, "F1", "README.md", "| Round 2 (resume + 7,000 docs, 2 epochs) | **0.764** |"
            )
        ],
    )
    before = len(reg.get("gemma-pii-shield").metrics)
    res = ship(DEFAULT_CLONES / "gemma-pii-shield", fake, tmp_path / "ship", registry=reg)
    assert res.workflow_state == "BLOCKED_UNVERIFIED_CLAIMS"
    assert not res.registered
    assert len(reg.get("gemma-pii-shield").metrics) == before
    draft = Path(res.artifacts["submission_draft"]).read_text()
    assert "0.95" not in draft


@needs_clones
def test_career_outputs_rules_and_gates(seeded, tmp_path):
    reg, _ = seeded
    summary = run_career(JOBS, reg.list(), tmp_path / "career")
    assert len(summary["jobs"]) == 12
    assert summary["workflow_state"] == "APPROVAL_REQUIRED"
    for j in summary["jobs"]:
        assert j["selected_projects"][0]["project_id"] == "starpulse-qnx"
        assert j["gate"]["status"] == "PENDING_HUMAN_APPROVAL"
        assert j["gate"]["action_type"] == "submit_application"
        assert j["page_target"] == (1 if j["role_type"] == "internship" else 2)
        md = Path(j["resume_selection_md"]).read_text()
        header = md.splitlines()[1]
        assert header.startswith("Eustis, FL")
        assert header.index("GitHub") < header.index("X:") < header.index("LinkedIn")
        assert scan(md) == [] and "kevinpinard.studio" not in md
        for s in j["selected_projects"]:
            assert s["label"].startswith(("Personal project", "Student project", "Hackathon project"))
    labels = {s["project_id"]: s["label"] for j in summary["jobs"] for s in j["selected_projects"]}
    assert labels["udacity-pytorch-cifar10-classifier"].startswith("Student project")


@needs_clones
def test_matcher_beats_naive_on_data_role(seeded):
    reg, _ = seeded
    cards = reg.list()
    jobs = {j.job_id: j for j in load_jobs(JOBS)}
    top = [r.project_id for r in rank_projects(jobs["zoox-data-scientist-intern-2027"], cards)][:3]
    assert set(top) == {"gemma-pii-shield", "beacon-new-york-city-plus", "nfl-big-data-bowl-2027"}
    assert naive_static_ranking(cards)[0] == "starpulse-qnx"


@needs_clones
def test_gap_detector_emits_spec(seeded, tmp_path):
    reg, _ = seeded
    cards = reg.list()
    jobs = load_jobs(JOBS)
    spec = detect_gaps(jobs, cards)
    assert spec.missing_skills and spec.missing_skills[0] != "n/a"
    net_new = [g.frequency for g in spec.gaps if g.gap_type == "net_new_skill_gap"]
    assert net_new == sorted(net_new, reverse=True)
    kinds = [g.gap_type for g in spec.gaps]
    assert kinds == sorted(kinds, key=lambda k: k != "net_new_skill_gap")
    assert "Python" not in spec.missing_skills and "Android" not in spec.missing_skills
    summary = run_career(JOBS, cards, tmp_path / "career")
    assert (tmp_path / "career" / "next_hackathon_spec.json").exists()
    assert summary["next_hackathon_spec"]["suggested_build_title"].startswith("Next hackathon build")
    assert detect_gaps(jobs, cards).to_dict() == spec.to_dict()
