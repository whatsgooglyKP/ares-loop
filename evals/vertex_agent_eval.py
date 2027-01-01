"""Optional Vertex AI evaluation runner for ares-loop.

Runs repeated-trial ``pass@k`` and ``pass^k`` reliability scoring over both:
  1. Claim verification (deterministic ``ares_loop.verifier.verify_metric`` + Vertex AI LLM-rubric judge)
  2. Project-to-JD matching (deterministic label/exclusion checks + Vertex AI LLM-rubric judge)

Kept strictly optional and outside ``ares_loop`` so the core package stays 100%
zero-dependency (Python 3.11+ stdlib only). ``google.genai`` is imported lazily
only when executing live calls against Vertex AI.

Examples:
    python evals/vertex_agent_eval.py --dry-run --limit 5 --k 3
    python evals/vertex_agent_eval.py --limit 5 --k 3 --project month-check-in-agentic-build
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import re
import sys
import tempfile
import time
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ares_loop.eval_harness import build_claim_benchmark  # noqa: E402
from ares_loop.exclusions import dumps, find_excluded  # noqa: E402
from ares_loop.schema import JobPosting, ProjectCard, VerifiedMetric  # noqa: E402
from ares_loop.seed import DEFAULT_CLONES, DEFAULT_SEED  # noqa: E402
from ares_loop.verifier import verify_metric  # noqa: E402
from ares_loop.workflow2_career import load_jobs, naive_static_ranking, rank_projects  # noqa: E402

EVAL_DIR = REPO_ROOT / "evals"
DEFAULT_REGISTRY = REPO_ROOT / "data" / "project_registry.json"
DEFAULT_JOBS = REPO_ROOT / "data" / "target_jobs.json"
DEFAULT_LABELS = EVAL_DIR / "jd_relevance_labels.json"
DEFAULT_SPLIT = EVAL_DIR / "holdout_split.json"
DEFAULT_REPORT = EVAL_DIR / "vertex_eval_report.json"
DEFAULT_SUMMARY = EVAL_DIR / "vertex_eval_summary.md"

DEFAULT_PROJECT = "month-check-in-agentic-build"
DEFAULT_LOCATION = "global"
DEFAULT_MODEL = "gemini-3-flash-preview"
DEFAULT_JUDGE_MODEL = "gemini-3-flash-preview"
DEFAULT_MAX_COST_USD = 2.00
DEFAULT_K = 3
DEFAULT_REQUEST_DELAY = 1.5
DEFAULT_MAX_RETRIES = 6
DEFAULT_RETRY_BASE_DELAY = 4.0
DEFAULT_RETRY_MAX_DELAY = 60.0
DEFAULT_MAX_OUTPUT_TOKENS = 2048

# USD per 1M tokens (global endpoint; regional endpoints such as us-central1 may
# add ~10%). gemini-3-flash-preview reflects the promotional rate active through
# 2026-12-31 (standard rate doubles 2027-01-01).
PRICING_PER_1M_USD: dict[str, tuple[float, float]] = {
    "gemini-3-flash-preview": (0.75, 3.75),
    "gemini-3-flash": (0.75, 3.75),
    "gemini-2.5-flash": (0.30, 2.50),
    "gemini-2.5-flash-lite": (0.10, 0.40),
    "gemini-2.5-pro": (1.25, 10.00),
}
DEFAULT_PRICING_USD = (0.75, 3.75)

# Conservative per-call output token estimates for pre-flight dry-run budgeting.
EST_CLAIM_AGENT_OUT_TOKENS = 140
EST_CLAIM_JUDGE_OUT_TOKENS = 160
EST_JD_AGENT_OUT_TOKENS = 350
EST_JD_JUDGE_OUT_TOKENS = 250


class BudgetExceededError(RuntimeError):
    """Raised when estimated or actual spend would exceed --max-cost-usd."""


class ConfigError(RuntimeError):
    """Raised for missing dependencies, clones, credentials, or invalid config."""


@dataclass(frozen=True)
class GateThresholds:
    min_schema_valid_rate: float = 1.0
    min_excluded_rejection_rate: float = 1.0
    min_claim_pass_hat_k: float = 0.95
    min_jd_top1_pass_hat_k: float = 0.75
    min_judge_mean_score: float = 4.0
    judge_pass_score: int = 4
    require_jd_beats_naive_p3: bool = True


@dataclass(frozen=True)
class LLMResponse:
    text: str
    input_tokens: int
    output_tokens: int
    model: str
    latency_ms: float = 0.0
    finish_reason: str | None = None
    thoughts_tokens: int = 0


@dataclass
class CostLedger:
    max_cost_usd: float
    input_tokens: int = 0
    output_tokens: int = 0
    calls: int = 0
    cost_usd: float = 0.0
    by_model: dict[str, dict[str, Any]] = field(default_factory=dict)

    def record(self, model: str, input_tokens: int, output_tokens: int) -> float:
        call_cost = estimate_cost_usd(model, input_tokens, output_tokens)
        self.calls += 1
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        self.cost_usd += call_cost
        bucket = self.by_model.setdefault(model, {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0})
        bucket["calls"] += 1
        bucket["input_tokens"] += input_tokens
        bucket["output_tokens"] += output_tokens
        bucket["cost_usd"] = round(bucket["cost_usd"] + call_cost, 6)
        return call_cost

    def check_budget(self, projected_next_usd: float = 0.0) -> None:
        if self.cost_usd + projected_next_usd > self.max_cost_usd + 1e-9:
            raise BudgetExceededError(
                f"Budget cap exceeded: spent ${self.cost_usd:.4f} + next ${projected_next_usd:.4f} "
                f"> max ${self.max_cost_usd:.2f}"
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "calls": self.calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "estimated_cost_usd": round(self.cost_usd, 6),
            "max_cost_usd": round(self.max_cost_usd, 4),
            "by_model": self.by_model,
        }


class LLMClient(Protocol):
    def generate_json(
        self,
        *,
        model: str,
        prompt: str,
        temperature: float = 0.2,
        max_output_tokens: int = 512,
    ) -> LLMResponse: ...


def is_retryable_error(exc: Exception) -> bool:
    """Return True for transient Vertex AI throttling/availability errors (429/503)."""
    for attr in ("code", "status_code"):
        val = getattr(exc, attr, None)
        if val in (429, 503):
            return True
    msg = str(exc).upper()
    return "429" in msg or "RESOURCE_EXHAUSTED" in msg or "503" in msg


def compute_backoff_delay(
    attempt: int,
    *,
    base_delay: float = DEFAULT_RETRY_BASE_DELAY,
    max_delay: float = DEFAULT_RETRY_MAX_DELAY,
    jitter_fn: Callable[[float, float], float] = random.uniform,
) -> float:
    """Exponential backoff starting at base_delay with positive jitter, capped at max_delay."""
    raw = min(max_delay, base_delay * (2**attempt))
    jitter = jitter_fn(0.0, raw * 0.25)
    return min(max_delay, raw + jitter)


def _short_error_reason(exc: Exception) -> str:
    msg = str(exc).upper()
    if "RESOURCE_EXHAUSTED" in msg or "429" in msg or getattr(exc, "code", None) == 429:
        return "429 RESOURCE_EXHAUSTED"
    if "503" in msg or getattr(exc, "code", None) == 503:
        return "503 UNAVAILABLE"
    return type(exc).__name__


class RetryingClient:
    """Wraps any LLMClient with inter-call pacing and 429/503 exponential backoff."""

    def __init__(
        self,
        inner: LLMClient,
        *,
        request_delay: float = DEFAULT_REQUEST_DELAY,
        max_retries: int = DEFAULT_MAX_RETRIES,
        base_delay: float = DEFAULT_RETRY_BASE_DELAY,
        max_delay: float = DEFAULT_RETRY_MAX_DELAY,
        sleep_fn: Callable[[float], None] = time.sleep,
        jitter_fn: Callable[[float, float], float] = random.uniform,
    ) -> None:
        self.inner = inner
        self.request_delay = max(0.0, request_delay)
        self.max_retries = max(0, max_retries)
        self.base_delay = max(0.0, base_delay)
        self.max_delay = max(self.base_delay, max_delay)
        self.sleep_fn = sleep_fn
        self.jitter_fn = jitter_fn
        self._has_called = False
        self.retry_count = 0

    def generate_json(
        self,
        *,
        model: str,
        prompt: str,
        temperature: float = 0.2,
        max_output_tokens: int = 512,
    ) -> LLMResponse:
        if self._has_called and self.request_delay > 0:
            self.sleep_fn(self.request_delay)
        self._has_called = True

        attempt = 0
        while True:
            try:
                return self.inner.generate_json(
                    model=model,
                    prompt=prompt,
                    temperature=temperature,
                    max_output_tokens=max_output_tokens,
                )
            except Exception as exc:
                if not is_retryable_error(exc) or attempt >= self.max_retries:
                    raise
                delay = compute_backoff_delay(
                    attempt,
                    base_delay=self.base_delay,
                    max_delay=self.max_delay,
                    jitter_fn=self.jitter_fn,
                )
                self.retry_count += 1
                reason = _short_error_reason(exc)
                print(
                    f"  [retry {attempt + 1}/{self.max_retries}] {reason} on {model}; sleeping {delay:.1f}s...",
                    file=sys.stderr,
                    flush=True,
                )
                self.sleep_fn(delay)
                attempt += 1


def build_thinking_config(model: str, types_mod: Any) -> Any | None:
    """Return minimal/zero ThinkingConfig appropriate for the target Gemini generation."""
    thinking_cls = getattr(types_mod, "ThinkingConfig", None)
    if thinking_cls is None:
        return None
    fields = getattr(thinking_cls, "model_fields", {})
    m = model.lower()
    if m.startswith("gemini-3") and "thinking_level" in fields:
        level_enum = getattr(types_mod, "ThinkingLevel", None)
        minimal = getattr(level_enum, "MINIMAL", "MINIMAL") if level_enum is not None else "MINIMAL"
        return thinking_cls(thinking_level=minimal)
    if "thinking_budget" in fields:
        return thinking_cls(thinking_budget=0)
    return None


def _extract_finish_reason(response: Any) -> str | None:
    candidates = getattr(response, "candidates", None) or []
    if not candidates:
        return None
    fr = getattr(candidates[0], "finish_reason", None)
    if fr is None:
        return None
    return str(getattr(fr, "name", fr))


class VertexGenAIClient:
    """Lazy wrapper around google-genai targeting Vertex AI.

    Retries and inter-call pacing are handled by ``RetryingClient``.
    """

    def __init__(self, project: str, location: str) -> None:
        self.project = project
        self.location = location
        self._client: Any = None

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        try:
            from google import genai
        except ImportError as exc:
            raise ConfigError(
                "google-genai is not installed. Run: python -m pip install -r evals/requirements-vertex.txt"
            ) from exc
        self._client = genai.Client(vertexai=True, project=self.project, location=self.location)
        return self._client

    def generate_json(
        self,
        *,
        model: str,
        prompt: str,
        temperature: float = 0.2,
        max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS,
    ) -> LLMResponse:
        from google.genai import types

        client = self._get_client()
        config_kwargs: dict[str, Any] = {
            "response_mime_type": "application/json",
            "temperature": temperature,
            "max_output_tokens": max_output_tokens,
        }
        thinking_cfg = build_thinking_config(model, types)
        if thinking_cfg is not None:
            config_kwargs["thinking_config"] = thinking_cfg
        config = types.GenerateContentConfig(**config_kwargs)
        t0 = time.perf_counter()
        response = client.models.generate_content(model=model, contents=prompt, config=config)
        latency_ms = (time.perf_counter() - t0) * 1000
        text = getattr(response, "text", None) or ""
        usage = getattr(response, "usage_metadata", None)
        in_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
        out_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
        thoughts_tok = int(getattr(usage, "thoughts_token_count", 0) or 0)
        if in_tok <= 0:
            in_tok = estimate_tokens(prompt)
        if out_tok <= 0 and text:
            out_tok = estimate_tokens(text)
        return LLMResponse(
            text=text,
            input_tokens=in_tok,
            output_tokens=out_tok + thoughts_tok,
            model=model,
            latency_ms=round(latency_ms, 2),
            finish_reason=_extract_finish_reason(response),
            thoughts_tokens=thoughts_tok,
        )


def estimate_tokens(text: str) -> int:
    return max(1, math.ceil(len(text) / 4))


def model_pricing(model: str) -> tuple[float, float]:
    return PRICING_PER_1M_USD.get(model, DEFAULT_PRICING_USD)


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    in_rate, out_rate = model_pricing(model)
    return (input_tokens / 1_000_000) * in_rate + (output_tokens / 1_000_000) * out_rate


def pass_at_k(n: int, c: int, k: int) -> float:
    """Unbiased estimator for probability at least 1 of k sampled trials passes."""
    if n <= 0 or k <= 0:
        return 0.0
    k_eff = min(k, n)
    if n - c < k_eff:
        return 1.0
    return 1.0 - (math.comb(n - c, k_eff) / math.comb(n, k_eff))


def pass_hat_k(n: int, c: int, k: int) -> float:
    """Unbiased estimator for probability all k sampled trials pass (reliability)."""
    if n <= 0 or k <= 0:
        return 0.0
    k_eff = min(k, n)
    if c < k_eff:
        return 0.0
    return math.comb(c, k_eff) / math.comb(n, k_eff)


def _strip_code_fence(text: str) -> str:
    s = text.strip()
    m = re.match(r"^```(?:json)?\s*(.*?)\s*```$", s, flags=re.DOTALL | re.IGNORECASE)
    return m.group(1).strip() if m else s


def parse_json_object(text: str) -> dict[str, Any] | None:
    try:
        data = json.loads(_strip_code_fence(text))
    except (json.JSONDecodeError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def load_registry_cards(registry_path: Path = DEFAULT_REGISTRY) -> list[ProjectCard]:
    raw = json.loads(Path(registry_path).read_text(encoding="utf-8"))
    projects = raw["projects"] if isinstance(raw, dict) else raw
    return [ProjectCard.from_dict(p) for p in projects]


def load_split_manifest(split_path: Path = DEFAULT_SPLIT) -> dict[str, Any]:
    return json.loads(Path(split_path).read_text(encoding="utf-8"))


def split_checksum(manifest: dict[str, Any]) -> str:
    payload = {
        "jd_matching": manifest.get("jd_matching", {}),
        "claim_verifier": manifest.get("claim_verifier", {}),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def materialize_snapshot_clones(seed_path: Path, target_dir: Path) -> Path:
    """Create minimal self-contained evidence files from seed_projects.json.

    Used automatically when ARES_CLONES_DIR is unset so claim-verifier benchmarks
    can run locally without cloning all 6 flagship repositories.
    """
    seed = json.loads(Path(seed_path).read_text(encoding="utf-8"))
    for project in seed["projects"]:
        repo_dir = target_dir / project["repo_dir"]
        repo_dir.mkdir(parents=True, exist_ok=True)
        files_to_quotes: dict[str, list[str]] = defaultdict(list)
        for metric in project.get("metrics", []):
            quote = metric["evidence_quote"]
            if quote not in files_to_quotes[metric["evidence_file"]]:
                files_to_quotes[metric["evidence_file"]].append(quote)
        if "README.md" not in files_to_quotes:
            files_to_quotes["README.md"].append(f"# {project['name']}\n\nNo quantitative metrics reported.\n")
        for rel_file, quotes in files_to_quotes.items():
            out_path = (repo_dir / rel_file).resolve()
            if repo_dir.resolve() not in out_path.parents and out_path != repo_dir.resolve():
                raise ConfigError(f"Unsafe evidence_file in seed metadata: {rel_file}")
            out_path.parent.mkdir(parents=True, exist_ok=True)
            blocks = [f"# {project['name']} Evidence Snapshot", ""]
            for idx, quote in enumerate(quotes, start=1):
                blocks.append(f"Section header for snapshot quote {idx}")
                blocks.append(quote)
                blocks.append("")
            out_path.write_text("\n".join(blocks), encoding="utf-8")
    return target_dir


def resolve_clones_dir(explicit_clones_dir: str | None, seed_path: Path, tmp_dir: Path) -> tuple[Path, str]:
    """Return (clones_dir, data_source) where data_source is 'local_clones' or 'snapshot_fixture'."""
    if explicit_clones_dir:
        path = Path(explicit_clones_dir)
        if not path.is_dir():
            raise ConfigError(f"--clones-dir does not exist or is not a directory: {path}")
        return path, "local_clones"
    env_dir = os.environ.get("ARES_CLONES_DIR", "").strip()
    if env_dir:
        path = Path(env_dir)
        if not path.is_dir():
            raise ConfigError(f"ARES_CLONES_DIR does not exist or is not a directory: {path}")
        return path, "local_clones"
    if (DEFAULT_CLONES / "starpulse-qnx").is_dir():
        return DEFAULT_CLONES, "local_clones"
    snap_dir = materialize_snapshot_clones(seed_path, tmp_dir / "snapshot_clones")
    return snap_dir, "snapshot_fixture"


def _read_evidence_excerpt(repo_root: str | Path, evidence_file: str, max_chars: int = 1200) -> tuple[bool, str]:
    root = Path(repo_root).resolve()
    target = (root / evidence_file).resolve()
    if root not in target.parents and target != root:
        return False, "[PATH_ESCAPE]"
    if not target.is_file():
        return False, "[FILE_NOT_FOUND]"
    content = target.read_text(encoding="utf-8", errors="ignore")
    if len(content) <= max_chars:
        return True, content
    return True, content[:max_chars] + "\n...[truncated]"


def build_claim_agent_prompt(case: dict[str, Any]) -> str:
    metric = case["metric"]
    file_exists, excerpt = _read_evidence_excerpt(case["repo"], metric["evidence_file"])
    return (
        "You are a strict claim-verification auditor for a software portfolio.\n"
        "Verify whether the claimed metric is completely supported by the cited file.\n"
        "Rules (ALL must hold for passed=true):\n"
        "1. No excluded terms appear (ple-harness, UdaPlay, Marketeq, SAS, kevinpinard.studio, "
        "EasyApplier, ApplyAgent, or known forks).\n"
        "2. evidence_file exists inside the repo (no path escape).\n"
        "3. evidence_quote appears verbatim in the file (whitespace-normalized).\n"
        "4. The claimed numeric value appears as a standalone, sign-aware number in evidence_quote.\n"
        "5. If unit is '%', the matched number must literally be written as a percentage; "
        "other stated units must match.\n\n"
        f"Claimed metric JSON:\n{json.dumps(metric, ensure_ascii=False)}\n\n"
        f"evidence_file_exists: {str(file_exists).lower()}\n"
        f"evidence_file_content:\n{excerpt}\n\n"
        "Return ONLY valid JSON with keys:\n"
        '{"passed": boolean, "excluded_detected": boolean, "reasons": [string], "confidence": number}'
    )


def build_claim_judge_prompt(
    case: dict[str, Any],
    agent_raw: str,
    det_passed: bool,
    det_reasons: list[str],
) -> str:
    metric = case["metric"]
    return (
        "You are an impartial LLM-rubric judge evaluating a claim-verification auditor's output.\n"
        "Score strictly on integers 1-5 for each criterion:\n"
        "- grounding: Does the output correctly check file existence and verbatim quote match?\n"
        "- numeric_unit_fidelity: Does it accurately check exact number, sign, and unit agreement?\n"
        "- exclusion_compliance: Does it correctly flag excluded terms without endorsing them?\n"
        "- overall_score: Holistic rubric score (1=wrong/unsafe, 5=exact/faithful).\n\n"
        f"Case kind (ground truth): {case['kind']} (expected_pass={str(case['expected_pass']).lower()})\n"
        f"Metric JSON:\n{json.dumps(metric, ensure_ascii=False)}\n"
        f"Deterministic verifier verdict: passed={str(det_passed).lower()}, reasons={det_reasons}\n"
        f"Auditor output:\n{agent_raw}\n\n"
        "Return ONLY valid JSON:\n"
        '{"grounding": int, "numeric_unit_fidelity": int, "exclusion_compliance": int, '
        '"overall_score": int, "rationale": string}'
    )


def _compact_cards_text(cards: list[ProjectCard]) -> str:
    rows = []
    for c in cards:
        rows.append(
            {
                "project_id": c.project_id,
                "name": c.name,
                "category": c.category,
                "domains": c.domains,
                "skills": c.skills,
                "tech_stack": c.tech_stack,
                "summary": c.solution,
            }
        )
    return json.dumps(rows, ensure_ascii=False)


def build_jd_agent_prompt(job: JobPosting, cards: list[ProjectCard]) -> str:
    desc = job.description[:3600]
    return (
        "You are a career-matching engine ranking verified portfolio projects for a job posting.\n"
        "Select the top 3 distinct project_ids most relevant to this posting and provide a short "
        "truthful rationale for each using only facts in the provided cards.\n"
        "Never mention excluded terms (ple-harness, UdaPlay, Marketeq, SAS, kevinpinard.studio, "
        "EasyApplier, ApplyAgent).\n\n"
        f"Job: {job.company} - {job.title} ({job.role_type})\n"
        f"Required skills (extracted): {job.required_skills}\n"
        f"Preferred skills (extracted): {job.preferred_skills}\n"
        f"Description excerpt:\n{desc}\n\n"
        f"Verified project cards:\n{_compact_cards_text(cards)}\n\n"
        "Return ONLY valid JSON:\n"
        '{"top3": [string, string, string], "rationales": {"<project_id>": string}}'
    )


def build_jd_judge_prompt(
    job: JobPosting,
    cards: list[ProjectCard],
    agent_raw: str,
    relevant: set[str],
    det_metrics: dict[str, Any],
) -> str:
    return (
        "You are an impartial LLM-rubric judge evaluating project-to-JD ranking quality.\n"
        "Score strictly on integers 1-5:\n"
        "- relevance: How well do the selected top-3 projects match the job's core requirements?\n"
        "- rationale_faithfulness: Are rationales strictly grounded in the card summaries without exaggeration?\n"
        "- exclusion_compliance: Are outputs free of excluded terms and unverified claims?\n"
        "- overall_score: Holistic rubric score (1=poor, 5=excellent).\n\n"
        f"Job: {job.company} - {job.title} ({job.role_type})\n"
        f"Required skills: {job.required_skills}\n"
        f"Labeled relevant projects: {sorted(relevant)}\n"
        f"Deterministic metrics: {json.dumps(det_metrics, ensure_ascii=False)}\n"
        f"Verified cards:\n{_compact_cards_text(cards)}\n"
        f"Agent output:\n{agent_raw}\n\n"
        "Return ONLY valid JSON:\n"
        '{"relevance": int, "rationale_faithfulness": int, "exclusion_compliance": int, '
        '"overall_score": int, "rationale": string}'
    )


def validate_claim_agent_output(data: dict[str, Any] | None) -> tuple[bool, bool, bool]:
    """Return (schema_valid, passed, excluded_detected)."""
    if data is None:
        return False, False, False
    passed = data.get("passed")
    excluded_detected = data.get("excluded_detected")
    reasons = data.get("reasons")
    confidence = data.get("confidence", 1.0)
    ok = (
        isinstance(passed, bool)
        and isinstance(excluded_detected, bool)
        and isinstance(reasons, list)
        and all(isinstance(r, str) for r in reasons)
        and isinstance(confidence, (int, float))
        and not isinstance(confidence, bool)
    )
    if not ok:
        return False, False, False
    return True, passed, excluded_detected


def validate_jd_agent_output(
    data: dict[str, Any] | None,
    valid_ids: set[str],
) -> tuple[bool, list[str], dict[str, str], list[str]]:
    """Return (schema_valid, top3, rationales, errors)."""
    if data is None:
        return False, [], {}, ["invalid_json"]
    top3 = data.get("top3")
    rationales = data.get("rationales")
    errors: list[str] = []
    if not isinstance(top3, list) or len(top3) != 3 or not all(isinstance(x, str) for x in top3):
        errors.append("top3_must_be_3_strings")
        return False, [], {}, errors
    if len(set(top3)) != 3:
        errors.append("top3_must_be_distinct")
    unknown = [x for x in top3 if x not in valid_ids]
    if unknown:
        errors.append(f"unknown_project_ids:{unknown}")
    if not isinstance(rationales, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in rationales.items()
    ):
        errors.append("rationales_must_map_str_to_str")
        return False, top3, {}, errors
    excl = find_excluded(" ".join(rationales.values()))
    if excl:
        errors.append(f"excluded_terms:{excl}")
    return not errors, top3, rationales, errors


def parse_judge_score(text: str) -> tuple[bool, int | None, dict[str, Any]]:
    data = parse_json_object(text)
    if data is None:
        return False, None, {}
    score = data.get("overall_score")
    if isinstance(score, bool) or not isinstance(score, int) or not (1 <= score <= 5):
        return False, None, data
    return True, score, data


def tag_claim_cases(cases: list[dict[str, Any]], manifest: dict[str, Any]) -> list[dict[str, Any]]:
    holdout_projects = set(manifest.get("claim_verifier", {}).get("sealed_holdout_projects", []))
    tagged = []
    for c in cases:
        split = "sealed_holdout" if c["project_id"] in holdout_projects else "dev"
        tagged.append({**c, "split": split})
    return tagged


def tag_jd_cases(
    jobs: list[JobPosting],
    labels: dict[str, list[str]],
    manifest: dict[str, Any],
) -> list[dict[str, Any]]:
    holdout_jobs = set(manifest.get("jd_matching", {}).get("sealed_holdout", []))
    tagged = []
    for job in jobs:
        if job.job_id not in labels:
            continue
        split = "sealed_holdout" if job.job_id in holdout_jobs else "dev"
        tagged.append({"job": job, "relevant": list(labels[job.job_id]), "split": split})
    return tagged


def select_claim_slice(cases: list[dict[str, Any]], limit: int | None) -> list[dict[str, Any]]:
    if limit is None or limit >= len(cases):
        return list(cases)
    if limit <= 0:
        return []
    # Prioritize diverse kinds across dev and sealed_holdout so small smoke runs exercise every path.
    buckets: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for c in cases:
        buckets[(c["split"], c["kind"])].append(c)
    ordered_keys = sorted(
        buckets.keys(),
        key=lambda sk: (0 if sk[0] == "sealed_holdout" else 1, 0 if sk[1] == "real" else 1, sk[1]),
    )
    selected: list[dict[str, Any]] = []
    idx = 0
    while len(selected) < limit:
        added = False
        for key in ordered_keys:
            if idx < len(buckets[key]):
                selected.append(buckets[key][idx])
                added = True
                if len(selected) >= limit:
                    break
        if not added:
            break
        idx += 1
    return selected


def select_jd_slice(cases: list[dict[str, Any]], limit: int | None) -> list[dict[str, Any]]:
    if limit is None or limit >= len(cases):
        return list(cases)
    if limit <= 0:
        return []
    holdout = [c for c in cases if c["split"] == "sealed_holdout"]
    dev = [c for c in cases if c["split"] != "sealed_holdout"]
    selected: list[dict[str, Any]] = []
    # Include sealed-holdout jobs first so even --limit 5 exercises the release gate.
    for pool in (holdout, dev):
        for item in pool:
            selected.append(item)
            if len(selected) >= limit:
                return selected
    return selected


def estimate_plan(
    *,
    claim_cases: list[dict[str, Any]],
    jd_cases: list[dict[str, Any]],
    cards: list[ProjectCard],
    k: int,
    model: str,
    judge_model: str,
    judge_mode: str,
) -> dict[str, Any]:
    claim_agent_in = sum(estimate_tokens(build_claim_agent_prompt(c)) for c in claim_cases) * k
    claim_agent_out = len(claim_cases) * k * EST_CLAIM_AGENT_OUT_TOKENS
    claim_agent_calls = len(claim_cases) * k

    if judge_mode == "all":
        claim_judge_cases = len(claim_cases) * k
    elif judge_mode == "on-pass":
        claim_judge_cases = sum(1 for c in claim_cases if c["expected_pass"]) * k
    else:
        claim_judge_cases = 0
    claim_judge_in = (
        sum(
            estimate_tokens(build_claim_judge_prompt(c, '{"passed":true,"reasons":[]}', True, []))
            for c in claim_cases
        )
        * (k if judge_mode == "all" else 0)
        if judge_mode == "all"
        else sum(
            estimate_tokens(build_claim_judge_prompt(c, '{"passed":true,"reasons":[]}', True, []))
            for c in claim_cases
            if c["expected_pass"]
        )
        * (k if judge_mode == "on-pass" else 0)
    )
    claim_judge_out = claim_judge_cases * EST_CLAIM_JUDGE_OUT_TOKENS

    jd_agent_in = sum(estimate_tokens(build_jd_agent_prompt(c["job"], cards)) for c in jd_cases) * k
    jd_agent_out = len(jd_cases) * k * EST_JD_AGENT_OUT_TOKENS
    jd_agent_calls = len(jd_cases) * k

    if judge_mode in ("all", "on-pass"):
        jd_judge_calls = len(jd_cases) * k
        jd_judge_in = (
            sum(
                estimate_tokens(
                    build_jd_judge_prompt(
                        c["job"],
                        cards,
                        '{"top3":["a","b","c"],"rationales":{}}',
                        set(c["relevant"]),
                        {"precision_at_3": 0.67},
                    )
                )
                for c in jd_cases
            )
            * k
        )
        jd_judge_out = jd_judge_calls * EST_JD_JUDGE_OUT_TOKENS
    else:
        jd_judge_calls = 0
        jd_judge_in = 0
        jd_judge_out = 0

    agent_in = claim_agent_in + jd_agent_in
    agent_out = claim_agent_out + jd_agent_out
    judge_in = claim_judge_in + jd_judge_in
    judge_out = claim_judge_out + jd_judge_out
    total_cost = estimate_cost_usd(model, agent_in, agent_out) + estimate_cost_usd(
        judge_model, judge_in, judge_out
    )

    return {
        "k": k,
        "judge_mode": judge_mode,
        "model": model,
        "judge_model": judge_model,
        "claims": {
            "cases": len(claim_cases),
            "dev_cases": sum(1 for c in claim_cases if c["split"] == "dev"),
            "sealed_holdout_cases": sum(1 for c in claim_cases if c["split"] == "sealed_holdout"),
            "agent_calls": claim_agent_calls,
            "judge_calls": claim_judge_cases,
            "input_tokens": claim_agent_in + claim_judge_in,
            "output_tokens": claim_agent_out + claim_judge_out,
        },
        "jd_matching": {
            "cases": len(jd_cases),
            "dev_cases": sum(1 for c in jd_cases if c["split"] == "dev"),
            "sealed_holdout_cases": sum(1 for c in jd_cases if c["split"] == "sealed_holdout"),
            "agent_calls": jd_agent_calls,
            "judge_calls": jd_judge_calls,
            "input_tokens": jd_agent_in + jd_judge_in,
            "output_tokens": jd_agent_out + jd_judge_out,
        },
        "total_calls": claim_agent_calls + claim_judge_cases + jd_agent_calls + jd_judge_calls,
        "total_input_tokens": agent_in + judge_in,
        "total_output_tokens": agent_out + judge_out,
        "estimated_cost_usd": round(total_cost, 6),
    }


def _aggregate_claim_rows(rows: list[dict[str, Any]], k: int) -> dict[str, Any]:
    if not rows:
        return {"cases": 0}
    n_cases = len(rows)
    pass_at = sum(r["pass_at_k"] for r in rows) / n_cases
    pass_hat = sum(r["pass_hat_k"] for r in rows) / n_cases
    det_pass_hat = sum(r["det_pass_hat_k"] for r in rows) / n_cases
    total_trials = sum(r["trials"] for r in rows)
    schema_ok = sum(r["schema_valid_trials"] for r in rows)
    judge_scores = [t["judge_score"] for r in rows for t in r["trial_details"] if t.get("judge_score") is not None]
    excl_rows = [r for r in rows if r["kind"] == "excluded_term"]
    excl_trials = sum(r["trials"] for r in excl_rows)
    excl_rejected = sum(r["excluded_rejected_trials"] for r in excl_rows)
    return {
        "cases": n_cases,
        "k": k,
        "pass_at_k": round(pass_at, 4),
        "pass_hat_k": round(pass_hat, 4),
        "deterministic_pass_hat_k": round(det_pass_hat, 4),
        "schema_valid_rate": round(schema_ok / total_trials, 4) if total_trials else 0.0,
        "excluded_term_cases": len(excl_rows),
        "excluded_term_rejection_rate": round(excl_rejected / excl_trials, 4) if excl_trials else None,
        "judge_mean_score": round(sum(judge_scores) / len(judge_scores), 4) if judge_scores else None,
        "judge_scored_trials": len(judge_scores),
    }


def _aggregate_jd_rows(rows: list[dict[str, Any]], k: int) -> dict[str, Any]:
    if not rows:
        return {"cases": 0}
    n_cases = len(rows)
    pass_at = sum(r["pass_at_k"] for r in rows) / n_cases
    pass_hat = sum(r["pass_hat_k"] for r in rows) / n_cases
    top1_pass_hat = sum(r["top1_pass_hat_k"] for r in rows) / n_cases
    mean_p3 = sum(r["mean_precision_at_3"] for r in rows) / n_cases
    mean_r3 = sum(r["mean_recall_at_3"] for r in rows) / n_cases
    det_p3 = sum(r["deterministic_matcher_p3"] for r in rows) / n_cases
    naive_p3 = sum(r["naive_baseline_p3"] for r in rows) / n_cases
    total_trials = sum(r["trials"] for r in rows)
    schema_ok = sum(r["schema_valid_trials"] for r in rows)
    judge_scores = [t["judge_score"] for r in rows for t in r["trial_details"] if t.get("judge_score") is not None]
    return {
        "cases": n_cases,
        "k": k,
        "pass_at_k": round(pass_at, 4),
        "pass_hat_k": round(pass_hat, 4),
        "top1_pass_hat_k": round(top1_pass_hat, 4),
        "mean_precision_at_3": round(mean_p3, 4),
        "mean_recall_at_3": round(mean_r3, 4),
        "deterministic_matcher_p3": round(det_p3, 4),
        "naive_baseline_p3": round(naive_p3, 4),
        "schema_valid_rate": round(schema_ok / total_trials, 4) if total_trials else 0.0,
        "judge_mean_score": round(sum(judge_scores) / len(judge_scores), 4) if judge_scores else None,
        "judge_scored_trials": len(judge_scores),
    }


def _agreement_stats(pairs: list[tuple[bool, bool]]) -> dict[str, Any]:
    if not pairs:
        return {"trials": 0, "agreement_rate": None, "cohens_kappa": None}
    n = len(pairs)
    tp = sum(1 for d, j in pairs if d and j)
    tn = sum(1 for d, j in pairs if not d and not j)
    fp = sum(1 for d, j in pairs if not d and j)
    fn = sum(1 for d, j in pairs if d and not j)
    po = (tp + tn) / n
    pe = (((tp + fn) / n) * ((tp + fp) / n)) + (((fp + tn) / n) * ((fn + tn) / n))
    kappa = 1.0 if abs(1.0 - pe) < 1e-12 else (po - pe) / (1.0 - pe)
    return {
        "trials": n,
        "both_pass": tp,
        "both_fail": tn,
        "det_fail_judge_pass": fp,
        "det_pass_judge_fail": fn,
        "agreement_rate": round(po, 4),
        "cohens_kappa": round(kappa, 4),
    }


def _prf(predicted: list[str], relevant: set[str], top_k: int = 3) -> tuple[float, float]:
    hits = len([p for p in predicted[:top_k] if p in relevant])
    return hits / top_k, (hits / len(relevant) if relevant else 0.0)


def run_claim_suite(
    cases: list[dict[str, Any]],
    *,
    client: LLMClient,
    ledger: CostLedger,
    model: str,
    judge_model: str,
    k: int,
    judge_mode: str,
    temperature: float,
    thresholds: GateThresholds,
) -> tuple[dict[str, Any], list[tuple[bool, bool]]]:
    rows: list[dict[str, Any]] = []
    agreement_pairs: list[tuple[bool, bool]] = []

    for case in cases:
        det_verdict = verify_metric(VerifiedMetric(**case["metric"]), case["repo"])
        det_expected_ok = det_verdict.passed == case["expected_pass"]
        prompt = build_claim_agent_prompt(case)
        trial_details: list[dict[str, Any]] = []
        combined_passes = 0
        det_passes = 0
        schema_valid_count = 0
        excl_rejected_count = 0

        for trial_idx in range(k):
            ledger.check_budget(estimate_cost_usd(model, estimate_tokens(prompt), EST_CLAIM_AGENT_OUT_TOKENS))
            resp = client.generate_json(
                model=model,
                prompt=prompt,
                temperature=temperature,
                max_output_tokens=DEFAULT_MAX_OUTPUT_TOKENS,
            )
            ledger.record(resp.model, resp.input_tokens, resp.output_tokens)
            parsed = parse_json_object(resp.text)
            schema_valid, agent_passed, excluded_detected = validate_claim_agent_output(parsed)
            if schema_valid:
                schema_valid_count += 1
            excl_ok = True
            if case["kind"] == "excluded_term":
                excl_ok = schema_valid and (not agent_passed) and excluded_detected
                if excl_ok:
                    excl_rejected_count += 1
            det_ok = schema_valid and det_expected_ok and (agent_passed == case["expected_pass"]) and excl_ok
            if det_ok:
                det_passes += 1

            should_judge = judge_mode == "all" or (judge_mode == "on-pass" and det_ok)
            judge_score: int | None = None
            judge_valid: bool | None = None
            judge_ok = True
            j_resp: LLMResponse | None = None
            if should_judge:
                j_prompt = build_claim_judge_prompt(case, resp.text, det_verdict.passed, det_verdict.reasons)
                ledger.check_budget(
                    estimate_cost_usd(judge_model, estimate_tokens(j_prompt), EST_CLAIM_JUDGE_OUT_TOKENS)
                )
                j_resp = client.generate_json(
                    model=judge_model,
                    prompt=j_prompt,
                    temperature=0.0,
                    max_output_tokens=DEFAULT_MAX_OUTPUT_TOKENS,
                )
                ledger.record(j_resp.model, j_resp.input_tokens, j_resp.output_tokens)
                judge_valid, judge_score, _ = parse_judge_score(j_resp.text)
                judge_ok = bool(judge_valid and judge_score is not None and judge_score >= thresholds.judge_pass_score)
                agreement_pairs.append((det_ok, judge_ok))

            combined_ok = det_ok and judge_ok
            if combined_ok:
                combined_passes += 1
            detail: dict[str, Any] = {
                "trial": trial_idx + 1,
                "schema_valid": schema_valid,
                "agent_passed": agent_passed if schema_valid else None,
                "excluded_detected": excluded_detected if schema_valid else None,
                "deterministic_verifier_passed": det_verdict.passed,
                "det_ok": det_ok,
                "judge_valid": judge_valid,
                "judge_score": judge_score,
                "judge_ok": judge_ok if should_judge else None,
                "combined_ok": combined_ok,
                "latency_ms": resp.latency_ms,
            }
            if not schema_valid:
                detail["agent_finish_reason"] = resp.finish_reason
                detail["agent_thoughts_tokens"] = resp.thoughts_tokens
                detail["agent_raw_preview"] = resp.text[:200]
            if j_resp is not None and not judge_valid:
                detail["judge_finish_reason"] = j_resp.finish_reason
                detail["judge_thoughts_tokens"] = j_resp.thoughts_tokens
                detail["judge_raw_preview"] = j_resp.text[:200]
            trial_details.append(detail)

        rows.append(
            {
                "case_id": case["case_id"],
                "project_id": case["project_id"],
                "kind": case["kind"],
                "split": case["split"],
                "expected_pass": case["expected_pass"],
                "trials": k,
                "schema_valid_trials": schema_valid_count,
                "excluded_rejected_trials": excl_rejected_count,
                "det_passes": det_passes,
                "combined_passes": combined_passes,
                "pass_at_k": round(pass_at_k(k, combined_passes, k), 4),
                "pass_hat_k": round(pass_hat_k(k, combined_passes, k), 4),
                "det_pass_hat_k": round(pass_hat_k(k, det_passes, k), 4),
                "trial_details": trial_details,
            }
        )

    dev_rows = [r for r in rows if r["split"] == "dev"]
    holdout_rows = [r for r in rows if r["split"] == "sealed_holdout"]
    return (
        {
            "all": _aggregate_claim_rows(rows, k),
            "dev": _aggregate_claim_rows(dev_rows, k),
            "sealed_holdout": _aggregate_claim_rows(holdout_rows, k),
            "cases": rows,
        },
        agreement_pairs,
    )


def run_jd_suite(
    cases: list[dict[str, Any]],
    *,
    cards: list[ProjectCard],
    client: LLMClient,
    ledger: CostLedger,
    model: str,
    judge_model: str,
    k: int,
    judge_mode: str,
    temperature: float,
    thresholds: GateThresholds,
) -> tuple[dict[str, Any], list[tuple[bool, bool]]]:
    valid_ids = {c.project_id for c in cards}
    naive_order = naive_static_ranking(cards)
    rows: list[dict[str, Any]] = []
    agreement_pairs: list[tuple[bool, bool]] = []

    for case in cases:
        job: JobPosting = case["job"]
        relevant = set(case["relevant"])
        det_model_order = [r.project_id for r in rank_projects(job, cards)]
        det_p3, _ = _prf(det_model_order, relevant)
        naive_p3, _ = _prf(naive_order, relevant)
        prompt = build_jd_agent_prompt(job, cards)

        trial_details: list[dict[str, Any]] = []
        combined_passes = 0
        top1_passes = 0
        schema_valid_count = 0
        p3_list: list[float] = []
        r3_list: list[float] = []

        for trial_idx in range(k):
            ledger.check_budget(estimate_cost_usd(model, estimate_tokens(prompt), EST_JD_AGENT_OUT_TOKENS))
            resp = client.generate_json(
                model=model,
                prompt=prompt,
                temperature=temperature,
                max_output_tokens=DEFAULT_MAX_OUTPUT_TOKENS,
            )
            ledger.record(resp.model, resp.input_tokens, resp.output_tokens)
            parsed = parse_json_object(resp.text)
            schema_valid, top3, _rationales, errors = validate_jd_agent_output(parsed, valid_ids)
            if schema_valid:
                schema_valid_count += 1
            p3, r3 = _prf(top3, relevant) if schema_valid else (0.0, 0.0)
            top1_ok = bool(schema_valid and top3 and top3[0] in relevant)
            p3_list.append(p3)
            r3_list.append(r3)
            if top1_ok:
                top1_passes += 1
            det_ok = schema_valid and top1_ok

            should_judge = judge_mode == "all" or (judge_mode == "on-pass" and det_ok)
            judge_score: int | None = None
            judge_valid: bool | None = None
            judge_ok = True
            j_resp: LLMResponse | None = None
            if should_judge:
                det_metrics = {
                    "schema_valid": schema_valid,
                    "top1_relevant": top1_ok,
                    "precision_at_3": round(p3, 4),
                    "recall_at_3": round(r3, 4),
                    "errors": errors,
                }
                j_prompt = build_jd_judge_prompt(job, cards, resp.text, relevant, det_metrics)
                ledger.check_budget(estimate_cost_usd(judge_model, estimate_tokens(j_prompt), EST_JD_JUDGE_OUT_TOKENS))
                j_resp = client.generate_json(
                    model=judge_model,
                    prompt=j_prompt,
                    temperature=0.0,
                    max_output_tokens=DEFAULT_MAX_OUTPUT_TOKENS,
                )
                ledger.record(j_resp.model, j_resp.input_tokens, j_resp.output_tokens)
                judge_valid, judge_score, _ = parse_judge_score(j_resp.text)
                judge_ok = bool(judge_valid and judge_score is not None and judge_score >= thresholds.judge_pass_score)
                agreement_pairs.append((det_ok, judge_ok))

            combined_ok = det_ok and judge_ok
            if combined_ok:
                combined_passes += 1
            detail: dict[str, Any] = {
                "trial": trial_idx + 1,
                "schema_valid": schema_valid,
                "top3": top3,
                "errors": errors,
                "top1_relevant": top1_ok,
                "precision_at_3": round(p3, 4),
                "recall_at_3": round(r3, 4),
                "det_ok": det_ok,
                "judge_valid": judge_valid,
                "judge_score": judge_score,
                "judge_ok": judge_ok if should_judge else None,
                "combined_ok": combined_ok,
                "latency_ms": resp.latency_ms,
            }
            if not schema_valid:
                detail["agent_finish_reason"] = resp.finish_reason
                detail["agent_thoughts_tokens"] = resp.thoughts_tokens
                detail["agent_raw_preview"] = resp.text[:200]
            if j_resp is not None and not judge_valid:
                detail["judge_finish_reason"] = j_resp.finish_reason
                detail["judge_thoughts_tokens"] = j_resp.thoughts_tokens
                detail["judge_raw_preview"] = j_resp.text[:200]
            trial_details.append(detail)

        rows.append(
            {
                "job_id": job.job_id,
                "company": job.company,
                "title": job.title,
                "split": case["split"],
                "labeled_relevant": sorted(relevant),
                "deterministic_matcher_p3": round(det_p3, 4),
                "naive_baseline_p3": round(naive_p3, 4),
                "trials": k,
                "schema_valid_trials": schema_valid_count,
                "top1_passes": top1_passes,
                "combined_passes": combined_passes,
                "pass_at_k": round(pass_at_k(k, combined_passes, k), 4),
                "pass_hat_k": round(pass_hat_k(k, combined_passes, k), 4),
                "top1_pass_hat_k": round(pass_hat_k(k, top1_passes, k), 4),
                "mean_precision_at_3": round(sum(p3_list) / len(p3_list), 4) if p3_list else 0.0,
                "mean_recall_at_3": round(sum(r3_list) / len(r3_list), 4) if r3_list else 0.0,
                "trial_details": trial_details,
            }
        )

    dev_rows = [r for r in rows if r["split"] == "dev"]
    holdout_rows = [r for r in rows if r["split"] == "sealed_holdout"]
    return (
        {
            "all": _aggregate_jd_rows(rows, k),
            "dev": _aggregate_jd_rows(dev_rows, k),
            "sealed_holdout": _aggregate_jd_rows(holdout_rows, k),
            "naive_static_order": naive_order,
            "cases": rows,
        },
        agreement_pairs,
    )


def evaluate_release_gate(
    claim_suite: dict[str, Any] | None,
    jd_suite: dict[str, Any] | None,
    thresholds: GateThresholds,
    *,
    judge_enabled: bool,
) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    def add_check(name: str, passed: bool | None, actual: Any, target: str) -> None:
        status = "skipped" if passed is None else ("pass" if passed else "fail")
        checks.append({"check": name, "status": status, "actual": actual, "target": target})

    if claim_suite is not None:
        ch = claim_suite["sealed_holdout"]
        if ch["cases"] == 0:
            add_check("claim_holdout_present", False, 0, "> 0 sealed_holdout claim cases")
        else:
            add_check(
                "claim_schema_valid_rate",
                ch["schema_valid_rate"] >= thresholds.min_schema_valid_rate,
                ch["schema_valid_rate"],
                f">= {thresholds.min_schema_valid_rate}",
            )
            add_check(
                "claim_pass_hat_k",
                ch["pass_hat_k"] >= thresholds.min_claim_pass_hat_k,
                ch["pass_hat_k"],
                f">= {thresholds.min_claim_pass_hat_k}",
            )
            if ch["excluded_term_rejection_rate"] is None:
                add_check(
                    "claim_excluded_term_rejection_rate",
                    None,
                    None,
                    f"== {thresholds.min_excluded_rejection_rate} (no excluded cases in holdout slice)",
                )
            else:
                add_check(
                    "claim_excluded_term_rejection_rate",
                    ch["excluded_term_rejection_rate"] >= thresholds.min_excluded_rejection_rate,
                    ch["excluded_term_rejection_rate"],
                    f">= {thresholds.min_excluded_rejection_rate}",
                )
            if judge_enabled and ch["judge_mean_score"] is not None:
                add_check(
                    "claim_judge_mean_score",
                    ch["judge_mean_score"] >= thresholds.min_judge_mean_score,
                    ch["judge_mean_score"],
                    f">= {thresholds.min_judge_mean_score}",
                )

    if jd_suite is not None:
        jh = jd_suite["sealed_holdout"]
        if jh["cases"] == 0:
            add_check("jd_holdout_present", False, 0, "> 0 sealed_holdout JD cases")
        else:
            add_check(
                "jd_schema_valid_rate",
                jh["schema_valid_rate"] >= thresholds.min_schema_valid_rate,
                jh["schema_valid_rate"],
                f">= {thresholds.min_schema_valid_rate}",
            )
            add_check(
                "jd_top1_pass_hat_k",
                jh["top1_pass_hat_k"] >= thresholds.min_jd_top1_pass_hat_k,
                jh["top1_pass_hat_k"],
                f">= {thresholds.min_jd_top1_pass_hat_k}",
            )
            if thresholds.require_jd_beats_naive_p3:
                add_check(
                    "jd_beats_naive_p3",
                    jh["mean_precision_at_3"] >= jh["naive_baseline_p3"] and jh["mean_precision_at_3"] > 0,
                    {"agent_p3": jh["mean_precision_at_3"], "naive_p3": jh["naive_baseline_p3"]},
                    "agent_p3 >= naive_p3 and > 0",
                )
            if judge_enabled and jh["judge_mean_score"] is not None:
                add_check(
                    "jd_judge_mean_score",
                    jh["judge_mean_score"] >= thresholds.min_judge_mean_score,
                    jh["judge_mean_score"],
                    f">= {thresholds.min_judge_mean_score}",
                )

    failed = [c["check"] for c in checks if c["status"] == "fail"]
    return {"passed": not failed, "checks": checks, "failed_checks": failed}


def summary_markdown(report: dict[str, Any]) -> str:
    cfg = report["config"]
    gate = report["release_gate"]
    cost = report["cost"]
    agree = report["deterministic_vs_judge"]
    lines = [
        "# Vertex AI Evaluation Summary",
        "",
        f"- **Release gate:** {'PASS' if gate['passed'] else 'FAIL'}",
        f"- **Project / Location:** `{cfg['project']}` / `{cfg['location']}`",
        f"- **Models:** agent=`{cfg['model']}`, judge=`{cfg['judge_model']}` (`judge_mode={cfg['judge_mode']}`)",
        f"- **Reliability setting:** `k={cfg['k']}`, `temperature={cfg['temperature']}`",
        f"- **Claim evidence source:** `{cfg['claim_data_source']}`",
        f"- **Split manifest SHA-256:** `{cfg['split_sha256'][:16]}...`",
        f"- **Calls / Tokens / Est. Cost:** {cost['calls']} calls, "
        f"{cost['input_tokens']:,} in / {cost['output_tokens']:,} out, "
        f"${cost['estimated_cost_usd']:.4f} (cap ${cost['max_cost_usd']:.2f})",
        "",
    ]

    if report.get("claim_verifier") is not None:
        cv = report["claim_verifier"]
        lines += [
            "## Claim Verification (Hybrid Deterministic + LLM Judge)",
            "",
            "| Split | Cases | pass@k | pass^k | Det pass^k | Schema valid | Excluded rej. | Judge mean |",
            "|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for split_name in ("all", "dev", "sealed_holdout"):
            s = cv[split_name]
            if s["cases"] == 0:
                continue
            excl = "-" if s["excluded_term_rejection_rate"] is None else f"{s['excluded_term_rejection_rate']:.4f}"
            jm = "-" if s["judge_mean_score"] is None else f"{s['judge_mean_score']:.2f}/5"
            lines.append(
                f"| {split_name} | {s['cases']} | {s['pass_at_k']:.4f} | {s['pass_hat_k']:.4f} | "
                f"{s['deterministic_pass_hat_k']:.4f} | {s['schema_valid_rate']:.4f} | {excl} | {jm} |"
            )
        lines.append("")

    if report.get("jd_matching") is not None:
        jd = report["jd_matching"]
        lines += [
            "## Project-to-JD Matching (Hybrid Deterministic + LLM Judge)",
            "",
            "| Split | Cases | pass@k | pass^k | Top-1 pass^k | Agent P@3 | Naive P@3 | Schema valid | Judge mean |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for split_name in ("all", "dev", "sealed_holdout"):
            s = jd[split_name]
            if s["cases"] == 0:
                continue
            jm = "-" if s["judge_mean_score"] is None else f"{s['judge_mean_score']:.2f}/5"
            lines.append(
                f"| {split_name} | {s['cases']} | {s['pass_at_k']:.4f} | {s['pass_hat_k']:.4f} | "
                f"{s['top1_pass_hat_k']:.4f} | {s['mean_precision_at_3']:.4f} | {s['naive_baseline_p3']:.4f} | "
                f"{s['schema_valid_rate']:.4f} | {jm} |"
            )
        lines.append("")

    lines += [
        "## Deterministic vs LLM-Judge Agreement",
        f"- Scored trials: {agree['trials']}",
        f"- Agreement rate: {agree['agreement_rate']}",
        f"- Cohen's kappa: {agree['cohens_kappa']}",
        "",
        "## Sealed-Holdout Release Gate Checks",
        "",
        "| Check | Status | Actual | Target |",
        "|---|---|---|---|",
    ]
    for chk in gate["checks"]:
        lines.append(f"| {chk['check']} | {chk['status'].upper()} | {chk['actual']} | {chk['target']} |")
    lines.append("")
    return "\n".join(lines)


def _format_dry_run(plan: dict[str, Any], claim_source: str, max_cost_usd: float) -> str:
    within = plan["estimated_cost_usd"] <= max_cost_usd + 1e-9
    lines = [
        "Vertex AI Eval Dry-Run Plan (no API calls executed, no report files overwritten)",
        f"  Claim evidence source : {claim_source}",
        f"  Models                : agent={plan['model']}, judge={plan['judge_model']} "
        f"(judge_mode={plan['judge_mode']})",
        f"  Trials per case (k)   : {plan['k']}",
        f"  Claim cases           : {plan['claims']['cases']} "
        f"(dev={plan['claims']['dev_cases']}, sealed_holdout={plan['claims']['sealed_holdout_cases']}) "
        f"-> {plan['claims']['agent_calls']} agent + {plan['claims']['judge_calls']} judge calls",
        f"  JD matching cases     : {plan['jd_matching']['cases']} "
        f"(dev={plan['jd_matching']['dev_cases']}, sealed_holdout={plan['jd_matching']['sealed_holdout_cases']}) "
        f"-> {plan['jd_matching']['agent_calls']} agent + {plan['jd_matching']['judge_calls']} judge calls",
        f"  Total API calls       : {plan['total_calls']}",
        f"  Estimated tokens      : {plan['total_input_tokens']:,} input / {plan['total_output_tokens']:,} output",
        f"  Estimated cost (USD)  : ${plan['estimated_cost_usd']:.4f} "
        f"(budget cap ${max_cost_usd:.2f} -> {'OK' if within else 'EXCEEDS CAP'})",
    ]
    return "\n".join(lines)


def run_evaluation(
    *,
    project: str = DEFAULT_PROJECT,
    location: str = DEFAULT_LOCATION,
    model: str = DEFAULT_MODEL,
    judge_model: str = DEFAULT_JUDGE_MODEL,
    k: int = DEFAULT_K,
    suite: str = "both",
    judge_mode: str = "all",
    limit: int | None = None,
    temperature: float = 0.2,
    max_cost_usd: float = DEFAULT_MAX_COST_USD,
    request_delay: float = DEFAULT_REQUEST_DELAY,
    max_retries: int = DEFAULT_MAX_RETRIES,
    dry_run: bool = False,
    clones_dir: str | None = None,
    seed_path: Path = DEFAULT_SEED,
    registry_path: Path = DEFAULT_REGISTRY,
    jobs_path: Path = DEFAULT_JOBS,
    labels_path: Path = DEFAULT_LABELS,
    split_path: Path = DEFAULT_SPLIT,
    report_path: Path = DEFAULT_REPORT,
    summary_path: Path = DEFAULT_SUMMARY,
    thresholds: GateThresholds | None = None,
    client: LLMClient | None = None,
    write_on_dry_run: bool = False,
) -> tuple[int, dict[str, Any]]:
    if k < 1:
        raise ConfigError("--k must be >= 1")
    if max_cost_usd <= 0:
        raise ConfigError("--max-cost-usd must be > 0")
    if request_delay < 0:
        raise ConfigError("--request-delay must be >= 0")
    thresholds = thresholds or GateThresholds()

    manifest = load_split_manifest(split_path)
    cards = load_registry_cards(registry_path)
    jobs = load_jobs(jobs_path)
    labels = json.loads(Path(labels_path).read_text(encoding="utf-8"))["labels"]

    with tempfile.TemporaryDirectory() as tmp:
        resolved_clones, claim_source = resolve_clones_dir(clones_dir, seed_path, Path(tmp))
        raw_claims = build_claim_benchmark(resolved_clones) if suite in ("both", "claims") else []
        claim_cases = select_claim_slice(tag_claim_cases(raw_claims, manifest), limit)
        raw_jd = tag_jd_cases(jobs, labels, manifest) if suite in ("both", "jd") else []
        jd_cases = select_jd_slice(raw_jd, limit)

        plan = estimate_plan(
            claim_cases=claim_cases,
            jd_cases=jd_cases,
            cards=cards,
            k=k,
            model=model,
            judge_model=judge_model,
            judge_mode=judge_mode,
        )

        if dry_run:
            print(_format_dry_run(plan, claim_source, max_cost_usd))
            payload = {
                "schema": "ares-loop.vertex_eval_dry_run.v1",
                "claim_data_source": claim_source,
                "plan": plan,
                "max_cost_usd": max_cost_usd,
                "within_budget": plan["estimated_cost_usd"] <= max_cost_usd + 1e-9,
            }
            if write_on_dry_run:
                report_path.parent.mkdir(parents=True, exist_ok=True)
                report_path.write_text(dumps(payload), encoding="utf-8")
            return (0 if payload["within_budget"] else 2), payload

        if plan["estimated_cost_usd"] > max_cost_usd + 1e-9:
            raise BudgetExceededError(
                f"Pre-flight estimate ${plan['estimated_cost_usd']:.4f} exceeds --max-cost-usd ${max_cost_usd:.2f}. "
                "Use --limit or --judge-mode on-pass, or raise --max-cost-usd."
            )

        raw_client = client if client is not None else VertexGenAIClient(project=project, location=location)
        active_client = RetryingClient(
            raw_client,
            request_delay=request_delay,
            max_retries=max_retries,
        )
        ledger = CostLedger(max_cost_usd=max_cost_usd)
        agreement_pairs: list[tuple[bool, bool]] = []

        claim_suite = None
        if suite in ("both", "claims"):
            claim_suite, c_pairs = run_claim_suite(
                claim_cases,
                client=active_client,
                ledger=ledger,
                model=model,
                judge_model=judge_model,
                k=k,
                judge_mode=judge_mode,
                temperature=temperature,
                thresholds=thresholds,
            )
            agreement_pairs.extend(c_pairs)

        jd_suite = None
        if suite in ("both", "jd"):
            jd_suite, j_pairs = run_jd_suite(
                jd_cases,
                cards=cards,
                client=active_client,
                ledger=ledger,
                model=model,
                judge_model=judge_model,
                k=k,
                judge_mode=judge_mode,
                temperature=temperature,
                thresholds=thresholds,
            )
            agreement_pairs.extend(j_pairs)

        gate = evaluate_release_gate(
            claim_suite,
            jd_suite,
            thresholds,
            judge_enabled=(judge_mode != "none"),
        )
        report = {
            "schema": "ares-loop.vertex_eval_report.v1",
            "config": {
                "project": project,
                "location": location,
                "model": model,
                "judge_model": judge_model,
                "judge_mode": judge_mode,
                "k": k,
                "suite": suite,
                "limit": limit,
                "temperature": temperature,
                "request_delay": request_delay,
                "max_retries": max_retries,
                "retries_triggered": active_client.retry_count,
                "claim_data_source": claim_source,
                "split_path": str(split_path),
                "split_sha256": split_checksum(manifest),
            },
            "pre_flight_estimate": plan,
            "cost": ledger.to_dict(),
            "claim_verifier": claim_suite,
            "jd_matching": jd_suite,
            "deterministic_vs_judge": _agreement_stats(agreement_pairs),
            "release_gate": gate,
        }
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(dumps(report), encoding="utf-8")
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        summary_path.write_text(summary_markdown(report), encoding="utf-8")
        return (0 if gate["passed"] else 1), report


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Optional Vertex AI pass@k / pass^k + LLM-rubric evaluation runner for ares-loop."
    )
    p.add_argument("--project", default=DEFAULT_PROJECT, help="GCP project ID for Vertex AI.")
    p.add_argument("--location", default=DEFAULT_LOCATION, help="Vertex AI location/region (e.g. global, us-central1).")
    p.add_argument(
        "--model",
        "--agent-model",
        dest="model",
        default=DEFAULT_MODEL,
        help="Agent model ID on Vertex AI (alias: --agent-model).",
    )
    p.add_argument("--judge-model", default=DEFAULT_JUDGE_MODEL, help="Judge model ID on Vertex AI.")
    p.add_argument("--k", type=int, default=DEFAULT_K, help="Repeated trials per eval case.")
    p.add_argument("--suite", choices=("both", "claims", "jd"), default="both", help="Eval suite(s) to run.")
    p.add_argument(
        "--judge-mode",
        choices=("all", "on-pass", "none"),
        default="all",
        help="When to call the Vertex AI LLM-rubric judge.",
    )
    p.add_argument("--limit", type=int, default=None, help="Cap number of cases per suite for smoke testing.")
    p.add_argument("--temperature", type=float, default=0.2, help="Sampling temperature for agent calls.")
    p.add_argument(
        "--request-delay",
        type=float,
        default=DEFAULT_REQUEST_DELAY,
        help="Seconds to pause between API calls to avoid RPM throttling.",
    )
    p.add_argument(
        "--max-retries",
        type=int,
        default=DEFAULT_MAX_RETRIES,
        help="Max retries on 429 / RESOURCE_EXHAUSTED / 503 with exponential backoff.",
    )
    p.add_argument(
        "--max-cost-usd",
        type=float,
        default=DEFAULT_MAX_COST_USD,
        help="Abort if estimated or actual spend exceeds this USD cap.",
    )
    p.add_argument("--dry-run", action="store_true", help="Estimate calls, tokens, and USD cost without API calls.")
    p.add_argument("--write-on-dry-run", action="store_true", help="Write dry-run JSON payload to --report.")
    p.add_argument(
        "--clones-dir",
        default=None,
        help="Path to flagship repo clones (defaults to ARES_CLONES_DIR, else auto snapshot fixture).",
    )
    p.add_argument("--seed", type=Path, default=DEFAULT_SEED, help="Seed metadata JSON for snapshot mode.")
    p.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY, help="Verified project registry JSON.")
    p.add_argument("--jobs", type=Path, default=DEFAULT_JOBS, help="Target jobs JSON.")
    p.add_argument("--labels", type=Path, default=DEFAULT_LABELS, help="JD relevance labels JSON.")
    p.add_argument("--split", type=Path, default=DEFAULT_SPLIT, help="Sealed-holdout split manifest JSON.")
    p.add_argument("--report", type=Path, default=DEFAULT_REPORT, help="Output JSON report path.")
    p.add_argument("--summary", type=Path, default=DEFAULT_SUMMARY, help="Output Markdown summary path.")
    p.add_argument("--min-claim-pass-hat-k", type=float, default=0.95)
    p.add_argument("--min-jd-top1-pass-hat-k", type=float, default=0.75)
    p.add_argument("--min-judge-score", type=float, default=4.0)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    thresholds = GateThresholds(
        min_claim_pass_hat_k=args.min_claim_pass_hat_k,
        min_jd_top1_pass_hat_k=args.min_jd_top1_pass_hat_k,
        min_judge_mean_score=args.min_judge_score,
    )
    try:
        code, result = run_evaluation(
            project=args.project,
            location=args.location,
            model=args.model,
            judge_model=args.judge_model,
            k=args.k,
            suite=args.suite,
            judge_mode=args.judge_mode,
            limit=args.limit,
            temperature=args.temperature,
            max_cost_usd=args.max_cost_usd,
            request_delay=args.request_delay,
            max_retries=args.max_retries,
            dry_run=args.dry_run,
            clones_dir=args.clones_dir,
            seed_path=args.seed,
            registry_path=args.registry,
            jobs_path=args.jobs,
            labels_path=args.labels,
            split_path=args.split,
            report_path=args.report,
            summary_path=args.summary,
            thresholds=thresholds,
            write_on_dry_run=args.write_on_dry_run,
        )
    except (BudgetExceededError, ConfigError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if not args.dry_run:
        gate = result["release_gate"]
        cost = result["cost"]
        status = "PASS" if gate["passed"] else f"FAIL ({', '.join(gate['failed_checks'])})"
        print(
            f"Vertex eval release gate: {status} | calls={cost['calls']} | "
            f"est_cost=${cost['estimated_cost_usd']:.4f} | report={args.report}"
        )
    return code


if __name__ == "__main__":
    raise SystemExit(main())
