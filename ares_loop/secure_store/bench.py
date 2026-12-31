"""Before/after query timings on a synthetic dataset."""

from __future__ import annotations

import statistics
import time
from pathlib import Path
from typing import Any

from ares_loop.registry import ProjectRegistry

QUERY_SQL = """
SELECT project_id, name
FROM projects
WHERE name = %s
"""
QUERY_LABEL = "projects WHERE name = 'Synthetic Project 15000' (point lookup)"
FILTER_SQL = """
SELECT project_id, name
FROM projects
WHERE category = %s AND %s = ANY(skills)
ORDER BY project_id ASC
"""
FILTER_LABEL = "projects WHERE category = 'Student' AND skills contains 'SQL'"


def _median_ms(samples: list[float]) -> float:
    return round(statistics.median(samples) * 1000.0, 3)


def _lookup_name(dataset_size: int) -> str:
    target = min(15000, max(1, dataset_size))
    return f"Synthetic Project {target:05d}"


def _time_pg(conn: Any, sql: str, params: tuple[Any, ...], repeats: int = 7) -> float:
    samples: list[float] = []
    for _ in range(repeats):
        start = time.perf_counter()
        conn.execute(sql, params).fetchall()
        samples.append(time.perf_counter() - start)
    return _median_ms(samples)


def _explain(conn: Any, sql: str, params: tuple[Any, ...]) -> list[str]:
    rows = conn.execute("EXPLAIN " + sql, params).fetchall()
    return [next(iter(row.values())) for row in rows]


def _time_sqlite(sqlite_path: Path, lookup_name: str, repeats: int = 7) -> float:
    registry = ProjectRegistry(sqlite_path)
    try:
        samples: list[float] = []
        for _ in range(repeats):
            start = time.perf_counter()
            registry.conn.execute(
                "SELECT project_id, name FROM projects WHERE name = ?",
                (lookup_name,),
            ).fetchall()
            samples.append(time.perf_counter() - start)
        return _median_ms(samples)
    finally:
        registry.close()


def drop_project_indexes(conn: Any) -> None:
    conn.execute("DROP INDEX IF EXISTS idx_projects_card_json")
    conn.execute("DROP INDEX IF EXISTS idx_projects_updated_at")
    conn.execute("DROP INDEX IF EXISTS idx_projects_skills")
    conn.execute("DROP INDEX IF EXISTS idx_projects_name")
    conn.execute("DROP INDEX IF EXISTS idx_projects_category")
    conn.commit()


def restore_project_indexes(conn: Any) -> None:
    from .migrations import SQL_DIR

    conn.execute((SQL_DIR / "002_indexes.sql").read_text(encoding="utf-8"))
    conn.commit()


def benchmark_queries(conn: Any, sqlite_path: Path | None = None) -> dict[str, Any]:
    count = int(conn.execute("SELECT COUNT(*) AS n FROM projects").fetchone()["n"])
    lookup_name = _lookup_name(count)
    drop_project_indexes(conn)
    conn.execute("ANALYZE projects")
    conn.commit()
    before = _time_pg(conn, QUERY_SQL, (lookup_name,))
    before_plan = _explain(conn, QUERY_SQL, (lookup_name,))
    filter_before = _time_pg(conn, FILTER_SQL, ("Student", "SQL"))
    restore_project_indexes(conn)
    conn.execute("ANALYZE projects")
    conn.commit()
    after = _time_pg(conn, QUERY_SQL, (lookup_name,))
    after_plan = _explain(conn, QUERY_SQL, (lookup_name,))
    filter_after = _time_pg(conn, FILTER_SQL, ("Student", "SQL"))
    sqlite_ms = _time_sqlite(sqlite_path, lookup_name) if sqlite_path is not None else None
    return {
        "query": QUERY_LABEL,
        "lookup_name": lookup_name,
        "dataset_size": count,
        "repeats": 7,
        "postgres_before_indexes_ms": before,
        "postgres_after_indexes_ms": after,
        "postgres_before_plan": before_plan,
        "postgres_after_plan": after_plan,
        "filter_query": FILTER_LABEL,
        "filter_before_indexes_ms": filter_before,
        "filter_after_indexes_ms": filter_after,
        "sqlite_ms": sqlite_ms,
        "note": (
            "Median wall time over 7 runs. The point lookup is the before/after index comparison. "
            "The category+skill filter is reported separately because it returns many rows."
        ),
    }
