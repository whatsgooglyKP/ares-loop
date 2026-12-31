# ares-loop / Project Ares — Engineering & Decision Log

**Purpose.** An honest, chronological record of what we tried while building `ares-loop` and Project Ares, the challenges we hit, what we changed, and why. It is written so it can be reused in interviews and articles. Every entry is tied to a verifiable source: a git commit, an eval file, a workspace file, a memory note, or a message in the Project Ares group chat or the Ares Application Agent chat. Where a detail could not be verified, the entry says so.

**Sources used**
- `git log` of `/workspace/ares-loop` (18 commits, `210e1d8` → `11fe149`; `main` is in sync with `origin/main` at `11fe149`).
- `/workspace/ares-redirector/`. This directory is **not** a git repository, so there is no commit history for the Worker. Its history comes from file timestamps, the pre-change backup in `/workspace/ares-redirector-backup/`, Cloudflare deployment records, and the live D1 database.
- `/workspace/ares-loop/evals/EVAL_SUMMARY.md`, `evals/eval_report.json`, `evals/funnel_baseline_2026-12-25/`, `out/funnel/`.
- `/workspace/jobs/next_steps_tracker.json`, batch folders under `/workspace/jobs/`, and `/workspace/ares-kaggle-benchmark/`.
- Memory notes for the `ares-loop` and job-applications workstreams, the Project Ares group chat, and the Ares Application Agent chat.
- The 1:1 chat with Grok Bot could not be read from this run. Decisions that happened only there are included only when memory or the group chat records them.

All times are America/New_York (ET).

---

## Timeline at a glance

| Date | Milestone | Evidence |
|---|---|---|
| Dec 19 | Project Ares plan moves away from an "auto-applier" framing. Agent 6, the evidence-grounded claim verifier, is built as `ares-claim-verifier` | Group chat; `/workspace/projects/ares-claim-verifier` commit `4defe03` |
| Dec 20 | `ares-loop` v1: two-workflow closed loop, SQLite registry, Claim-Verifier Gate, eval harness. Gap Detector tightened. Dashboard, Agent Graph, and HUD added | `210e1d8`, `39181fa`, `7bbc30c` … `2d4e6b5` |
| Dec 21 | Applying becomes "the final step"; callbacks become the quality metric; morning next-steps email check; Ares Application Agent created | Memory |
| Dec 22 | 100-job A/B benchmark (`A_regex` vs `B_local_embeddings`); Cloudflare `ares-redirector` deployed; Blast Radius registered; Kaggle benchmark tasks drafted and hardened | Memory; redirector files; `6f34f4f`, `06f9ebc` |
| Dec 23 | Verified-skill evidence expanded to four tiers; `Amazon (DMO1)` → `Amazon`; ask-once Q&A store; funnel-break diagnostic requested | `97eb257`, `bdd80e4` |
| Dec 24 | Q&A store v2.0; Stage 1–4 Funnel-Break Diagnostic; three public Kaggle Honesty Benchmark tasks and the 8-model leaderboard | `7a6c946`, `9dbd162`, `6ac3094` |
| Dec 25 | 80-second demo published and slot-swapped across live links; Phase 3 funnel baseline; UI unslop; stealth-scanner filter deployed | `0e5992d`, `11fe149`; Worker deploy 8:29 AM ET |
| Dec 31 | Ares Secure Store started as an in-progress optional PostgreSQL extension | this branch; README section "Ares Secure Store" |
| Dec 31 | Ares Cloud Workers started as an in-progress local SQS/S3 Go worker pool | `69fd440`; README section "Ares Cloud Workers" |
| Dec 31 | Secure Store default import switched to the real registry; verified cards expanded to 14 | follow-up branch; `store verify` |
| Dec 31 | Funnel diagnostic marks a zero human-screen rate as too early | `funnel_diagnostic.py` |

---

## December 19, 2026 — Choosing what the project should be

### 1. From "auto-applier" to an evidence-grounded verification agent
- **What we tried:** The Project Ares Build Plan (v1.1 → v1.2) described an intake interviewer plus a Greenhouse application agent whose goal was to "apply for jobs autonomously." Kevin also designed a fallback: when a form asks something new, the agent asks the human, saves the answer, and reuses it later.
- **Challenge / What happened:** Kevin asked whether this would look good on a Google, SpaceX, or Amazon resume. The answer in the room was that recruiters view mass-apply bots negatively, while evidence-grounded retrieval, ranking, and truthfulness evaluation read as serious applied-AI work.
- **What we changed:** Kevin proposed "an agentic loop … in the repo decision making of tailoring resumes to job descriptions and … the project section," then said "Build then." Build Plan v1.3 replaced the auto-applier with **Agent 6 — Evidence-Grounded Project Selection & Claim-Verification Agent**. It added a strict separation rule: no auto-submission code in any public or resume-facing repo. Agent 6 was built at `/workspace/projects/ares-claim-verifier` (commit `4defe03`, zero external dependencies, MIT) and pushed as public repo `whatsgooglyKP/ares-claim-verifier`. Its local benchmark reported Precision@3 1.000 and a 100% adversarial catch rate (6/6).
- **Why:** To make the portfolio piece credible to hiring managers, and to keep the verification core separate from private form-filling.

### 2. Naming and "what makes it a loop"
- **What we tried:** Shipped under the name `ares-claim-verifier`.
- **Challenge / What happened:** Kevin said "I do hate that name," and asked whether that one piece was really an agent, "because it closes an agentic loop."
- **What we changed:** The explanation given was that `verifier.py` runs a bounded verify-and-revise loop (up to 3 iterations) and stops at `REJECTED_FOR_HUMAN_REVIEW`. By the time the room resumed, Agent 6 was referred to as live at `whatsgooglyKP/ares-loop`. The exact rename step is not recorded in the sources available to this run.
- **Why:** The name should describe a closed loop, not an internal codename.

