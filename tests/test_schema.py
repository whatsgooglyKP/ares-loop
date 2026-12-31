import pytest

from ares_loop.schema import (
    ApprovalGate,
    JobPosting,
    ProjectCard,
    SchemaError,
    VerifiedMetric,
    assert_gates_block,
)


def metric(**kw):
    base = dict(name="m", value=1.0, unit="%", evidence_file="README.md", evidence_quote="1%")
    base.update(kw)
    return VerifiedMetric(**base)


def card(**kw):
    base = dict(
        project_id="p1",
        name="P",
        category="Personal",
        repo_url="https://github.com/x/p",
        problem="prob",
        solution="sol",
        tech_stack=["Python"],
        updated_at="2026-12-19T20:07:53-05:00",
    )
    base.update(kw)
    return ProjectCard(**base)


def test_metric_rejects_non_numeric_and_absolute_paths():
    with pytest.raises(SchemaError):
        metric(value="1.0")
    with pytest.raises(SchemaError):
        metric(evidence_file="/etc/passwd")
    with pytest.raises(SchemaError):
        metric(evidence_file="../secret")


def test_card_category_and_urls_validated():
    with pytest.raises(SchemaError):
        card(category="Fork")
    with pytest.raises(SchemaError):
        card(repo_url="not-a-url")
    with pytest.raises(SchemaError):
        card(updated_at="yesterday")
    assert card(category="Student").category == "Student"
    assert card(category="Hackathon").category == "Hackathon"


def test_unknown_fields_rejected():
    with pytest.raises(SchemaError):
        ProjectCard.from_dict({**card().to_dict(), "extra": 1})


def test_roundtrip_nested_metrics():
    c = card(metrics=[metric(verified=True)])
    again = ProjectCard.from_dict(c.to_dict())
    assert again == c
    assert again.verified_metrics[0].name == "m"


def test_job_role_type():
    with pytest.raises(SchemaError):
        JobPosting(
            job_id="j", company="c", title="t", url="https://x.com/j", role_type="contract", required_skills=["Python"]
        )


def test_gate_defaults_pending_and_hard_stop():
    g = ApprovalGate(action_type="submit_application", artifact_path="a.md", reason="r")
    assert g.status == "PENDING_HUMAN_APPROVAL"
    with pytest.raises(RuntimeError, match="APPROVAL_REQUIRED"):
        assert_gates_block([g], ("submit_application", "publish_media"))
    with pytest.raises(SchemaError):
        ApprovalGate(action_type="delete_everything", artifact_path="a", reason="r")
