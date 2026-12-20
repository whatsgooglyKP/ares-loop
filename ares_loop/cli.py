"""Command-line interface: seed, ship, career, eval, pages."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .eval_harness import run_eval
from .pages_builder import build_pages
from .registry import ProjectRegistry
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
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