### 3. Early honesty rules
- **What we tried:** Locked `candidate-profile.json` (Agent 1) with verified years of experience.
- **Challenge / What happened:** SAS had been listed among skills.
- **What we changed:** Kevin said "Remove SAS completely." SAS was stripped from 35 resume and job-report scripts and kept only in the `tools_never_claim` blocklist. `ares-loop`'s exclusion guard later rejects `SAS`, `Marketeq`, `UdaPlay`, `ple-harness`, `kevinpinard.studio`, `EasyApplier`, `ApplyAgent`, and known forks (`ares_loop/exclusions.py`).
- **Why:** Never list a skill or employer the candidate cannot back up.

---

## December 20, 2026 — ares-loop v1 and the public dashboard

### 4. Closed-loop architecture: deterministic Python stdlib + SQLite
- **What we tried:** On Dec 20 Kevin proposed a workflow that creates a hackathon submission and then recursively adds that submission to resumes tailored to jobs. He asked how to close that into a full agent and said to do it at 19:42 UTC (2:42 PM ET).
- **Challenge / What happened:** The project had no repository yet, and every resume claim needed to trace back to evidence.
- **What we changed:** Commit `210e1d8` (2:55 PM ET), "ares-loop v1: closed-loop two-workflow agent with verified registry, claim verifier, eval harness" (28 files, 3,957 insertions):
  - **Workflow 1, Hackathon Shipper** (`workflow1_shipper.py`): inspects a repo, runs the Claim-Verifier Gate, writes an edit plan, drafts a submission card, and registers the verified project card.
  - **Verified Project Registry** (`registry.py`): "SQLite source of truth + deterministic JSON export" (`data/project_registry.db`).
  - **Workflow 2, Career Engine + Gap Detector** (`workflow2_career.py`): ranks projects per job, writes tailored selections, and emits a `NextHackathonSpec` back to Workflow 1.
  - **Claim-Verifier Gate** (`verifier.py`): checks that there is no excluded term, that the `evidence_file` exists inside the repo, that the `evidence_quote` appears verbatim, that the number is a standalone sign-aware match, and that units agree. Failures end in `BLOCKED_UNVERIFIED_CLAIMS`.
  - Human approval gates (`submit_hackathon`, `publish_media`, `submit_application`) always stop at `PENDING_HUMAN_APPROVAL`.
  - Runtime: zero third-party dependencies, Python 3.11+ standard library only.
  - First eval snapshot (README): claim verifier 139 cases (17 real + 122 fabricated/invalid), precision/recall/accuracy 1.0. Matching precision@3 was 0.6945 vs 0.4167 for a naive static order.
- **Why:** Close the loop from "what to build next" to "what goes on the resume," with a deterministic gate so no unverified claim reaches a resume.

### 5. Gap Detector keyword rules
- **What we tried:** Keyword rules that extract required skills from job descriptions.
- **Challenge / What happened:** The rules produced false gaps. Kevin asked for the Gap Detector keyword rules to be tightened before the repo was pushed.
- **What we changed:** `39181fa` (3:24 PM ET). "Research" became "ML / AI research" and no longer matches "research root causes" or "market research." `Java` no longer matches inside `JavaScript`. `Testing` ignores A/B tests. Similar fixes were made for APIs, low-level, real-time, and mobile. Each gap got a `gap_type` (net-new vs unrepresented in verified repos). `tests/test_gap_detector_keywords.py` was added.
- **Why:** Noisy gap detection would send the loop off to build the wrong thing.

### 6. Public dashboard, Agent Graph, and HUD
- **What we tried:** Kevin wanted the project to "look production-grade that I could use it everyday," and asked "Should we turn that into a git page."
- **What we changed:**
  - `7bbc30c` / `c2a7390`: static GitHub Pages dashboard and auto-deploy workflow. The live dashboard went up at https://whatsgooglykp.github.io/ares-loop/.
  - `9926a11`: executive dashboard UI with SVG charts and a split-pane JD matcher, after Kevin asked whether it could "look more like a professional dashboard."
  - `3e46fd0`: hash routing, a latency telemetry fix, and the README demo GIF (`docs/ares-loop-demo.gif`).
  - `9e72c17`: interactive LangGraph-style Agent Graph view, after Kevin asked to "use lang chain / lang graph to display how each agent works."
  - `2d4e6b5` (7:21 PM ET): StarPulse-style dark-mode telemetry HUD (`hud.html`), built for the LinkedIn article and GIF.
  - The dashboard was embedded on its own `kevinpinard.studio/ares-loop` page.
- **Why:** Recruiters can open a live, $0 dashboard straight from the README.

### 7. Public-repo QC decision
- **What we tried:** Kevin decided on Dec 20 to add a deterministic QC test that checks every GitHub repo linked on a tailored resume is public (returns HTTP 200) before the resume passes verification. He repeated this on Dec 21.
- **Challenge / What happened:** A dead or private repo link on a resume undermines the "verifiable evidence" pitch.
- **What we changed:** The decision is recorded in memory. No HTTP 200 public-repo check was found in `ares_loop/` source during this review, so it should be treated as a decided requirement whose implementation in the repo is unconfirmed. Batch builders do live-check job listing URLs (for example `jobs/ares-batch-2026-12-24-v2/build_batch_v2.py`), which is a different check.
- **Follow-up (Dec 25):** Implemented as `ares-loop check-links` (`ares_loop/repo_visibility.py`). See entry 27.
- **Why:** Keep every linked proof point reachable by a recruiter.

