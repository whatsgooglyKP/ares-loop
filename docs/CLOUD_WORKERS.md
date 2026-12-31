# Ares Cloud Workers

In-progress extension of `ares-loop`. A Go worker pool processes claim-verification jobs from a local AWS emulator. No real AWS account is required, and the stack runs at zero cloud cost.

## What a verification job is

`ares-loop` already has a deterministic Claim-Verifier Gate (`ares_loop/verifier.py`). A cloud job is one project-card fragment plus an evidence bundle:

- `job_id`, `project_id`
- `metrics[]` with `name`, `value`, `unit`, `evidence_file`, `evidence_quote`
- `evidence` map of relative file path → file text

The Go worker re-runs the same five checks: excluded terms, path safety, verbatim quote, standalone sign-aware number, and unit agreement. Jobs in this extension are **synthetic**. They use fictional project `synth-cache-lab` and invented benchmark text. They do not include personal data.

## Architecture

```
optional Python producer          Go workers
scripts/enqueue_cloud_jobs.py --> SQS ares-verify  --> verify claims
                                  S3  ares-jobs     <-- inputs/ and results/
                                  SQS ares-verify-dlq  (poison / exhausted retries)
```

- Queue: SQS on LocalStack
- Objects: S3 on LocalStack (`inputs/{job_id}.json`, `results/{job_id}.json`)
- Python core stays zero-dependency. Enqueueing is an optional script.

## Reliability

- Visibility timeout hides an in-flight message from other workers.
- Heartbeats extend visibility while a worker is still running.
- Failed receives use exponential backoff (`ChangeMessageVisibility`).
- After `maxReceiveCount` (default 3), SQS redrive moves the message to `ares-verify-dlq`. Poison JSON is handled the same way.
- Result writes use S3 `If-None-Match: *`. A duplicate delivery sees the existing result and acks without writing a second object.

## Run locally

```bash
# from the repo root
sudo docker compose -f cloud-workers/docker-compose.yml up -d

export AWS_ACCESS_KEY_ID=test
export AWS_SECRET_ACCESS_KEY=test
export AWS_REGION=us-east-1
export AWS_ENDPOINT_URL=http://127.0.0.1:4566

cd cloud-workers
go run ./cmd/initlocal
go run ./cmd/worker
```

In another terminal:

```bash
python3 scripts/enqueue_cloud_jobs.py --count 8
# or: cd cloud-workers && go run ./cmd/producer --n 8
```

Dummy keys `test` / `test` are LocalStack defaults, not real credentials.

## Tests

```bash
cd cloud-workers && go test ./...
python3 -m pytest -q
```

Kill-worker failure test (worker A is SIGKILLed mid-job; worker B finishes it):

```bash
cd cloud-workers
ARES_VISIBILITY_TIMEOUT=5 go run ./cmd/killtest --worker "$(pwd)/bin/worker"
```

Build the worker first if you pass `--worker`:

```bash
mkdir -p bin && go build -o bin/worker ./cmd/worker
```

## Benchmarks

```bash
cd cloud-workers
go build -o bin/worker ./cmd/worker
go run ./cmd/bench --n 48 --delay-ms 40 --worker "$(pwd)/bin/worker" --out results/benchmark.json
```

The bench writes throughput and latency for 1, 2, and 4 workers.

Measured on 2026-12-31 against LocalStack 4.3, 48 synthetic jobs, 40 ms delay per job:

| Workers | Completed | Duration (ms) | Throughput (jobs/s) | p50 latency (ms) | p95 latency (ms) | Lost | Duplicates |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 48 | 2674.6 | 17.95 | 1430.2 | 2565.1 | 0 | 0 |
| 2 | 48 | 1529.4 | 31.39 | 880.2 | 1432.9 | 0 | 0 |
| 4 | 48 | 926.3 | 51.82 | 597.1 | 853.5 | 0 | 0 |

Kill-worker result from the same emulator: worker A was SIGKILLed after starting `kill-001`; worker B completed it; result count stayed 1 after a duplicate enqueue. See `cloud-workers/results/kill_worker.json`.
