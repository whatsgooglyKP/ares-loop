"""Tests for the ask-once verified Q&A store and bypass-and-notate batch evaluator."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ares_loop.cli import main as cli_main
from ares_loop.qa_store import (
    YES_NO_OPTIONS,
    VerifiedQAStore,
    apply_user_answers,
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
        "Paused_Needs_Input": 2,
        "Skipped_Not_Qualified": 1,
    }
    by_id = {r.job_id: r for r in result.roles}
    assert by_id["j001"].status == "Ready_To_Submit"
    assert by_id["j001"].resolved_answers["Are you legally authorized to work in the United States?"] == "Yes"
    assert by_id["j002"].status == "Skipped_Not_Qualified"
    assert "references" in by_id["j002"].skip_reasons[0].lower()
    assert by_id["j003"].status == "Paused_Needs_Input"
    assert by_id["j004"].status == "Paused_Needs_Input"

    # Deduplicated end-of-batch questionnaire: non-compete unblocks 2 roles and comes first
    assert len(result.questionnaire) == 2
    first_q = result.questionnaire[0]
    assert first_q["unblocks_count"] == 2
    assert set(first_q["unblocks_job_ids"]) == {"j003", "j004"}
    assert first_q["field_type"] == "yes_no"
    assert first_q["ui_control"] == "dropdown"
    assert first_q["options"] == ["Yes", "No"]

    # Scout exclusion signal emitted for RefCorp's references requirement
    assert len(result.scout_exclusions) == 1
    assert result.scout_exclusions[0]["question_key"] == "references_required"
    assert result.scout_exclusions[0]["affected_job_ids"] == ["j002"]

    # HTML questionnaire renders real <select> Yes/No dropdowns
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
        "Paused_Needs_Input": 0,
        "Skipped_Not_Qualified": 1,
    }
    assert updated.questionnaire == []
    by_id = {r.job_id: r for r in updated.roles}
    assert by_id["j010"].status == "Ready_To_Submit"
    assert by_id["j010"].resolved_answers["Are you bound by a non-compete agreement?"] == "No"
    assert by_id["j011"].status == "Skipped_Not_Qualified"

    # Reload from disk to prove persistence (ask-once guarantee)
    reloaded = VerifiedQAStore.load(store_path)
    second_pass = evaluate_batch(reloaded, batch)
    assert second_pass.counts == updated.counts
    assert second_pass.questionnaire == []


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
