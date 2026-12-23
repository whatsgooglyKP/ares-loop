"""Evaluation harness: claim-verifier accuracy, project-to-JD matching, latency, reproducibility."""

from __future__ import annotations

import hashlib
import json
import platform
import re
import statistics
import sys
import tempfile
import time
from pathlib import Path

from .evidence import evidence_summary
from .exclusions import dumps
from .registry import ProjectRegistry
from .schema import JobPosting, ProjectCard, VerifiedMetric
from .seed import DEFAULT_CLONES, DEFAULT_SEED, PACKAGE_ROOT, seed_registry
from .verifier import verify_metric
from .workflow2_career import detect_gaps, load_jobs, naive_static_ranking, rank_projects

EVAL_DIR = PACKAGE_ROOT / "evals"


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def build_claim_benchmark(clones_dir: Path = DEFAULT_CLONES) -> list[dict]:
    """Real seeded metrics (positives) + deterministic mutations (negatives)."""
    seed = json.loads(DEFAULT_SEED.read_text(encoding="utf-8"))
    cases: list[dict] = []
    for p in seed["projects"]:
        repo = Path(clones_dir) / p["repo_dir"]
        readme = _norm((repo / "README.md").read_text(encoding="utf-8", errors="ignore"))
        for i, m in enumerate(p["metrics"]):
            base = {"project_id": p["project_id"], "repo": str(repo)}
            pid = f"{p['project_id']}#{i}"
            cases.append({**base, "case_id": f"{pid}:real", "kind": "real", "expected_pass": True, "metric": dict(m)})
            v = float(m["value"])
            quote = m["evidence_quote"]

            tweaked = round(v + (0.01 if abs(v) < 10 else 1), 3)
            cases.append(
                {
                    **base,
                    "case_id": f"{pid}:altered_value",
                    "kind": "altered_value",
                    "expected_pass": False,
                    "metric": {**m, "value": tweaked},
                }
            )

            inflated = round(v * 1.1 + (0.05 if v >= 0 else -0.05), 3)
            cases.append(
                {
                    **base,
                    "case_id": f"{pid}:inflated_value",
                    "kind": "inflated_value",
                    "expected_pass": False,
                    "metric": {**m, "value": inflated},
                }
            )

            cases.append(
                {
                    **base,
                    "case_id": f"{pid}:missing_file",
                    "kind": "missing_evidence_file",
                    "expected_pass": False,
                    "metric": {**m, "evidence_file": "does_not_exist.md"},
                }
            )

            cases.append(
                {
                    **base,
                    "case_id": f"{pid}:altered_quote",
                    "kind": "altered_quote",
                    "expected_pass": False,
                    "metric": {**m, "evidence_quote": quote + " (independently audited)"},
                }
            )

            if v < 0:
                cases.append(
                    {
                        **base,
                        "case_id": f"{pid}:sign_flip",
                        "kind": "sign_flip",
                        "expected_pass": False,
                        "metric": {**m, "value": -v},
                    }
                )

            if m["unit"] != "%":
                cases.append(
                    {
                        **base,
                        "case_id": f"{pid}:wrong_unit",
                        "kind": "wrong_unit_percent",
                        "expected_pass": False,
                        "metric": {**m, "unit": "%"},
                    }
                )

            idx = readme.find(_norm(quote))
            if idx > 0:
                prefix = readme[max(0, idx - 40) : idx].strip()
                if prefix and not any(ch.isdigit() for ch in prefix):
                    cases.append(
                        {
                            **base,
                            "case_id": f"{pid}:quote_without_number",
                            "kind": "quote_without_number",
                            "expected_pass": False,
                            "metric": {**m, "evidence_quote": prefix},
                        }
                    )

            for term in ("ple-harness", "SAS"):
                cases.append(
                    {
                        **base,
                        "case_id": f"{pid}:excluded_{term}",
                        "kind": "excluded_term",
                        "expected_pass": False,
                        "metric": {**m, "name": f"{m['name']} ({term})"},
                    }
                )
    return cases


