from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "evals"))

import vertex_agent_eval as vae  # noqa: E402


class FakeClient:
    """Offline deterministic stand-in for VertexGenAIClient."""

    def __init__(self, *, flaky_claim: bool = False, bad_judge_score: int | None = None, wrong_jd: bool = False):
        self.flaky_claim = flaky_claim
        self.bad_judge_score = bad_judge_score
        self.wrong_jd = wrong_jd
        self.calls: list[dict] = []
        self._claim_toggle = 0

    def generate_json(self, *, model: str, prompt: str, temperature: float = 0.2, max_output_tokens: int = 512):
        self.calls.append({"model": model, "temperature": temperature, "max_output_tokens": max_output_tokens})
        if "LLM-rubric judge evaluating a claim-verification" in prompt:
            score = self.bad_judge_score if self.bad_judge_score is not None else 5
            text = json.dumps(
                {
                    "grounding": score,
                    "numeric_unit_fidelity": score,
                    "exclusion_compliance": score,
                    "overall_score": score,
                    "rationale": "Consistent with deterministic check.",
                }
            )
        elif "LLM-rubric judge evaluating project-to-JD" in prompt:
            score = self.bad_judge_score if self.bad_judge_score is not None else 5
            text = json.dumps(
                {
                    "relevance": score,
                    "rationale_faithfulness": score,
                    "exclusion_compliance": score,
                    "overall_score": score,
                    "rationale": "Top match fits requirements.",
                }
            )
        elif "strict claim-verification auditor" in prompt:
            # Extract ground-truth-free check using the same evidence facts present in prompt.
            marker = "Claimed metric JSON:\n"
            line = prompt.split(marker, 1)[1].splitlines()[0]
            metric = json.loads(line)
            has_excl = bool(vae.find_excluded(json.dumps(metric)))
            file_missing = "evidence_file_exists: false" in prompt
            quote = metric["evidence_quote"]
            content = prompt.split("evidence_file_content:\n", 1)[1].split("\n\nReturn ONLY", 1)[0]
            norm_quote = " ".join(quote.split())
            norm_content = " ".join(content.split())
            quote_present = norm_quote in norm_content
            # Use verify_metric logic only for deciding mock response cleanly on temp snapshot.
            passed = (not has_excl) and (not file_missing) and quote_present
            if passed:
                # Re-check exact number & unit with a simple numeric check via numbers_in.
                from ares_loop.verifier import numbers_in

                nums = numbers_in(norm_quote)
                from decimal import Decimal

                claimed = Decimal(repr(float(metric["value"]))).normalize()
                matched = [(v, p) for v, _, p in nums if v.normalize() == claimed]
                if not matched:
                    passed = False
                elif metric["unit"] == "%" and not any(p for _, p in matched):
                    passed = False
            if self.flaky_claim:
                self._claim_toggle += 1
                if self._claim_toggle % 3 == 0:
                    passed = not passed
            text = json.dumps(
                {
                    "passed": passed,
                    "excluded_detected": has_excl,
                    "reasons": [] if passed else ["check failed"],
                    "confidence": 0.99,
                }
            )
        else:
            # JD matching prompt: pick from labeled order using card skills overlap.
            labels = json.loads((ROOT / "evals" / "jd_relevance_labels.json").read_text(encoding="utf-8"))["labels"]
            cards = vae.load_registry_cards()
            all_ids = [c.project_id for c in cards]
            job_header = prompt.split("Job: ", 1)[1].splitlines()[0]
            relevant: list[str] = []
            for job in vae.load_jobs(ROOT / "data" / "target_jobs.json"):
                if f"{job.company} - {job.title}" in job_header:
                    relevant = list(labels[job.job_id])
                    break
            if self.wrong_jd:
                picked = [pid for pid in all_ids if pid not in relevant][:3]
            else:
                picked = list(relevant)
                for pid in all_ids:
                    if pid not in picked:
                        picked.append(pid)
                picked = picked[:3]
            text = json.dumps(
                {
                    "top3": picked,
                    "rationales": {pid: f"Relevant verified project {pid}." for pid in picked},
                }
            )
        return vae.LLMResponse(
            text=text,
            input_tokens=vae.estimate_tokens(prompt),
            output_tokens=vae.estimate_tokens(text),
            model=model,
            latency_ms=12.5,
        )


