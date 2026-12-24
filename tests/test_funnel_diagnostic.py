"""Tests for Stage 1-4 Funnel-Break Diagnostic and <90s post-submit scanner filter."""

from __future__ import annotations

import json
from pathlib import Path

from ares_loop.cli import main as cli_main
from ares_loop.funnel_diagnostic import (
    compute_funnel_diagnostic,
    filter_post_submit_scanner_clicks,
    render_funnel_markdown,
)


def test_post_submit_scanner_filter_drops_lt_90s_and_bots() -> None:
    submitted_at = {"j101": "2026-12-23T15:00:00Z", "j102": "2026-12-23T15:00:00Z"}
    clicks = [
        {"job_id": "j101", "clicked_at": "2026-12-23T15:00:45Z", "is_bot": False},  # 45s -> scanner
        {"job_id": "j101", "clicked_at": "2026-12-23T16:15:00Z", "is_bot": False},  # 75m -> human
        {"job_id": "j102", "clicked_at": "2026-12-23T18:00:00Z", "is_bot": True},   # bot UA -> scanner
    ]
    human, filtered = filter_post_submit_scanner_clicks(clicks, submitted_at, min_seconds=90)
    assert len(human) == 1
    assert human[0]["job_id"] == "j101"
    assert len(filtered) == 2
    reasons = {f["filter_reason"] for f in filtered}
    assert reasons == {"post_submit_scanner_lt_90s", "bot_ua"}


def test_compute_funnel_diagnostic_segments_by_arm_location_track_and_ats() -> None:
    jobs = [
        {
            "job_id": "j001",
            "status": "Applied",
            "ab_arm": "A_regex",
            "location": "Atlanta, GA",
            "location_mode": "hybrid",
            "role_track": "SWE/ML",
            "ats_source": "lever",
            "submitted_at": "2026-12-23T12:00:00Z",
        },
        {
            "job_id": "j002",
            "status": "Applied",
            "ab_arm": "B_local_embeddings",
            "location": "Remote",
            "location_mode": "remote",
            "role_track": "Data/BI",
            "ats_source": "greenhouse",
            "submitted_at": "2026-12-23T12:00:00Z",
        },
        {
            "job_id": "j003",
            "status": "Paused_Needs_Input",
            "ab_arm": "A_regex",
            "location": "Remote",
            "location_mode": "remote",
            "role_track": "SWE/ML",
            "ats_source": "ashby",
        },
    ]
    tracker = [
        {"tracked_demo_id": "j001", "stage": "auto_assessment"},
        {"tracked_demo_id": "j002", "stage": "human_screen"},
    ]
    clicks = [
        {"job_id": "j001", "clicked_at": "2026-12-23T12:00:20Z"},  # filtered (<90s)
        {"job_id": "j002", "clicked_at": "2026-12-23T14:00:00Z"},  # human
    ]
    report = compute_funnel_diagnostic(jobs, tracker, clicks)
    assert report.totals["submitted"] == 2
    assert report.totals["human_click_jobs"] == 1
    assert report.scanner_clicks_filtered == 1
    assert report.totals["auto_assessments"] == 1
    assert report.totals["human_screens"] == 1
    assert report.by_ab_arm["A_regex"]["auto_assessments"] == 1
    assert report.by_ab_arm["B_local_embeddings"]["human_screens"] == 1
    assert report.by_location["southeast_onsite_hybrid"]["submitted"] == 1
    assert report.by_location["remote"]["human_screens"] == 1
    md = render_funnel_markdown(report)
    assert "Funnel-Break Diagnostic" in md
    assert "B_local_embeddings" in md


def test_cli_funnel_writes_json_and_markdown(tmp_path: Path) -> None:
    batch_path = tmp_path / "batch.json"
    batch_path.write_text(
        json.dumps([{"job_id": "j1", "status": "Applied", "ab_arm": "A_regex", "role_track": "SWE/ML"}]),
        encoding="utf-8",
    )
    tracker_path = tmp_path / "tracker.json"
    tracker_path.write_text(
        json.dumps({"entries": [{"tracked_demo_id": "j1", "stage": "rejection"}]}),
        encoding="utf-8",
    )
    out_dir = tmp_path / "out"
    rc = cli_main(["funnel", "--tracker", str(tracker_path), "--batches", str(batch_path), "--out", str(out_dir)])
    assert rc == 0
    data = json.loads((out_dir / "funnel_diagnostic.json").read_text(encoding="utf-8"))
    assert data["totals"]["submitted"] == 1
    assert data["totals"]["rejections"] == 1
    assert (out_dir / "funnel_diagnostic.md").exists()