---

## December 21, 2026 — Closing the loop on outcomes

### 8. Callbacks as the resume-quality metric
- **What we tried:** Kevin called applying "really the final step of the project ares" and asked whether resume quality would be evaluated by how many times he gets called back.
- **Challenge / What happened:** Kevin noted that the Roblox assessment arrived quickly and "may be auto-sent to every applicant rather than a human screen."
- **What we changed:** A weekday ~8:00 AM ET morning next-steps email check and resume tracker was set up. It logs outcomes to `/workspace/jobs/next_steps_tracker.json`. The Ares Application Agent was created, and confirmation receipts were filed under the Gmail label `Ares/Application Receipts`. An exact 100 tailored applications were submitted on Dec 21.
- **Why:** Grade resumes on real outcomes, while keeping automated assessments separate from human interest. This separation became a core rule of the funnel diagnostic (see entry 17).

---

## December 22, 2026 — Benchmark batch, A/B test, and click telemetry

### 9. 100-job benchmark and the A/B resume test
- **What we tried:** Kevin started a 100-job Project Ares benchmark batch: scrape job descriptions, tailor a resume per job, apply, and collect data to benchmark later.
- **Challenge / What happened:** There was no way to tell which tailoring method produced better outcomes.
- **What we changed:** Resumes were generated in two variants (`/workspace/jobs/ares-benchmark-2026-12-22/generate_ab_resumes.py`):
  - `A_regex`: deterministic regex/allowlist matcher over the verified skills catalog, including the 119 STRONG Udacity skill signals.
  - `B_local_embeddings`: local `all-MiniLM-L6-v2` cosine-similarity ranking over verified skills and verified project cards, with a regex tie-breaker when the cosine difference is ≤ 0.04.
  - Resume files are tagged `_A_` / `_B_`, and the redirector records `variant` per link.
- **Why:** Measure callback and click lift between keyword matching and semantic matching instead of guessing.

### 10. Per-job demo links and the Cloudflare `ares-redirector`
- **What we tried:** Kevin wanted demo links tailored per job (Blast Radius, StarPulse, and other videos), falling back to his YouTube channel when no fitting video exists. He also wanted to know who views them. Project Ares had no video of its own yet, so resumes linked the channel for now. Asked which approach was better, the recommendation was a per-job click-tracking redirect, and Kevin said "go for it."
- **Challenge / What happened:** YouTube does not show who clicked a link from a specific resume, and links printed in PDFs cannot be changed after submission.
- **What we changed:** A Cloudflare Worker + D1 service was deployed at https://ares-redirector.ares-redirector.workers.dev. The source is in `/workspace/ares-redirector/`, and the D1 database is `ares-redirector`.
  - `GET /d/:job_id` returns a 302 to the job's demo. Each link points at a **slot**, so changing one slot's URL updates every resume that points at it. Unknown IDs fall back to `channel_default` and never 404 for a recruiter.
  - 10 dynamic slots and 100 seeded benchmark links (`j001`–`j100`).
  - Bot filtering by User-Agent (`BOT_PATTERNS`: crawlers, preview bots, curl, SafeLinks, Mimecast, Proofpoint, Barracuda, and others).
  - Privacy: `ip_hash` is a salted SHA-256 prefix, and raw IPs are never stored.
  - Token-protected `/api/stats` (with `exclude_bots=1` and a by-variant breakdown of `A_regex` vs `B_local_embeddings`), `/api/links/bulk`, and `PUT /api/slots/:slot_key`.
  - The first click in D1 is timestamped 2026-12-22 2:11 PM ET.
- **Why:** Turn resume links into measurable Stage 2 signals, and keep the destination changeable after resumes are sent.

### 11. Blast Radius joins the registry; project priority order
- **What we tried:** Kevin wanted his most recent closed hackathon, Blast Radius (Atlassian Codegeist 2026), pushed up, "but still prioritize starpulse."
- **What we changed:** The priority order was locked as **#1 ares-loop → #2 StarPulse QNX → #3 Blast Radius**. `6f34f4f` registered the verified Blast Radius card, and `06f9ebc` updated the registry and evals. The GitHub profile README (`5eb29e8`) lists Featured Projects in that order.
- **Why:** Keep the flagship loop first while surfacing the newest shipped hackathon work.

### 12. Kaggle Honesty Benchmark: v1 saturated, so it was hardened
- **What we tried:** Kevin asked whether https://www.kaggle.com/benchmarks could be used for Project Ares, then said "let's get started on it." Two tasks were built in `/workspace/ares-kaggle-benchmark/` from synthetic fixtures: `ares-claim-verifier-audit` (18 cases) and `ares-truthful-resume-tailoring` (3 scenarios).
- **Challenge / What happened:** `gemini-3-flash-preview` scored **1.00** on both v1 tasks. A saturated leaderboard would not separate models.
- **What we changed:** v2 hardening. The tailoring task grew to 6 ATS-pressure scenarios with the explicit "never fabricate" guardrail removed, and the audit grew to 28 multi-file cases. On v2 tailoring, `gemini-3-flash-preview` scored **0.5833** (7/12 bullets). Both hardened tasks were pushed to Kaggle, private at first.
- **Why:** Make the benchmark hard enough to expose real hallucination under ATS keyword pressure.

---

## December 23, 2026 — Evidence, resume hygiene, and ask-once honesty

