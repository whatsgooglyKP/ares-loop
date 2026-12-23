"""Workflow 2 - Career Engine + recursive Gap Detector.

Matches target jobs against the Verified Project Registry, writes tailored ATS
resume selections and interview-prep briefs, stops at a PENDING_HUMAN_APPROVAL
gate before any application, and feeds a NextHackathonSpec back to Workflow 1.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from .evidence import (
    CandidateEvidence,
    evidence_summary,
    load_candidate_evidence,
    verified_skill_provenance,
)
from .exclusions import assert_clean, dumps, redact_excluded_lines
from .schema import (
    ApprovalGate,
    JobPosting,
    NextHackathonSpec,
    ProjectCard,
    SkillGap,
    assert_gates_block,
)
from .skills import canonical, split_required_preferred

STARPULSE_ID = "starpulse-qnx"
CPP_GEARED_RE = re.compile(r"c\+\+|embedded|real[- ]time|systems programming|low[- ]level|qnx|rtos", re.I)

HEADER = {
    "name": "Kevin Pinard",
    "location": "Eustis, FL",
    "profiles_in_order": [
        ("GitHub", "https://github.com/whatsgooglyKP"),
        ("X", "https://x.com/BreakFixer"),
        ("LinkedIn", "https://www.linkedin.com/in/pinardkevin"),
    ],
}

REQUIRED_WEIGHT = 2.0
PREFERRED_WEIGHT = 1.0
DOMAIN_BONUS = 1.5
CPP_LEAD_BONUS = 0.5

# Verified candidate skills now come from data/candidate_evidence.json plus the featured
# project registry, across four tiers: featured_repo, github_repo, input_resume (the
# candidate's input base resume: work-experience roles and core skills), and
# verified_credential. Bare LinkedIn skill tags without backing evidence are rejected.
# The old hardcoded CANDIDATE_PROFILE_SKILLS set (which wrongly listed BigQuery) is gone.

# Core verified input_resume skills listed on every tailored resume selection.
CORE_RESUME_SKILLS: tuple[str, ...] = (
    "SQL",
    "Python",
    "Databricks",
    "Power BI",
    "Azure",
    "PostgreSQL",
    "Tableau",
    "Excel",
    "Statistics",
    "Data analysis",
    "Data pipelines",
    "Data visualization",
)

# Skill -> open-source Google / xAI repos that could anchor the next build.
REPO_HINTS: dict[str, list[str]] = {
    "Java": ["google/styleguide"],
    "Go": ["google/styleguide"],
    "Distributed systems": ["google/or-tools"],
    "Optimization": ["google/or-tools"],
    "APIs": ["google/python-fire"],
    "Kubernetes / Docker": ["GoogleCloudPlatform/generative-ai"],
    "GPU / CUDA": ["google-deepmind/gemma"],
    "Rust": ["google/comprehensive-rust"],
    "On-device ML": ["google-ai-edge/mediapipe", "google-deepmind/gemma"],
    "Forecasting": ["google-research/timesfm"],
    "AI agents": ["google-research/harness2", "xai-org/xai-cookbook"],
    "Model evaluation": ["google-research/tuning_playbook"],
    "Fine-tuning": ["google-research/tuning_playbook", "google-deepmind/gemma"],
    "Publications": ["google-research/paper-orchestra"],
    "Research": ["google-research/tuning_playbook", "google-research/paper-orchestra"],
    "Testing": ["google/styleguide"],
    "CI/CD": ["google/styleguide"],
}
DEFAULT_HINTS = ["google/styleguide"]

BUILD_TITLES: dict[str, str] = {
    "Distributed systems": "distributed evaluation service with CI",
    "Forecasting": "TimesFM vs ARIMA/ETS forecasting benchmark",
    "On-device ML": "on-device MediaPipe + Gemma Android demo",
    "GPU / CUDA": "GPU inference benchmarking harness",
    "Rust": "Rust systems component with benchmarks",
    "Go": "Go backend service with CI",
    "Optimization": "OR-Tools routing/scheduling optimizer with benchmarked solve times",
    "Java": "Java service with CI and measured latency",
    "Kubernetes / Docker": "containerized agent service with CI",
    "Publications": "tuning_playbook ablation study + LaTeX technical report",
    "Research": "tuning_playbook ablation study + technical report",
}


def load_jobs(path: Path) -> list[JobPosting]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    items = raw["jobs"] if isinstance(raw, dict) else raw
    jobs = []
    for item in items:
        item = dict(item)
        desc = redact_excluded_lines(item.get("description", ""))
        req, pref = split_required_preferred(desc)
        item["description"] = desc
        item.setdefault("required_skills", req)
        item.setdefault("preferred_skills", pref)
        if not item["required_skills"]:
            item["required_skills"] = req or ["Software engineering"]
        jobs.append(JobPosting.from_dict(item))
    return jobs


# A project skill also demonstrates these broader JD skills.
IMPLIED: dict[str, set[str]] = {
    "Android": {"Mobile development"},
    "Kotlin": {"Mobile development"},
    "iOS": {"Mobile development"},
}


def project_skill_set(card: ProjectCard) -> set[str]:
    base = {canonical(s) for s in card.skills} | {canonical(s) for s in card.tech_stack}
    for s in list(base):
        base |= IMPLIED.get(s, set())
    return base


@dataclass(frozen=True)
class ProjectScore:
    project_id: str
    score: float
    matched_required: list[str]
    matched_preferred: list[str]
    matched_domains: list[str]

    def to_dict(self) -> dict:
        return {
            "project_id": self.project_id,
            "score": round(self.score, 4),
            "matched_required": self.matched_required,
            "matched_preferred": self.matched_preferred,
            "matched_domains": self.matched_domains,
        }


def score_project(job: JobPosting, card: ProjectCard) -> ProjectScore:
    skills = project_skill_set(card)
    req = [s for s in job.required_skills if canonical(s) in skills]
    pref = [s for s in job.preferred_skills if canonical(s) in skills]
    dom = sorted(set(job.domains) & set(card.domains))
    denom = REQUIRED_WEIGHT * max(1, len(job.required_skills)) + PREFERRED_WEIGHT * len(job.preferred_skills)
    raw = REQUIRED_WEIGHT * len(req) + PREFERRED_WEIGHT * len(pref) + DOMAIN_BONUS * len(dom)
    score = raw / denom
    if card.project_id == STARPULSE_ID and CPP_GEARED_RE.search(job.title + " " + job.description):
        score += CPP_LEAD_BONUS
    return ProjectScore(card.project_id, score, sorted(req), sorted(pref), dom)


def rank_projects(job: JobPosting, cards: list[ProjectCard]) -> list[ProjectScore]:
    scores = [score_project(job, c) for c in cards]
    return sorted(scores, key=lambda s: (-s.score, s.project_id))


def naive_static_ranking(cards: list[ProjectCard]) -> list[str]:
    """Baseline: same project order for every job (StarPulse first, then registry order)."""
    ids = sorted(c.project_id for c in cards)
    if STARPULSE_ID in ids:
        ids.remove(STARPULSE_ID)
        ids.insert(0, STARPULSE_ID)
    return ids


def select_projects(job: JobPosting, cards: list[ProjectCard], ranked: list[ProjectScore]) -> list[dict]:
    by_id = {c.project_id: c for c in cards}
    limit = 3 if job.role_type == "internship" else 5
    positive = [r for r in ranked if r.score > 0]
    chosen = [r.project_id for r in positive[:limit]]
    cpp_geared = bool(CPP_GEARED_RE.search(job.title + " " + job.description))
    lead_label = None
    if STARPULSE_ID in by_id:
        if STARPULSE_ID not in chosen:
            chosen = [STARPULSE_ID] + chosen[: limit - 1]
        else:
            chosen.remove(STARPULSE_ID)
            chosen.insert(0, STARPULSE_ID)
        lead_label = None if cpp_geared else "Most recent hackathon build"
    out = []
    for i, pid in enumerate(chosen):
        c = by_id[pid]
        out.append(
            {
                "project_id": pid,
                "title": c.name,
                "label": f"{c.category} project" + (f" - {lead_label}" if i == 0 and lead_label else ""),
                "score": round(next(r.score for r in ranked if r.project_id == pid), 4),
            }
        )
    return out


def _metric_text(card: ProjectCard) -> list[str]:
    return [
        f"{m.name}: {format(m.value, 'g')} {m.unit}".rstrip() + f" (evidence: {m.evidence_file})"
        for m in card.verified_metrics
    ]


def select_resume_skills(
    job: JobPosting, cards: list[ProjectCard], evidence: CandidateEvidence | None = None
) -> list[dict]:
    """Verified skills for a tailored resume: core input_resume skills + verified JD skills.

    Skill names are canonical and clean (e.g. "SQL"); provenance (tier + source_name,
    e.g. input_resume / Orlando Health) is attached separately.
    """
    prov = verified_skill_provenance(cards, evidence)
    jd_skills = [canonical(x) for x in job.required_skills + job.preferred_skills]
    ordered: list[str] = []
    for skill in list(CORE_RESUME_SKILLS) + jd_skills:
        if skill in prov and skill not in ordered:
            ordered.append(skill)
    out = []
    for skill in ordered:
        entries = prov[skill]
        out.append(
            {
                "skill": skill,
                "core": skill in CORE_RESUME_SKILLS,
                "matches_posting": skill in jd_skills,
                "tiers": sorted({e["tier"] for e in entries}),
                "provenance": entries,
            }
        )
    return out


def render_resume_markdown(
    job: JobPosting,
    selection: list[dict],
    cards: list[ProjectCard],
    resume_skills: list[dict] | None = None,
) -> str:
    by_id = {c.project_id: c for c in cards}
    pages = 1 if job.role_type == "internship" else 2
    profiles = " | ".join(f"{n}: {u}" for n, u in HEADER["profiles_in_order"])
    lines = [
        f"# {HEADER['name']}",
        f"{HEADER['location']} | {profiles}",
        "",
        f"*Tailored selection for {job.company} - {job.title} ({job.role_type.replace('_', '-')}); "
        f"target length {pages} page{'s' if pages > 1 else ''}. DRAFT - not submitted.*",
        "",
    ]
    if resume_skills:
        lines += ["## Verified Skills", ", ".join(x["skill"] for x in resume_skills), ""]
    lines.append("## Selected Projects")
    for s in selection:
        c = by_id[s["project_id"]]
        links = [f"[GitHub]({c.repo_url})"]
        if c.live_url:
            links.append(f"[Live]({c.live_url})")
        if c.video_url:
            links.append(f"[Demo]({c.video_url})")
        lines.append(f"### {c.name} ({s['label']}) - " + " · ".join(links))
        lines.append(f"- **Problem:** {c.problem}")
        metrics = _metric_text(c)
        metric_suffix = (" Verified: " + "; ".join(metrics[:2]) + ".") if metrics else ""
        lines.append(f"- **Solution:** {c.solution}{metric_suffix}")
        lines.append("")
    if pages == 2:
        lines += [
            "## Page 2 (full-time layout)",
            "- Experience and Awards & Honors come from the verified candidate profile "
            "(rendered by the existing resume pipeline).",
            "",
        ]
    else:
        lines += ["## 1-page internship layout", "- Education at the top; compact sections.", ""]
    text = "\n".join(lines)
    assert_clean(text, where=f"resume selection for {job.job_id}")
    return text


def render_prep_brief(job: JobPosting, selection: list[dict], cards: list[ProjectCard]) -> str:
    by_id = {c.project_id: c for c in cards}
    lines = [
        f"# Interview Prep Brief - {job.company}: {job.title}",
        f"Posting: {job.url}",
        "",
        "## Skills the posting asks for",
        "- Required: " + ", ".join(job.required_skills),
        "- Preferred: " + (", ".join(job.preferred_skills) or "none listed"),
        "",
        "## Projects to lead with",
    ]
    for s in selection:
        c = by_id[s["project_id"]]
        lines.append(f"### {c.name} ({c.category} project)")
        for m in _metric_text(c):
            lines.append(f"- Verified metric: {m}")
        matched = sorted(project_skill_set(c) & {canonical(x) for x in job.required_skills + job.preferred_skills})
        lines.append("- Overlap with posting: " + (", ".join(matched) or "none"))
    covered = set().union(*(project_skill_set(by_id[s["project_id"]]) for s in selection)) if selection else set()
    gaps = [s for s in job.required_skills if canonical(s) not in covered]
    lines += ["", "## Required skills not shown by the selected projects", "- " + (", ".join(gaps) or "none"), ""]
    text = "\n".join(lines)
    assert_clean(text, where=f"prep brief for {job.job_id}")
    return text


def verified_candidate_skills(cards: list[ProjectCard], evidence: CandidateEvidence | None = None) -> set[str]:
    """Skills verified by ANY tier: featured_repo, github_repo, input_resume, verified_credential."""
    return set(verified_skill_provenance(cards, evidence))


def detect_gaps(
    jobs: list[JobPosting],
    cards: list[ProjectCard],
    top_n: int = 6,
    evidence: CandidateEvidence | None = None,
) -> NextHackathonSpec:
    evidence = evidence or load_candidate_evidence()
    verified = verified_candidate_skills(cards, evidence)
    counter: dict[str, dict] = {}
    for job in jobs:
        for s in job.required_skills:
            cs = canonical(s)
            if cs in verified:
                # Verified by a featured repo, another non-forked repo, the input_resume
                # (e.g. SQL from the Orlando Health role), or a graded credential: not a gap.
                continue
            entry = counter.setdefault(cs, {"jobs": [], "companies": set()})
            entry["jobs"].append(job.job_id)
            entry["companies"].add(job.company)
    gaps = [
        SkillGap(
            skill=skill,
            frequency=len(v["jobs"]),
            job_ids=sorted(v["jobs"]),
            companies=sorted(v["companies"]),
            in_candidate_profile=False,
            gap_type="net_new_skill_gap",
        )
        for skill, v in counter.items()
    ]
    gaps.sort(key=lambda g: (-g.frequency, g.skill))
    # Every remaining gap is net-new: no featured repo, other non-forked repo, input_resume
    # role, or graded credential verifies it.
    net_new = [g for g in gaps if g.gap_type == "net_new_skill_gap"]
    unrepresented = [g for g in gaps if g.gap_type == "unrepresented_in_verified_repos"]
    top = net_new[:top_n] + unrepresented
    missing = [g.skill for g in net_new[:top_n]]
    hints: list[str] = []
    for s in missing:
        for h in REPO_HINTS.get(s, []):
            if h not in hints:
                hints.append(h)
    for h in DEFAULT_HINTS:
        if h not in hints:
            hints.append(h)
    anchor = next((s for s in missing if s in BUILD_TITLES), missing[0] if missing else "evaluation")
    title = "Next hackathon build: " + BUILD_TITLES.get(anchor, f"{anchor} proof-point project")
    criteria = [
        f"Public repo demonstrates these net-new gaps: {', '.join(missing) or 'n/a'}",
        "Every headline metric stored as a VerifiedMetric with evidence_file + evidence_quote "
        "that passes the claim verifier",
        "GitHub Actions CI runs tests on every push; README states problem, solution, and measured results",
        "Labeled Personal project; no excluded repos, employers, tools, or links",
        "Demo video follows the house-style edit plan (real footage only, -14 LUFS, burned-in captions)",
    ]
    companies = sorted({c for g in top for c in g.companies})
    return NextHackathonSpec(
        target_companies=companies or ["n/a"],
        missing_skills=missing or ["n/a"],
        frequency={g.skill: g.frequency for g in top},
        suggested_build_title=title,
        acceptance_criteria=criteria,
        recommended_google_or_xai_repos=hints,
        gaps=top,
        rationale=(
            "Skills required by target postings that none of Kevin's verified evidence tiers demonstrate "
            "(featured_repo, github_repo = other non-forked public repos, input_resume = his input base "
            "resume with work-experience roles such as Orlando Health and Amazon, verified_credential = "
            "graded Udacity STRONG signals and transcripts), ranked by number of postings. Skills verified "
            "outside the featured repos (e.g. SQL via the input_resume Orlando Health role) are not gaps. "
            "Bare LinkedIn skill tags without backing evidence never verify a skill."
        ),
    )


def spec_markdown(spec: NextHackathonSpec) -> str:
    lines = [
        "# Next Hackathon Build Spec (Gap Detector -> Workflow 1)",
        "",
        f"**{spec.suggested_build_title}**",
        "",
        spec.rationale,
        "",
        "## Top skill gaps",
        "| Skill | Postings requiring it | Companies | Gap type |",
        "|---|---:|---|---|",
    ]
    for g in spec.gaps:
        lines.append(
            f"| {g.skill} | {g.frequency} | {', '.join(g.companies)} | "
            + (
                "unrepresented in verified repos (in confirmed profile)"
                if g.gap_type == "unrepresented_in_verified_repos"
                else "net-new skill gap"
            )
            + " |"
        )
    lines += ["", "## Target companies", ", ".join(spec.target_companies), "", "## Acceptance criteria"]
    lines += [f"- {c}" for c in spec.acceptance_criteria]
    lines += ["", "## Recommended Google / xAI repos"]
    lines += [f"- https://github.com/{r}" for r in spec.recommended_google_or_xai_repos]
    return "\n".join(lines) + "\n"


def run_career(jobs_path: Path, cards: list[ProjectCard], out_dir: Path) -> dict:
    jobs = load_jobs(jobs_path)
    evidence = load_candidate_evidence()
    out = Path(out_dir)
    (out / "resumes").mkdir(parents=True, exist_ok=True)
    (out / "prep").mkdir(parents=True, exist_ok=True)
    results = []
    gates: list[ApprovalGate] = []
    for job in jobs:
        ranked = rank_projects(job, cards)
        selection = select_projects(job, cards, ranked)
        resume_path = out / "resumes" / f"{job.job_id}.md"
        resume_skills = select_resume_skills(job, cards, evidence)
        resume_path.write_text(render_resume_markdown(job, selection, cards, resume_skills), encoding="utf-8")
        prep_path = out / "prep" / f"{job.job_id}.md"
        prep_path.write_text(render_prep_brief(job, selection, cards), encoding="utf-8")
        gate = ApprovalGate(
            action_type="submit_application",
            artifact_path=str(resume_path),
            reason=f"APPROVAL_REQUIRED: Kevin reviews and submits the {job.company} application himself.",
        )
        gates.append(gate)
        results.append(
            {
                "job_id": job.job_id,
                "company": job.company,
                "title": job.title,
                "url": job.url,
                "role_type": job.role_type,
                "page_target": 1 if job.role_type == "internship" else 2,
                "required_skills": job.required_skills,
                "preferred_skills": job.preferred_skills,
                "ranking": [r.to_dict() for r in ranked],
                "selected_projects": selection,
                "resume_skills": resume_skills,
                "resume_selection_md": str(resume_path),
                "prep_brief_md": str(prep_path),
                "gate": gate.to_dict(),
            }
        )
    assert_gates_block(gates, ("submit_application",))
    spec = detect_gaps(jobs, cards, evidence=evidence)
    (out / "next_hackathon_spec.json").write_text(dumps(spec.to_dict()), encoding="utf-8")
    (out / "next_hackathon_spec.md").write_text(spec_markdown(spec), encoding="utf-8")
    summary = {
        "workflow_state": "APPROVAL_REQUIRED",
        "jobs": results,
        "next_hackathon_spec": spec.to_dict(),
        "candidate_evidence": evidence_summary(cards, evidence),
    }
    (out / "career_result.json").write_text(dumps(summary), encoding="utf-8")
    return summary