def test_pass_at_k_and_pass_hat_k_math():
    assert vae.pass_at_k(3, 0, 3) == 0.0
    assert vae.pass_at_k(3, 1, 3) == 1.0
    assert vae.pass_hat_k(3, 2, 3) == 0.0
    assert vae.pass_hat_k(3, 3, 3) == 1.0
    # Unbiased estimators when n > k.
    assert vae.pass_at_k(4, 2, 2) == pytest.approx(1 - 1 / 6)
    assert vae.pass_hat_k(4, 2, 2) == pytest.approx(1 / 6)


def test_dry_run_limit_and_no_report_overwrite(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
):
    # Exercise the automatic snapshot fallback regardless of clones available in the environment.
    monkeypatch.delenv("ARES_CLONES_DIR", raising=False)
    monkeypatch.setattr(vae, "DEFAULT_CLONES", tmp_path / "no_clones")
    report_path = tmp_path / "vertex_eval_report.json"
    summary_path = tmp_path / "vertex_eval_summary.md"
    code, payload = vae.run_evaluation(
        dry_run=True,
        limit=5,
        k=3,
        report_path=report_path,
        summary_path=summary_path,
    )
    out = capsys.readouterr().out
    assert code == 0
    assert payload["claim_data_source"] == "snapshot_fixture"
    assert payload["plan"]["total_calls"] == 60
    assert payload["within_budget"] is True
    assert "Dry-Run Plan" in out
    assert not report_path.exists()
    assert not summary_path.exists()


def test_dry_run_uses_configured_and_default_local_clones(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
):
    clones = vae.materialize_snapshot_clones(ROOT / "data" / "seed_projects.json", tmp_path / "clones")
    report_path = tmp_path / "report.json"
    summary_path = tmp_path / "summary.md"

    monkeypatch.setattr(vae, "DEFAULT_CLONES", tmp_path / "no_clones")
    monkeypatch.setenv("ARES_CLONES_DIR", str(clones))
    code, payload = vae.run_evaluation(dry_run=True, limit=5, k=3, report_path=report_path, summary_path=summary_path)
    assert code == 0
    assert payload["claim_data_source"] == "local_clones"
    assert payload["plan"]["total_calls"] == 60
    assert "local_clones" in capsys.readouterr().out

    monkeypatch.delenv("ARES_CLONES_DIR")
    monkeypatch.setattr(vae, "DEFAULT_CLONES", clones)
    code, payload = vae.run_evaluation(dry_run=True, limit=5, k=3, report_path=report_path, summary_path=summary_path)
    assert code == 0
    assert payload["claim_data_source"] == "local_clones"
    assert not report_path.exists()
    assert not summary_path.exists()


def test_live_mocked_pass_writes_report_and_summary(tmp_path: Path):
    report_path = tmp_path / "vertex_eval_report.json"
    summary_path = tmp_path / "vertex_eval_summary.md"
    client = FakeClient()
    code, report = vae.run_evaluation(
        limit=6,
        k=3,
        judge_mode="all",
        report_path=report_path,
        summary_path=summary_path,
        request_delay=0.0,
        client=client,
    )
    assert code == 0
    assert report["release_gate"]["passed"] is True
    assert report["claim_verifier"]["sealed_holdout"]["pass_hat_k"] == 1.0
    assert report["jd_matching"]["sealed_holdout"]["top1_pass_hat_k"] == 1.0
    assert report["deterministic_vs_judge"]["trials"] > 0
    assert report_path.is_file()
    assert summary_path.is_file()
    saved = json.loads(report_path.read_text(encoding="utf-8"))
    assert saved["schema"] == "ares-loop.vertex_eval_report.v1"
    assert "PASS" in summary_path.read_text(encoding="utf-8")
    assert len(client.calls) == report["cost"]["calls"]


def test_release_gate_fails_on_low_judge_score(tmp_path: Path):
    client = FakeClient(bad_judge_score=2)
    code, report = vae.run_evaluation(
        limit=5,
        k=3,
        report_path=tmp_path / "r.json",
        summary_path=tmp_path / "s.md",
        request_delay=0.0,
        client=client,
    )
    assert code == 1
    assert report["release_gate"]["passed"] is False
    assert "claim_judge_mean_score" in report["release_gate"]["failed_checks"]
    assert "jd_judge_mean_score" in report["release_gate"]["failed_checks"]