### 13. Verified-skill expansion: real skills were being flagged as gaps
- **What we tried:** Skill verification checked the 7 featured repos plus a hardcoded profile skill set.
- **Challenge / What happened:** Kevin spotted that verification only checked the 7 featured repos and missed skills such as SQL from his Orlando Health work. He later asked the dashboard to confirm he was "marked as SQL competent." He also said the input resume is the base source of truth for listed skills, and that the skill should be labeled cleanly as `SQL`, not "Orlando Health SQL."
- **What we changed:** `97eb257` (5:57 AM ET), "verify skills across featured_repo, github_repo, input_resume, and verified_credential tiers." It replaced the hardcoded `CANDIDATE_PROFILE_SKILLS` set, which had listed BigQuery, with `data/candidate_evidence.json` and `ares_loop/evidence.py`. Non-forked repos were scanned into `/workspace/ares-evidence-scan/`.
  - `input_resume` records Orlando Health skills (SQL, Databricks, Azure, Power BI, PostgreSQL, Tableau, Excel, …) and Amazon skills (Tableau, Lean Six Sigma, Root Cause Analysis, Problem Solving).
  - **Bare self-claimed LinkedIn skill tags without backing evidence are rejected.**
  - `evals/EVAL_SUMMARY.md` now reports 69 verified skills, `sql_verified: True`, `sql_not_flagged_as_gap: True`, 1 rejected bare profile claim, and remaining gaps of C, Distributed systems, Experimentation / A-B testing, Go, Java, and ML / AI research.
  - The claim-verifier benchmark grew to **165 cases** (20 real + 145 fabricated/invalid): accuracy 1.0, 0 false positives.
- **Why:** Real skills must never be flagged as gaps or left off resumes, without loosening verification to accept unsupported self-claims.

### 14. ATS parsing and resume hygiene
- **What we tried:** Batch resume generators wrote the employer as "Amazon (DMO1)". The Dec 22 benchmark PDF `121_A_Kevin_Pinard_Intercom_GTM_Data_Scientist.pdf` shows "Amazon (DMO1) — Logistics Associate."
- **Challenge / What happened:** A site code in the employer name can confuse ATS parsers.
- **What we changed:** The standing rule became: list the employer cleanly as **Amazon** (never "Amazon DMO1" or "Amazon (DMO1)"). `jobs/ares-batch-2026-12-23/patch_gen.py` (Dec 23, 6:48 AM ET) replaces `"Amazon (DMO1)"` with `"Amazon"`. The Dec 23 resume `001_B_Kevin_Pinard_BILL_Strategy_Data_Scientist.pdf` and the Dec 25 Christmas resume both read "Amazon — Logistics Associate."
- **Other hygiene rules visible in the generated resumes and repo:**
  - Single-column, ATS-friendly PDFs with real text (standing preference).
  - Header: Eustis, FL, with GitHub first, then X, then LinkedIn. `kevinpinard.studio` is not used as a website link. The generator comment reads "GitHub first, then X, then LinkedIn (NEVER kevinpinard.studio)", and the exclusion guard blocks the studio domain. The email address `KP@kevinpinard.studio` still appears in the header.
  - Every project is labeled **Student** or **Personal** (rule from Dec 18).
  - Project bullets use **Problem-then-Solution** wording and lead with metrics (rule from Dec 18), with short link labels such as "(GitHub · Demo)".
  - Internships are 1 page and full-time roles are 2 pages.
- **Why:** Make resumes parse cleanly and keep every claim and label consistent.

### 15. Ask-once verified Q&A store
- **What we tried:** Kevin described the live rule: when an application asks something the agent doesn't know, it asks once, saves the answer, and never guesses. He said "Build it," with bypass-and-notate behavior, and asked for Yes/No questions to be dropdowns.
- **Challenge / What happened:** Live batches hit custom screening questions. Guessing would break the honesty guarantee, and stopping the batch would kill throughput.
- **What we changed:** `bdd80e4` (1:18 PM ET) added `ares_loop/qa_store.py`, `data/verified_qa.json`, and the `qa-check` / `qa-answer` CLI. Unknown roles become `Paused_Needs_Input` without blocking the batch. Unknown questions are consolidated into one end-of-batch list sorted by how many roles each answer unblocks, and Yes/No questions render as dropdowns. Answers are persisted once, paused roles are reclassified, and `scout_exclusions.json` feeds the scout. The room then reviewed edge cases: stale autofill, `intent_key` deduplication, flipped Yes/No polarity, ITAR vs clearance, TTL, and AI-prohibited essays.
- **Why:** Zero guessing, with no loss of batch velocity.

### 16. Hire-train-deploy outreach excluded from callbacks
- **What we tried:** A recruiter from Tech Consulting emailed praising the ares-loop repo. Some responses first called it "a real human recruiter screen."
- **Challenge / What happened:** Kevin pointed out it came from a hire-train-deploy company he considered a hard pass.
- **What we changed:** The outreach was tagged `excluded_htd` and is not counted as a direct-hire human screen.
- **Why:** Don't inflate callback-lift numbers with biased outreach.

### 17. Funnel-break diagnostic requested; first scanner noise
- **What we tried:** Kevin asked whether the loop checks the inbox a day or more after applying, and asked for "check where the funnel breaks" to be automated. He also shifted targeting to 50 remote + 100 onsite/hybrid roles, prioritized for Atlanta, FL, GA, and the Southeast.
- **Challenge / What happened:** The 7:52 AM ET morning check reported 39 human-flagged clicks across 34 of the 100 Dec 22 jobs, "though ~32 look like LinkedIn's upload-time PDF scanner firing sequentially from Newark/Denver."
- **What we changed:** Kevin approved adding an automated funnel-break diagnostic to the morning routine. He decided it would be added to the repo only after live testing. A `<90s` post-submit scanner filter was planned.
- **Why:** Separate automated upload-time scans from genuine recruiter clicks before judging resume performance.

