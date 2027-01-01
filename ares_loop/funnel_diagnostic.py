"""Stage 1-4 Funnel-Break Diagnostic & A/B Readout for Project Ares.

Measures real career funnel progression across four stages:
  Stage 1: Submitted applications
  Stage 2: Verified human demo clicks (filtering <90s post-submit ATS/LinkedIn scanners)
  Stage 3: Automated assessments (OAs) vs. Rejections vs. Excluded HTDs
  Stage 4: Human recruiter screens / next-step callbacks

Segments conversion rates by A/B arm (`A_regex` vs `B_local_embeddings`),
location mode (`remote`, `southeast_onsite_hybrid`, `other_onsite_hybrid`),
role track (`SWE/ML`, `Data/BI`), and ATS source (`greenhouse`, `ashby`, `lever`,
`linkedin_easy_apply`, etc.).
"""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SOUTHEAST_STATES = {
    "fl", "ga", "al", "sc", "nc", "tn", "ms", "la", "va", "ky", "ar",
    "florida", "georgia", "alabama", "south carolina", "north carolina",
    "tennessee", "mississippi", "louisiana", "virginia", "kentucky", "arkansas",
    "atlanta", "orlando", "tampa", "miami", "jacksonville", "charlotte", "raleigh",
    "nashville", "savannah", "birmingham",
}

SCANNER_MIN_SECONDS_DEFAULT = 90


def _parse_ts(ts: str | None) -> datetime | None:
    if not ts:
        return None
    s = str(ts).strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def classify_location_bucket(location: str = "", location_mode: str = "") -> str:
    loc_l = (location or "").lower()
    mode_l = (location_mode or "").lower()
    if "remote" in mode_l or "remote" in loc_l:
        return "remote"
    if any(token in loc_l for token in SOUTHEAST_STATES):
        return "southeast_onsite_hybrid"
    if any(k in mode_l for k in ("onsite", "on-site", "hybrid")):
        return "other_onsite_hybrid"
    return "unknown"


def normalize_ab_arm(arm: str | None) -> str:
    raw = (arm or "").strip()
    if raw in ("A_regex", "B_local_embeddings"):
        return raw
    if raw.lower().startswith("a"):
        return "A_regex"
    if raw.lower().startswith("b"):
        return "B_local_embeddings"
    return "pre_ab_or_unmatched"


