from conftest import DEFAULT_CLONES, needs_clones

from ares_loop.schema import ProjectCard, VerifiedMetric
from ares_loop.verifier import verify_card, verify_metric

GEMMA = DEFAULT_CLONES / "gemma-pii-shield"
REAL_QUOTE = "| Round 2 (resume + 7,000 docs, 2 epochs) | **0.764** |"


def m(**kw):
    base = dict(
        name="Strict span F1 round 2", value=0.764, unit="F1", evidence_file="README.md", evidence_quote=REAL_QUOTE
    )
    base.update(kw)
    return VerifiedMetric(**base)


@needs_clones
def test_real_metric_passes():
    assert verify_metric(m(), GEMMA).passed


@needs_clones
def test_fake_number_is_rejected_with_reason():
    v = verify_metric(m(value=0.864), GEMMA)
    assert not v.passed
    assert any("does not appear" in r for r in v.reasons)


@needs_clones
def test_missing_file_and_fake_quote_rejected():
    assert not verify_metric(m(evidence_file="nope.md"), GEMMA).passed
    assert not verify_metric(m(evidence_quote=REAL_QUOTE + " audited"), GEMMA).passed


@needs_clones
def test_percent_unit_requires_percent_in_quote():
    assert not verify_metric(m(unit="%"), GEMMA).passed


@needs_clones
def test_excluded_term_rejected():
    assert not verify_metric(m(name="F1 ple-harness"), GEMMA).passed


@needs_clones
def test_sign_flip_rejected():
    nfl = DEFAULT_CLONES / "NFL-Big-Data-Bowl-2027-Combine-Testing.v1"
    q = "draft-year-controlled ρ = −0.47, 95% CI −0.65 to −0.24, Holm p = 0.00016"
    assert verify_metric(VerifiedMetric("dl", -0.47, "rho", "README.md", q), nfl).passed
    assert not verify_metric(VerifiedMetric("dl", 0.47, "rho", "README.md", q), nfl).passed


@needs_clones
def test_card_marks_metrics_unverified():
    card = ProjectCard(
        project_id="gemma-pii-shield",
        name="Gemma PII Shield",
        category="Personal",
        repo_url="https://github.com/whatsgooglyKP/gemma-pii-shield",
        problem="p",
        solution="s",
        tech_stack=["Python"],
        updated_at="2026-12-19T20:07:47-05:00",
        metrics=[m(), m(value=0.9)],
    )
    new_card, verdict = verify_card(card, GEMMA)
    assert not verdict.passed
    assert [x.verified for x in new_card.metrics] == [True, False]