def eval_claim_verifier(clones_dir: Path = DEFAULT_CLONES) -> dict:
    cases = build_claim_benchmark(clones_dir)
    tp = fp = tn = fn = 0
    by_kind: dict[str, dict[str, int]] = {}
    failures = []
    for c in cases:
        verdict = verify_metric(VerifiedMetric(**c["metric"]), c["repo"])
        predicted_fake = not verdict.passed  # positive class = fabricated/invalid claim
        actual_fake = not c["expected_pass"]
        if predicted_fake and actual_fake:
            tp += 1
        elif predicted_fake and not actual_fake:
            fp += 1
        elif not predicted_fake and actual_fake:
            fn += 1
        else:
            tn += 1
        k = by_kind.setdefault(c["kind"], {"cases": 0, "correct": 0})
        k["cases"] += 1
        correct = predicted_fake == actual_fake
        k["correct"] += int(correct)
        if not correct:
            failures.append({"case_id": c["case_id"], "reasons": verdict.reasons})
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    excluded = by_kind.get("excluded_term", {"cases": 0, "correct": 0})
    return {
        "positive_class": "fabricated_or_invalid_claim",
        "cases": len(cases),
        "real_cases": tn + fp,
        "fabricated_cases": tp + fn,
        "confusion": {"tp": tp, "fp": fp, "tn": tn, "fn": fn},
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "accuracy": round((tp + tn) / len(cases), 4) if cases else 0.0,
        "excluded_term_rejection_rate": round(excluded["correct"] / excluded["cases"], 4)
        if excluded["cases"]
        else None,
        "by_kind": dict(sorted(by_kind.items())),
        "failures": failures,
    }


def _prf(predicted: list[str], relevant: set[str], k: int = 3) -> tuple[float, float]:
    hits = len([p for p in predicted[:k] if p in relevant])
    return hits / k, hits / len(relevant) if relevant else 0.0


def eval_matching(cards: list[ProjectCard], jobs: list[JobPosting], labels_path: Path) -> dict:
    labels = json.loads(labels_path.read_text(encoding="utf-8"))["labels"]
    naive = naive_static_ranking(cards)
    rows = []
    for job in jobs:
        relevant = set(labels[job.job_id])
        model = [r.project_id for r in rank_projects(job, cards)]
        mp, mr = _prf(model, relevant)
        np_, nr = _prf(naive, relevant)
        rows.append(
            {
                "job_id": job.job_id,
                "company": job.company,
                "title": job.title,
                "labeled_relevant": sorted(relevant),
                "model_top3": model[:3],
                "naive_top3": naive[:3],
                "model_precision_at_3": round(mp, 4),
                "model_recall_at_3": round(mr, 4),
                "model_top1_relevant": model[0] in relevant,
                "naive_precision_at_3": round(np_, 4),
                "naive_recall_at_3": round(nr, 4),
                "naive_top1_relevant": naive[0] in relevant,
            }
        )
    n = len(rows)

    def mean(key: str) -> float:
        return round(sum(r[key] for r in rows) / n, 4) if n else 0.0

    def top1(key: str) -> float:
        return round(sum(r[key] for r in rows) / n, 4) if n else 0.0

    return {
        "jobs": n,
        "label_source": str(labels_path.relative_to(PACKAGE_ROOT)),
        "model": {
            "precision_at_3": mean("model_precision_at_3"),
            "recall_at_3": mean("model_recall_at_3"),
            "top1_accuracy": top1("model_top1_relevant"),
        },
        "naive_static_baseline": {
            "order": naive,
            "precision_at_3": mean("naive_precision_at_3"),
            "recall_at_3": mean("naive_recall_at_3"),
            "top1_accuracy": top1("naive_top1_relevant"),
        },
        "per_job": rows,
    }