def filter_post_submit_scanner_clicks(
    clicks: list[dict[str, Any]],
    submitted_at_by_job: dict[str, str],
    *,
    min_seconds: int = SCANNER_MIN_SECONDS_DEFAULT,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Separate likely human clicks from <90s post-submit ATS/LinkedIn upload scanners."""
    human_clicks: list[dict[str, Any]] = []
    scanner_clicks: list[dict[str, Any]] = []

    for click in clicks:
        if click.get("is_bot"):
            scanner_clicks.append({**click, "filter_reason": "bot_ua"})
            continue
        job_id = str(click.get("job_id") or click.get("tracked_demo_id") or "")
        click_ts = _parse_ts(click.get("clicked_at") or click.get("timestamp"))
        sub_ts = _parse_ts(submitted_at_by_job.get(job_id))
        if click_ts is not None and sub_ts is not None:
            delta_s = (click_ts - sub_ts).total_seconds()
            if 0 <= delta_s < min_seconds:
                scanner_clicks.append(
                    {
                        **click,
                        "filter_reason": f"post_submit_scanner_lt_{min_seconds}s",
                        "delta_seconds": round(delta_s, 1),
                    }
                )
                continue
        human_clicks.append(click)

    return human_clicks, scanner_clicks


@dataclass
class SegmentMetrics:
    submitted: int = 0
    human_click_jobs: int = 0
    human_click_events: int = 0
    auto_assessments: int = 0
    human_screens: int = 0
    rejections: int = 0
    excluded_htd: int = 0

    def to_dict(self) -> dict[str, Any]:
        sub = self.submitted
        return {
            "submitted": sub,
            "human_click_jobs": self.human_click_jobs,
            "human_click_events": self.human_click_events,
            "auto_assessments": self.auto_assessments,
            "human_screens": self.human_screens,
            "rejections": self.rejections,
            "excluded_htd": self.excluded_htd,
            "click_rate_pct": round((self.human_click_jobs / sub) * 100, 1) if sub else 0.0,
            "auto_oa_rate_pct": round((self.auto_assessments / sub) * 100, 1) if sub else 0.0,
            "human_screen_rate_pct": (
                None
                if self.human_screens == 0
                else (round((self.human_screens / sub) * 100, 1) if sub else 0.0)
            ),
            "human_screen_rate_status": "too_early" if self.human_screens == 0 else "measured",
            "rejection_rate_pct": round((self.rejections / sub) * 100, 1) if sub else 0.0,
        }


@dataclass
class FunnelDiagnosticReport:
    totals: dict[str, Any]
    scanner_clicks_filtered: int
    by_ab_arm: dict[str, dict[str, Any]] = field(default_factory=dict)
    by_location: dict[str, dict[str, Any]] = field(default_factory=dict)
    by_role_track: dict[str, dict[str, Any]] = field(default_factory=dict)
    by_ats: dict[str, dict[str, Any]] = field(default_factory=dict)
    primary_bottleneck: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "totals": self.totals,
            "scanner_clicks_filtered": self.scanner_clicks_filtered,
            "by_ab_arm": self.by_ab_arm,
            "by_location": self.by_location,
            "by_role_track": self.by_role_track,
            "by_ats": self.by_ats,
            "primary_bottleneck": self.primary_bottleneck,
        }


def compute_funnel_diagnostic(
    submitted_jobs: list[dict[str, Any]],
    tracker_entries: list[dict[str, Any]],
    clicks: list[dict[str, Any]] | None = None,
    *,
    min_scanner_seconds: int = SCANNER_MIN_SECONDS_DEFAULT,
) -> FunnelDiagnosticReport:
    """Compute Stage 1-4 funnel metrics and segment breakdowns."""
    submitted_at_by_job: dict[str, str] = {}
    job_meta: dict[str, dict[str, str]] = {}

    totals = SegmentMetrics()
    by_arm: dict[str, SegmentMetrics] = defaultdict(SegmentMetrics)
    by_loc: dict[str, SegmentMetrics] = defaultdict(SegmentMetrics)
    by_track: dict[str, SegmentMetrics] = defaultdict(SegmentMetrics)
    by_ats: dict[str, SegmentMetrics] = defaultdict(SegmentMetrics)

    for job in submitted_jobs:
        status = str(job.get("applied_status") or job.get("status") or "")
        if status.lower() not in ("applied", "submitted"):
            continue
        jid = str(job.get("tracked_demo_id") or job.get("job_id") or job.get("job_index") or job.get("index") or "")
        arm = normalize_ab_arm(job.get("ab_arm") or job.get("resume_variant") or job.get("arm"))
        loc_str = f"{job.get('location', '')} {job.get('region', '')}".strip()
        mode_str = str(job.get("location_mode") or job.get("work_mode") or "")
        loc = classify_location_bucket(loc_str, mode_str)
        track = str(job.get("track") or job.get("role_track") or "unknown").strip()
        ats = str(job.get("ats_source") or job.get("ats") or "unknown").strip().lower()

        if jid:
            sub_ts = job.get("applied_at") or job.get("submitted_at")
            if sub_ts:
                submitted_at_by_job[jid] = str(sub_ts)
            job_meta[jid] = {"arm": arm, "loc": loc, "track": track, "ats": ats}

        for bucket in (totals, by_arm[arm], by_loc[loc], by_track[track], by_ats[ats]):
            bucket.submitted += 1

    # Stage 2: Clicks with <90s post-submit scanner filtering.
    human_clicks, scanner_clicks = filter_post_submit_scanner_clicks(
        clicks or [], submitted_at_by_job, min_seconds=min_scanner_seconds
    )
    clicked_jobs_seen: set[str] = set()
    for click in human_clicks:
        jid = str(click.get("job_id") or click.get("tracked_demo_id") or "")
        meta = job_meta.get(jid, {"arm": "pre_ab_or_unmatched", "loc": "unknown", "track": "unknown", "ats": "unknown"})
        is_new_job = bool(jid) and jid not in clicked_jobs_seen
        if jid:
            clicked_jobs_seen.add(jid)
        for bucket in (
            totals,
            by_arm[meta["arm"]],
            by_loc[meta["loc"]],
            by_track[meta["track"]],
            by_ats[meta["ats"]],
        ):
            bucket.human_click_events += 1
            if is_new_job:
                bucket.human_click_jobs += 1

    # Stage 3 & 4: Tracker outcomes (auto_assessment, human_screen/interview, rejection, excluded_htd).
    for entry in tracker_entries:
        stage = str(entry.get("stage", "")).strip().lower()
        jid = str(entry.get("tracked_demo_id") or entry.get("job_id") or "")
        if jid and jid in job_meta:
            meta = job_meta[jid]
        else:
            meta = {
                "arm": normalize_ab_arm(entry.get("ab_arm")),
                "loc": classify_location_bucket(str(entry.get("location", "")), str(entry.get("location_mode", ""))),
                "track": str(entry.get("role_track") or "unknown").strip(),
                "ats": str(entry.get("ats_source") or "unknown").strip().lower(),
            }
        buckets = (
            totals,
            by_arm[meta["arm"]],
            by_loc[meta["loc"]],
            by_track[meta["track"]],
            by_ats[meta["ats"]],
        )
        if stage in ("auto_assessment", "oa", "assessment"):
            for b in buckets:
                b.auto_assessments += 1
        elif stage in ("human_screen", "recruiter_screen", "interview", "next_step", "offer"):
            for b in buckets:
                b.human_screens += 1
        elif stage == "rejection":
            for b in buckets:
                b.rejections += 1
        elif stage == "excluded_htd":
            for b in buckets:
                b.excluded_htd += 1

    tot_d = totals.to_dict()
    if tot_d["submitted"] == 0:
        bottleneck = "No submitted applications loaded yet."
    elif tot_d["human_screens"] == 0:
        bottleneck = "Too early: no human screens yet"
    else:
        bottleneck = (
            f"Active funnel: {tot_d['human_screens']} human screen(s) "
            f"({tot_d['human_screen_rate_pct']}% of {tot_d['submitted']} submitted)."
        )

    return FunnelDiagnosticReport(
        totals=tot_d,
        scanner_clicks_filtered=len(scanner_clicks),
        by_ab_arm={k: v.to_dict() for k, v in sorted(by_arm.items())},
        by_location={k: v.to_dict() for k, v in sorted(by_loc.items())},
        by_role_track={k: v.to_dict() for k, v in sorted(by_track.items())},
        by_ats={k: v.to_dict() for k, v in sorted(by_ats.items())},
        primary_bottleneck=bottleneck,
    )


def format_human_screen_rate(metrics: dict[str, Any]) -> str:
    if metrics.get("human_screens", 0) == 0 or metrics.get("human_screen_rate_status") == "too_early":
        return "too early"
    return f"{metrics['human_screen_rate_pct']}%"


def render_funnel_markdown(report: FunnelDiagnosticReport) -> str:
    t = report.totals
    lines = [
        "# Project Ares — Funnel-Break Diagnostic & A/B Readout",
        "",
        f"- **Submitted:** {t['submitted']}",
        f"- **Verified Human Clicks:** {t['human_click_events']} events across {t['human_click_jobs']} jobs "
        f"({t['click_rate_pct']}%) — *{report.scanner_clicks_filtered} scanner click(s) filtered (<90s / bot)*",
        f"- **Auto-Assessments (OA):** {t['auto_assessments']} ({t['auto_oa_rate_pct']}%)",
        f"- **Human Screens:** {t['human_screens']} ({format_human_screen_rate(t)})",
        f"- **Rejections:** {t['rejections']} ({t['rejection_rate_pct']}%) | **Excluded HTD:** {t['excluded_htd']}",
        f"- **Primary Bottleneck:** {report.primary_bottleneck}",
        "",
        "## By A/B Arm",
        "| Arm | Submitted | Human Click Jobs | Auto OA | Human Screens | Rejections |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for arm, m in report.by_ab_arm.items():
        lines.append(
            f"| `{arm}` | {m['submitted']} | {m['human_click_jobs']} | "
            f"{m['auto_assessments']} | {m['human_screens']} | {m['rejections']} |"
        )
    lines.append("")
    return "\n".join(lines)


def load_json_entries(path: Path) -> list[dict[str, Any]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, list):
        return raw
    if isinstance(raw, dict):
        for key in ("entries", "jobs", "applications", "clicks", "roles"):
            if key in raw and isinstance(raw[key], list):
                return raw[key]
    return []
