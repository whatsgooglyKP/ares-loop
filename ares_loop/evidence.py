"""Verified candidate skill evidence across all verified tiers.

Fixes the structural flaw where skill verification only looked at the 7 featured
repos in the project registry plus a stale hardcoded profile skill list.

Verified tiers (a skill needs at least one of these to count as verified):
  * featured_repo       - curated cards in data/project_registry.json
  * github_repo         - other non-forked public repos owned by whatsgooglyKP
  * input_resume        - the candidate's input base resume (work-experience roles
                          such as Orlando Health and Amazon, and core skills)
  * verified_credential - graded Udacity STRONG signals and verified transcripts

Rejected: bare self-claimed profile tags (e.g. linkedin_skill) that have no
backing_evidence pointing at a project, input_resume deliverable, or graded
credential. They are recorded as rejected and never verify a skill.

Skill names stay canonical and clean ("SQL", "Databricks", "Power BI"); the
employer or repo lives only in provenance (source_name).
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from .exclusions import assert_clean, scan
from .schema import ProjectCard
from .skills import canonical

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_EVIDENCE_PATH = PACKAGE_ROOT / "data" / "candidate_evidence.json"
DEFAULT_REGISTRY_JSON = PACKAGE_ROOT / "data" / "project_registry.json"

FEATURED_REPO = "featured_repo"
GITHUB_REPO = "github_repo"
INPUT_RESUME = "input_resume"
VERIFIED_CREDENTIAL = "verified_credential"
VERIFIED_TIERS: tuple[str, ...] = (FEATURED_REPO, GITHUB_REPO, INPUT_RESUME, VERIFIED_CREDENTIAL)
NON_REPO_TIERS: tuple[str, ...] = (GITHUB_REPO, INPUT_RESUME, VERIFIED_CREDENTIAL)

REJECTED_SOURCE_TYPES: frozenset[str] = frozenset(
    {"linkedin_skill", "linkedin_skill_tag", "unverified_profile_claim", "self_claimed_profile_tag"}
)

# Skills that must never be treated as verified, whatever a record claims.
NEVER_VERIFIED: frozenset[str] = frozenset(
    {"BigQuery", "Kubernetes", "Kubernetes / Docker", "Docker", "MongoDB", "EDI"}
)


class EvidenceError(ValueError):
    """Raised when the candidate evidence file is malformed or violates a rule."""


@dataclass(frozen=True)
class EvidenceRecord:
    id: str
    source_type: str
    source_name: str
    evidence_summary: str
    skills: tuple[str, ...]
    evidence_kind: str = ""
    backing_evidence: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        out = {
            "id": self.id,
            "source_type": self.source_type,
            "source_name": self.source_name,
            "evidence_summary": self.evidence_summary,
            "skills": list(self.skills),
        }
        if self.evidence_kind:
            out["evidence_kind"] = self.evidence_kind
        if self.backing_evidence:
            out["backing_evidence"] = list(self.backing_evidence)
        return out


@dataclass
class CandidateEvidence:
    records: list[EvidenceRecord] = field(default_factory=list)
    rejected: list[dict] = field(default_factory=list)
    implications: dict[str, set[str]] = field(default_factory=dict)
    never_verified: set[str] = field(default_factory=lambda: set(NEVER_VERIFIED))

    def _expand(self, raw: str) -> set[str]:
        skill = canonical(raw)
        return {skill} | set(self.implications.get(skill, set())) | set(self.implications.get(raw, set()))

    def provenance(self) -> dict[str, list[dict]]:
        """canonical skill -> list of {tier, source_name, evidence_id} provenance entries."""
        prov: dict[str, list[dict]] = {}
        for rec in self.records:
            for raw in rec.skills:
                for skill in self._expand(raw):
                    if skill in self.never_verified:
                        continue
                    entry = {"tier": rec.source_type, "source_name": rec.source_name, "evidence_id": rec.id}
                    if rec.evidence_kind:
                        entry["evidence_kind"] = rec.evidence_kind
                    if entry not in prov.setdefault(skill, []):
                        prov[skill].append(entry)
        return prov

    def verified_skills(self) -> set[str]:
        return set(self.provenance())

    def tiers_for(self, skill: str) -> list[str]:
        tiers = {p["tier"] for p in self.provenance().get(canonical(skill), [])}
        return [t for t in VERIFIED_TIERS if t in tiers]


def _record_from_dict(item: dict) -> EvidenceRecord:
    for key in ("id", "source_type", "source_name", "evidence_summary"):
        if not isinstance(item.get(key), str) or not item[key].strip():
            raise EvidenceError(f"evidence record missing {key!r}: {item.get('id')!r}")
    skills = item.get("skills", [])
    if not isinstance(skills, list) or not all(isinstance(s, str) for s in skills):
        raise EvidenceError(f"evidence record {item['id']!r}: skills must be a list of strings")
    backing = item.get("backing_evidence") or []
    if isinstance(backing, str):
        backing = [backing]
    return EvidenceRecord(
        id=item["id"],
        source_type=item["source_type"].strip(),
        source_name=item["source_name"],
        evidence_summary=item["evidence_summary"],
        skills=tuple(skills),
        evidence_kind=str(item.get("evidence_kind", "")),
        backing_evidence=tuple(str(b) for b in backing),
    )


def classify_record(rec: EvidenceRecord, known_ids: set[str]) -> tuple[bool, str]:
    """Return (accepted, reason). Enforces the verified-tier and LinkedIn-claim rules."""
    if rec.source_type in NON_REPO_TIERS:
        return True, "verified tier"
    if rec.source_type == FEATURED_REPO:
        return False, "featured_repo evidence comes from data/project_registry.json, not this file"
    backed = [b for b in rec.backing_evidence if b in known_ids]
    if backed and rec.source_type in REJECTED_SOURCE_TYPES:
        return True, f"profile claim backed by verified evidence {backed}"
    if rec.source_type in REJECTED_SOURCE_TYPES:
        return False, (
            f"{rec.source_type!r} is a bare self-claimed profile tag without backing_evidence "
            "from a project, input_resume deliverable, or graded credential"
        )
    return False, f"unknown source_type {rec.source_type!r}"


def load_candidate_evidence(path: str | Path = DEFAULT_EVIDENCE_PATH) -> CandidateEvidence:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    parsed = [_record_from_dict(i) for i in raw.get("evidence", [])]
    known_ids = {r.id for r in parsed if r.source_type in NON_REPO_TIERS}
    never = set(NEVER_VERIFIED) | {canonical(s) for s in raw.get("never_verified_skills", [])}
    ev = CandidateEvidence(never_verified=never)
    ev.implications = {
        canonical(k): {canonical(v) for v in vals} for k, vals in raw.get("skill_implications", {}).items()
    }
    for rec in parsed:
        hits = scan([rec.source_name, rec.evidence_summary, *rec.skills])
        if hits:
            ev.rejected.append({**rec.to_dict(), "reason": f"excluded source/term {hits}"})
            continue
        ok, reason = classify_record(rec, known_ids)
        if ok:
            ev.records.append(rec)
        else:
            ev.rejected.append({**rec.to_dict(), "reason": reason})
    for item in raw.get("rejected_claims", []):
        rec = _record_from_dict(item)
        ok, reason = classify_record(rec, known_ids)
        if ok:
            ev.records.append(rec)
        else:
            ev.rejected.append({**rec.to_dict(), "reason": reason})
    return ev


def featured_repo_provenance(cards: Iterable[ProjectCard]) -> dict[str, list[dict]]:
    from .workflow2_career import project_skill_set  # local import avoids a cycle

    prov: dict[str, list[dict]] = {}
    for card in cards:
        for skill in sorted(project_skill_set(card)):
            prov.setdefault(skill, []).append(
                {"tier": FEATURED_REPO, "source_name": card.name, "evidence_id": card.project_id}
            )
    return prov


def verified_skill_provenance(
    cards: Iterable[ProjectCard], evidence: CandidateEvidence | None = None
) -> dict[str, list[dict]]:
    """All verified skills across the four tiers, with provenance."""
    evidence = evidence or load_candidate_evidence()
    prov = featured_repo_provenance(cards)
    for skill, entries in evidence.provenance().items():
        prov.setdefault(skill, []).extend(entries)
    for skill in list(prov):
        if skill in evidence.never_verified:
            del prov[skill]
    return dict(sorted(prov.items()))


def verified_skill_set(cards: Iterable[ProjectCard], evidence: CandidateEvidence | None = None) -> set[str]:
    return set(verified_skill_provenance(cards, evidence))


def evidence_summary(cards: Iterable[ProjectCard], evidence: CandidateEvidence | None = None) -> dict:
    """Portfolio-safe summary of verified evidence for career output, evals, and the site."""
    evidence = evidence or load_candidate_evidence()
    prov = verified_skill_provenance(cards, evidence)
    by_tier: dict[str, list[str]] = {}
    for tier in VERIFIED_TIERS:
        by_tier[tier] = sorted({p["source_name"] for entries in prov.values() for p in entries if p["tier"] == tier})
    summary = {
        "verified_tiers": list(VERIFIED_TIERS),
        "sources_by_tier": by_tier,
        "verified_skills": {
            skill: {
                "tiers": [t for t in VERIFIED_TIERS if any(p["tier"] == t for p in entries)],
                "sources": sorted({p["source_name"] for p in entries}),
            }
            for skill, entries in prov.items()
        },
        "rejected_claims": [
            {"id": r.get("id"), "source_type": r.get("source_type"), "reason": r.get("reason")}
            for r in evidence.rejected
        ],
        "rejection_rule": (
            "Bare self-claimed profile tags (e.g. linkedin_skill) without backing_evidence from a project, "
            "input_resume employer deliverable, or graded credential are rejected and never verify a skill."
        ),
        "never_verified_skills": sorted(evidence.never_verified),
    }
    assert_clean(summary, where="candidate evidence summary")
    return summary
