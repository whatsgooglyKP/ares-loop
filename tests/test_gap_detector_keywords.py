from pathlib import Path

import pytest
from conftest import needs_clones

from ares_loop.registry import ProjectRegistry
from ares_loop.schema import SkillGap
from ares_loop.seed import PACKAGE_ROOT
from ares_loop.skills import extract_skills, split_required_preferred
from ares_loop.workflow2_career import detect_gaps, load_jobs, spec_markdown


@pytest.mark.parametrize(
    "text",
    [
        "Troubleshoot data, analyses, and code, research root causes, propose solutions",
        "Conduct market research and competitor analysis",
        "Partner with user research and design",
        "Experience in vulnerability research or cyber operations",
        "Use LLM-driven research workflows to accelerate data work",
        "Our research team is hiring",
    ],
)
def test_non_ml_research_is_not_counted(text):
    assert "ML / AI research" not in extract_skills(text)
    assert "Research" not in extract_skills(text)


@pytest.mark.parametrize(
    "text",
    [
        "Research Scientist, Machine Learning",
        "Research Intern, PhD, Summer 2027",
        "Publications at NeurIPS or ICML are a plus",
        "Run an ablation study of the model",
        "Design a novel architecture",
        "Track record of publishing papers",
        "We invest in foundational research",
        "Student Researcher, BS/MS",
        "Accelerate research on scaling test-time compute",
    ],
)
def test_genuine_ml_research_is_counted(text):
    assert "ML / AI research" in extract_skills(text)


def test_javascript_does_not_trigger_java():
    skills = extract_skills("Experience with JavaScript and TypeScript")
    assert "JavaScript" in skills
    assert "Java" not in skills
    assert "Java" in extract_skills("Experience programming in Java, Kotlin, or C++")


def test_c_does_not_match_cpp_csharp_or_cicd():
    for text in ("C++ systems", "C# services", "CI/CD pipelines", "Los Angeles County", "U.S.C. 1157"):
        assert "C" not in extract_skills(text), text
    assert "C" in extract_skills("one or more of the following: C, C++, C#, Java")
    assert "C++" in extract_skills("C++ systems")


def test_go_is_case_sensitive():
    assert "Go" not in extract_skills("we go fast and google it")
    assert "Go" in extract_skills("software engineering in Python, Go, or C++")


def test_apis_ignores_collaborating_with_backend_teams():
    assert "APIs" not in extract_skills("collaborating with designers, backend, iOS, and web engineers")
    assert "APIs" in extract_skills("Strong backend experience with APIs")
    assert "APIs" in extract_skills("REST/gRPC API design")


def test_low_level_ignores_generic_latency_and_marketing():
    assert "Low-level / performance" not in extract_skills("build secure, low-latency, and reliable AI solutions")
    assert "Low-level / performance" not in extract_skills("high-performance AI compute for Earth")
    assert "Low-level / performance" in extract_skills("deep low-level optimizations, including GPU kernels")
    assert "Low-level / performance" in extract_skills("excellent tail latency")


def test_testing_ignores_ab_and_hypothesis_tests():
    assert "Testing" not in extract_skills("running a/b tests, finding issues")
    assert "Testing" not in extract_skills("hypothesis testing, and Bayesian methods")
    assert "Testing" in extract_skills("debugging, performance optimization and unit testing")


def test_real_time_metrics_dashboards_are_not_real_time_systems():
    assert "Real-time systems" not in extract_skills("dashboards to track real-time metrics on shipments")
    assert "Real-time systems" in extract_skills("real-time systems programming")


def test_mobile_ignores_google_generic_area_list():
    assert "Mobile development" not in extract_skills(
        "artificial intelligence, natural language processing, UI design and mobile; the list goes on"
    )
    assert "Mobile development" in extract_skills("shape cutting-edge mobile experiences")


def test_privacy_notice_boilerplate_ignored():
    assert "Security / privacy" not in extract_skills("view our Recruitment Privacy Notice")


def test_preferred_split_still_works():
    req, pref = split_required_preferred("Minimum: Python. Preferred qualifications: JavaScript")
    assert req == ["Python"] and pref == ["JavaScript"]


def test_gap_type_validation():
    with pytest.raises(ValueError):
        SkillGap(skill="SQL", frequency=1, job_ids=["j"], companies=["c"], gap_type="bogus")


@needs_clones
def test_sql_is_labeled_unrepresented_not_missing(tmp_path):
    from ares_loop.seed import seed_registry

    db = tmp_path / "r.db"
    seed_registry(db, tmp_path / "r.json")
    reg = ProjectRegistry(db)
    cards = reg.list()
    reg.close()
    spec = detect_gaps(load_jobs(PACKAGE_ROOT / "data" / "target_jobs.json"), cards)
    by_skill = {g.skill: g for g in spec.gaps}
    assert "Research" not in by_skill
    assert by_skill["SQL"].gap_type == "unrepresented_in_verified_repos"
    assert by_skill["SQL"].in_candidate_profile is True
    assert "SQL" not in spec.missing_skills
    net_new = [g for g in spec.gaps if g.gap_type == "net_new_skill_gap"]
    assert spec.gaps[: len(net_new)] == net_new  # net-new gaps listed first
    assert all(not g.in_candidate_profile for g in net_new)
    md = spec_markdown(spec)
    assert "unrepresented in verified repos (in confirmed profile)" in md
    assert Path(PACKAGE_ROOT / "data" / "target_jobs.json").exists()
