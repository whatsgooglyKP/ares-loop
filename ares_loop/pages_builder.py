"""Build a portfolio-safe static GitHub Pages dashboard for ares-loop.

Generates a self-contained static site (index.html, hud.html + .nojekyll) from
verified registry data, career-engine rankings, Gap Detector output, and
evaluation-harness metrics. Enforces the repository exclusion guard on the
entire rendered payload so excluded terms never reach the public site.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .exclusions import ExclusionError, find_excluded


def _normalize_latency(raw: dict[str, Any]) -> dict[str, Any]:
    seed_stats = raw.get("seed_registry_including_claim_verification") or {}
    rank_stats = raw.get("rank_all_jobs") or {}
    return {
        **raw,
        "seed_verify_median_ms": raw.get("seed_verify_median_ms") or seed_stats.get("median_ms", 0.0),
        "career_rank_median_ms": raw.get("career_rank_median_ms") or rank_stats.get("median_ms", 0.0),
    }


def _build_payload(
    registry_json: Path,
    career_json: Path,
    eval_json: Path,
) -> dict[str, Any]:
    reg = json.loads(registry_json.read_text(encoding="utf-8"))
    career = json.loads(career_json.read_text(encoding="utf-8"))
    ev = json.loads(eval_json.read_text(encoding="utf-8"))

    projects = []
    for p in reg.get("projects", []):
        projects.append(
            {
                "id": p.get("project_id"),
                "name": p.get("name"),
                "category": p.get("category"),
                "repo_url": p.get("repo_url"),
                "skills": p.get("skills", []),
                "problem": p.get("problem", ""),
                "solution": p.get("solution", ""),
                "metrics": [
                    {
                        "name": m.get("name"),
                        "value": m.get("value"),
                        "unit": m.get("unit", ""),
                        "evidence_file": m.get("evidence_file", ""),
                    }
                    for m in (p.get("metrics") or p.get("verified_metrics") or [])
                ],
            }
        )

    jobs = []
    for j in career.get("jobs", []):
        jobs.append(
            {
                "job_id": j.get("job_id"),
                "company": j.get("company"),
                "title": j.get("title"),
                "role_type": j.get("role_type"),
                "page_target": j.get("page_target"),
                "selected_projects": [
                    {
                        "project_id": s.get("project_id"),
                        "label": s.get("label"),
                        "score": round(float(s.get("score", 0.0)), 3),
                    }
                    for s in j.get("selected_projects", [])[:3]
                ],
            }
        )

    spec = career.get("next_hackathon_spec", {})
    payload = {
        "repo_url": "https://github.com/whatsgooglyKP/ares-loop",
        "projects": projects,
        "jobs": jobs,
        "next_hackathon_spec": {
            "suggested_build_title": spec.get("suggested_build_title", ""),
            "target_companies": spec.get("target_companies", []),
            "recommended_repos": spec.get("recommended_google_or_xai_repos", []),
            "gaps": spec.get("gaps", []),
        },
        "candidate_evidence": career.get("candidate_evidence", {}),
        "eval": {
            "claim_verifier": ev.get("claim_verifier", {}),
            "skill_evidence_and_gaps": ev.get("skill_evidence_and_gaps", {}),
            "matching": ev.get("matching", {}),
            "latency": _normalize_latency(ev.get("latency_and_reproducibility") or {}),
        },
    }

    serialized = json.dumps(payload, ensure_ascii=False)
    hits = find_excluded(serialized)
    if hits:
        raise ExclusionError(f"Excluded terms found in GitHub Pages payload: {hits}")
    return payload


TEMPLATE_PATH = Path(__file__).resolve().parent / "templates" / "pages.html"
HUD_TEMPLATE_PATH = Path(__file__).resolve().parent / "templates" / "hud.html"


def _render(template_path: Path, safe_json: str, name: str) -> str:
    html = template_path.read_text(encoding="utf-8").replace("__PAYLOAD_JSON__", safe_json)
    hits = find_excluded(html)
    if hits:
        raise ExclusionError(f"Excluded terms found in rendered {name}: {hits}")
    return html


def build_pages(
    registry_json: Path,
    career_json: Path,
    eval_json: Path,
    out_dir: Path,
) -> Path:
    payload = _build_payload(registry_json, career_json, eval_json)
    out_dir.mkdir(parents=True, exist_ok=True)
    # Prevent </script> breakout inside embedded JSON.
    safe_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    html = _render(TEMPLATE_PATH, safe_json, "index.html")
    index_path = out_dir / "index.html"
    index_path.write_text(html, encoding="utf-8")
    hud_html = _render(HUD_TEMPLATE_PATH, safe_json, "hud.html")
    (out_dir / "hud.html").write_text(hud_html, encoding="utf-8")
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")
    return index_path
