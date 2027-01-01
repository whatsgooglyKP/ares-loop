# Vertex AI Evaluation Summary

- **Release gate:** FAIL
- **Project / Location:** `month-check-in-agentic-build` / `global`
- **Models:** agent=`gemini-3-flash-preview`, judge=`gemini-3-flash-preview` (`judge_mode=all`)
- **Reliability setting:** `k=3`, `temperature=0.2`
- **Claim evidence source:** `snapshot_fixture`
- **Split manifest SHA-256:** `ead5d539e0cc9801...`
- **Calls / Tokens / Est. Cost:** 60 calls, 61,994 in / 7,940 out, $0.0763 (cap $2.00)

## Claim Verification (Hybrid Deterministic + LLM Judge)

| Split | Cases | pass@k | pass^k | Det pass^k | Schema valid | Excluded rej. | Judge mean |
|---|---:|---:|---:|---:|---:|---:|---:|
| all | 5 | 1.0000 | 0.8000 | 0.8000 | 1.0000 | 1.0000 | 4.73/5 |
| sealed_holdout | 5 | 1.0000 | 0.8000 | 0.8000 | 1.0000 | 1.0000 | 4.73/5 |

## Project-to-JD Matching (Hybrid Deterministic + LLM Judge)

| Split | Cases | pass@k | pass^k | Top-1 pass^k | Agent P@3 | Naive P@3 | Schema valid | Judge mean |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| all | 5 | 1.0000 | 0.8000 | 0.8000 | 0.6667 | 0.2666 | 0.9333 | 4.93/5 |
| dev | 1 | 1.0000 | 0.0000 | 0.0000 | 0.6667 | 0.0000 | 0.6667 | 5.00/5 |
| sealed_holdout | 4 | 1.0000 | 1.0000 | 1.0000 | 0.6667 | 0.3333 | 1.0000 | 4.92/5 |

## Deterministic vs LLM-Judge Agreement
- Scored trials: 30
- Agreement rate: 0.9667
- Cohen's kappa: 0.6512

## Sealed-Holdout Release Gate Checks

| Check | Status | Actual | Target |
|---|---|---|---|
| claim_schema_valid_rate | PASS | 1.0 | >= 1.0 |
| claim_pass_hat_k | FAIL | 0.8 | >= 0.95 |
| claim_excluded_term_rejection_rate | PASS | 1.0 | >= 1.0 |
| claim_judge_mean_score | PASS | 4.7333 | >= 4.0 |
| jd_schema_valid_rate | PASS | 1.0 | >= 1.0 |
| jd_top1_pass_hat_k | PASS | 1.0 | >= 0.75 |
| jd_beats_naive_p3 | PASS | {'agent_p3': 0.6667, 'naive_p3': 0.3333} | agent_p3 >= naive_p3 and > 0 |
| jd_judge_mean_score | PASS | 4.9167 | >= 4.0 |
