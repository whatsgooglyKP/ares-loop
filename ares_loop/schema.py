"""Strict, dependency-free schemas for ares-loop.

Every record is a frozen dataclass that validates itself in __post_init__.
Invalid values raise SchemaError; unknown enum values are rejected.
"""

from __future__ import annotations

import dataclasses
import re
from dataclasses import dataclass, field
from typing import Any, ClassVar, Literal, get_args
from urllib.parse import urlparse

Category = Literal["Personal", "Student", "Hackathon"]
RoleType = Literal["internship", "full_time"]
ActionType = Literal["submit_hackathon", "publish_media", "submit_application"]
GateStatus = Literal["PENDING_HUMAN_APPROVAL", "APPROVED", "REJECTED"]

GATED_ACTIONS: tuple[str, ...] = ("submit_hackathon", "publish_media", "submit_application")
PENDING = "PENDING_HUMAN_APPROVAL"

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:[+-]\d{2}:\d{2}|Z)$")


class SchemaError(ValueError):
    """Raised when a record violates its schema."""


def _req_str(obj: Any, name: str, allow_empty: bool = False) -> None:
    value = getattr(obj, name)
    if not isinstance(value, str):
        raise SchemaError(f"{type(obj).__name__}.{name} must be a string")
    if not allow_empty and not value.strip():
        raise SchemaError(f"{type(obj).__name__}.{name} must be a non-empty string")


def _opt_url(obj: Any, name: str) -> None:
    value = getattr(obj, name)
    if value is None:
        return
    if not isinstance(value, str):
        raise SchemaError(f"{type(obj).__name__}.{name} must be a string or null")
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise SchemaError(f"{type(obj).__name__}.{name} must be an http(s) URL, got {value!r}")


def _str_list(obj: Any, name: str) -> None:
    value = getattr(obj, name)
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise SchemaError(f"{type(obj).__name__}.{name} must be a list of non-empty strings")


def _literal(obj: Any, name: str, literal: Any) -> None:
    if getattr(obj, name) not in get_args(literal):
        raise SchemaError(f"{type(obj).__name__}.{name} must be one of {get_args(literal)}, got {getattr(obj, name)!r}")


def _bool(obj: Any, name: str) -> None:
    if not isinstance(getattr(obj, name), bool):
        raise SchemaError(f"{type(obj).__name__}.{name} must be a bool")


def _ident(obj: Any, name: str) -> None:
    _req_str(obj, name)
    if not _ID_RE.match(getattr(obj, name)):
        raise SchemaError(f"{type(obj).__name__}.{name} must match {_ID_RE.pattern}")


class _Record:
    """Common (de)serialization helpers."""

    _nested: ClassVar[dict[str, type]] = {}

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)  # type: ignore[call-overload]

    @classmethod
    def from_dict(cls, data: dict[str, Any]):
        if not isinstance(data, dict):
            raise SchemaError(f"{cls.__name__} expects an object")
        names = {f.name for f in dataclasses.fields(cls)}  # type: ignore[arg-type]
        unknown = set(data) - names
        if unknown:
            raise SchemaError(f"{cls.__name__} got unknown fields: {sorted(unknown)}")
        kwargs = dict(data)
        for key, nested in cls._nested.items():
            if key in kwargs and kwargs[key] is not None:
                kwargs[key] = [nested.from_dict(v) if isinstance(v, dict) else v for v in kwargs[key]]
        try:
            return cls(**kwargs)
        except TypeError as exc:  # missing required field
            raise SchemaError(f"{cls.__name__}: {exc}") from exc


@dataclass(frozen=True)
class VerifiedMetric(_Record):
    name: str
    value: float
    unit: str
    evidence_file: str
    evidence_quote: str
    verified: bool = False

    def __post_init__(self) -> None:
        _req_str(self, "name")
        if isinstance(self.value, bool) or not isinstance(self.value, (int, float)):
            raise SchemaError("VerifiedMetric.value must be a number")
        _req_str(self, "unit", allow_empty=True)
        _req_str(self, "evidence_file")
        _req_str(self, "evidence_quote")
        _bool(self, "verified")
        if self.evidence_file.startswith("/") or ".." in self.evidence_file.split("/"):
            raise SchemaError("VerifiedMetric.evidence_file must be a relative path inside the repo")