def test_release_gate_fails_on_wrong_jd_ranking(tmp_path: Path):
    client = FakeClient(wrong_jd=True)
    code, report = vae.run_evaluation(
        suite="jd",
        limit=4,
        k=2,
        report_path=tmp_path / "r.json",
        summary_path=tmp_path / "s.md",
        request_delay=0.0,
        client=client,
    )
    assert code == 1
    assert "jd_top1_pass_hat_k" in report["release_gate"]["failed_checks"]
    assert "jd_beats_naive_p3" in report["release_gate"]["failed_checks"]


def test_budget_cap_blocks_run(tmp_path: Path):
    with pytest.raises(vae.BudgetExceededError):
        vae.run_evaluation(
            limit=5,
            k=3,
            max_cost_usd=0.01,
            report_path=tmp_path / "r.json",
            summary_path=tmp_path / "s.md",
            client=FakeClient(),
        )


def test_excluded_term_in_jd_rationale_rejected():
    valid_ids = {c.project_id for c in vae.load_registry_cards()}
    ids = sorted(valid_ids)[:3]
    ok, _top3, _rat, errors = vae.validate_jd_agent_output(
        {"top3": ids, "rationales": {ids[0]: "Used SAS in analytics.", ids[1]: "Good.", ids[2]: "Good."}},
        valid_ids,
    )
    assert not ok
    assert any(e.startswith("excluded_terms:") for e in errors)


def test_snapshot_mode_materializes_valid_fixture_repos(tmp_path: Path):
    snap = vae.materialize_snapshot_clones(ROOT / "data" / "seed_projects.json", tmp_path / "snap")
    cases = vae.build_claim_benchmark(snap)
    seed = json.loads((ROOT / "data" / "seed_projects.json").read_text(encoding="utf-8"))
    expected_metrics = {
        f"{p['project_id']}#{i}:real": m
        for p in seed["projects"]
        for i, m in enumerate(p["metrics"])
    }
    positive_cases = [c for c in cases if c["expected_pass"]]
    assert len(expected_metrics) > 0
    assert len(positive_cases) == len(expected_metrics)
    assert {c["case_id"]: c["metric"] for c in positive_cases} == expected_metrics
    assert all(c["kind"] == "real" for c in positive_cases)
    assert all(not c["expected_pass"] for c in cases if c["kind"] != "real")
    assert any(c["kind"] == "excluded_term" for c in cases)
    # Every real case verifies cleanly against the materialized snapshot files.
    for c in cases:
        if c["expected_pass"]:
            verdict = vae.verify_metric(vae.VerifiedMetric(**c["metric"]), c["repo"])
            assert verdict.passed, f"{c['case_id']} failed: {verdict.reasons}"


class _FlakyThrottleClient:
    def __init__(self, errors: list[Exception]):
        self.errors = list(errors)
        self.attempts = 0

    def generate_json(self, *, model: str, prompt: str, temperature: float = 0.2, max_output_tokens: int = 512):
        self.attempts += 1
        if self.errors:
            raise self.errors.pop(0)
        return vae.LLMResponse(text='{"ok": true}', input_tokens=10, output_tokens=5, model=model)


def test_retry_backoff_handles_429_and_503_with_pacing(capsys: pytest.CaptureFixture[str]):
    sleeps: list[float] = []
    inner = _FlakyThrottleClient(
        [
            RuntimeError("429 RESOURCE_EXHAUSTED: quota exceeded"),
            RuntimeError("503 Service Unavailable"),
        ]
    )
    client = vae.RetryingClient(
        inner,
        request_delay=1.5,
        max_retries=6,
        base_delay=4.0,
        max_delay=60.0,
        sleep_fn=sleeps.append,
        jitter_fn=lambda lo, hi: 0.5,
    )
    r1 = client.generate_json(model="gemini-3-flash-preview", prompt="p1")
    r2 = client.generate_json(model="gemini-2.5-flash", prompt="p2")
    assert r1.text == '{"ok": true}'
    assert r2.text == '{"ok": true}'
    assert inner.attempts == 4
    assert client.retry_count == 2
    # First call has no pre-delay; retries sleep 4.5s then 8.5s; second call paces by 1.5s.
    assert sleeps == [4.5, 8.5, 1.5]
    err = capsys.readouterr().err
    assert "[retry 1/6] 429 RESOURCE_EXHAUSTED" in err
    assert "[retry 2/6] 503 UNAVAILABLE" in err


