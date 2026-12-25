"""Command-line interface: seed, ship, career, eval, pages, qa-check, qa-answer, funnel, check-links."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .eval_harness import run_eval
from .funnel_diagnostic import (
    compute_funnel_diagnostic,
    load_json_entries,
    render_funnel_markdown,
)
from .pages_builder import build_pages
from .qa_store import (
    VerifiedQAStore,
    apply_user_answers,
    evaluate_batch,
    render_questionnaire_html,
    render_questionnaire_markdown,
)
from .registry import ProjectRegistry
from .repo_visibility import (
    check_public_repos,
    collect_linked_repo_urls,
    evaluate_account_repos,
    load_json,
)
from .schema import ProjectCard
from .seed import DEFAULT_CLONES, PACKAGE_ROOT, seed_registry
from .workflow1_shipper import ship
from .workflow2_career import run_career

DATA = PACKAGE_ROOT / "data"
OUT = PACKAGE_ROOT / "out"


def _registry_cards(db: Path) -> list[ProjectCard]:
    if not db.exists():
        raise SystemExit(f"Registry not found at {db}; run 'seed' first.")
    reg = ProjectRegistry(db)
    cards = reg.list()
    reg.close()
    return cards


def cmd_seed(args: argparse.Namespace) -> int:
    report = seed_registry(Path(args.db), Path(args.json), clones_dir=Path(args.clones))
    print(json.dumps(report, indent=2))
    return 0 if not report["rejected"] else 1


def cmd_ship(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    cards = _registry_cards(Path(args.db))
    card = None
    if args.metadata:
        card = ProjectCard.from_dict(json.loads(Path(args.metadata).read_text(encoding="utf-8")))
    else:
        card = next((c for c in cards if c.local_path == repo.name), None)
    if card is None:
        raise SystemExit("No registry card matches this repo; pass --metadata <project card json>.")
    reg = ProjectRegistry(args.db)
    result = ship(repo, card, Path(args.out), registry=reg)
    reg.export_json(Path(args.db).with_suffix(".json"))
    reg.close()
    print(json.dumps(result.to_dict(), indent=2))
    return 0 if result.workflow_state == "APPROVAL_REQUIRED" else 2


def cmd_career(args: argparse.Namespace) -> int:
    cards = _registry_cards(Path(args.db))
    summary = run_career(Path(args.jobs), cards, Path(args.out))
    for j in summary["jobs"]:
        sel = ", ".join(f"{s['project_id']} [{s['label']}]" for s in j["selected_projects"])
        print(f"{j['company']} | {j['title']} ({j['role_type']}, {j['page_target']}p): {sel}")
    spec = summary["next_hackathon_spec"]
    print("\nNext hackathon spec:", spec["suggested_build_title"])
    for g in spec["gaps"]:
        print(f"  - {g['skill']}: {g['frequency']} posting(s) {g['companies']} [{g['gap_type']}]")
    print("Workflow state:", summary["workflow_state"])
    return 0


def cmd_eval(args: argparse.Namespace) -> int:
    report = run_eval(jobs_path=Path(args.jobs), clones_dir=Path(args.clones), out_dir=Path(args.out))
    cv, mt, lt = report["claim_verifier"], report["matching"], report["latency_and_reproducibility"]
    print(
        f"claim verifier: precision={cv['precision']} recall={cv['recall']} "
        f"excluded_term_rejection={cv['excluded_term_rejection_rate']} cases={cv['cases']}"
    )
    print(f"matching P@3: model={mt['model']['precision_at_3']} naive={mt['naive_static_baseline']['precision_at_3']}")
    print(f"reproducible={lt['reproducible']}")
    return 0




def cmd_pages(args: argparse.Namespace) -> int:
    index_path = build_pages(
        registry_json=Path(args.registry_json),
        career_json=Path(args.career_json),
        eval_json=Path(args.eval_json),
        out_dir=Path(args.out),
    )
    print(f"Wrote static GitHub Pages dashboard to {index_path}")
    return 0



def cmd_qa_check(args: argparse.Namespace) -> int:
    store = VerifiedQAStore.load(Path(args.store))
    apps = json.loads(Path(args.batch).read_text(encoding="utf-8"))
    result = evaluate_batch(store, apps)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "qa_evaluation.json").write_text(
        json.dumps(result.to_dict(), indent=2) + "\n", encoding="utf-8"
    )
    (out_dir / "end_of_batch_questions.md").write_text(
        render_questionnaire_markdown(result.questionnaire), encoding="utf-8"
    )
    (out_dir / "end_of_batch_questions.html").write_text(
        render_questionnaire_html(result.questionnaire), encoding="utf-8"
    )
    (out_dir / "scout_exclusions.json").write_text(
        json.dumps(result.scout_exclusions, indent=2) + "\n", encoding="utf-8"
    )
    snapshots = {
        r.job_id: {
            "company": r.company,
            "title": r.title,
            "status": r.status,
            "submitted_qa_snapshot": r.submitted_qa_snapshot,
        }
        for r in result.roles
    }
    (out_dir / "submitted_qa_snapshots.json").write_text(
        json.dumps(snapshots, indent=2) + "\n", encoding="utf-8"
    )
    c = result.counts
    print(
        f"qa-check: Ready_To_Submit={c['Ready_To_Submit']} "
        f"Ready_With_Essays={c['Ready_With_Essays']} "
        f"Paused_Needs_Input={c['Paused_Needs_Input']} "
        f"Skipped_Not_Qualified={c['Skipped_Not_Qualified']} "
        f"Skipped_User_Preference={c['Skipped_User_Preference']} "
        f"Closed={c['Closed']} "
        f"unique_questions={len(result.questionnaire)}"
    )
    return 0


def cmd_qa_answer(args: argparse.Namespace) -> int:
    store_path = Path(args.store)
    store = VerifiedQAStore.load(store_path)
    apps = json.loads(Path(args.batch).read_text(encoding="utf-8"))
    answers = json.loads(Path(args.answers).read_text(encoding="utf-8"))
    result = apply_user_answers(store, apps, answers)
    store.save(store_path)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "qa_evaluation.json").write_text(
        json.dumps(result.to_dict(), indent=2) + "\n", encoding="utf-8"
    )
    (out_dir / "end_of_batch_questions.md").write_text(
        render_questionnaire_markdown(result.questionnaire), encoding="utf-8"
    )
    (out_dir / "end_of_batch_questions.html").write_text(
        render_questionnaire_html(result.questionnaire), encoding="utf-8"
    )
    (out_dir / "scout_exclusions.json").write_text(
        json.dumps(result.scout_exclusions, indent=2) + "\n", encoding="utf-8"
    )
    snapshots = {
        r.job_id: {
            "company": r.company,
            "title": r.title,
            "status": r.status,
            "submitted_qa_snapshot": r.submitted_qa_snapshot,
        }
        for r in result.roles
    }
    (out_dir / "submitted_qa_snapshots.json").write_text(
        json.dumps(snapshots, indent=2) + "\n", encoding="utf-8"
    )
    c = result.counts
    print(
        f"qa-answer: Ready_To_Submit={c['Ready_To_Submit']} "
        f"Ready_With_Essays={c['Ready_With_Essays']} "
        f"Paused_Needs_Input={c['Paused_Needs_Input']} "
        f"Skipped_Not_Qualified={c['Skipped_Not_Qualified']} "
        f"Skipped_User_Preference={c['Skipped_User_Preference']} "
        f"Closed={c['Closed']} "
        f"remaining_questions={len(result.questionnaire)}"
    )
    return 0



def cmd_funnel(args: argparse.Namespace) -> int:
    submitted_jobs: list[dict] = []
    for bp in args.batches:
        submitted_jobs.extend(load_json_entries(Path(bp)))
    tracker_entries = load_json_entries(Path(args.tracker))
    clicks = load_json_entries(Path(args.clicks)) if args.clicks else []
    report = compute_funnel_diagnostic(
        submitted_jobs,
        tracker_entries,
        clicks,
        min_scanner_seconds=args.min_scanner_seconds,
    )
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "funnel_diagnostic.json").write_text(
        json.dumps(report.to_dict(), indent=2) + "\n", encoding="utf-8"
    )
    (out_dir / "funnel_diagnostic.md").write_text(
        render_funnel_markdown(report), encoding="utf-8"
    )
    t = report.totals
    print(
        f"funnel: submitted={t['submitted']} click_jobs={t['human_click_jobs']} "
        f"scanner_filtered={report.scanner_clicks_filtered} auto_oa={t['auto_assessments']} "
        f"human_screens={t['human_screens']} rejections={t['rejections']}"
    )
    return 0


def cmd_check_links(args: argparse.Namespace) -> int:
    root = Path(args.root)
    linked = collect_linked_repo_urls(root)
    urls = list(linked)
    for extra in args.url or []:
        if extra not in urls:
            urls.append(extra)
    checks = check_public_repos(urls, timeout=args.timeout)
    by_url = {c.url.lower(): c for c in checks}
    del by_url
    print(f"linked repo URLs: {len(checks)}")
    failures = 0
    for c in checks:
        flag = "public" if c.public else "NOT PUBLIC"
        if not c.public:
            failures += 1
        status = c.status if c.status is not None else f"error ({c.error})"
        print(f"  {status}  {flag}  {c.url}")

    report: dict = {"linked": [dict(c.to_dict(), sources=linked.get(c.url, [])) for c in checks]}
    if args.inventory:
        inventory = load_json(Path(args.inventory))
        if isinstance(inventory, dict):
            inventory = inventory.get("repos", [])
        judging: dict = {}
        for jp in args.judging or []:
            data = load_json(Path(jp))
            judging.update(data.get("repos", data))
        inv_checks = check_public_repos([r["url"] for r in inventory], timeout=args.timeout)
        inv_by_url = {c.url.lower(): c for c in inv_checks}
        decisions = evaluate_account_repos(inventory, judging, inv_by_url)
        report["account_repos"] = [d.to_dict() for d in decisions]
        pub = sum(d.visibility == "public" for d in decisions)
        priv = sum(d.visibility == "private" for d in decisions)
        print(f"account repos: {len(decisions)} (public {pub}, private {priv})")
        for d in decisions:
            status = d.http_status if d.http_status is not None else "error"
            hack = f" | {d.hackathon_name}" if d.hackathon_name else ""
            skills = "yes" if d.skill_evidence_allowed else "no"
            print(
                f"  {status}  {d.visibility:7}  judging={d.judging_status:7}  "
                f"{d.publish_decision:27}  skills={skills:3}  {d.name}{hack}"
            )
        counts: dict[str, int] = {}
        for d in decisions:
            counts[d.publish_decision] = counts.get(d.publish_decision, 0) + 1
        print("publish decisions: " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {out}")
    print(f"linked repo URLs not returning HTTP 200: {failures}")
    return 1 if failures else 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ares-loop", description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("seed", help="seed the registry from real local flagship repos")
    s.add_argument("--db", default=str(DATA / "project_registry.db"))
    s.add_argument("--json", default=str(DATA / "project_registry.json"))
    s.add_argument("--clones", default=str(DEFAULT_CLONES))
    s.set_defaults(func=cmd_seed)

    s = sub.add_parser("ship", help="run Workflow 1 (Hackathon Shipper) on a repo")
    s.add_argument("--repo", required=True)
    s.add_argument("--metadata", help="project card JSON (defaults to the registry card for this repo)")
    s.add_argument("--db", default=str(DATA / "project_registry.db"))
    s.add_argument("--out", default=str(OUT / "ship"))
    s.set_defaults(func=cmd_ship)

    s = sub.add_parser("career", help="run Workflow 2 (Career Engine + Gap Detector)")
    s.add_argument("--jobs", default=str(DATA / "target_jobs.json"))
    s.add_argument("--db", default=str(DATA / "project_registry.db"))
    s.add_argument("--out", default=str(OUT / "career"))
    s.set_defaults(func=cmd_career)

    s = sub.add_parser("eval", help="run the evaluation harness")
    s.add_argument("--jobs", default=str(DATA / "target_jobs.json"))
    s.add_argument("--clones", default=str(DEFAULT_CLONES))
    s.add_argument("--out", default=str(PACKAGE_ROOT / "evals"))
    s.set_defaults(func=cmd_eval)

    pg = sub.add_parser("pages", help="build the static GitHub Pages dashboard")
    pg.add_argument("--registry-json", default=str(DATA / "project_registry.json"))
    pg.add_argument("--career-json", default=str(OUT / "career" / "career_result.json"))
    pg.add_argument("--eval-json", default=str(PACKAGE_ROOT / "evals" / "eval_report.json"))
    pg.add_argument("--out", default=str(PACKAGE_ROOT / "site"))
    pg.set_defaults(func=cmd_pages)

    qc = sub.add_parser("qa-check", help="evaluate batch application questions against the verified Q&A store")
    qc.add_argument("--store", default=str(DATA / "verified_qa.json"))
    qc.add_argument("--batch", required=True, help="JSON file of batch applications with required questions")
    qc.add_argument("--out", default=str(OUT / "qa"))
    qc.set_defaults(func=cmd_qa_check)

    qa = sub.add_parser("qa-answer", help="persist user answers, reclassify paused roles, and emit scout exclusions")
    qa.add_argument("--store", default=str(DATA / "verified_qa.json"))
    qa.add_argument("--batch", required=True, help="JSON file of batch applications with required questions")
    qa.add_argument("--answers", required=True, help="JSON file of user-confirmed answers")
    qa.add_argument("--out", default=str(OUT / "qa"))
    qa.set_defaults(func=cmd_qa_answer)
    fn = sub.add_parser("funnel", help="run Stage 1-4 funnel-break diagnostic and A/B readout")
    fn.add_argument("--tracker", required=True, help="JSON file of next_steps_tracker entries")
    fn.add_argument("--batches", nargs="+", required=True, help="One or more batch_jobs.json files")
    fn.add_argument("--clicks", help="Optional JSON file of redirector click events")
    fn.add_argument("--min-scanner-seconds", type=int, default=90, help="Filter clicks <N seconds after submit")
    fn.add_argument("--out", default=str(OUT / "funnel"))
    fn.set_defaults(func=cmd_funnel)
    cl = sub.add_parser(
        "check-links",
        help="unauthenticated HTTP check that linked GitHub repos are public, plus the hackathon publish gate",
    )
    cl.add_argument("--root", default=str(PACKAGE_ROOT), help="repo root to scan for linked GitHub repo URLs")
    cl.add_argument("--url", action="append", help="extra GitHub repo URL to check (repeatable)")
    cl.add_argument(
        "--inventory",
        help="JSON list of account repos (gh repo list --json name,url,isPrivate,isFork,description)",
    )
    cl.add_argument(
        "--judging",
        action="append",
        default=None,
        help="JSON file of hackathon judging status per repo (repeatable; later files override)",
    )
    cl.add_argument("--timeout", type=float, default=20.0)
    cl.add_argument("--out", help="optional path to write the JSON report")
    cl.set_defaults(func=cmd_check_links)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
