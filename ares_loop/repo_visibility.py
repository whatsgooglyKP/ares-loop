"""Unauthenticated public-repo link check and hackathon publish gate.

Two separate questions, kept separate on purpose:

1. Is a GitHub repo link reachable by a recruiter? `check_public_repos` sends
   unauthenticated HEAD (GET fallback) requests and records the exact status.
   HTTP 200 means public. HTTP 404 means private or missing.
2. May a repo be pushed or made public right now? Since Dec 25, 2026 ares-loop
   may use verified skills from both public and private repos, except auto-shop
   testing repos. Before pushing or making a hackathon repo public, judging must
   have ended. `publish_decision` returns `hold_active_judging` while judging is
   active (or its status is unknown), and `ok_to_publish` when judging ended or
   the repo is not tied to a hackathon.

Standard library only. No GitHub token is read or sent.
"""

from __future__ import annotations

import json
import re
import sqlite3
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

USER_AGENT = "ares-loop-public-repo-check"
GITHUB_REPO_RE = re.compile(
    r"https?://(?:www\.)?github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)",
    re.IGNORECASE,
)
_NON_REPO_OWNERS = {"features", "topics", "orgs", "settings", "marketplace", "sponsors", "about"}
_TEXT_SUFFIXES = {".json", ".md", ".html", ".txt", ".py", ".yml", ".yaml", ".csv"}

JUDGING_ACTIVE = "active"
JUDGING_ENDED = "ended"
JUDGING_NONE = "none"
JUDGING_UNKNOWN = "unknown"
JUDGING_STATUSES = (JUDGING_ACTIVE, JUDGING_ENDED, JUDGING_NONE, JUDGING_UNKNOWN)

OK_TO_PUBLISH = "ok_to_publish"
HOLD_ACTIVE_JUDGING = "hold_active_judging"
EXCLUDED_AUTO_SHOP_TESTING = "excluded_auto_shop_testing"

_AUTO_SHOP_RE = re.compile(r"auto[\s_-]?shops?|hard[\s_-]?up[\s_-]?garage|garage", re.IGNORECASE)
_TESTING_RE = re.compile(r"\btest(?:ing|s)?\b", re.IGNORECASE)


@dataclass
class LinkCheck:
    url: str
    status: int | None
    public: bool
    method: str
    final_url: str | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def normalize_repo_url(url: str) -> str | None:
    """Return https://github.com/<owner>/<repo> or None if not a repo URL."""
    m = GITHUB_REPO_RE.match(url.strip())
    if not m:
        return None
    owner, repo = m.group(1), m.group(2)
    if repo.endswith(".git"):
        repo = repo[: -len(".git")]
    repo = repo.rstrip(".")
    if owner.lower() in _NON_REPO_OWNERS or not repo:
        return None
    return f"https://github.com/{owner}/{repo}"


def extract_repo_urls(text: str) -> list[str]:
    found: list[str] = []
    for m in GITHUB_REPO_RE.finditer(text):
        norm = normalize_repo_url(m.group(0))
        if norm and norm.lower() not in {f.lower() for f in found}:
            found.append(norm)
    return found


def _request(url: str, method: str, timeout: float, opener: Callable[..., Any]) -> tuple[int, str]:
    req = urllib.request.Request(url, method=method, headers={"User-Agent": USER_AGENT})
    try:
        with opener(req, timeout=timeout) as resp:
            return int(resp.status), str(resp.geturl())
    except urllib.error.HTTPError as exc:
        return int(exc.code), url


def check_public_repo(
    url: str,
    timeout: float = 20.0,
    opener: Callable[..., Any] | None = None,
) -> LinkCheck:
    """Unauthenticated visibility check for one GitHub repo URL."""
    opener = opener or urllib.request.urlopen
    norm = normalize_repo_url(url)
    if norm is None:
        return LinkCheck(url=url, status=None, public=False, method="none", error="not_a_github_repo_url")
    errors: list[str] = []
    for method in ("HEAD", "GET"):
        try:
            status, final = _request(norm, method, timeout, opener)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            errors.append(f"{method}: {type(exc).__name__}: {exc}")
            continue
        # Some hosts reject HEAD; fall back to GET before trusting that answer.
        if method == "HEAD" and status in (403, 405, 501):
            errors.append(f"HEAD: HTTP {status}")
            continue
        return LinkCheck(url=norm, status=status, public=status == 200, method=method, final_url=final)
    return LinkCheck(url=norm, status=None, public=False, method="none", error="; ".join(errors) or "network_error")