@dataclass(frozen=True)
class ProjectCard(_Record):
    project_id: str
    name: str
    category: Category
    repo_url: str
    problem: str
    solution: str
    tech_stack: list[str]
    metrics: list[VerifiedMetric] = field(default_factory=list)
    live_url: str | None = None
    video_url: str | None = None
    ci_passing: bool = False
    style_checked: bool = False
    updated_at: str = ""
    skills: list[str] = field(default_factory=list)
    domains: list[str] = field(default_factory=list)
    local_path: str | None = None

    _nested: ClassVar[dict[str, type]] = {"metrics": VerifiedMetric}

    def __post_init__(self) -> None:
        _ident(self, "project_id")
        _req_str(self, "name")
        _literal(self, "category", Category)
        _req_str(self, "repo_url")
        _opt_url(self, "repo_url")
        _opt_url(self, "live_url")
        _opt_url(self, "video_url")
        _req_str(self, "problem")
        _req_str(self, "solution")
        _str_list(self, "tech_stack")
        _str_list(self, "skills")
        _str_list(self, "domains")
        if not isinstance(self.metrics, list) or not all(isinstance(m, VerifiedMetric) for m in self.metrics):
            raise SchemaError("ProjectCard.metrics must be a list of VerifiedMetric")
        _bool(self, "ci_passing")
        _bool(self, "style_checked")
        if not isinstance(self.updated_at, str) or not _ISO_RE.match(self.updated_at):
            raise SchemaError("ProjectCard.updated_at must be an ISO-8601 timestamp with offset")
        if self.local_path is not None and not isinstance(self.local_path, str):
            raise SchemaError("ProjectCard.local_path must be a string or null")

    @property
    def verified_metrics(self) -> list[VerifiedMetric]:
        return [m for m in self.metrics if m.verified]


@dataclass(frozen=True)
class JobPosting(_Record):
    job_id: str
    company: str
    title: str
    url: str
    role_type: RoleType
    required_skills: list[str]
    preferred_skills: list[str] = field(default_factory=list)
    description: str = ""
    domains: list[str] = field(default_factory=list)
    source_file: str | None = None

    def __post_init__(self) -> None:
        _ident(self, "job_id")
        _req_str(self, "company")
        _req_str(self, "title")
        _req_str(self, "url")
        _opt_url(self, "url")
        _literal(self, "role_type", RoleType)
        _str_list(self, "required_skills")
        _str_list(self, "preferred_skills")
        _str_list(self, "domains")
        _req_str(self, "description", allow_empty=True)


@dataclass(frozen=True)
class SkillGap(_Record):
    skill: str
    frequency: int
    job_ids: list[str]
    companies: list[str]
    in_candidate_profile: bool = False
    gap_type: str = "net_new_skill_gap"

    def __post_init__(self) -> None:
        _req_str(self, "skill")
        if not isinstance(self.frequency, int) or isinstance(self.frequency, bool) or self.frequency < 1:
            raise SchemaError("SkillGap.frequency must be a positive int")
        _str_list(self, "job_ids")
        _str_list(self, "companies")
        _bool(self, "in_candidate_profile")
        if self.gap_type not in ("net_new_skill_gap", "unrepresented_in_verified_repos"):
            raise SchemaError(f"SkillGap.gap_type invalid: {self.gap_type!r}")


@dataclass(frozen=True)
class NextHackathonSpec(_Record):
    target_companies: list[str]
    missing_skills: list[str]
    frequency: dict[str, int]
    suggested_build_title: str
    acceptance_criteria: list[str]
    recommended_google_or_xai_repos: list[str]
    gaps: list[SkillGap] = field(default_factory=list)
    rationale: str = ""

    _nested: ClassVar[dict[str, type]] = {"gaps": SkillGap}

    def __post_init__(self) -> None:
        _str_list(self, "target_companies")
        _str_list(self, "missing_skills")
        if not isinstance(self.frequency, dict) or not all(
            isinstance(k, str) and isinstance(v, int) for k, v in self.frequency.items()
        ):
            raise SchemaError("NextHackathonSpec.frequency must map skill -> int")
        _req_str(self, "suggested_build_title")
        _str_list(self, "acceptance_criteria")
        _str_list(self, "recommended_google_or_xai_repos")


@dataclass(frozen=True)
class ApprovalGate(_Record):
    action_type: ActionType
    artifact_path: str
    reason: str
    status: GateStatus = PENDING

    def __post_init__(self) -> None:
        _literal(self, "action_type", ActionType)
        _literal(self, "status", GateStatus)
        _req_str(self, "artifact_path")
        _req_str(self, "reason")


def assert_gates_block(gates: list[ApprovalGate], required: tuple[str, ...]) -> None:
    """Hard stop: every required irreversible action must have a PENDING gate."""
    present = {g.action_type for g in gates if g.status == PENDING}
    missing = [a for a in required if a not in present]
    if missing:
        raise RuntimeError(f"APPROVAL_REQUIRED: missing pending human approval gate(s): {missing}")
