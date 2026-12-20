from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ares_loop.registry import ProjectRegistry  # noqa: E402
from ares_loop.seed import DEFAULT_CLONES, seed_registry  # noqa: E402

CLONES_AVAILABLE = (DEFAULT_CLONES / "starpulse-qnx").is_dir()
needs_clones = pytest.mark.skipif(not CLONES_AVAILABLE, reason="flagship repo clones not on this machine")


@pytest.fixture()
def seeded(tmp_path: Path):
    if not CLONES_AVAILABLE:
        pytest.skip("flagship repo clones not on this machine")
    db = tmp_path / "registry.db"
    seed_registry(db, tmp_path / "registry.json")
    reg = ProjectRegistry(db)
    yield reg, db
    reg.close()
