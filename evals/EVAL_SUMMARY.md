# ares-loop Evaluation Summary

All numbers below are measured by the eval command.

## (a) Claim-verifier gate
- Benchmark cases: 139 (17 real, 122 fabricated/invalid)
- Precision (flagging fabricated claims): 1.0
- Recall (fabricated claims caught): 1.0
- Accuracy: 1.0
- Excluded-term rejection rate: 1.0
- Confusion: {'tp': 122, 'fp': 0, 'tn': 17, 'fn': 0}

| Case kind | Cases | Correct |
|---|---:|---:|
| altered_quote | 17 | 17 |
| altered_value | 17 | 17 |
| excluded_term | 34 | 34 |
| inflated_value | 17 | 17 |
| missing_evidence_file | 17 | 17 |
| quote_without_number | 6 | 6 |
| real | 17 | 17 |
| sign_flip | 1 | 1 |
| wrong_unit_percent | 13 | 13 |

## (b) Project-to-JD matching (Top-3)
- Jobs: 12 (labels: evals/jd_relevance_labels.json; hand-labeled, see caveat in README)
- Matcher: precision@3 0.6945, recall@3 0.9444, top-1 accuracy 0.8333
- Naive static order ['starpulse-qnx', '305hackshells-empowher', 'beacon-new-york-city-plus', 'gemma-pii-shield', 'nfl-big-data-bowl-2027', 'udacity-pytorch-cifar10-classifier']: precision@3 0.4167, recall@3 0.625, top-1 accuracy 0.5

| Job | Labeled relevant | Matcher top-3 | Matcher P@3 | Naive P@3 |
|---|---|---|---:|---:|
| Google - Student Researcher, BS/MS, Winter-Summer 2027 | gemma-pii-shield, nfl-big-data-bowl-2027, udacity-pytorch-cifar10-classifier | starpulse-qnx, udacity-pytorch-cifar10-classifier, nfl-big-data-bowl-2027 | 0.6667 | 0.0 |
| Google - Software Engineer III, AI/ML, Core | 305hackshells-empowher, beacon-new-york-city-plus, gemma-pii-shield | gemma-pii-shield, 305hackshells-empowher, beacon-new-york-city-plus | 1.0 | 0.6667 |
| Google - Software Engineer III, Mobile, Android | starpulse-qnx | starpulse-qnx, 305hackshells-empowher, gemma-pii-shield | 0.3333 | 0.3333 |
| Google - Software Engineer, AI/ML, Technical Delivery, Google Public Sector | 305hackshells-empowher, gemma-pii-shield | starpulse-qnx, gemma-pii-shield, 305hackshells-empowher | 0.6667 | 0.3333 |
| xAI - Summer 2027 Software Engineering Internship/Co-op | beacon-new-york-city-plus, starpulse-qnx | starpulse-qnx, beacon-new-york-city-plus, gemma-pii-shield | 0.6667 | 0.6667 |
| xAI - Software Engineer, Training/Inference (C++) | gemma-pii-shield, starpulse-qnx | starpulse-qnx, gemma-pii-shield, udacity-pytorch-cifar10-classifier | 0.6667 | 0.3333 |
| xAI - Mobile Android Engineer | starpulse-qnx | starpulse-qnx, beacon-new-york-city-plus, nfl-big-data-bowl-2027 | 0.3333 | 0.3333 |
| SpaceX - Software Engineer, Ground Network (Starlink) | beacon-new-york-city-plus, starpulse-qnx | starpulse-qnx, beacon-new-york-city-plus, nfl-big-data-bowl-2027 | 0.6667 | 0.6667 |
| SpaceX - Data Engineer, Ground Network Engineering (Gateway) | beacon-new-york-city-plus, nfl-big-data-bowl-2027, starpulse-qnx | starpulse-qnx, beacon-new-york-city-plus, nfl-big-data-bowl-2027 | 1.0 | 0.6667 |
| Amazon - Business Intelligence Engineer Internship - 2027 (US) | beacon-new-york-city-plus, nfl-big-data-bowl-2027 | beacon-new-york-city-plus, nfl-big-data-bowl-2027, gemma-pii-shield | 0.6667 | 0.3333 |
| Zoox - Data Scientist Intern [Summer 2027] | beacon-new-york-city-plus, gemma-pii-shield, nfl-big-data-bowl-2027 | beacon-new-york-city-plus, gemma-pii-shield, nfl-big-data-bowl-2027 | 1.0 | 0.3333 |
| Neuralink - Machine Learning Engineer Intern | 305hackshells-empowher, gemma-pii-shield, udacity-pytorch-cifar10-classifier | 305hackshells-empowher, beacon-new-york-city-plus, gemma-pii-shield | 0.6667 | 0.3333 |

## (c) Latency and reproducibility
- Runs: 5
- Seed registry + claim verification: median 34.679 ms
- Rank all jobs: median 3.583 ms
- Verify claim benchmark: median 65.047 ms
- Deterministic across runs: True (sha256 70a5089148e92b8a...)
