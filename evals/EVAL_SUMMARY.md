# ares-loop Evaluation Summary

All numbers below are measured by the eval command.

## (a) Claim-verifier gate
- Benchmark cases: 165 (20 real, 145 fabricated/invalid)
- Precision (flagging fabricated claims): 1.0
- Recall (fabricated claims caught): 1.0
- Accuracy: 1.0
- Excluded-term rejection rate: 1.0
- Confusion: {'tp': 145, 'fp': 0, 'tn': 20, 'fn': 0}

| Case kind | Cases | Correct |
|---|---:|---:|
| altered_quote | 20 | 20 |
| altered_value | 20 | 20 |
| excluded_term | 40 | 40 |
| inflated_value | 20 | 20 |
| missing_evidence_file | 20 | 20 |
| quote_without_number | 8 | 8 |
| real | 20 | 20 |
| sign_flip | 1 | 1 |
| wrong_unit_percent | 16 | 16 |

## (b) Project-to-JD matching (Top-3)
- Jobs: 12 (labels: evals/jd_relevance_labels.json; hand-labeled, see caveat in README)
- Matcher: precision@3 0.6667, recall@3 0.9167, top-1 accuracy 0.8333
- Naive static order ['starpulse-qnx', '305hackshells-empowher', 'beacon-new-york-city-plus', 'blast-radius', 'gemma-pii-shield', 'nfl-big-data-bowl-2027', 'udacity-pytorch-cifar10-classifier']: precision@3 0.4167, recall@3 0.625, top-1 accuracy 0.5

| Job | Labeled relevant | Matcher top-3 | Matcher P@3 | Naive P@3 |
|---|---|---|---:|---:|
| Google - Student Researcher, BS/MS, Winter-Summer 2027 | gemma-pii-shield, nfl-big-data-bowl-2027, udacity-pytorch-cifar10-classifier | starpulse-qnx, udacity-pytorch-cifar10-classifier, nfl-big-data-bowl-2027 | 0.6667 | 0.0 |
| Google - Software Engineer III, AI/ML, Core | 305hackshells-empowher, beacon-new-york-city-plus, gemma-pii-shield | gemma-pii-shield, 305hackshells-empowher, beacon-new-york-city-plus | 1.0 | 0.6667 |
| Google - Software Engineer III, Mobile, Android | starpulse-qnx | starpulse-qnx, 305hackshells-empowher, gemma-pii-shield | 0.3333 | 0.3333 |
| Google - Software Engineer, AI/ML, Technical Delivery, Google Public Sector | 305hackshells-empowher, gemma-pii-shield | starpulse-qnx, gemma-pii-shield, 305hackshells-empowher | 0.6667 | 0.3333 |
| xAI - Summer 2027 Software Engineering Internship/Co-op | beacon-new-york-city-plus, starpulse-qnx | starpulse-qnx, beacon-new-york-city-plus, gemma-pii-shield | 0.6667 | 0.6667 |
| xAI - Software Engineer, Training/Inference (C++) | gemma-pii-shield, starpulse-qnx | starpulse-qnx, gemma-pii-shield, blast-radius | 0.6667 | 0.3333 |
| xAI - Mobile Android Engineer | starpulse-qnx | starpulse-qnx, beacon-new-york-city-plus, nfl-big-data-bowl-2027 | 0.3333 | 0.3333 |
| SpaceX - Software Engineer, Ground Network (Starlink) | beacon-new-york-city-plus, starpulse-qnx | starpulse-qnx, beacon-new-york-city-plus, nfl-big-data-bowl-2027 | 0.6667 | 0.6667 |
| SpaceX - Data Engineer, Ground Network Engineering (Gateway) | beacon-new-york-city-plus, nfl-big-data-bowl-2027, starpulse-qnx | starpulse-qnx, beacon-new-york-city-plus, nfl-big-data-bowl-2027 | 1.0 | 0.6667 |
| Amazon - Business Intelligence Engineer Internship - 2027 (US) | beacon-new-york-city-plus, nfl-big-data-bowl-2027 | beacon-new-york-city-plus, nfl-big-data-bowl-2027, gemma-pii-shield | 0.6667 | 0.3333 |
| Zoox - Data Scientist Intern [Summer 2027] | beacon-new-york-city-plus, gemma-pii-shield, nfl-big-data-bowl-2027 | beacon-new-york-city-plus, gemma-pii-shield, nfl-big-data-bowl-2027 | 1.0 | 0.3333 |
| Neuralink - Machine Learning Engineer Intern | 305hackshells-empowher, gemma-pii-shield, udacity-pytorch-cifar10-classifier | 305hackshells-empowher, beacon-new-york-city-plus, blast-radius | 0.3333 | 0.3333 |

## (c) Verified skill evidence and Gap Detector
- Verified tiers: `featured_repo`, `github_repo`, `input_resume`, `verified_credential`
- Verified skills across all tiers: 69
- SQL provenance: github_repo, input_resume (BEACON-FAAB.v1, Orlando Health, ares-loop, date-safety-vibe-checker, risk-managed-etf-agent)
- Remaining gap skills: C, Distributed systems, Experimentation / A-B testing, Go, Java, ML / AI research
- Rejected bare profile claims: 1
- sql_verified: True
- sql_verified_via_input_resume: True
- sql_not_flagged_as_gap: True
- bigquery_not_verified: True
- bare_profile_claims_rejected: True
- All skill-evidence checks passed: True

## (d) Latency and reproducibility
- Runs: 5
- Seed registry + claim verification: median 32.762 ms
- Rank all jobs: median 3.815 ms
- Verify claim benchmark: median 77.084 ms
- Deterministic across runs: True (sha256 9faa80a3639e677b...)
