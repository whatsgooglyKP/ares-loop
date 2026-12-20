"""Workflow 1 - Hackathon Shipper: repo -> verified ProjectCard + edit plan + submission draft.

Irreversible edges (submitting the hackathon entry, publishing the video) always
stop at PENDING_HUMAN_APPROVAL gates.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, replace
from pathlib import Path

from .exclusions import assert_clean, dumps
from .registry import ProjectRegistry
from .schema import ApprovalGate, ProjectCard, assert_gates_block
from .verifier import verify_card

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv"}


def _git(repo: Path, *args: str) -> str:
    try:
        return subprocess.check_output(["git", "-C", str(repo), *args], text=True, stderr=subprocess.DEVNULL).strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return ""


def _walk_files(repo: Path):
    for p in sorted(repo.rglob("*")):
        if any(part in SKIP_DIRS for part in p.relative_to(repo).parts):
            continue
        if p.is_file():
            yield p


def inspect_repo(repo: Path) -> dict:
    files = list(_walk_files(repo))
    rel = [str(p.relative_to(repo)) for p in files]
    tests = [
        r
        for r in rel
        if Path(r).name.startswith("test_")
        and r.endswith(".py")
        or r.endswith("Test.kt")
        or r.endswith(".test.mjs")
        or r.endswith(".test.js")
        or r.endswith(".test.ts")
    ]
    ci = [r for r in rel if r.startswith(".github/workflows/") and r.endswith((".yml", ".yaml"))]
    status = _git(repo, "status", "--porcelain")
    readme = repo / "README.md"
    return {
        "repo": repo.name,
        "is_git_repo": (repo / ".git").exists(),
        "branch": _git(repo, "rev-parse", "--abbrev-ref", "HEAD"),
        "head_commit": _git(repo, "rev-parse", "--short", "HEAD"),
        "head_commit_time": _git(repo, "log", "-1", "--format=%cI"),
        "dirty_paths": sorted(line[3:] for line in status.splitlines() if line.strip()),
        "has_readme": readme.is_file(),
        "readme_bytes": readme.stat().st_size if readme.is_file() else 0,
        "has_license": any((repo / n).exists() for n in ("LICENSE", "LICENSE.md", "LICENSE.txt")),
        "test_files": tests,
        "test_file_count": len(tests),
        "ci_workflows": ci,
        "has_ci": bool(ci),
    }


def build_edit_plan(card: ProjectCard) -> dict:
    """Structured edit plan for the Remotion + GSAP + FFmpeg video editor.

    House style comes from portfolio-video-engine/video-editor-house-style-brief.md.
    Only verified metrics may appear on screen.
    """
    metrics = [
        {"label": m.name, "value": m.value, "unit": m.unit, "evidence": f"{m.evidence_file}: {m.evidence_quote}"}
        for m in card.verified_metrics
    ]
    links = {"github_repo": card.repo_url}
    if card.live_url:
        links["live_demo"] = card.live_url
    if card.video_url:
        links["existing_demo_video"] = card.video_url
    credit = None
    if "305" in card.name:
        credit = "305 HackShells EmpowHER, hosted by FIU - thank you to FIU"
    return {
        "schema": "ares-loop.edit_plan.v1",
        "status": "DRAFT_EDIT_PLAN_AWAITING_APPROVAL",
        "project_id": card.project_id,
        "project_name": card.name,
        "category": card.category,
        "toolchain": ["Remotion", "GSAP", "FFmpeg"],
        "footage_policy": {
            "real_footage_only": True,
            "no_fake_ui_or_mock_data_as_live": True,
            "label_simulations": True,
            "never_modify_originals": True,
        },
        "deliverables": [
            {
                "name": "full_demo",
                "aspect": "16:9",
                "resolution": "1920x1080",
                "fps": 30,
                "length_s": [120, 180],
                "codec": "H.264 + AAC 48 kHz",
            },
            {"name": "short_vertical", "aspect": "9:16", "resolution": "1080x1920", "length_s": [30, 60]},
            {"name": "thumbnails", "count": 3, "resolution": "1280x720"},
        ],
        "timeline_beats": [
            {"t": "0:00-0:10", "beat": "hook_problem", "on_screen": card.problem},
            {"t": "0:10-0:25", "beat": "what_it_is", "on_screen": card.solution, "stack_chips": card.tech_stack},
            {
                "t": "0:25-1:45",
                "beat": "live_demo",
                "source": "real screen/device/field footage",
                "punch_in_zoom_pct": [110, 140],
                "avg_shot_max_s": 6,
            },
            {"t": "1:45-2:20", "beat": "proof_metrics", "gsap_metric_counters": metrics},
            {
                "t": "2:20-2:35",
                "beat": "contribution_and_limits",
                "on_screen": "What I built, what is real vs simulated, honest limits",
            },
            {"t": "last 5-8 s", "beat": "end_card", "hold_min_s": 4},
        ],
        "audio": {
            "integrated_loudness_lufs": -14,
            "tolerance_lufs": 1,
            "true_peak_max_dbtp": -1.0,
            "music_under_narration_lufs": [-30, -25],
        },
        "captions": {
            "burned_in": True,
            "export_srt": True,
            "max_lines": 2,
            "max_chars_per_line": 42,
            "emphasize_metrics": True,
        },
        "end_card": {
            "lines": [
                card.name,
                "Built by Kevin Pinard",
                "github.com/whatsgooglyKP",
                "X: @breakfixer",
                "linkedin.com/in/pinardkevin",
            ],
            "links": links,
            "note": "kevinpinard.studio is allowed on video end cards only; never on resumes.",
        },
        "public_credit": credit,
        "thumbnail_checklist_taste_skill_hallmark": [
            "One clear focal point; project name readable at small size",
            "Real product frame, not a generic AI-looking template",
            "At most one verified headline metric",
            "Consistent brand fonts/colors across projects",
            "No keys, tokens, emails, or personal paths visible",
        ],
        "content_lead_hard_fails": [
            "Any leaked key/token/PII on screen",
            "Metric on screen that is not in the verified registry",
            "305 HackShells shown without thanking FIU",
            "Mention of online-only hackathon limits, Marketeq, EasyApplier, UdaPlay, or forks",
        ],
    }


def build_submission_draft(card: ProjectCard) -> str:
    links = [f"- GitHub: {card.repo_url}"]
    if card.live_url:
        links.append(f"- Live / notebook: {card.live_url}")
    if card.video_url:
        links.append(f"- Demo video: {card.video_url}")
    metric_lines = [
        f"- **{m.name}:** {format(m.value, 'g')} {m.unit}".rstrip() + f" _(evidence: {m.evidence_file})_"
        for m in card.verified_metrics
    ] or ["- _No verified numeric metrics yet; do not add numbers until the claim verifier passes them._"]
    label = "Student project" if card.category == "Student" else "Personal project"
    return "\n".join(
        [
            f"# {card.name}",
            "",
            f"*{label} - DRAFT for Kevin's review. Not submitted.*",
            "",
            "## Problem",
            card.problem,
            "",
            "## Solution",
            card.solution,
            "",
            "## Verified results",
            *metric_lines,
            "",
            "## Built with",
            ", ".join(card.tech_stack),
            "",
            "## Links",
            *links,
            "",
        ]
    )


@dataclass
class ShipResult:
    project_id: str
    inspection: dict
    verdict: dict
    registered: bool
    artifacts: dict[str, str]
    gates: list[ApprovalGate]
    workflow_state: str

    def to_dict(self) -> dict:
        return {
            "project_id": self.project_id,
            "workflow_state": self.workflow_state,
            "registered": self.registered,
            "inspection": self.inspection,
            "claim_verification": self.verdict,
            "artifacts": self.artifacts,
            "gates": [g.to_dict() for g in self.gates],
        }


def ship(
    repo: Path,
    card: ProjectCard,
    out_dir: Path,
    registry: ProjectRegistry | None = None,
) -> ShipResult:
    repo = Path(repo)
    out = Path(out_dir) / card.project_id
    out.mkdir(parents=True, exist_ok=True)
    inspection = inspect_repo(repo)
    verified_card, verdict = verify_card(card, repo)
    verified_card = replace(
        verified_card,
        metrics=[m for m in verified_card.metrics if m.verified],
        ci_passing=card.ci_passing,
    )
    registered = False
    if registry is not None and verdict.passed:
        registry.upsert(verified_card)
        registered = True

    artifacts: dict[str, str] = {}
    plan_path = out / "edit_plan.json"
    plan_path.write_text(dumps(build_edit_plan(verified_card)), encoding="utf-8")
    artifacts["edit_plan"] = str(plan_path)

    draft_path = out / "submission_draft.md"
    draft = build_submission_draft(verified_card)
    assert_clean(draft, where="submission draft")
    draft_path.write_text(draft, encoding="utf-8")
    artifacts["submission_draft"] = str(draft_path)

    card_path = out / "project_card.json"
    card_path.write_text(dumps(verified_card.to_dict()), encoding="utf-8")
    artifacts["project_card"] = str(card_path)

    gates = [
        ApprovalGate(
            action_type="submit_hackathon",
            artifact_path=str(draft_path),
            reason="APPROVAL_REQUIRED: Kevin reviews and submits the hackathon entry himself.",
        ),
        ApprovalGate(
            action_type="publish_media",
            artifact_path=str(plan_path),
            reason="APPROVAL_REQUIRED: edit plan must be approved before rendering; Kevin publishes video himself.",
        ),
    ]
    assert_gates_block(gates, ("submit_hackathon", "publish_media"))
    state = "APPROVAL_REQUIRED" if verdict.passed else "BLOCKED_UNVERIFIED_CLAIMS"
    result = ShipResult(card.project_id, inspection, verdict.to_dict(), registered, artifacts, gates, state)
    (out / "ship_result.json").write_text(dumps(result.to_dict()), encoding="utf-8")
    artifacts["ship_result"] = str(out / "ship_result.json")
    return result