def test_retry_exhausts_six_retries_and_caps_at_60s():
    sleeps: list[float] = []
    inner = _FlakyThrottleClient([RuntimeError("429 RESOURCE_EXHAUSTED")] * 7)
    client = vae.RetryingClient(
        inner,
        request_delay=0.0,
        max_retries=6,
        base_delay=4.0,
        max_delay=60.0,
        sleep_fn=sleeps.append,
        jitter_fn=lambda lo, hi: hi,
    )
    with pytest.raises(RuntimeError, match="429"):
        client.generate_json(model="gemini-3-flash-preview", prompt="p")
    assert inner.attempts == 7
    assert sleeps == [5.0, 10.0, 20.0, 40.0, 60.0, 60.0]


def test_non_retryable_error_fails_immediately():
    sleeps: list[float] = []
    inner = _FlakyThrottleClient([ValueError("400 INVALID_ARGUMENT")])
    client = vae.RetryingClient(inner, request_delay=0.0, sleep_fn=sleeps.append)
    with pytest.raises(ValueError, match="INVALID_ARGUMENT"):
        client.generate_json(model="gemini-3-flash-preview", prompt="p")
    assert inner.attempts == 1
    assert sleeps == []


def test_cli_agent_model_alias_and_gemini_25_flash_pricing():
    args = vae.build_parser().parse_args(
        ["--agent-model", "gemini-2.5-flash", "--judge-model", "gemini-2.5-flash", "--location", "us-central1"]
    )
    assert args.model == "gemini-2.5-flash"
    assert args.judge_model == "gemini-2.5-flash"
    assert args.location == "us-central1"
    assert args.request_delay == 1.5
    assert vae.estimate_cost_usd("gemini-2.5-flash", 1_000_000, 1_000_000) == pytest.approx(2.80)


def test_build_thinking_config_selects_level_or_budget():
    class FakeLevel:
        MINIMAL = "MINIMAL"

    class FakeThinkingConfig:
        model_fields = {"thinking_level": None, "thinking_budget": None}

        def __init__(self, **kwargs):
            self.kwargs = kwargs

    class FakeTypes:
        ThinkingLevel = FakeLevel
        ThinkingConfig = FakeThinkingConfig

    cfg_g3 = vae.build_thinking_config("gemini-3-flash-preview", FakeTypes)
    assert cfg_g3 is not None and cfg_g3.kwargs == {"thinking_level": "MINIMAL"}
    cfg_g25 = vae.build_thinking_config("gemini-2.5-flash", FakeTypes)
    assert cfg_g25 is not None and cfg_g25.kwargs == {"thinking_budget": 0}


def test_parse_failure_logs_finish_reason_and_raw_preview(tmp_path: Path):
    long_truncated = '{"passed": tr' + ("x" * 250)

    class TruncatingClient:
        def __init__(self):
            self.max_output_tokens_seen: list[int] = []

        def generate_json(self, *, model: str, prompt: str, temperature: float = 0.2, max_output_tokens: int = 512):
            self.max_output_tokens_seen.append(max_output_tokens)
            return vae.LLMResponse(
                text=long_truncated,
                input_tokens=50,
                output_tokens=max_output_tokens,
                model=model,
                finish_reason="MAX_TOKENS",
                thoughts_tokens=1900,
            )

    client = TruncatingClient()
    code, report = vae.run_evaluation(
        suite="claims",
        limit=1,
        k=1,
        request_delay=0.0,
        report_path=tmp_path / "r.json",
        summary_path=tmp_path / "s.md",
        client=client,
    )
    assert code == 1
    assert all(tok == 2048 for tok in client.max_output_tokens_seen)
    detail = report["claim_verifier"]["cases"][0]["trial_details"][0]
    assert detail["schema_valid"] is False
    assert detail["agent_finish_reason"] == "MAX_TOKENS"
    assert detail["agent_thoughts_tokens"] == 1900
    assert detail["agent_raw_preview"] == long_truncated[:200]
    assert detail["judge_finish_reason"] == "MAX_TOKENS"
    assert detail["judge_thoughts_tokens"] == 1900
    assert detail["judge_raw_preview"] == long_truncated[:200]