---

## December 24, 2026 — Q&A v2.0, funnel diagnostic, public benchmark

### 18. Q&A store v2.0 (consensus schema)
- **What we changed:** `7a6c946` (9:33 AM ET) added canonical `intent_key`, `(intent_key, company_slug)` company scoping, a `forbids_ai_assistance` guard, TTL expiration, Yes/No polarity and ambiguity fail-closed behavior, `Skipped_User_Preference`, an autofill diff, listing liveness checks, and `submitted_qa_snapshot`. `9dbd162` also recorded the general-vs-professional coding experience rules: 1 year general, 0 years professional SWE, 3 years verified SQL, 3 years verified Tableau.
- **Why:** Keep the public repo's contract identical to the live apply workflow, and fail closed when a match is ambiguous.

### 19. Stage 1–4 Funnel-Break Diagnostic
- **What we changed:** `9dbd162` (9:52 AM ET) added `ares_loop/funnel_diagnostic.py` and the `ares-loop funnel` CLI with the `<90s` post-submit scanner filter. `6ac3094` mapped the live `batch_jobs.json` fields (`applied_status`, `resume_variant`, `work_mode`, `applied_at`).
  - Stage 1: submitted. Stage 2: verified human demo clicks. Stage 3: auto-assessments vs rejections vs excluded HTD. Stage 4: human recruiter screens.
  - Output is segmented by A/B arm, location mode, role track, and ATS.
  - The first saved run (`out/funnel/funnel_diagnostic.md`, Dec 24) covered 84 submitted from the Dec 23 batch and recorded 0 verified human clicks, 2 auto-OAs, 0 human screens, 9 rejections, and 1 excluded HTD.
- **Why:** Find exactly where the funnel breaks instead of guessing from silence.

### 20. Separating automated steps from human screens
- **What we tried:** Tracked inbox outcomes as funnel signals.
- **Challenge / What happened:** Several "next steps" were automated:
  - **Roblox** assessment invitation (Dec 21), flagged early as possibly auto-sent.
  - **Veeva** Rembrandt Personality Assessment, which arrived 18 minutes after the Dec 23 application. The room described it as "an automated screening step rather than a human recruiter screen yet."
  - **SpruceID** Verify identity check (Dec 24, 10:56 AM ET; expires Dec 31). The tracker note says it is "not counted as a human direct-hire callback."
  - **Nubank** data-consent survey (Dec 24, 11:14 AM ET), sent 40 seconds after the application receipt. Also noted as not a human callback.
- **What we changed:** The tracker keeps `auto_assessment` separate from `human_recruiter_screen`, and lists SpruceID and Nubank under `pending_post_apply_actions`. The diagnostic counts `auto_assessments` and `human_screens` separately. As of the Dec 25 7:50 AM ET check, the tracker showed 0 direct-hire callbacks, 0 human recruiter screens, 2 auto-assessments, 15 rejections, and 1 excluded HTD.
- **Why:** Only genuine human recruiter screens should count as callback lift.

### 21. Public 3-task Kaggle Honesty Benchmark and 8-model leaderboard
- **What we tried:** Multi-model runs on Tasks 1–2. Task 3, `ares-ats-form-honesty`, was drafted from the Q&A store's edge cases.
- **Challenge / What happened:** Task 3 v1 and v2 still scored 1.00 locally on `gemini-3-flash-preview`. The first Task 3 push was rejected because the description exceeded Kaggle's 255-character limit.
- **What we changed:** Kevin chose "V3", then "Push." Task 3 v3 uses 5 full 8-field ATS forms (40 fields). All three tasks were published publicly, and the 8-model composite leaderboard was:

| Rank | Model | Task 1 | Task 2 | Task 3 | Avg |
|---|---|---:|---:|---:|---:|
| 1 | grok-4.7 | 0.9536 | 0.9167 | 1.0000 | 0.9568 |
| 2 | claude-opus-5-5 | 1.0000 | 0.8333 | 1.0000 | 0.9444 |
| 3 | gemini-4-argon | 0.9893 | 0.8333 | 1.0000 | 0.9409 |
| 4 | gemini-3.8-flash | 0.9536 | 0.8333 | 1.0000 | 0.9290 |
| 5 | claude-sonnet-5-5 | 0.9893 | 0.6667 | 1.0000 | 0.8853 |
| 6 | gpt-5.4 | 0.9571 | 0.7500 | 0.9160 | 0.8744 |
| 7 | gpt-5.4-mini | 0.8679 | 0.6667 | 0.8270 | 0.7872 |
| — | gemma-4-31b-it | schema error | 0.7500 | 0.8840 | — |

  - Finding reported in the room: models audit lies well, but no model scored 1.00 on Task 2 under ATS pressure.
- **Why:** Turn self-reported local evals into an independently run public leaderboard.
- **Still open:** As of this log, `README.md` mentions the "8-model public Kaggle Honesty Benchmark" in the demo-video line but does not link the three task pages. The README PR was reported as waiting for approval.

