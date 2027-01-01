"""Compare PostgreSQL project rows with the original SQLite or JSON store."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ares_loop.registry import ProjectRegistry
from ares_loop.schema import ProjectCard

from .registry import PostgresProjectRegistry


def _canonical(card: ProjectCard) -> str:
    return json.dumps(card.to_dict(), sort_keys=True, ensure_ascii=False)


def compare_cards(source: list[ProjectCard], target: list[ProjectCard]) -> dict[str, Any]:
    src = {c.project_id: _canonical(c) for c in source}
    dst = {c.project_id: _canonical(c) for c in target}
    missing = sorted(set(src) - set(dst))
    extra = sorted(set(dst) - set(src))
    mismatched = sorted(pid for pid in set(src) & set(dst) if src[pid] != dst[pid])
    return {
        "match": not missing and not extra and not mismatched,
        "sqlite_count": len(src),
        "postgres_count": len(dst),
        "missing_in_postgres": missing,
        "extra_in_postgres": extra,
        "mismatched": mismatched,
    }


def parity_sqlite(sqlite_path: Path, pg_registry: PostgresProjectRegistry) -> dict[str, Any]:
    source = ProjectRegistry(sqlite_path)
    try:
        cards = source.list()
    finally:
        source.close()
    return compare_cards(cards, pg_registry.list())


def parity_json(json_path: Path, pg_registry: PostgresProjectRegistry) -> dict[str, Any]:
    cards = ProjectRegistry.load_json(json_path)
    report = compare_cards(cards, pg_registry.list())
    report["source_count"] = len(cards)
    return report
