"""Resolve the real registry source of truth for Secure Store import and verify.

SQLite at ``data/project_registry.db`` is the source of truth. The JSON file at
``data/project_registry.json`` is the deterministic export used only when the
SQLite database is absent.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from ares_loop.registry import ProjectRegistry
from ares_loop.schema import ProjectCard
from ares_loop.seed import PACKAGE_ROOT

DEFAULT_REGISTRY_DB = PACKAGE_ROOT / "data" / "project_registry.db"
DEFAULT_REGISTRY_JSON = PACKAGE_ROOT / "data" / "project_registry.json"


@dataclass(frozen=True)
class RegistrySource:
    kind: str
    path: Path
    role: str

    def to_dict(self) -> dict[str, str]:
        return {"kind": self.kind, "path": str(self.path), "role": self.role}


def default_registry_db() -> Path:
    raw = os.environ.get("ARES_REGISTRY_DB")
    return Path(raw) if raw else DEFAULT_REGISTRY_DB


def default_registry_json() -> Path:
    raw = os.environ.get("ARES_REGISTRY_JSON")
    return Path(raw) if raw else DEFAULT_REGISTRY_JSON


def resolve_real_source(
    *,
    from_sqlite: str | Path | None = None,
    from_json: str | Path | None = None,
) -> RegistrySource:
    if from_sqlite and from_json:
        raise ValueError("pass only one of --from-sqlite or --from-json")
    if from_sqlite:
        path = Path(from_sqlite)
        if not path.is_file():
            raise FileNotFoundError(f"SQLite registry not found: {path}")
        return RegistrySource("sqlite", path, "explicit SQLite path")
    if from_json:
        path = Path(from_json)
        if not path.is_file():
            raise FileNotFoundError(f"JSON registry export not found: {path}")
        return RegistrySource("json", path, "explicit JSON export")

    db_path = default_registry_db()
    if db_path.is_file():
        return RegistrySource("sqlite", db_path, "SQLite source of truth")

    json_path = default_registry_json()
    if json_path.is_file():
        return RegistrySource(
            "json",
            json_path,
            "JSON export fallback; SQLite source of truth is missing",
        )

    raise FileNotFoundError(
        "No real registry found. Expected SQLite source of truth at "
        f"{db_path} or JSON export at {json_path}. Run 'ares-loop seed' first."
    )


def load_source_cards(source: RegistrySource) -> list[ProjectCard]:
    if source.kind == "sqlite":
        registry = ProjectRegistry(source.path)
        try:
            return registry.list()
        finally:
            registry.close()
    if source.kind == "json":
        return ProjectRegistry.load_json(source.path)
    raise ValueError(f"unknown registry source kind: {source.kind}")


def project_summaries(cards: list[ProjectCard]) -> list[dict[str, str]]:
    return [{"project_id": card.project_id, "name": card.name} for card in cards]
