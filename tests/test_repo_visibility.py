"""Offline tests for the public-repo link check and hackathon publish gate."""

from __future__ import annotations

import io
import json
import urllib.error
from pathlib import Path

from ares_loop import cli
from ares_loop.repo_visibility import (
    EXCLUDED_AUTO_SHOP_TESTING,
    HOLD_ACTIVE_JUDGING,
    OK_TO_PUBLISH,
    check_public_repo,
    check_public_repos,
    collect_linked_repo_urls,
    evaluate_account_repos,
    extract_repo_urls,
    is_auto_shop_testing_repo,
    normalize_repo_url,
    publish_decision,
)


class _Resp:
    def __init__(self, status: int, url: str) -> None:
        self.status = status
        self._url = url

    def geturl(self) -> str:
        return self._url

    def __enter__(self) -> _Resp:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


def _opener(routes: dict[tuple[str, str], object], calls: list[tuple[str, str, dict[str, str]]]):
    def opener(req, timeout=None):  # noqa: ANN001
        method = req.get_method()
        calls.append((method, req.full_url, dict(req.header_items())))
        outcome = routes[(method, req.full_url)]
        if isinstance(outcome, Exception):
            raise outcome
        return _Resp(int(outcome), req.full_url)

    return opener


def _http_error(url: str, code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(url, code, "err", hdrs=None, fp=io.BytesIO(b""))


PUBLIC = "https://github.com/whatsgooglyKP/ares-loop"
PRIVATE = "https://github.com/whatsgooglyKP/some-private-repo"


def test_http_200_is_public_and_sends_no_auth() -> None:
    calls: list = []
    opener = _opener({("HEAD", PUBLIC): 200}, calls)
    result = check_public_repo(PUBLIC, opener=opener)
    assert result.status == 200
    assert result.public is True
    assert result.method == "HEAD"
    assert calls[0][0] == "HEAD"
    headers = {k.lower(): v for k, v in calls[0][2].items()}
    assert "authorization" not in headers


def test_http_404_is_not_public() -> None:
    calls: list = []
    opener = _opener({("HEAD", PRIVATE): _http_error(PRIVATE, 404)}, calls)
    result = check_public_repo(PRIVATE, opener=opener)
    assert result.status == 404
    assert result.public is False
    assert [c[0] for c in calls] == ["HEAD"]


def test_head_rejected_falls_back_to_get() -> None:
    calls: list = []
    opener = _opener(
        {("HEAD", PUBLIC): _http_error(PUBLIC, 405), ("GET", PUBLIC): 200},
        calls,
    )
    result = check_public_repo(PUBLIC, opener=opener)
    assert result.status == 200
    assert result.public is True
    assert result.method == "GET"
    assert [c[0] for c in calls] == ["HEAD", "GET"]


def test_non_github_url_is_rejected_without_a_request() -> None:
    calls: list = []
    opener = _opener({}, calls)
    result = check_public_repo("https://example.com/whatsgooglyKP/ares-loop", opener=opener)
    assert result.status is None
    assert result.public is False
    assert result.error == "not_a_github_repo_url"
    assert calls == []
    assert normalize_repo_url("https://github.com/features/actions") is None


def test_network_error_is_reported_not_raised() -> None:
    calls: list = []
    err = urllib.error.URLError("offline")
    opener = _opener({("HEAD", PUBLIC): err, ("GET", PUBLIC): err}, calls)
    result = check_public_repo(PUBLIC, opener=opener)
    assert result.status is None
    assert result.public is False
    assert result.error and "URLError" in result.error


def test_duplicate_urls_are_checked_once() -> None:
    calls: list = []
    opener = _opener({("HEAD", PUBLIC): 200}, calls)
    results = check_public_repos([PUBLIC, PUBLIC + "/", PUBLIC + ".git"], opener=opener)
    assert len(results) == 1
    assert len(calls) == 1


def test_extract_repo_urls_strips_paths_and_git_suffix() -> None:
    text = (
        "[repo](https://github.com/whatsgooglyKP/ares-loop) "
        "https://github.com/whatsgooglyKP/ares-loop/actions/workflows/ci.yml "
        "https://github.com/google/or-tools.git"
    )
    assert extract_repo_urls(text) == [PUBLIC, "https://github.com/google/or-tools"]


def test_collect_linked_repo_urls_reads_registry_and_resumes(tmp_path: Path) -> None:
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "project_registry.json").write_text(
        json.dumps({"projects": [{"repo_url": PUBLIC}]}), encoding="utf-8"
    )
    resumes = tmp_path / "out" / "career" / "resumes"
    resumes.mkdir(parents=True)
    (resumes / "role.md").write_text("[GitHub](https://github.com/whatsgooglyKP/starpulse-qnx)", encoding="utf-8")
    found = collect_linked_repo_urls(tmp_path)
    assert set(found) == {PUBLIC, "https://github.com/whatsgooglyKP/starpulse-qnx"}
    assert found[PUBLIC] == ["data/project_registry.json"]