def _stable_hash(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def eval_latency_and_repro(jobs_path: Path, clones_dir: Path, runs: int = 5) -> dict:
    seed_ms: list[float] = []
    match_ms: list[float] = []
    verify_ms: list[float] = []
    hashes = []
    with tempfile.TemporaryDirectory() as tmp:
        for i in range(runs):
            db = Path(tmp) / f"r{i}.db"
            js = Path(tmp) / f"r{i}.json"
            t0 = time.perf_counter()
            seed_registry(db, js, clones_dir=clones_dir)
            seed_ms.append((time.perf_counter() - t0) * 1000)
            reg = ProjectRegistry(db)
            cards = reg.list()
            reg.close()
            jobs = load_jobs(jobs_path)
            t1 = time.perf_counter()
            rankings = {j.job_id: [r.to_dict() for r in rank_projects(j, cards)] for j in jobs}
            match_ms.append((time.perf_counter() - t1) * 1000)
            cases = build_claim_benchmark(clones_dir)
            t2 = time.perf_counter()
            verdicts = [verify_metric(VerifiedMetric(**c["metric"]), c["repo"]).passed for c in cases]
            verify_ms.append((time.perf_counter() - t2) * 1000)
            hashes.append(
                _stable_hash(
                    {
                        "registry": json.loads(js.read_text(encoding="utf-8")),
                        "rankings": rankings,
                        "verdicts": verdicts,
                    }
                )
            )

    def stats(xs: list[float]) -> dict:
        return {"median_ms": round(statistics.median(xs), 3), "min_ms": round(min(xs), 3), "max_ms": round(max(xs), 3)}

    return {
        "runs": runs,
        "seed_registry_including_claim_verification": stats(seed_ms),
        "rank_all_jobs": stats(match_ms),
        "claim_benchmark_verification": stats(verify_ms),
        "reproducible": len(set(hashes)) == 1,
        "output_sha256": hashes[0],
        "environment": {"python": sys.version.split()[0], "platform": platform.system()},
    }


def eval_skill_evidence(cards: list[ProjectCard], jobs: list[JobPosting]) -> dict:
    """Gap Detector check across all verified evidence tiers.

    Reports the verified tiers, whether SQL is verified (via the input_resume Orlando Health
    role) without being flagged as a gap, and that BigQuery is not verified.
    """
    ev = evidence_summary(cards)
    spec = detect_gaps(jobs, cards)
    gap_skills = sorted({g.skill for g in spec.gaps})
    sql = ev["verified_skills"].get("SQL", {})
    checks = {
        "sql_verified": "SQL" in ev["verified_skills"],
        "sql_verified_via_input_resume": "input_resume" in sql.get("tiers", []),
        "sql_not_flagged_as_gap": "SQL" not in gap_skills,
        "bigquery_not_verified": "BigQuery" not in ev["verified_skills"],
        "bare_profile_claims_rejected": all("bare" in (r.get("reason") or "") for r in ev["rejected_claims"]),
    }
    return {
        "verified_tiers": ev["verified_tiers"],
        "sources_by_tier": ev["sources_by_tier"],
        "verified_skill_count": len(ev["verified_skills"]),
        "sql_provenance": sql,
        "gap_skills": gap_skills,
        "rejected_claims": ev["rejected_claims"],
        "checks": checks,
        "passed": all(checks.values()),
    }


def run_eval(
    jobs_path: Path = PACKAGE_ROOT / "data" / "target_jobs.json",
    labels_path: Path = EVAL_DIR / "jd_relevance_labels.json",
    clones_dir: Path = DEFAULT_CLONES,
    out_dir: Path = EVAL_DIR,
) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "reg.db"
        seed_registry(db, Path(tmp) / "reg.json", clones_dir=clones_dir)
        reg = ProjectRegistry(db)
        cards = reg.list()
        reg.close()
    jobs = load_jobs(jobs_path)
    report = {
        "schema": "ares-loop.eval_report.v1",
        "registry_projects": [c.project_id for c in cards],
        "claim_verifier": eval_claim_verifier(clones_dir),
        "matching": eval_matching(cards, jobs, labels_path),
        "skill_evidence_and_gaps": eval_skill_evidence(cards, jobs),
        "latency_and_reproducibility": eval_latency_and_repro(jobs_path, clones_dir),
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "eval_report.json").write_text(dumps(report), encoding="utf-8")
    (out_dir / "EVAL_SUMMARY.md").write_text(summary_markdown(report), encoding="utf-8")
    return report


def summary_markdown(r: dict) -> str:
    cv, mt, lt = r["claim_verifier"], r["matching"], r["latency_and_reproducibility"]
    lines = [
        "# ares-loop Evaluation Summary",
        "",
        "All numbers below are measured by the eval command.",
        "",
        "## (a) Claim-verifier gate",
        f"- Benchmark cases: {cv['cases']} ({cv['real_cases']} real, {cv['fabricated_cases']} fabricated/invalid)",
        f"- Precision (flagging fabricated claims): {cv['precision']}",
        f"- Recall (fabricated claims caught): {cv['recall']}",
        f"- Accuracy: {cv['accuracy']}",
        f"- Excluded-term rejection rate: {cv['excluded_term_rejection_rate']}",
        f"- Confusion: {cv['confusion']}",
        "",
        "| Case kind | Cases | Correct |",
        "|---|---:|---:|",
    ]
    for k, v in cv["by_kind"].items():
        lines.append(f"| {k} | {v['cases']} | {v['correct']} |")
    lines += [
        "",
        "## (b) Project-to-JD matching (Top-3)",
        f"- Jobs: {mt['jobs']} (labels: {mt['label_source']}; hand-labeled, see caveat in README)",
        f"- Matcher: precision@3 {mt['model']['precision_at_3']}, recall@3 {mt['model']['recall_at_3']}, "
        f"top-1 accuracy {mt['model']['top1_accuracy']}",
        f"- Naive static order {mt['naive_static_baseline']['order']}: precision@3 "
        f"{mt['naive_static_baseline']['precision_at_3']}, recall@3 {mt['naive_static_baseline']['recall_at_3']}, "
        f"top-1 accuracy {mt['naive_static_baseline']['top1_accuracy']}",
        "",
        "| Job | Labeled relevant | Matcher top-3 | Matcher P@3 | Naive P@3 |",
        "|---|---|---|---:|---:|",
    ]
    for row in mt["per_job"]:
        lines.append(
            f"| {row['company']} - {row['title']} | {', '.join(row['labeled_relevant'])} | "
            f"{', '.join(row['model_top3'])} | {row['model_precision_at_3']} | {row['naive_precision_at_3']} |"
        )
    se = r.get("skill_evidence_and_gaps")
    if se:
        tick = chr(96)
        lines += [
            "",
            "## (c) Verified skill evidence and Gap Detector",
            "- Verified tiers: " + ", ".join(f"{tick}{t}{tick}" for t in se["verified_tiers"]),
            f"- Verified skills across all tiers: {se['verified_skill_count']}",
            "- SQL provenance: "
            + ", ".join(se["sql_provenance"].get("tiers", []))
            + " ("
            + ", ".join(se["sql_provenance"].get("sources", []))
            + ")",
            "- Remaining gap skills: " + (", ".join(se["gap_skills"]) or "none"),
            f"- Rejected bare profile claims: {len(se['rejected_claims'])}",
        ]
        lines += [f"- {k}: {v}" for k, v in se["checks"].items()]
        lines.append(f"- All skill-evidence checks passed: {se['passed']}")
    lines += [
        "",
        "## (d) Latency and reproducibility",
        f"- Runs: {lt['runs']}",
        "- Seed registry + claim verification: median "
        f"{lt['seed_registry_including_claim_verification']['median_ms']} ms",
        f"- Rank all jobs: median {lt['rank_all_jobs']['median_ms']} ms",
        f"- Verify claim benchmark: median {lt['claim_benchmark_verification']['median_ms']} ms",
        f"- Deterministic across runs: {lt['reproducible']} (sha256 {lt['output_sha256'][:16]}...)",
        "",
    ]
    return "\n".join(lines)
