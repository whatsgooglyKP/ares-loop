"""Verified Project Registry: SQLite source of truth + deterministic JSON export."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from .exclusions import assert_clean, dumps
from .schema import ProjectCard

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS projects (
    project_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    category TEXT NOT NULL CHECK (category IN ('Personal', 'Student', 'Hackathon')),
    card_json TEXT NOT NULL
);
"""


class ProjectRegistry:
    """Deterministic CRUD over verified ProjectCards."""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.executescript(SCHEMA_SQL)
        self._ensure_hackathon_category()

    def _ensure_hackathon_category(self) -> None:
        """Widen the category CHECK on databases created before Hackathon existed."""
        row = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'projects'"
        ).fetchone()
        if row is None or "Hackathon" in (row[0] or ""):
            return
        self.conn.executescript(
            """
            CREATE TABLE projects_new (
                project_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                category TEXT NOT NULL CHECK (category IN ('Personal', 'Student', 'Hackathon')),
                card_json TEXT NOT NULL
            );
            INSERT INTO projects_new (project_id, name, category, card_json)
            SELECT project_id, name, category, card_json FROM projects;
            DROP TABLE projects;
            ALTER TABLE projects_new RENAME TO projects;
            """
        )
        self.conn.commit()

    # -- lifecycle -----------------------------------------------------
    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> ProjectRegistry:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def reset(self) -> None:
        self.conn.execute("DELETE FROM projects")
        self.conn.commit()

    # -- CRUD ----------------------------------------------------------
    def upsert(self, card: ProjectCard) -> None:
        if not isinstance(card, ProjectCard):
            raise TypeError("upsert expects a ProjectCard")
        # Re-validate (defensive against mutated nested objects) and guard.
        card = ProjectCard.from_dict(card.to_dict())
        assert_clean(card, where=f"project card {card.project_id}")
        unverified = [m.name for m in card.metrics if not m.verified]
        if unverified:
            raise ValueError(
                f"Project {card.project_id} has unverified metric(s) {unverified}; "
                "run the claim verifier before registering"
            )
        payload = json.dumps(card.to_dict(), sort_keys=True, ensure_ascii=False)
        self.conn.execute(
            "INSERT INTO projects (project_id, name, category, card_json) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(project_id) DO UPDATE SET name=excluded.name, "
            "category=excluded.category, card_json=excluded.card_json",
            (card.project_id, card.name, card.category, payload),
        )
        self.conn.commit()

    def get(self, project_id: str) -> ProjectCard | None:
        row = self.conn.execute("SELECT card_json FROM projects WHERE project_id = ?", (project_id,)).fetchone()
        return ProjectCard.from_dict(json.loads(row[0])) if row else None

    def list(self) -> list[ProjectCard]:
        rows = self.conn.execute("SELECT card_json FROM projects ORDER BY project_id ASC").fetchall()
        return [ProjectCard.from_dict(json.loads(r[0])) for r in rows]

    def delete(self, project_id: str) -> bool:
        cur = self.conn.execute("DELETE FROM projects WHERE project_id = ?", (project_id,))
        self.conn.commit()
        return cur.rowcount > 0

    def __len__(self) -> int:
        return int(self.conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0])

    # -- export --------------------------------------------------------
    def export_json(self, json_path: str | Path) -> Path:
        json_path = Path(json_path)
        json_path.parent.mkdir(parents=True, exist_ok=True)
        cards = [c.to_dict() for c in self.list()]
        assert_clean(cards, where="registry export")
        json_path.write_text(
            dumps({"schema": "ares-loop.project_registry.v1", "count": len(cards), "projects": cards}),
            encoding="utf-8",
        )
        return json_path

    @staticmethod
    def load_json(json_path: str | Path) -> list[ProjectCard]:
        data = json.loads(Path(json_path).read_text(encoding="utf-8"))
        cards = [ProjectCard.from_dict(p) for p in data["projects"]]
        for c in cards:
            assert_clean(c, where=f"project card {c.project_id}")
        return cards
