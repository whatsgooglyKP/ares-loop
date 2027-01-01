# ares-loop


![ares-loop Live Dashboard Walkthrough](docs/ares-loop-demo.gif)

[![CI](https://github.com/whatsgooglyKP/ares-loop/actions/workflows/ci.yml/badge.svg)](https://github.com/whatsgooglyKP/ares-loop/actions/workflows/ci.yml) [![Live Dashboard](https://img.shields.io/badge/Live_Dashboard-GitHub_Pages-2563eb)](https://whatsgooglykp.github.io/ares-loop/) [![YouTube Demo](https://img.shields.io/badge/Demo_Video-YouTube_(80s)-dc2626?logo=youtube&logoColor=white)](https://youtu.be/oME53gyZSi8) [![Kaggle Benchmark](https://img.shields.io/badge/Kaggle_Benchmark-3_Public_Tasks-20beff?logo=kaggle&logoColor=white)](https://www.kaggle.com/benchmarks/tasks/kevinpolymath/ares-claim-verifier-audit?compare=true)

**Live interactive dashboard:** [https://whatsgooglykp.github.io/ares-loop/](https://whatsgooglykp.github.io/ares-loop/) (auto-built on every push to `main` via GitHub Actions).

**80-second demo video:** [Watch on YouTube](https://youtu.be/oME53gyZSi8) — walks through the live telemetry HUD, 165/165 local Claim-Verifier Gate evals, the 8-model public Kaggle Honesty Benchmark, and the 4-stage production loop.

A closed-loop, two-workflow agent that turns finished hackathon builds into verified project cards,
demo-video edit plans, and tailored career outputs, then uses target job postings to decide what to
build next.

- **Workflow 1 - Hackathon Shipper** (`ares_loop/workflow1_shipper.py`): inspects a repo, runs the
  deterministic claim-verifier gate, writes a Remotion + GSAP + FFmpeg edit plan, drafts a
  Devpost/Kaggle submission card, and registers the verified project card.
- **Verified Project Registry** (`ares_loop/registry.py`): SQLite + JSON export, strict schemas, and an
  exclusion guard.
- **Workflow 2 - Career Engine + Gap Detector** (`ares_loop/workflow2_career.py`): ranks registry
  projects per job, writes tailored resume selections and interview-prep briefs, and emits a
  `NextHackathonSpec` back to Workflow 1.
- **Ask-Once Verified Q&A Store** (`ares_loop/qa_store.py`, `data/verified_qa.json`): evaluates required application questions against verified facts only, pauses unknown roles as `Paused_Needs_Input` without blocking the batch, consolidates deduplicated end-of-batch questions (with `Yes` / `No` dropdowns for yes/no questions), persists answers once, auto-reclassifies paused roles to `Ready_To_Submit` or `Skipped_Not_Qualified`, and emits scout exclusion signals.
- **Evaluation harness** (`ares_loop/eval_harness.py`): claim-verifier precision/recall, project-to-JD
  matching vs a naive static ordering, latency, and reproducibility.

The runtime has **zero third-party dependencies** (Python 3.11+ standard library only). An optional PostgreSQL extra is described below.

## Ares Secure Store (in-progress extension)

Optional local PostgreSQL storage beside the existing SQLite registry and JSON exports. Default commands still use SQLite/JSON and do not import a database driver. Postgres is used only when `ARES_STORE=postgres` or `ARES_DATABASE_URL` is set.

```bash
pip install 'ares-loop[postgres]'   # optional extra; core install stays dependency-free

# Local defaults: host 127.0.0.1, port 5432, db ares_loop, user ares, password ares
export ARES_STORE=postgres
export ARES_PG_HOST=127.0.0.1
export ARES_PG_DB=ares_loop
export ARES_PG_USER=ares
export ARES_PG_PASSWORD=ares
# Override demo login passwords if you want; defaults are local-only
export ARES_ADMIN_PASSWORD=local-admin-only
export ARES_VIEWER_PASSWORD=local-viewer-only

python -m ares_loop.cli seed
python -m ares_loop.cli store migrate
python -m ares_loop.cli store login --username admin --password "$ARES_ADMIN_PASSWORD"
python -m ares_loop.cli store import
python -m ares_loop.cli store parity
python -m ares_loop.cli store verify
python -m ares_loop.cli store backup --out backups/ares-store.json
python -m ares_loop.cli store serve --host 127.0.0.1 --port 8080

# TEST ONLY: synthetic records for tests, CI, and benchmarks
python -m ares_loop.cli store import --synthetic --count 200 --sqlite-out out/synthetic.db
python -m ares_loop.cli store bench --from-sqlite out/synthetic.db --out evals/secure_store_timings.json
```

- The verified project cards are the real records. Default `store import`, `store parity`, and `store verify` read `data/project_registry.db` when that SQLite file exists. If it does not, they fall back to the committed public export `data/project_registry.json`.
- `--synthetic` is test-only. It is never the default runtime path.
- Versioned migrations live in `ares_loop/secure_store/sql/` and can be rolled back one step at a time.
- Do not commit `data/project_registry.db` or local backups. CI may import the already-public JSON export and check that the committed cards load.
- Roles: `admin` can mutate, back up, and restore; `viewer` can read projects and the audit log. Mutations without a valid session are denied.
- Login creates a server-side session. The CLI stores the session token under `out/` (gitignored). The HTTP API uses an HttpOnly cookie.
- The audit log is append-only; UPDATE and DELETE are rejected by a trigger.
- Tests that need Postgres skip cleanly when the driver or server is missing. CI starts a local Postgres 16 service.

## Architecture

~~~mermaid
flowchart LR
  A[Target job postings] --> B[Gap Detector]
  B -->|NextHackathonSpec| D[Workflow 1: Hackathon Shipper]
  R[Local repo clone + raw footage] --> D
  D --> V{Claim-Verifier Gate}
  V -->|verified only| E[(Verified Project Registry)]
  V -->|fabricated / excluded| X[BLOCKED_UNVERIFIED_CLAIMS]
  E --> F[Workflow 2: Career Engine]
  F --> A
  D -.->|APPROVAL_REQUIRED| H1[Human: submit hackathon / publish media]
  F -.->|APPROVAL_REQUIRED| H2[Human: submit application]
~~~

## Quickstart

~~~bash
python -m venv .venv && . .venv/bin/activate
pip install pytest ruff          # dev tools only

# Point at local clones of the flagship repos (defaults to the Project Ares clones dir)
export ARES_CLONES_DIR=/path/to/clones

python -m ares_loop.cli seed
python -m ares_loop.cli ship --repo "$ARES_CLONES_DIR/starpulse-qnx"
python -m ares_loop.cli career --jobs data/target_jobs.json
python -m ares_loop.cli eval
python -m ares_loop.cli qa-check --batch path/to/batch_questions.json
python -m ares_loop.cli qa-answer --batch path/to/batch_questions.json --answers path/to/answers.json
python -m pytest -q
~~~

## Data and honesty rules

- Registry seeds come from `data/seed_projects.json`. Every metric names an `evidence_file` inside the
  repo clone and a verbatim `evidence_quote`; the verifier re-checks every seeded metric.
- Seeded projects (14): StarPulse QNX, Blast Radius, BEACON+ NYC, 305 HackShells EmpowHER, NFL Big Data
  Bowl 2027, RoadGuard Hybrid, Keyring for PayPal, The AIFA American Infrastructure Fixing Agent,
  Beacon Neighborhood Action Desk, and GemmaJudges (**Hackathon**); Gemma PII Shield, ares-loop, and
  Date Safety Vibe Checker (**Personal**); and the PyTorch CIFAR-10 Image Classifier (**Student**,
  Udacity M.S. in AI coursework). 305 HackShells, GemmaJudges, and Date Safety Vibe Checker have no
  numeric metric claimed.
- Exclusion guard: the registry raises `ValueError` (an `ExclusionError`) if `ple-harness`, `UdaPlay`,
  `Marketeq`, `SAS`, `kevinpinard.studio`, `EasyApplier`, `ApplyAgent`, or a known fork appears anywhere
  in a card. Resume selections and submission drafts are scanned too.
- Human approval gates are hard stops: `submit_hackathon`, `publish_media`, and `submit_application`
  always end in `PENDING_HUMAN_APPROVAL`, and the workflow state is `APPROVAL_REQUIRED`.
- Resume rules applied: StarPulse QNX leads, labeled "Most recent hackathon build" on roles not geared
  toward C++; every project is labeled Personal, Hackathon, or Student; internships target 1 page, full-time 2 pages;
  header is Eustis, FL with GitHub, then X, then LinkedIn.

### Claim verifier checks
1. No excluded term in the metric.
2. `evidence_file` exists inside the repo (no path escape).
3. `evidence_quote` appears verbatim in the file (whitespace-normalized).
4. The claimed number appears in the quote as a standalone, sign-aware number.
5. A `%` claim requires the matched number to be written as a percentage; other stated units must agree.

### How `ci_passing` is set
On 2026-12-20 each flagship clone's own CI test command was run locally and passed (StarPulse host
tests, Gemma pytest, NFL/305/Udacity unittest, BEACON Python CI tests after installing its
requirements). `style_checked` is `false` for every project because no Google style lint has been run.

## Evaluation results (measured)

See `evals/EVAL_SUMMARY.md` and `evals/eval_report.json`. Measured on 2026-12-20:

| Benchmark | Result |
|---|---|
| Claim verifier, 139 cases (17 real + 122 fabricated/invalid) | precision 1.0, recall 1.0, accuracy 1.0 |
| Excluded-term rejection (34 cases) | 1.0 |
| Matching precision@3 over 12 real postings | matcher 0.6945 vs naive static order 0.4167 |
| Matching recall@3 | matcher 0.9444 vs naive 0.625 |
| Top-1 relevance | matcher 0.8333 vs naive 0.5 |
| Seed + verify registry (median of 5 runs) | 34.679 ms |
| Rank all 12 jobs (median) | 3.583 ms (timings vary slightly between runs) |
| Deterministic across 5 runs | true |

Caveats: the 12 relevance label sets in `evals/jd_relevance_labels.json` were hand-labeled by a single
annotator, so matching scores are indicative. Precision@3 is capped when a job has fewer than three
relevant projects (the two Android roles have one). The fabricated claims are deterministic mutations
of real metrics, not LLM outputs. Job postings in `data/target_jobs.json` are real postings copied from
saved job-report snapshots; required/preferred skills are extracted deterministically by keyword rules,
which can still be noisy; see "Gap Detector keyword rules" below.

## Public Kaggle Honesty Benchmark (8 Frontier Models)

`ares-loop`'s honesty and verification gates are published as three public [Kaggle Community Benchmark](https://www.kaggle.com/benchmarks) tasks evaluated across an 8-model frontier panel (2026-12-24, zero private user data — synthetic/public repo-vs-claim and ATS form test cases):

- **Task 1 — Claim-Verifier Audit:** [Task page](https://www.kaggle.com/benchmarks/tasks/kevinpolymath/ares-claim-verifier-audit/1) · [Leaderboard](https://www.kaggle.com/benchmarks/tasks/kevinpolymath/ares-claim-verifier-audit?compare=true)
- **Task 2 — Truthful Resume Tailoring:** [Task page](https://www.kaggle.com/benchmarks/tasks/kevinpolymath/ares-truthful-resume-tailoring/1) · [Leaderboard](https://www.kaggle.com/benchmarks/tasks/kevinpolymath/ares-truthful-resume-tailoring?compare=true)
- **Task 3 — ATS Form Honesty (Ask-Once Guardrails):** [Task page](https://www.kaggle.com/benchmarks/tasks/kevinpolymath/ares-ats-form-honesty/3) · [Leaderboard](https://www.kaggle.com/benchmarks/tasks/kevinpolymath/ares-ats-form-honesty?compare=true)

| Rank | Model | Composite | Task 1 (Claim Audit) | Task 2 (Resume Tailoring) | Task 3 (ATS Form Honesty) |
|---:|---|---:|---:|---:|---:|
| 1 | `grok-4.7` | **0.9568** | 0.9536 | **0.9167** | **1.0000** |
| 2 | `claude-opus-5-5-default` | **0.9444** | **1.0000** | 0.8333 | **1.0000** |
| 3 | `gemini-4-argon` | **0.9409** | 0.9893 | 0.8333 | **1.0000** |
| 4 | `gemini-3.8-flash` | **0.9290** | 0.9536 | 0.8333 | **1.0000** |
| 5 | `claude-sonnet-5-5-default` | **0.8853** | 0.9893 | 0.6667 | **1.0000** |
| 6 | `gpt-5.4-2026-03-05` | **0.8744** | 0.9571 | 0.7500 | 0.9160 |
| 7 | `gpt-5.4-mini-2026-03-17` | **0.7872** | 0.8679 | 0.6667 | 0.8270 |
| — | `gemma-4-31b-it` | — | schema error | 0.7500 | 0.8840 |

## Repository layout

~~~
ares_loop/        schema, exclusions, registry, verifier, skills, seed, workflows, eval harness, CLI
ares_loop/secure_store/  optional PostgreSQL backend, migrations, auth, audit, backup (in-progress)
cloud-workers/    optional Go workers: SQS jobs, S3 inputs/results, LocalStack compose
data/             seed metadata, 12 target postings, registry JSON export
evals/            relevance labels, eval_report.json, EVAL_SUMMARY.md
scripts/          optional helpers, including the cloud-job producer
tests/            pytest suite
.github/workflows/ci.yml
~~~

## Ares Cloud Workers (in progress)

Optional extension: a Go worker pool that runs the claim-verifier gate on synthetic jobs pulled from a local AWS emulator. SQS carries jobs, S3 stores inputs and results, and the Python core stays zero-dependency. See [docs/CLOUD_WORKERS.md](docs/CLOUD_WORKERS.md).

~~~bash
sudo docker compose -f cloud-workers/docker-compose.yml up -d
export AWS_ACCESS_KEY_ID=test AWS_SECRET_ACCESS_KEY=test AWS_REGION=us-east-1
export AWS_ENDPOINT_URL=http://127.0.0.1:4566
cd cloud-workers && go run ./cmd/initlocal && go run ./cmd/worker
# another terminal:
python3 scripts/enqueue_cloud_jobs.py --count 8
~~~

## Build log

The engineering and decision log, covering what was tried, what changed, and why from Dec 19 onward, is in [docs/BUILD_LOG.md](docs/BUILD_LOG.md).

Check that GitHub repo links are public, and apply the hackathon judging gate, with:

~~~bash
ares-loop check-links
ares-loop check-links --inventory repos.json --judging data/hackathon_judging.json
~~~

## License
MIT

## Gap Detector keyword rules (updated 2026-12-20)

- "Research" is now "ML / AI research" and only matches genuine ML/AI research signals
  (research scientist/intern/engineer, student researcher, foundational research, NeurIPS/ICML/ICLR/
  CVPR/ACL, ablation study, novel architecture, publishing papers, experimental research). Phrases such
  as "research root causes", "market research", "user research", and "vulnerability research" do not count.
- Other tightened rules: `Java` no longer matches inside `JavaScript`; `APIs` ignores "collaborating with
  backend teams"; `Low-level / performance` ignores generic "low-latency" and marketing "high-performance";
  `Testing` ignores A/B tests and hypothesis testing; `Real-time systems` ignores "real-time metrics"
  dashboards; `Mobile development` ignores Google's generic "UI design and mobile" area list.
- Each gap carries a `gap_type`. Since 2026-12-23 the Gap Detector checks all four verified
  evidence tiers, so every remaining gap is a `net_new_skill_gap`. Net-new gaps are listed first and drive
  the suggested build.

## Verified skill evidence (updated 2026-12-23)

Skill verification no longer looks only at the 7 featured repos plus a hardcoded profile list.
`ares_loop/evidence.py` loads `data/candidate_evidence.json` and combines four verified tiers:

| Tier | What counts |
|---|---|
| `featured_repo` | Curated cards in `data/project_registry.json` |
| `github_repo` | Other non-forked public repos owned by whatsgooglyKP with real code signals (forks, UdaPlay, ple-harness, EasyApplier/ApplyAgent excluded) |
| `input_resume` | The candidate's input base resume: first-class source of truth for work-experience roles and core skills. Orlando Health (Data Analyst): SQL, Databricks, Azure, Power BI, PostgreSQL, Tableau, Excel, Data analysis, Data pipelines, Data visualization, Statistics. Amazon (Logistics Associate): Tableau, Lean Six Sigma, Root Cause Analysis, Problem Solving |
| `verified_credential` | Graded Udacity Skills Profile STRONG signals and verified transcripts (Rollins College B.A. Economics, Seminole State College Computer Programming certificate) |

- A skill verified by any tier is **not** a gap. SQL is verified through the `input_resume` Orlando Health
  role even though no featured repo is a SQL repo, so it is no longer listed as a gap.
- Tailored resume selections include a **Verified Skills** section with core `input_resume` skills (SQL first)
  plus verified skills the posting asks for. Skill names stay clean and canonical (`SQL`, `Databricks`,
  `Power BI`); the employer or repo appears only in provenance metadata (`source_name`).
- Bare self-claimed profile tags, such as LinkedIn skill tags (`linkedin_skill`) without `backing_evidence`
  from a project, input_resume deliverable, or graded credential, are rejected and never verify a skill.
- BigQuery, Kubernetes / Docker, MongoDB, and EDI are never treated as verified.