def test_publish_gate_rules() -> None:
    assert publish_decision("ended", excluded=False) == OK_TO_PUBLISH
    assert publish_decision("none", excluded=False) == OK_TO_PUBLISH
    assert publish_decision("active", excluded=False) == HOLD_ACTIVE_JUDGING
    assert publish_decision("unknown", excluded=False) == HOLD_ACTIVE_JUDGING
    assert publish_decision("ended", excluded=True) == EXCLUDED_AUTO_SHOP_TESTING


def test_auto_shop_testing_exclusion_is_specific() -> None:
    assert is_auto_shop_testing_repo("autoshops-obd2-testing-kp", "AutoShops.com OBD2 Android app - testing copy (KP)")
    assert not is_auto_shop_testing_repo("autoshops.com", "AutoShops.com Android app MVP")
    assert not is_auto_shop_testing_repo("NFL-Big-Data-Bowl-2027-Combine-Testing.v1", "NFL Big Data Bowl 2027")


def test_account_repo_decisions_allow_private_skills_but_hold_active_judging() -> None:
    inventory = [
        {"name": "ended-private", "url": "https://github.com/o/ended-private", "isPrivate": True, "description": ""},
        {"name": "starpulse-qnx", "url": "https://github.com/o/starpulse-qnx", "isPrivate": False, "description": ""},
        {"name": "plain", "url": "https://github.com/o/plain", "isPrivate": True, "description": ""},
        {
            "name": "autoshops-obd2-testing-kp",
            "url": "https://github.com/o/autoshops-obd2-testing-kp",
            "isPrivate": True,
            "description": "testing copy",
        },
        {"name": "pico", "url": "https://github.com/o/pico", "isPrivate": True, "description": ""},
    ]
    judging = {
        "ended-private": {"judging_status": "ended", "hackathon_name": "Old Hack"},
        "starpulse-qnx": {"judging_status": "active", "hackathon_name": "QNX Global Hackathon 2026"},
        "pico": {"judging_status": "unknown", "hackathon_name": "PICO"},
    }
    decisions = {d.name: d for d in evaluate_account_repos(inventory, judging)}
    assert decisions["ended-private"].publish_decision == OK_TO_PUBLISH
    assert decisions["ended-private"].skill_evidence_allowed is True
    assert decisions["plain"].judging_status == "none"
    assert decisions["plain"].publish_decision == OK_TO_PUBLISH
    assert decisions["starpulse-qnx"].publish_decision == HOLD_ACTIVE_JUDGING
    assert decisions["pico"].publish_decision == HOLD_ACTIVE_JUDGING
    assert decisions["autoshops-obd2-testing-kp"].publish_decision == EXCLUDED_AUTO_SHOP_TESTING
    assert decisions["autoshops-obd2-testing-kp"].skill_evidence_allowed is False


def test_cli_check_links_exit_code(tmp_path: Path, monkeypatch, capsys) -> None:
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "project_registry.json").write_text(json.dumps({"repo_url": PUBLIC}), encoding="utf-8")

    def fake_checks(urls, timeout=20.0, opener=None):  # noqa: ANN001
        from ares_loop.repo_visibility import LinkCheck

        return [LinkCheck(url=u, status=200, public=True, method="HEAD") for u in urls]

    monkeypatch.setattr(cli, "check_public_repos", fake_checks)
    assert cli.main(["check-links", "--root", str(tmp_path)]) == 0
    assert "linked repo URLs not returning HTTP 200: 0" in capsys.readouterr().out

    def fake_404(urls, timeout=20.0, opener=None):  # noqa: ANN001
        from ares_loop.repo_visibility import LinkCheck

        return [LinkCheck(url=u, status=404, public=False, method="HEAD") for u in urls]

    monkeypatch.setattr(cli, "check_public_repos", fake_404)
    assert cli.main(["check-links", "--root", str(tmp_path)]) == 1
    assert "NOT PUBLIC" in capsys.readouterr().out