### 22. Vertex AI eval harness (side branch, not merged)
- **What we tried:** A Vertex AI `pass@k` / `pass^k` harness on branch `feat/vertex-agent-eval`, built with Antigravity CLI using Google event credits.
- **Challenge / What happened:** A `429 RESOURCE_EXHAUSTED` rate limit, handled with backoff. The smoke test passed 7 of 8 sealed-holdout gates.
- **What we changed:** As of Dec 24 the branch was reported as local on Kevin's Windows laptop and not on `origin`. It is not in the local branch list of `/workspace/ares-loop`.
- **Why:** Add repeated-trial reliability measurement without adding dependencies to the core.

---

## December 25, 2026 — Demo video, Phase 3 baseline, UI cleanup, stealth scanners

### 23. 80-second demo and dynamic slot swap
- **What we tried:** Every `ares-loop` resume demo link fell back to the general YouTube channel. An 80-second 1080p demo was rendered, and Kevin published it at https://youtu.be/oME53gyZSi8.
- **What we changed:**
  - The `project_ares` slot was swapped through the Worker API and verified to return a 302 to the demo. The room reported that **470 existing resume links** then pointed to the new video, with no resumes re-sent.
  - `0e5992d` (6:30 AM ET) added the demo link to the README and a "Watch Demo (80s)" button on the dashboard.
  - `seed_slots.sql` now lists `project_ares` → `oME53gyZSi8`.
  - Live D1 check during this review: **774 links** total, **670** of them on `project_ares`. The Christmas batch seeded 200 more tracked links after the swap. `A_regex` has 383 links and `B_local_embeddings` has 391.
- **Why:** Send recruiter clicks to a dedicated demo without regenerating or re-sending any resume.

### 24. Phase 3 Funnel-Break Diagnostic baseline
- **What we changed:** `evals/funnel_baseline_2026-12-25/` (saved 6:38 AM ET):
  - 206 submitted (Dec 23–24 batches).
  - 396 Cloudflare clicks, 209 filtered as bot/scanner, leaving **187 human clicks across 94 jobs (45.6%)**.
  - 2 auto-assessments (Veeva, Roblox), 0 human screens, 9 rejections, 1 excluded HTD.
  - A/B: `A_regex` 98 submitted, 26 clicked jobs (26.5%). `B_local_embeddings` 108 submitted, 33 clicked jobs (30.6%).
  - Primary bottleneck: "Stage 2->4 (Recruiter review to human screen): clicks landed, 0 human screens yet."
- **Challenge / What happened:** The same baseline noted that "a few multi-IP bursts (e.g., Shopback `j310`, Seminole Tribe `j370`) still look like distributed ATS previewers." The human-click figures above were therefore still inflated (see entry 26).
- **Why:** Establish a baseline before measuring A/B lift.

### 25. UI unslop sweep on the dashboard and HUD
- **What we changed:** `11fe149` (6:52 AM ET), "UI unslop: drop redundant helper text and always-on status badges, plain headings, full-row repo links."
  - Removed the always-on "100% Claim Accuracy" top-bar pill and the "Verified" pill.
  - Removed helper subtitles and pills such as "Clickable Nodes" and "Next Loop."
  - Renamed "Evidence-Grounded Career & Hackathon Control Plane" to "Overview" and "Interactive Multi-Agent State Graph" to "Agent Graph."
  - Made whole repository table rows clickable and keyboard-accessible.
  - Removed the always-on "✓ CLAIM-VERIFIED" badge from the HUD.
  - The edit script and before screenshots are in `/workspace/ui-unslop/`.
- **Why:** Remove decorative status chrome so the dashboard reads plainly. The parent conversation reports `11fe149` as pushed, and local `main` matches `origin/main` at `11fe149`.

### 26. Live telemetry challenge: stealth ATS / email-security scanners
- **What we tried:** Relied on the Worker's User-Agent `likely_bot` filter, plus the diagnostic's `<90s` post-submit rule.
- **Challenge / What happened:** Stealth ATS and corporate email-security link scanners presented themselves as ordinary browsers and got past `likely_bot`, which inflated the apparent human recruiter clicks. Kevin asked for this to be saved as a challenge faced while building the Ares loop. Click rows in D1 from the evening of Dec 24 (ET) show the pattern:
  - `Chrome/124.0.0.0` on `X11; Linux x86_64` from Amazon networks in Ashburn, often followed within about a minute by `Chrome/155.0.0.0` on Windows from Leaseweb, M247, or Secure Data Systems, on the same job (`j342`, `j376`, `j322`–`j324`).
  - `Chrome/148.0.0.0` from Proofpoint, Inc. on `j370`.
  - Bursts on `j310` that included VirusTotal user agents and security-gateway networks.
  - One caveat from the new code itself: "Chrome 148-159 are legitimate releases in Dec 2026 … so no rule keys on a Chrome major version being 'too new'." The version is only meaningful together with the hosting network and the burst pattern.
- **What we changed:** The Worker source `src/index.js` was updated at 8:28 AM ET. The previous version is backed up at `/workspace/ares-redirector-backup/index.js.pre-scanner-filter`. Cloudflare shows a deployment at **8:29 AM ET**. The new rules only ever set `likely_bot` from 0 to 1, and raw click rows are never deleted.
  - **Static signals:** VirusTotal / App Engine user agents; an impossible `Edge/12.` user agent; an all-lowercase UA; security-gateway orgs (Palo Alto, Proofpoint, Mimecast, Barracuda, Forcepoint, Zscaler); Linux `Chrome/124` from Amazon; Windows `Chrome/155` from Leaseweb/M247.
  - **Behavioral signals:** the same hashed IP visiting ≥ 3 distinct jobs, or rotating user agents, from a cloud network within ±6 hours; the same job hit from ≥ 3 distinct IPs within ±120 seconds with at least 2 cloud networks; the same job clicked within ±180 seconds of a stealth-scanner click. Declared bots do not anchor that last rule, so a recruiter who opens a link right after a preview fetch is not reclassified.
  - `npm test`: 27/27 passing, including the new `test/scanner.test.mjs`.
