import json
from pathlib import Path

import pytest
from conftest import needs_clones

from ares_loop.evidence import (
    INPUT_RESUME,
    VERIFIED_TIERS,
    evidence_summary,
    load_candidate_evidence,
    verified_skill_provenance,
)
from ares_loop.registry import ProjectRegistry
from ares_loop.schema import JobPosting
from ares_loop.seed import PACKAGE_ROOT, seed_registry
from ares_loop.workflow2_career import (
    detect_gaps,
    load_jobs,
    render_resume_markdown,
    run_career,
    select_resume_skills,
)

JOBS = PACKAGE_ROOT / "data" / "target_jobs.json"


def _cards(tmp_path: Path):
    db = tmp_path / "r.db"
    seed_registry(db, tmp_path / "r.json")
    reg = ProjectRegistry(db)
    cards = reg.list()
    reg.close()
    return cards


def _job(required: list[str], preferred: list[str] | None = None) -> JobPosting:
    return JobPosting.from_dict(
        {
            "job_id": "test-job",
            "company": "Example Co",
            "title": "Data Analyst",
            "url": "https://example.com/job",
            "role_type": "full_time",
            "description": "Required: " + ", ".join(required),
            "required_skills": required,
            "preferred_skills": preferred or [],
        }
    )


def _write_evidence(tmp_path: Path, records: list[dict], base: dict | None = None) -> Path:
    data = base or json.loads((PACKAGE_ROOT / "data" / "candidate_evidence.json").read_text())
    data = dict(data)
    data["evidence"] = records
    path = tmp_path / "evidence.json"
    path.write_text(json.dumps(data))
    return path


def test_evidence_file_declares_input_resume_as_verified_tier():
    raw = json.loads((PACKAGE_ROOT / "data" / "candidate_evidence.json").read_text())
    assert set(raw["verified_tiers"]) == {"featured_repo", "github_repo", "input_resume", "verified_credential"}
    assert INPUT_RESUME in VERIFIED_TIERS
    roles = {r["source_name"]: r for r in raw["evidence"] if r["source_type"] == "input_resume"}
    assert set(roles) == {"Orlando Health", "Amazon"}  # employer named cleanly as Amazon
    assert "SQL" in roles["Orlando Health"]["skills"]
    assert {"Tableau", "Lean Six Sigma", "Root Cause Analysis", "Problem Solving"} <= set(roles["Amazon"]["skills"])


def test_sql_verified_via_input_resume_orlando_health_without_sql_repo(tmp_path):
    # Keep ONLY the input_resume records: no github_repo SQL/SQLite evidence at all.
    raw = json.loads((PACKAGE_ROOT / "data" / "candidate_evidence.json").read_text())
    only_resume = [r for r in raw["evidence"] if r["source_type"] == "input_resume"]
    ev = load_candidate_evidence(_write_evidence(tmp_path, only_resume, raw))
    prov = ev.provenance()
    assert "SQL" in prov
    assert any(p["tier"] == "input_resume" and p["source_name"] == "Orlando Health" for p in prov["SQL"])
    assert ev.tiers_for("SQL") == ["input_resume"]


@needs_clones
def test_sql_is_not_a_gap_even_with_no_sql_repo(tmp_path):
    cards = _cards(tmp_path)
    raw = json.loads((PACKAGE_ROOT / "data" / "candidate_evidence.json").read_text())
    only_resume = [r for r in raw["evidence"] if r["source_type"] == "input_resume"]
    ev = load_candidate_evidence(_write_evidence(tmp_path, only_resume, raw))
    jobs = [_job(["SQL", "Python", "Rust"])]
    spec = detect_gaps(jobs, cards, evidence=ev)
    gap_skills = {g.skill for g in spec.gaps}
    assert "SQL" not in gap_skills
    assert "SQL" not in spec.missing_skills
    assert "Rust" in gap_skills

    prov = verified_skill_provenance(cards)
    assert any(p["tier"] == "input_resume" and p["source_name"] == "Orlando Health" for p in prov["SQL"])
    spec_all = detect_gaps(load_jobs(JOBS), cards)
    assert "SQL" not in {g.skill for g in spec_all.gaps}
    assert "SQL" not in spec_all.missing_skills


@needs_clones
def test_bigquery_not_verified_and_is_a_gap(tmp_path):
    cards = _cards(tmp_path)
    prov = verified_skill_provenance(cards)
    assert "BigQuery" not in prov
    for skill in ("Kubernetes / Docker", "MongoDB", "Rust", "Go"):
        assert skill not in prov, skill
    spec = detect_gaps([_job(["BigQuery", "SQL", "Kubernetes / Docker"])], cards)
    gaps = {g.skill: g for g in spec.gaps}
    assert gaps["BigQuery"].gap_type == "net_new_skill_gap"
    assert "Kubernetes / Docker" in gaps
    assert "SQL" not in gaps
    assert "BigQuery" in spec.missing_skills


