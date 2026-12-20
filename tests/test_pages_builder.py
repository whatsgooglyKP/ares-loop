"""Tests for the static GitHub Pages builder."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ares_loop.exclusions import ExclusionError, find_excluded
from ares_loop.pages_builder import build_pages


def test_build_pages_generates_clean_html(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parent.parent
    out_dir = tmp_path / "site"
    index = build_pages(
        registry_json=root / "data" / "project_registry.json",
        career_json=root / "out" / "career" / "career_result.json",
        eval_json=root / "evals" / "eval_report.json",
        out_dir=out_dir,
    )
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