def check_public_repos(
    urls: Iterable[str],
    timeout: float = 20.0,
    opener: Callable[..., Any] | None = None,
) -> list[LinkCheck]:
    seen: dict[str, None] = {}
    for u in urls:
        key = normalize_repo_url(u) or u
        seen.setdefault(key, None)
    return [check_public_repo(u, timeout=timeout, opener=opener) for u in seen]


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def collect_linked_repo_urls(root: Path) -> dict[str, list[str]]:
    """Map each GitHub repo URL linked by the registry, evidence, or resume outputs to its sources."""
    sources: list[Path] = []
    for rel in (
        "data/project_registry.json",
        "data/seed_projects.json",
        "data/candidate_evidence.json",
    ):
        p = root / rel
        if p.exists():
            sources.append(p)
    for rel in ("out/career", "ares_loop/templates", "site"):
        d = root / rel
        if d.exists():
            sources.extend(sorted(p for p in d.rglob("*") if p.is_file() and p.suffix in _TEXT_SUFFIXES))
    found: dict[str, list[str]] = {}
    for p in sources:
        for u in extract_repo_urls(_read_text(p)):
            found.setdefault(u, []).append(str(p.relative_to(root)))
    db = root / "data" / "project_registry.db"
    if db.exists():
        try:
            conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
            rows = conn.execute("SELECT card_json FROM projects").fetchall()
            conn.close()
        except sqlite3.Error:
            rows = []
        for (card_json,) in rows:
            for u in extract_repo_urls(card_json or ""):
                found.setdefault(u, []).append("data/project_registry.db")
    return found


def is_auto_shop_testing_repo(name: str, description: str = "") -> bool:
    text = f"{name} {description or ''}"
    return bool(_AUTO_SHOP_RE.search(text) and _TESTING_RE.search(text))


def is_auto_shop_repo(name: str, description: str = "") -> bool:
    return bool(_AUTO_SHOP_RE.search(f"{name} {description or ''}"))


@dataclass
class RepoDecision:
    name: str
    url: str
    visibility: str
    http_status: int | None
    is_fork: bool
    auto_shop: bool
    excluded: bool
    hackathon_name: str | None
    judging_status: str
    judging_end_date: str | None
    publish_decision: str
    skill_evidence_allowed: bool
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def publish_decision(judging_status: str, excluded: bool) -> str:
    if excluded:
        return EXCLUDED_AUTO_SHOP_TESTING
    if judging_status in (JUDGING_ENDED, JUDGING_NONE):
        return OK_TO_PUBLISH
    # active, unknown, or any unrecognized value fails closed
    return HOLD_ACTIVE_JUDGING


def evaluate_account_repos(
    inventory: list[dict[str, Any]],
    judging: dict[str, dict[str, Any]],
    checks: dict[str, LinkCheck] | None = None,
) -> list[RepoDecision]:
    """Apply the auto-shop exclusion and the hackathon judging gate to every account repo."""
    judging_ci = {k.lower(): v for k, v in judging.items()}
    out: list[RepoDecision] = []
    for repo in inventory:
        name = str(repo["name"])
        desc = str(repo.get("description") or "")
        url = str(repo.get("url") or f"https://github.com/{name}")
        private = bool(repo.get("isPrivate"))
        rule = judging_ci.get(name.lower(), {})
        status = str(rule.get("judging_status", JUDGING_NONE))
        if status not in JUDGING_STATUSES:
            status = JUDGING_UNKNOWN
        excluded = is_auto_shop_testing_repo(name, desc)
        check = (checks or {}).get(url.lower())
        notes: list[str] = []
        if is_auto_shop_repo(name, desc) and not excluded:
            notes.append("auto-shop repo, not a testing copy: not excluded by the testing-repo rule")
        if check is not None and check.status is not None:
            if private and check.status == 200:
                notes.append("listed private but unauthenticated request returned 200")
            if not private and check.status != 200:
                notes.append(f"listed public but unauthenticated request returned {check.status}")
        out.append(
            RepoDecision(
                name=name,
                url=url,
                visibility="private" if private else "public",
                http_status=check.status if check is not None else None,
                is_fork=bool(repo.get("isFork")),
                auto_shop=is_auto_shop_repo(name, desc),
                excluded=excluded,
                hackathon_name=rule.get("hackathon_name"),
                judging_status=status,
                judging_end_date=rule.get("judging_end_date"),
                publish_decision=publish_decision(status, excluded),
                skill_evidence_allowed=not excluded,
                notes=notes,
            )
        )
    return out


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))
