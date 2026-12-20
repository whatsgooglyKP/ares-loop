"""Tests for the static GitHub Pages builder."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ares_loop.exclusions import ExclusionError, find_excluded
from ares_loop.pages_builder import build_pages


def test_build_pages_generates_clean_html(tmp_path: Path) -> None:
    reg = tmp_path / "project_registry.json"
    career = tmp_path / "career_result.json"
    ev = tmp_path / "eval_report.json"

    reg.write_text(
        json.dumps(
            {
                "projects": [
                    {
                        "project_id": "starpulse-qnx",
                        "name": "StarPulse QNX",
                        "category": "Personal",
                        "repo_url": "https://github.com/whatsgooglyKP/starpulse-qnx",
                        "skills": ["C++", "QNX / RTOS", "Kotlin", "Android"],
                        "problem": "Starlink dropouts are hard to map on a moving vehicle.",
                        "solution": "Built a 250 ms QNX 8.0 logger with a Kotlin/Android app.",
                        "metrics": [
                            {
                                "name": "QNX IPC p50",
                                "value": 1.81,
                                "unit": "us",
                                "evidence_file": "README.md",
                            }
                        ],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    career.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "job_id": "spacex-starlink",
                        "company": "SpaceX",
                        "title": "Software Engineer, Ground Network",
                        "role_type": "full_time",
                        "page_target": 2,
                        "selected_projects": [
                            {"project_id": "starpulse-qnx", "label": "Personal", "score": 0.722}
                        ],
                    }
                ],
                "next_hackathon_spec": {
                    "suggested_build_title": "Java service with CI and measured latency",
                    "target_companies": ["Google", "SpaceX", "xAI"],
                    "recommended_google_or_xai_repos": ["google/styleguide"],
                    "gaps": [
                        {
                            "skill": "Java",
                            "frequency": 4,
                            "companies": ["Google", "SpaceX", "xAI"],
                            "gap_type": "net_new_skill_gap",
                        }
                    ],
                },
            }
        ),
        encoding="utf-8",
    )
    ev.write_text(
        json.dumps(
            {
                "claim_verifier": {
                    "cases": 139,
                    "precision": 1.0,
                    "recall": 1.0,
                    "excluded_term_rejection_rate": 1.0,
                },
                "matching": {
                    "model": {"precision_at_3": 0.6945, "recall_at_3": 0.9444, "top1_accuracy": 0.8333},
                    "naive_static_baseline": {
                        "precision_at_3": 0.4167,
                        "recall_at_3": 0.625,
                        "top1_accuracy": 0.5,
                    },
                },
                "latency_and_reproducibility": {
                    "seed_verify_median_ms": 30.0,
                    "career_rank_median_ms": 3.5,
                    "reproducible": True,
                },
            }
        ),
        encoding="utf-8",
    )

    out_dir = tmp_path / "site"
    index = build_pages(reg, career, ev, out_dir)
    assert index.exists()
    assert (out_dir / ".nojekyll").exists()
    html = index.read_text(encoding="utf-8")
    assert "ares-loop" in html
    assert "StarPulse QNX" in html
    assert "Interactive JD Matcher" in html
    assert find_excluded(html) == []


def test_build_pages_blocks_excluded_terms(tmp_path: Path) -> None:
    reg = tmp_path / "reg.json"
    career = tmp_path / "career.json"
    ev = tmp_path / "ev.json"
    reg.write_text(
        json.dumps({"projects": [{"project_id": "bad", "name": "ple-harness", "category": "Personal"}]}),
        encoding="utf-8",
    )
    career.write_text(json.dumps({"jobs": [], "next_hackathon_spec": {}}), encoding="utf-8")
    ev.write_text(json.dumps({}), encoding="utf-8")
    with pytest.raises(ExclusionError):
        build_pages(reg, career, ev, tmp_path / "site")