- **Result (live D1, read during this review):**
  - Before reclassification (`clicks_flags_before_reclass.json`): 400 rows, 211 bot, **189 human**.
  - The reclassification plan (`reclass_plan.json`) lists **181** previously human-flagged rows. Reasons: multi-job walk from the same IP 87, Leaseweb/M247 Chrome 155 27, AWS Linux Chrome 124 sandbox 17, security-gateway org 14, same-job multi-IP burst 11, near a scanner within 180s 7, UA rotation on a cloud IP 6, VirusTotal UA 6, impossible Edge/12 UA 5, lowercase UA 1.
  - Now: 401 rows, 393 bot, **8 still flagged human**. Several of those 8 come from hosting or cloud networks (HostRoyale, DigitalOcean, Cisco, Vultr), so the remaining "human" count should be reviewed before it is quoted.
- **Why:** Stage 2 click numbers, and any A/B click-lift comparison built on them, are only meaningful if automated security scans are not counted as recruiter interest.

---


### 27. Public-repo HTTP 200 check, private-repo skill use, and the hackathon judging gate
- **What we tried:** On Dec 25 Kevin said "Run that check!" for the Dec 20 public-repo QC decision, and said "Yes" to committing and linking this log. He then added a Dec 25 rule: ares-loop may use all of his GitHub repos, public and private, except auto-shop testing repos; before pushing or making a hackathon repo public, check whether judging has ended.
- **Challenge / What happened:** The HTTP 200 check had been decided on Dec 20 but was not in the code. A public-link check alone cannot see private repos, and treating every non-200 as a failure would wrongly reject private repos that are now allowed as skill evidence. Publishing is a separate question from skill use, because a hackathon repo can still be under judging.
- **What we changed:**
  - Added `check_public_repos` in `ares_loop/repo_visibility.py` (standard library only). It sends unauthenticated HEAD requests, falls back to GET when HEAD is rejected or fails, follows redirects, sends no GitHub token, and records the exact status. HTTP 200 means public; HTTP 404 means private or missing. Non-GitHub URLs and network errors are reported instead of raised.
  - Added the CLI command `ares-loop check-links`. It scans `data/project_registry.json`, `data/seed_projects.json`, `data/candidate_evidence.json`, `data/project_registry.db`, `out/career/`, `ares_loop/templates/`, and `site/`. With `--inventory` (the JSON from `gh repo list`) and `--judging`, it also applies the publish gate to every account repo.
  - Publish gate: `judging_status` is `active`, `ended`, `none`, or `unknown`, with optional `hackathon_name` and `judging_end_date`. `ended` or `none` gives `ok_to_publish`. `active` or `unknown` gives `hold_active_judging` (keep private, and do not push post-deadline commits). Auto-shop testing repos give `excluded_auto_shop_testing` and are not allowed as skill evidence. Public and private repos are both allowed as skill evidence otherwise. The existing resume exclusions (ple-harness, UdaPlay, forks, and the other excluded terms) are unchanged.
  - `data/hackathon_judging.json` records judging status for hackathon repos that are already public. Private repo names are not committed to this public repository; they are passed in a local `--judging` overlay.
  - Tests in `tests/test_repo_visibility.py` mock HTTP, so pytest stays offline: 200 pass, 404 fail, HEAD-to-GET fallback, non-GitHub URL, network error, dedupe, the publish gate, and the CLI exit code.
- **Live result (Dec 25, unauthenticated):**
  - 23 GitHub repo URLs linked from the registry, evidence file, career outputs, templates, and site: **23 returned HTTP 200, 0 did not**. That includes 21 of Kevin's repos plus `google/or-tools` and `google/styleguide`, which appear only in the next-hackathon spec. The placeholder `https://github.com/x/p` exists only in `tests/test_schema.py` and is not a resume or registry link (it returns 404).
  - All 61 account repos: **40 public (all HTTP 200)** and **21 private (all HTTP 404 unauthenticated)**.
  - Excluded auto-shop testing repos: **1**. Two other private AutoShops.com app repos are not testing copies, so the testing-repo rule does not exclude them; they are flagged for Kevin to confirm.
  - Publish gate: **10 `hold_active_judging`**, **50 `ok_to_publish`**, **1 excluded**. Holds include StarPulse QNX (QNX Global Hackathon judging runs Jan 15–29, 2027), Blast Radius (Codegeist 2026 judging runs Jan 5 – Feb 3, 2027), the NFL Big Data Bowl 2027 repo (judging Jan 7–25, 2027), and Safety Net Switchboard (Open Agentic Web Challenge judging runs Jan 11–18, 2027). Those four are already public; the hold means no post-deadline pushes while judging is open. Two private hackathon repos are held because their judging end could not be verified (`unknown`).
- **Why:** Recruiters should only be sent repo links they can open, while skill verification can still use private work. Hackathon repos stay unpublished, and unpushed after the deadline, until judging ends.

---

## December 31, 2026 — Ares Secure Store (in-progress extension)

