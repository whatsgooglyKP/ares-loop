"""Tests for the ask-once verified Q&A store (v2.0 consensus schema) and batch evaluator."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from ares_loop.cli import main as cli_main
from ares_loop.qa_store import (
    YES_NO_OPTIONS,
    ApplicationQuestion,
    VerifiedQAEntry,
    VerifiedQAStore,
    apply_user_answers,
    check_listing_liveness,
    diff_autofill_submission,
    evaluate_batch,
    infer_field_type,
    render_questionnaire_html,
    render_questionnaire_markdown,
)
from ares_loop.seed import PACKAGE_ROOT


def test_yes_no_questions_infer_dropdown_with_yes_no_options() -> None:
    ft, opts = infer_field_type("Are you bound by a non-compete agreement?")
    assert ft == "yes_no"
    assert opts == ["Yes", "No"]

    ft2, opts2 = infer_field_type("Willing to travel up to 25%?", options=["yes", "no"])
    assert ft2 == "yes_no"
    assert opts2 == YES_NO_OPTIONS


def test_select_and_number_field_type_inference() -> None:
    ft_sel, opts_sel = infer_field_type(
        "Preferred office hub?", options=["Atlanta, GA", "Orlando, FL", "Remote"]
    )
    assert ft_sel == "select"
    assert opts_sel == ["Atlanta, GA", "Orlando, FL", "Remote"]

    ft_num, opts_num = infer_field_type("How many years of production SQL experience do you have?")
    assert ft_num == "number"
    assert opts_num == []


def test_bypass_and_notate_never_blocks_batch_and_deduplicates_questions() -> None:
    store = VerifiedQAStore.load(PACKAGE_ROOT / "data" / "verified_qa.json")
    batch = [
        {
            "job_id": "j001",
            "company": "Acme AI",
            "title": "Applied AI Engineer",
            "questions": [
                {"question_text": "Are you legally authorized to work in the United States?"},
                {"question_text": "Will you now or in the future require sponsorship for employment visa status?"},
            ],
        },
        {
            "job_id": "j002",
            "company": "RefCorp",
            "title": "Data Analyst",
            "questions": [
                {"question_text": "Are you legally authorized to work in the United States?"},
                {"question_text": "Please provide professional references."},
            ],
        },
        {
            "job_id": "j003",
            "company": "BetaCo",
            "title": "Software Engineer",
            "questions": [
                {"question_text": "Are you legally authorized to work in the United States?"},
                {"question_text": "Are you bound by a non-compete agreement?"},
            ],
        },
        {
            "job_id": "j004",
            "company": "GammaCo",
            "title": "ML Engineer",
            "questions": [
                {"question_text": "Are you bound by a non-compete agreement?"},
                {"question_text": "Are you willing to travel up to 25% of the time?"},
            ],
        },
    ]

    result = evaluate_batch(store, batch)
    assert result.counts == {
        "Ready_To_Submit": 1,
        "Ready_With_Essays": 0,
        "Paused_Needs_Input": 2,
        "Skipped_Not_Qualified": 0,
        "Skipped_User_Preference": 1,
        "Closed": 0,
    }
    by_id = {r.job_id: r for r in result.roles}
    assert by_id["j001"].status == "Ready_To_Submit"
    assert by_id["j001"].resolved_answers["Are you legally authorized to work in the United States?"] == "Yes"
    assert len(by_id["j001"].submitted_qa_snapshot) == 2
    assert by_id["j001"].submitted_qa_snapshot[0]["intent_key"] == "us_work_authorization"
    assert by_id["j002"].status == "Skipped_User_Preference"
    assert "references" in by_id["j002"].skip_reasons[0].lower()
    assert by_id["j003"].status == "Paused_Needs_Input"
    assert by_id["j004"].status == "Paused_Needs_Input"

    assert len(result.questionnaire) == 2
    first_q = result.questionnaire[0]
    assert first_q["unblocks_count"] == 2
    assert set(first_q["unblocks_job_ids"]) == {"j003", "j004"}
    assert first_q["field_type"] == "yes_no"
    assert first_q["ui_control"] == "dropdown"
    assert first_q["options"] == ["Yes", "No"]

    assert len(result.scout_exclusions) == 1
    assert result.scout_exclusions[0]["question_key"] == "references_required"
    assert result.scout_exclusions[0]["skip_category"] == "user_preference"
    assert result.scout_exclusions[0]["affected_job_ids"] == ["j002"]

    html_out = render_questionnaire_html(result.questionnaire)
    assert "<select " in html_out
    assert '<option value="Yes">Yes</option>' in html_out
    assert '<option value="No">No</option>' in html_out
    md_out = render_questionnaire_markdown(result.questionnaire)
    assert "Options: Yes, No" in md_out


def test_apply_user_answers_persists_and_auto_reclassifies_paused_roles(tmp_path: Path) -> None:
    store_path = tmp_path / "verified_qa.json"
    store = VerifiedQAStore.load(PACKAGE_ROOT / "data" / "verified_qa.json")
    batch = [
        {
            "job_id": "j010",
            "company": "BetaCo",
            "title": "Software Engineer",
            "questions": [
                {"question_text": "Are you bound by a non-compete agreement?"},
            ],
        },
        {
            "job_id": "j011",
            "company": "DeltaCo",
            "title": "Field Engineer",
            "questions": [
                {"question_text": "Are you bound by a non-compete agreement?"},
                {"question_text": "Are you willing to work overnight weekend shifts?"},
            ],
        },
    ]

    initial = evaluate_batch(store, batch)
    assert initial.counts["Paused_Needs_Input"] == 2

    answers = [
        {
            "question_key": "are_you_bound_by_a_non_compete_agreement",
            "canonical_question": "Are you bound by a non-compete agreement?",
            "field_type": "yes_no",
            "answer": "no",
        },
        {
            "question_key": "are_you_willing_to_work_overnight_weekend_shifts",
            "canonical_question": "Are you willing to work overnight weekend shifts?",
            "field_type": "yes_no",
            "answer": "No",
            "skip_when_question_requires": True,
            "skip_reason": "Candidate does not work overnight weekend shifts",
        },
    ]

    updated = apply_user_answers(store, batch, answers)
    store.save(store_path)

    assert updated.counts == {
        "Ready_To_Submit": 1,
        "Ready_With_Essays": 0,
        "Paused_Needs_Input": 0,
        "Skipped_Not_Qualified": 1,
        "Skipped_User_Preference": 0,
        "Closed": 0,
    }
    assert updated.questionnaire == []
    by_id = {r.job_id: r for r in updated.roles}
    assert by_id["j010"].status == "Ready_To_Submit"
    assert by_id["j010"].resolved_answers["Are you bound by a non-compete agreement?"] == "No"
    assert by_id["j011"].status == "Skipped_Not_Qualified"

    reloaded = VerifiedQAStore.load(store_path)
    second_pass = evaluate_batch(reloaded, batch)
    assert second_pass.counts == updated.counts
    assert second_pass.questionnaire == []


def test_itar_separated_from_security_clearance() -> None:
    store = VerifiedQAStore.load(PACKAGE_ROOT / "data" / "verified_qa.json")
    batch = [
        {
            "job_id": "j_itar",
            "company": "SpaceCo",
            "title": "Flight Software Engineer",
            "questions": [
                {"question_text": "Are you a U.S. Person under ITAR / Export Control regulations?"},
            ],
        },
        {
            "job_id": "j_clr",
            "company": "DefenseCo",
            "title": "Systems Engineer",
            "questions": [
                {"question_text": "Do you currently hold an active Top Secret security clearance?"},
            ],
        },
    ]
    res = evaluate_batch(store, batch)
    by_id = {r.job_id: r for r in res.roles}
    assert by_id["j_itar"].status == "Ready_To_Submit"
    assert by_id["j_itar"].resolved_answers["Are you a U.S. Person under ITAR / Export Control regulations?"] == "Yes"
    assert by_id["j_clr"].status == "Skipped_Not_Qualified"


def test_company_specific_scoping_does_not_leak_across_companies() -> None:
    store = VerifiedQAStore.load(PACKAGE_ROOT / "data" / "verified_qa.json")
    batch = [
        {
            "job_id": "j_amz",
            "company": "Amazon",
            "title": "Data Engineer",
            "questions": [
                {
                    "question_text": "Have you ever worked at Amazon?",
                    "intent_key": "prior_employment",
                    "scope": "company_specific",
                }
            ],
        },
        {
            "job_id": "j_goog",
            "company": "Google",
            "title": "Data Engineer",
            "questions": [
                {
                    "question_text": "Have you ever worked at Google?",
                    "intent_key": "prior_employment",
                    "scope": "company_specific",
                }
            ],
        },
    ]
    res = evaluate_batch(store, batch)
    by_id = {r.job_id: r for r in res.roles}
    assert by_id["j_amz"].status == "Ready_To_Submit"
    assert by_id["j_amz"].resolved_answers["Have you ever worked at Amazon?"] == "Yes"
    assert by_id["j_goog"].status == "Paused_Needs_Input"
    assert res.questionnaire[0]["company_slug"] == "google"


def test_forbids_ai_assistance_requires_human_authored_company_answer() -> None:
    store = VerifiedQAStore()
    batch = [
        {
            "job_id": "j_bt",
            "company": "Braintrust",
            "title": "Software Engineer, Managed Agents",
            "questions": [
                {
                    "question_text": "Why Braintrust? (DO NOT use AI; 1-2 informal sentences is ideal)",
                    "intent_key": "why_company",
                    "category": "essay_fit",
                }
            ],
        }
    ]
    res1 = evaluate_batch(store, batch)
    assert res1.roles[0].status == "Paused_Needs_Input"
    assert res1.questionnaire[0]["forbids_ai_assistance"] is True
    assert "HUMAN-ONLY" in render_questionnaire_markdown(res1.questionnaire)
    assert "HUMAN ONLY" in render_questionnaire_html(res1.questionnaire)

    # A generic/non-human entry must NOT auto-fill an AI-prohibited prompt.
    store.record_answer(
        question_key="why_company",
        canonical_question="Why Braintrust? (DO NOT use AI; 1-2 informal sentences is ideal)",
        answer="Generic template",
        scope="global",
        provenance="user_confirmed",
    )
    res2 = evaluate_batch(store, batch)
    assert res2.roles[0].status == "Paused_Needs_Input"

    # Once Kevin supplies a company-specific human-authored answer, it becomes Ready_With_Essays.
    res3 = apply_user_answers(
        store,
        batch,
        [
            {
                "intent_key": "why_company",
                "canonical_question": "Why Braintrust? (DO NOT use AI; 1-2 informal sentences is ideal)",
                "answer": "I build closed-loop eval harnesses and want to work on Brainstore and Loop.",
                "scope": "company_specific",
                "company_slug": "braintrust",
                "category": "essay_fit",
                "provenance": "human_authored",
            }
        ],
    )
    assert res3.roles[0].status == "Ready_With_Essays"
    assert res3.roles[0].submitted_qa_snapshot[0]["provenance"] == "human_authored"
    assert res3.roles[0].submitted_qa_snapshot[0]["forbids_ai_assistance"] is True


def test_ttl_expiration_and_polarity_guard_and_ambiguous_regex_fail_closed() -> None:
    store = VerifiedQAStore(
        [
            VerifiedQAEntry(
                question_key="immediate_start",
                canonical_question="Are you available to start immediately?",
                category="hours_availability",
                field_type="yes_no",
                options=["Yes", "No"],
                answer="Yes",
                patterns=[r"start\s+immediately"],
                verified_at="2026-01-01T00:00:00Z",
                ttl_days=30,
            ),
            VerifiedQAEntry(
                question_key="us_auth",
                canonical_question="Are you legally authorized to work in the United States?",
                category="work_authorization",
                field_type="yes_no",
                options=["Yes", "No"],
                answer="Yes",
                patterns=[r"authorized\s+to\s+work"],
            ),
            VerifiedQAEntry(
                question_key="ambig_a",
                canonical_question="Skill A",
                category="skill_experience",
                field_type="text",
                options=[],
                answer="1",
                patterns=[r"cloud\s+experience"],
            ),
            VerifiedQAEntry(
                question_key="ambig_b",
                canonical_question="Skill B",
                category="skill_experience",
                field_type="text",
                options=[],
                answer="2",
                patterns=[r"cloud\s+experience"],
            ),
        ]
    )
    # Expired TTL fails closed.
    later = datetime(2026, 3, 1, tzinfo=UTC)
    assert store.lookup(ApplicationQuestion("Are you available to start immediately?"), as_of=later) is None
    within = datetime(2026, 1, 15, tzinfo=UTC)
    assert store.lookup(ApplicationQuestion("Are you available to start immediately?"), as_of=within) is not None

    # Polarity mismatch fails closed.
    assert store.lookup(ApplicationQuestion("Are you NOT authorized to work in the United States?")) is None

    # Ambiguous regex across two distinct intent keys fails closed.
    assert store.lookup(ApplicationQuestion("Describe your cloud experience.")) is None

    # Explicit expires_at in the past also expires.
    past = (datetime.now(UTC) - timedelta(days=1)).isoformat().replace("+00:00", "Z")
    exp_entry = VerifiedQAEntry(
        question_key="temp",
        canonical_question="Temp?",
        category="other",
        field_type="text",
        options=[],
        answer="x",
        expires_at=past,
    )
    assert exp_entry.is_expired() is True


def test_autofill_diff_and_listing_liveness() -> None:
    drifts = diff_autofill_submission(
        {"Work Authorized": "Yes", "Years of SQL": "3"},
        {"Work Authorized": "Yes", "Years of SQL": "5"},
    )
    assert drifts == [{"field": "Years of SQL", "expected": "3", "observed": "5"}]

    is_live, reason = check_listing_liveness("https://example.com/job/1", fetcher=lambda _u: (404, "Not found"))
    assert is_live is False
    assert reason == "http_404"

    store = VerifiedQAStore()
    res = evaluate_batch(
        store,
        [
            {
                "job_id": "j_dead",
                "company": "OldCo",
                "title": "Engineer",
                "url": "https://example.com/dead",
                "questions": [],
            }
        ],
        liveness_fetcher=lambda _u: (200, "This position has been filled."),
    )
    assert res.counts["Closed"] == 1
    assert res.roles[0].status == "Closed"


def test_yes_no_dropdown_rejects_invalid_free_text() -> None:
    store = VerifiedQAStore()
    with pytest.raises(ValueError, match="yes/no dropdown"):
        store.record_answer(
            question_key="non_compete",
            canonical_question="Are you bound by a non-compete agreement?",
            field_type="yes_no",
            answer="maybe",
        )


def test_cli_qa_check_and_qa_answer_roundtrip(tmp_path: Path) -> None:
    store_path = tmp_path / "qa.json"
    store_path.write_text((PACKAGE_ROOT / "data" / "verified_qa.json").read_text(encoding="utf-8"), encoding="utf-8")
    batch_path = tmp_path / "batch.json"
    batch_path.write_text(
        json.dumps(
            [
                {
                    "job_id": "j100",
                    "company": "TestCo",
                    "title": "AI Engineer",
                    "questions": [{"question_text": "Are you willing to travel up to 10%?"}],
                }
            ]
        ),
        encoding="utf-8",
    )
    out_dir = tmp_path / "out"
    rc = cli_main(["qa-check", "--store", str(store_path), "--batch", str(batch_path), "--out", str(out_dir)])
    assert rc == 0
    ev = json.loads((out_dir / "qa_evaluation.json").read_text(encoding="utf-8"))
    assert ev["counts"]["Paused_Needs_Input"] == 1
    assert (out_dir / "end_of_batch_questions.html").exists()
    assert (out_dir / "submitted_qa_snapshots.json").exists()
    assert "<select " in (out_dir / "end_of_batch_questions.html").read_text(encoding="utf-8")

    ans_path = tmp_path / "answers.json"
    ans_path.write_text(
        json.dumps(
            [
                {
                    "question_key": ev["questionnaire"][0]["question_key"],
                    "canonical_question": ev["questionnaire"][0]["prompt"],
                    "field_type": "yes_no",
                    "answer": "Yes",
                }
            ]
        ),
        encoding="utf-8",
    )
    rc2 = cli_main(
        [
            "qa-answer",
            "--store",
            str(store_path),
            "--batch",
            str(batch_path),
            "--answers",
            str(ans_path),
            "--out",
            str(out_dir),
        ]
    )
    assert rc2 == 0
    ev2 = json.loads((out_dir / "qa_evaluation.json").read_text(encoding="utf-8"))
    assert ev2["counts"]["Ready_To_Submit"] == 1
    assert ev2["questionnaire"] == []
    snaps = json.loads((out_dir / "submitted_qa_snapshots.json").read_text(encoding="utf-8"))
    assert snaps["j100"]["status"] == "Ready_To_Submit"
    assert snaps["j100"]["submitted_qa_snapshot"][0]["answer"] == "Yes"
