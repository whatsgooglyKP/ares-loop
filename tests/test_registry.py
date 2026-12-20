import json
from dataclasses import replace

import pytest

from ares_loop.exclusions import ExclusionError, find_excluded
from ares_loop.registry import ProjectRegistry
from ares_loop.schema import ProjectCard, VerifiedMetric


def make_card(pid="alpha", **kw):
    base = dict(
        project_id=pid,
        name=pid.title(),
        category="Personal",
        repo_url=f"https://github.com/whatsgooglyKP/{pid}",
        problem="p",
        solution="s",
        tech_stack=["Python"],
        updated_at="2026-12-19T20:07:53-05:00",
        metrics=[VerifiedMetric("acc", 88.4, "%", "README.md", "88.40%", verified=True)],
    )
    base.update(kw)
    return ProjectCard(**base)


def test_crud(tmp_path):
    reg = ProjectRegistry(tmp_path / "r.db")
    reg.upsert(make_card("beta"))
    reg.upsert(make_card("alpha"))
    assert len(reg) == 2
    assert [c.project_id for c in reg.list()] == ["alpha", "beta"]
    assert reg.get("alpha").name == "Alpha"
    reg.upsert(replace(make_card("alpha"), name="Alpha v2"))
    assert reg.get("alpha").name == "Alpha v2" and len(reg) == 2
    assert reg.delete("beta") and not reg.delete("beta")
    assert reg.get("missing") is None
    reg.close()


@pytest.mark.parametrize("term", ["ple-harness", "UdaPlay", "Marketeq Digital", "SAS", "kevinpinard.studio"])
def test_exclusion_guard_rejects(tmp_path, term):
    reg = ProjectRegistry(tmp_path / "r.db")
    with pytest.raises(ExclusionError):
        reg.upsert(make_card("bad", solution=f"Built with {term}"))
    assert len(reg) == 0
    reg.close()


def test_exclusion_guard_rejects_forks_and_metric_text(tmp_path):
    reg = ProjectRegistry(tmp_path / "r.db")
    with pytest.raises(ExclusionError):
        reg.upsert(make_card("f", repo_url="https://github.com/whatsgooglyKP/awesome-llm-apps"))
    bad_metric = VerifiedMetric("score", 1, "", "README.md", "SAS output 1", verified=True)
    with pytest.raises(ExclusionError):
        reg.upsert(make_card("m", metrics=[bad_metric]))
    reg.close()


def test_sas_word_boundary():
    assert find_excluded("usage in Texas and assessment") == []
    assert find_excluded("Built with SAS") == ["SAS"]


def test_unverified_metric_cannot_be_registered(tmp_path):
    reg = ProjectRegistry(tmp_path / "r.db")
    m = VerifiedMetric("acc", 99.0, "%", "README.md", "99%", verified=False)
    with pytest.raises(ValueError, match="unverified"):
        reg.upsert(make_card("u", metrics=[m]))
    reg.close()


def test_json_export_deterministic(tmp_path):
    outs = []
    for i in range(2):
        reg = ProjectRegistry(tmp_path / f"r{i}.db")
        reg.upsert(make_card("beta"))
        reg.upsert(make_card("alpha"))
        outs.append(reg.export_json(tmp_path / f"r{i}.json").read_text())
        reg.close()
    assert outs[0] == outs[1]
    assert json.loads(outs[0])["count"] == 2
    assert [c.project_id for c in ProjectRegistry.load_json(tmp_path / "r0.json")] == ["alpha", "beta"]
