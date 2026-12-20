"""Strict exclusion guard shared by the registry, workflows, and eval harness.

Kevin's rules: never put ple-harness, UdaPlay, Marketeq, SAS, forked repos, or
kevinpinard.studio on resumes or in the registry. EasyApplier / ApplyAgent are
also excluded by candidate-profile.json (strict_exclusions.repos_excluded).
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from typing import Any

# Term -> matching regex. Short tokens use word boundaries so "usage" or
# "Texas" never trip the SAS rule.
EXCLUDED_TERMS: dict[str, re.Pattern[str]] = {
    "ple-harness": re.compile(r"ple[-_ ]?harness", re.IGNORECASE),
    "UdaPlay": re.compile(r"uda[-_ ]?play", re.IGNORECASE),
    "Marketeq": re.compile(r"marketeq", re.IGNORECASE),
    "SAS": re.compile(r"\bSAS\b"),
    "kevinpinard.studio": re.compile(r"kevinpinard\.studio", re.IGNORECASE),
    "EasyApplier": re.compile(r"easy[-_ ]?applier", re.IGNORECASE),
    "ApplyAgent": re.compile(r"apply[-_ ]?agent", re.IGNORECASE),
}

# Known forks on Kevin's GitHub (excluded from resumes by rule).
KNOWN_FORKS: tuple[str, ...] = (
    "OpenMausBot",
    "devfest-florida-2026-webxr-voice-workshop",
    "ShadowMCP",
    "react-native-multi-tv-app-sample",
    "awesome-llm-apps",
    "hackathons-HACKUNIVERSITYWORLDWIDE",
    "i2cdevlib",
    "specs-driven-development-spring-angular",
    "realnews",
    "elephant-goldfish-model",
    "ask-my-data",
    "305HACKFIESTA-hackathon-project",
)
_FORK_PATTERNS = [re.compile(re.escape(f), re.IGNORECASE) for f in KNOWN_FORKS]


class ExclusionError(ValueError):
    """Raised when excluded content tries to enter the registry or a resume."""


def find_excluded(text: str) -> list[str]:
    hits = [term for term, pat in EXCLUDED_TERMS.items() if pat.search(text)]
    hits += [f"fork:{f}" for f, pat in zip(KNOWN_FORKS, _FORK_PATTERNS, strict=True) if pat.search(text)]
    return hits


def iter_strings(obj: Any) -> Iterable[str]:
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield str(k)
            yield from iter_strings(v)
    elif isinstance(obj, (list, tuple, set)):
        for v in obj:
            yield from iter_strings(v)
    elif hasattr(obj, "to_dict"):
        yield from iter_strings(obj.to_dict())


def scan(obj: Any) -> list[str]:
    found: set[str] = set()
    for s in iter_strings(obj):
        found.update(find_excluded(s))
    return sorted(found)


def assert_clean(obj: Any, where: str = "content") -> None:
    hits = scan(obj)
    if hits:
        raise ExclusionError(f"Excluded term(s) {hits} found in {where}; refusing to proceed")


def redact_excluded_lines(text: str) -> str:
    """Drop lines containing excluded terms (used for third-party JD text)."""
    return "\n".join(line for line in text.splitlines() if not find_excluded(line))


def dumps(obj: Any) -> str:
    return json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