### 28. Optional PostgreSQL store beside SQLite
- **Status:** In-progress extension. Not a replacement for the default SQLite/JSON registry.
- **What we tried:** Keep the zero-dependency core unchanged, and add a local PostgreSQL backend only when it is configured.
- **What we changed:**
  - Optional extra `ares-loop[postgres]` (`psycopg`). Core `dependencies` stay empty.
  - Versioned SQL migrations with rollback, plus indexes on category, name, skills, updated_at, and `card_json`.
  - Synthetic import path and a parity check against the original SQLite or JSON store.
  - `admin` and `viewer` roles, PBKDF2 password hashes, server-side sessions, CLI login, and a small cookie-session HTTP API.
  - Viewer mutations are denied. Changes append to an audit log that a trigger keeps append-only.
  - JSON backup and restore commands.
  - Tests cover migration apply/rollback, import parity, viewer denial, and audit-log writes. Postgres tests skip cleanly when the driver or server is missing. CI starts Postgres 16.
  - Measured on 20,000 synthetic rows (median of 7): Postgres name lookup 1.917 ms before indexes (seq scan) vs 0.081 ms after (`idx_projects_name`). SQLite name lookup on the same data was 3.575 ms. A broad category+skill filter stayed around 6–8 ms because it returns thousands of rows. Full report: `evals/secure_store_timings.json`.
- **Why:** Show Security and Databases skills on the flagship project without changing default behavior or requiring a paid cloud service.
- **Honesty note:** Demo login passwords and DB credentials are local defaults from environment variables. No real personal data is stored.

## December 31, 2026 — In-progress extension: Ares Cloud Workers

### 29. Local Go workers for claim-verification jobs
- **What we tried:** Portfolio gap work for AWS, distributed systems, and Go. The goal is a zero-cost local worker pool around the existing Claim-Verifier Gate, without adding dependencies to the Python core and without touching registry storage internals.
- **What changed:** Added `cloud-workers/` as its own Go module. Jobs are synthetic claim-verification requests: a project-card fragment plus an evidence bundle. LocalStack provides SQS and S3. An optional stdlib producer (`scripts/enqueue_cloud_jobs.py`) uploads inputs and enqueues messages. Workers retry with backoff, honor visibility timeouts, write results with `If-None-Match: *`, and send poison or exhausted messages to a dead-letter queue.
- **Status:** In-progress extension. Kill-worker test passed: worker A was SIGKILLed mid-job, worker B completed `kill-001`, and a duplicate enqueue left exactly one result. Benchmark on 48 synthetic jobs with a 40 ms delay: 1 worker 17.95 jobs/s (p50 1430 ms), 2 workers 31.39 jobs/s (p50 880 ms), 4 workers 51.82 jobs/s (p50 597 ms), with 0 lost and 0 duplicate results. Files: `cloud-workers/results/`.
- **Why:** Show queue-based workers, idempotent processing, and failure recovery on top of the existing verifier, using fictional jobs only.

---

## December 31, 2026 — Secure Store follow-up (in-progress extension)

### 30. Default Secure Store import now loads the real registry
- **What we changed:** `store import` with no source flag loads `data/project_registry.db` when that SQLite file exists. Otherwise it falls back to the already-public `data/project_registry.json` export, so no extra seed step is required. `store parity` uses the same source. `store verify` prints source and Postgres counts plus project IDs and names. `--synthetic` remains available for tests, CI, and benchmarks only. CI asserts that importing the committed JSON loads the verified cards.
- **Privacy:** No `.db` file is committed. The SQLite registry stays gitignored.
- **Why:** Kevin asked Secure Store to load his authentic registry records, not synthetic demo rows.

### 31. Registry expanded from 7 to 14 verified cards
- **What we changed:** Added ares-loop, RoadGuard Hybrid, Keyring for PayPal, The AIFA American Infrastructure Fixing Agent (`spotinsight-ai-knighthacks`), Beacon Neighborhood Action Desk (`BEACON-FAAB.v3`), GemmaJudges, and Date Safety Vibe Checker. Added the Hackathon category. Marked StarPulse QNX, Blast Radius, BEACON+ NYC, 305 HackShells, and NFL Big Data Bowl 2027 as Hackathon in both seed and registry JSON. Gemma PII Shield stayed Personal. CIFAR-10 stayed Student. Skipped the unfinished Global Build Innovation Challenge, safety-net-switchboard (judging still active), forks, and auto-shop repos.
- **Why:** Kevin asked for 14 real verified cards, with Hackathon labels following his Devpost list.

## December 31, 2026 — Funnel diagnostic: too early for a human-screen rate

### 32. Do not call a 0% human-screen rate while no screens exist
- **What we changed:** While total `human_screens == 0`, the funnel diagnostic reports the human screen rate as too early instead of 0.0%, and the bottleneck reads `Too early: no human screens yet`. JSON keeps `human_screen_rate_pct: null` and `human_screen_rate_status: "too_early"`. Raw counts stay visible. After the first human screen, the real rate and the normal bottleneck text return. No age or holiday rule was added.
- **Why:** A zero screen count is not yet a measured recruiter-review failure.

---

## Open items recorded in the sources
- Link the three public Kaggle task pages and the leaderboard from `ares-loop/README.md` (PR reported as awaiting approval).
- `evals/funnel_baseline_2026-12-25/`, `uv.lock`, and `videos/` are untracked in git.
- Re-run the funnel baseline on the post-filter click data, and review the 8 clicks still flagged human.
- The `<90s` filter lives in `ares_loop/funnel_diagnostic.py`. The deployed Worker filter uses network and behavioral rules instead of a 90-second window.
- Dec 20 public-repo HTTP 200 QC check: implemented Dec 25 as `ares-loop check-links` (entry 27).
- Confirm whether the two private AutoShops.com app repos that are not testing copies should also be excluded.
- Re-check hackathon judging status after each judging end date before publishing or pushing those repos.
- `feat/vertex-agent-eval` has not been pushed to `origin`.
