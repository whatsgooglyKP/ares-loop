"""Seed the Verified Project Registry from real local flagship repo clones."""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import replace
from pathlib import Path

from .exclusions import assert_clean
from .registry import ProjectRegistry
from .schema import ProjectCard, VerifiedMetric
from .verifier import verify_card

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SEED = PACKAGE_ROOT / "data" / "seed_projects.json"
DEFAULT_CLONES = Path(os.environ.get("ARES_CLONES_DIR", "/workspace/workflows/github-build-factory/clones"))

# Repos whose own CI test command was executed locally on 2026-12-20 and passed.
# (See README "How ci_passing is set".) style_checked stays False: no Google
# style lint has been run on these repos yet.
LOCAL_CI_TEST_RESULTS: dict[str, bool] = {
    "starpulse-qnx": True,
    "blast-radius": True,
    "gemma-pii-shield": True,
    "NFL-Big-Data-Bowl-2027-Combine-Testing.v1": True,
    "beacon-new-york-city-plus": True,
    "305HACKSHELLS-September2026": True,
    "Udacity-ML-PyTorch-Image-Classifier-Project": True,
}


def git_commit_time(repo: Path) -> str:
    return subprocess.check_output(["git", "-C", str(repo), "log", "-1", "--format=%cI"], text=True).strip()


def seed_registry(
    db_path: Path,
    json_path: Path,
    seed_path: Path = DEFAULT_SEED,
    clones_dir: Path = DEFAULT_CLONES,
) -> dict:
    seed = json.loads(Path(seed_path).read_text(encoding="utf-8"))
    registry = ProjectRegistry(db_path)
    registry.reset()
    report = {"registered": [], "rejected": []}
    for raw in seed["projects"]:
        repo = Path(clones_dir) / raw["repo_dir"]
        if not repo.is_dir():
            report["rejected"].append({"project_id": raw["project_id"], "reason": f"clone missing: {repo}"})
            continue
        card = ProjectCard(
            project_id=raw["project_id"],
            name=raw["name"],
            category=raw["category"],
            repo_url=raw["repo_url"],
            problem=raw["problem"],
            solution=raw["solution"],
            tech_stack=list(raw["tech_stack"]),
            metrics=[VerifiedMetric(**m) for m in raw["metrics"]],
            live_url=raw.get("live_url"),
            video_url=raw.get("video_url"),
            ci_passing=LOCAL_CI_TEST_RESULTS.get(raw["repo_dir"], False),
            style_checked=False,
            updated_at=git_commit_time(repo),
            skills=list(raw["skills"]),
            domains=list(raw["domains"]),
            local_path=raw["repo_dir"],
        )
        try:
            assert_clean(card, where=f"seed {card.project_id}")
        except ValueError as exc:
            report["rejected"].append({"project_id": card.project_id, "reason": str(exc)})
            continue
        verified_card, verdict = verify_card(card, repo)
        if not verdict.passed:
            report["rejected"].append({"project_id": card.project_id, "verdict": verdict.to_dict()})
            continue
        registry.upsert(verified_card)
        report["registered"].append(
            {
                "project_id": card.project_id,
                "category": card.category,
                "metrics_verified": len(verified_card.verified_metrics),
            }
        )
    registry.export_json(json_path)
    report["count"] = len(registry)
    registry.close()
    return report


__all__ = ["seed_registry", "DEFAULT_CLONES", "DEFAULT_SEED", "replace"]
