"""Synthetic project records for local import, parity, and timing checks."""

from __future__ import annotations

from pathlib import Path

from ares_loop.registry import ProjectRegistry
from ares_loop.schema import ProjectCard, VerifiedMetric


def make_synthetic_card(index: int) -> ProjectCard:
    pid = f"synth-{index:05d}"
    category = "Personal" if index % 2 == 0 else "Student"
    skills = ["Python", "SQL"] if index % 3 == 0 else ["Python"]
    score = float(index % 100)
    return ProjectCard(
        project_id=pid,
        name=f"Synthetic Project {index:05d}",
        category=category,  # type: ignore[arg-type]
        repo_url=f"https://example.com/synthetic/{pid}",
        problem="Synthetic problem statement for local Secure Store testing.",
        solution="Synthetic solution statement for local Secure Store testing.",
        tech_stack=["Python", "PostgreSQL"],
        metrics=[
            VerifiedMetric(
                name="score",
                value=score,
                unit="%",
                evidence_file="README.md",
                evidence_quote=f"{int(score)}%",
                verified=True,
            )
        ],
        live_url=None,
        video_url=None,
        ci_passing=True,
        style_checked=False,
        updated_at="2026-12-31T00:00:00Z",
        skills=skills,
        domains=["testing", "synthetic"],
        local_path=pid,
    )


def synthetic_cards(count: int) -> list[ProjectCard]:
    if count < 1:
        raise ValueError("count must be >= 1")
    return [make_synthetic_card(i) for i in range(1, count + 1)]


def write_synthetic_sqlite(db_path: Path, count: int = 25) -> list[ProjectCard]:
    cards = synthetic_cards(count)
    registry = ProjectRegistry(db_path)
    registry.reset()
    for card in cards:
        registry.upsert(card)
    registry.close()
    return cards