def test_bare_linkedin_skill_claim_is_rejected(tmp_path):
    raw = json.loads((PACKAGE_ROOT / "data" / "candidate_evidence.json").read_text())
    records = [r for r in raw["evidence"] if r["source_type"] == "input_resume"] + [
        {
            "id": "linkedin-rust",
            "source_type": "linkedin_skill",
            "source_name": "LinkedIn profile",
            "evidence_summary": "Self-claimed LinkedIn skill tag with no backing project.",
            "skills": ["Rust", "BigQuery"],
        },
        {
            "id": "linkedin-tag-go",
            "source_type": "linkedin_skill_tag",
            "source_name": "LinkedIn profile",
            "evidence_summary": "Self-claimed LinkedIn skill tag.",
            "skills": ["Go"],
        },
    ]
    ev = load_candidate_evidence(_write_evidence(tmp_path, records, raw))
    verified = ev.verified_skills()
    assert "Rust" not in verified and "Go" not in verified and "BigQuery" not in verified
    rejected_ids = {r["id"] for r in ev.rejected}
    assert {"linkedin-rust", "linkedin-tag-go"} <= rejected_ids
    assert "SQL" in verified


def test_linkedin_claim_backed_by_input_resume_is_accepted(tmp_path):
    raw = json.loads((PACKAGE_ROOT / "data" / "candidate_evidence.json").read_text())
    records = [r for r in raw["evidence"] if r["source_type"] == "input_resume"] + [
        {
            "id": "linkedin-sql",
            "source_type": "linkedin_skill",
            "source_name": "LinkedIn profile",
            "evidence_summary": "LinkedIn SQL tag tied to the Orlando Health role on the input resume.",
            "skills": ["SQL"],
            "backing_evidence": ["input-resume-orlando-health"],
        }
    ]
    ev = load_candidate_evidence(_write_evidence(tmp_path, records, raw))
    assert "linkedin-sql" not in {r["id"] for r in ev.rejected}
    assert "SQL" in ev.verified_skills()


def test_never_verified_skills_cannot_be_smuggled_in(tmp_path):
    raw = json.loads((PACKAGE_ROOT / "data" / "candidate_evidence.json").read_text())
    records = [
        {
            "id": "bad-cred",
            "source_type": "verified_credential",
            "source_name": "Some credential",
            "evidence_summary": "Claims tools Kevin does not have.",
            "skills": ["BigQuery", "MongoDB", "EDI", "Kubernetes"],
        }
    ]
    ev = load_candidate_evidence(_write_evidence(tmp_path, records, raw))
    assert not ({"BigQuery", "MongoDB", "EDI", "Kubernetes"} & ev.verified_skills())


@needs_clones
def test_resume_skills_include_clean_sql_with_provenance(tmp_path):
    cards = _cards(tmp_path)
    job = _job(["SQL", "Python"], ["BigQuery"])
    skills = select_resume_skills(job, cards)
    names = [s["skill"] for s in skills]
    assert "SQL" in names and "Databricks" in names and "Power BI" in names
    assert "BigQuery" not in names
    assert not any("Orlando" in n or "Amazon" in n for n in names)  # clean canonical names only
    sql = next(s for s in skills if s["skill"] == "SQL")
    assert "input_resume" in sql["tiers"] and sql["matches_posting"] is True
    ranked_sel: list = []
    md = render_resume_markdown(job, ranked_sel, cards, skills)
    assert "## Verified Skills" in md and "SQL" in md
    assert "Orlando Health SQL" not in md


@needs_clones
def test_career_output_carries_evidence_summary_and_no_sql_gap(tmp_path):
    cards = _cards(tmp_path)
    summary = run_career(JOBS, cards, tmp_path / "career")
    ev = summary["candidate_evidence"]
    assert "input_resume" in ev["verified_tiers"]
    assert set(ev["sources_by_tier"]["input_resume"]) == {"Orlando Health", "Amazon"}
    assert "SQL" in ev["verified_skills"]
    assert "BigQuery" not in ev["verified_skills"]
    assert all("SQL" in j_skills for j_skills in ([s["skill"] for s in j["resume_skills"]] for j in summary["jobs"]))
    for j in summary["jobs"]:
        md = Path(j["resume_selection_md"]).read_text()
        assert "## Verified Skills" in md and "SQL" in md
    assert "SQL" not in {g["skill"] for g in summary["next_hackathon_spec"]["gaps"]}
    assert evidence_summary(cards)["verified_skills"]["SQL"]["tiers"]


@pytest.mark.parametrize("skill", ["SQL", "Databricks", "Power BI", "PostgreSQL", "Tableau", "Excel"])
def test_input_resume_core_skills_verified(skill):
    assert skill in load_candidate_evidence().verified_skills()
