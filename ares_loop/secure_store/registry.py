"""PostgreSQL implementation of the verified project registry CRUD surface."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from ares_loop.exclusions import assert_clean, dumps
from ares_loop.schema import ProjectCard


def _parse_updated_at(value: str) -> datetime | None:
    if not value:
        return None
    cleaned = value.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(cleaned)
    except ValueError:
        return None


class PostgresProjectRegistry:
    """CRUD over verified ProjectCards stored in PostgreSQL."""

    def __init__(self, conn: Any):
        self.conn = conn

    def close(self) -> None:
        self.conn.close()

    def reset(self) -> None:
        self.conn.execute("DELETE FROM projects")
        self.conn.commit()

    def upsert(self, card: ProjectCard) -> None:
        if not isinstance(card, ProjectCard):
            raise TypeError("upsert expects a ProjectCard")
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
            """
            INSERT INTO projects (project_id, name, category, card_json, skills, updated_at)
            VALUES (%s, %s, %s, %s::jsonb, %s, %s)
            ON CONFLICT (project_id) DO UPDATE SET
                name = EXCLUDED.name,
                category = EXCLUDED.category,
                card_json = EXCLUDED.card_json,
                skills = EXCLUDED.skills,
                updated_at = EXCLUDED.updated_at
            """,
            (
                card.project_id,
                card.name,
                card.category,
                payload,
                list(card.skills),
                _parse_updated_at(card.updated_at),
            ),
        )
        self.conn.commit()

    def get(self, project_id: str) -> ProjectCard | None:
        row = self.conn.execute("SELECT card_json FROM projects WHERE project_id = %s", (project_id,)).fetchone()
        if not row:
            return None
        payload = row["card_json"]
        if isinstance(payload, str):
            payload = json.loads(payload)
        return ProjectCard.from_dict(payload)

    def list(self) -> list[ProjectCard]:
        rows = self.conn.execute("SELECT card_json FROM projects ORDER BY project_id ASC").fetchall()
        cards: list[ProjectCard] = []
        for row in rows:
            payload = row["card_json"]
            if isinstance(payload, str):
                payload = json.loads(payload)
            cards.append(ProjectCard.from_dict(payload))
        return cards

    def delete(self, project_id: str) -> bool:
        cur = self.conn.execute("DELETE FROM projects WHERE project_id = %s", (project_id,))
        self.conn.commit()
        return cur.rowcount > 0

    def __len__(self) -> int:
        return int(self.conn.execute("SELECT COUNT(*) AS n FROM projects").fetchone()["n"])

    def export_json(self, json_path: str) -> None:
        from pathlib import Path

        path = Path(json_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        cards = [c.to_dict() for c in self.list()]
        assert_clean(cards, where="registry export")
        path.write_text(
            dumps({"schema": "ares-loop.project_registry.v1", "count": len(cards), "projects": cards}),
            encoding="utf-8",
        )
