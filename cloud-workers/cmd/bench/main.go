package main

import (
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"math"
	"os"
	"os/exec"
	"path/filepath"
	"sort"
	"time"

	"github.com/aws/aws-sdk-go-v2/aws"
	"github.com/aws/aws-sdk-go-v2/service/s3"

	"github.com/whatsgooglyKP/ares-loop/cloud-workers/internal/jobs"
	"github.com/whatsgooglyKP/ares-loop/cloud-workers/internal/runtime"
	"github.com/whatsgooglyKP/ares-loop/cloud-workers/internal/verify"
	"github.com/whatsgooglyKP/ares-loop/cloud-workers/internal/worker"
)

type runResult struct {
	Workers         int     `json:"workers"`
	Jobs            int     `json:"jobs"`
	Completed       int     `json:"completed"`
	DurationMS      float64 `json:"duration_ms"`
	ThroughputPerS  float64 `json:"throughput_jobs_per_s"`
	LatencyP50MS    float64 `json:"latency_p50_ms"`
	LatencyP95MS    float64 `json:"latency_p95_ms"`
	LatencyP99MS    float64 `json:"latency_p99_ms"`
	LostJobs        int     `json:"lost_jobs"`
	DuplicateResult int     `json:"duplicate_results"`
}

type report struct {
	GeneratedAt string      `json:"generated_at"`
	Emulator    string      `json:"emulator"`
	JobSet      string      `json:"job_set"`
	DelayMS     int         `json:"delay_ms"`
	Runs        []runResult `json:"runs"`
}

func main() {
	n := flag.Int("n", 48, "synthetic jobs per run")
	delay := flag.Int("delay-ms", 40, "per-job processing delay")
	out := flag.String("out", "results/benchmark.json", "results file")
	workerBin := flag.String("worker", "", "path to worker binary; empty uses go run")
	flag.Parse()

	ctx := context.Background()
	session, err := runtime.Open(ctx)
	if err != nil {
		fatal(err)
	}

	var runs []runResult
	for _, workers := range []int{1, 2, 4} {
		fmt.Printf("benchmark workers=%d jobs=%d\n", workers, *n)
		run, err := runOnce(ctx, session, workers, *n, *delay, *workerBin)
		if err != nil {
			fatal(err)
		}
		runs = append(runs, run)
		fmt.Printf("  completed=%d duration=%.1fms throughput=%.2f/s p50=%.1fms p95=%.1fms lost=%d\n",
			run.Completed, run.DurationMS, run.ThroughputPerS, run.LatencyP50MS, run.LatencyP95MS, run.LostJobs)
	}

	rep := report{
		GeneratedAt: time.Now().UTC().Format(time.RFC3339),
		Emulator:    session.Clients.Settings.Endpoint,
		JobSet:      "synthetic claim-verification jobs",
		DelayMS:     *delay,
		Runs:        runs,
	}
	if err := os.MkdirAll(filepath.Dir(*out), 0o755); err != nil {
		fatal(err)
	}
	payload, _ := json.MarshalIndent(rep, "", "  ")
	if err := os.WriteFile(*out, append(payload, '\n'), 0o644); err != nil {
		fatal(err)
	}
	md := markdown(rep)
	_ = os.WriteFile(stringsTrimJSON(*out)+".md", []byte(md), 0o644)
	fmt.Printf("wrote %s\n", *out)
}

func stringsTrimJSON(path string) string {
	if filepath.Ext(path) == ".json" {
		return path[:len(path)-5]
	}
	return path
}

func runOnce(ctx context.Context, session *runtime.Session, workers, n, delay int, workerBin string) (runResult, error) {
	if err := reset(ctx, session); err != nil {
		return runResult{}, err
	}
	prefix := fmt.Sprintf("bench-w%d", workers)
	enqueuedAt := map[string]time.Time{}
	list := jobs.Synthetic(n)
	for i := range list {
		list[i].JobID = fmt.Sprintf("%s-%03d", prefix, i+1)
		list[i].DelayMS = delay
		if err := enqueue(ctx, session, list[i]); err != nil {
			return runResult{}, err
		}
		enqueuedAt[list[i].JobID] = time.Now()
	}

	start := time.Now()
	cmds, err := startWorkers(workers, workerBin)
	if err != nil {
		return runResult{}, err
	}
	defer func() {
		stopWorkers(cmds)
		// Let in-flight long polls expire so a killed worker cannot hide the next run's first message.
		time.Sleep(1500 * time.Millisecond)
		_ = session.Queue.Purge(ctx)
	}()
	deadline := start.Add(2 * time.Minute)
	var keys []string
	for time.Now().Before(deadline) {
		keys, err = session.Store.List(ctx, "results/"+prefix)
		if err != nil {
			return runResult{}, err
		}
		if len(keys) >= n {
			break
		}
		time.Sleep(50 * time.Millisecond)
	}
	elapsed := time.Since(start)

	latencies := make([]float64, 0, len(keys))
	seen := map[string]int{}
	for _, key := range keys {
		body, err := session.Store.Get(ctx, key)
		if err != nil {
			return runResult{}, err
		}
		var result verify.JobResult
		if err := json.Unmarshal(body, &result); err != nil {
			return runResult{}, err
		}
		seen[result.JobID]++
		if t0, ok := enqueuedAt[result.JobID]; ok {
			if completed, err := time.Parse(time.RFC3339Nano, result.CompletedAt); err == nil {
				latencies = append(latencies, float64(completed.Sub(t0).Microseconds())/1000.0)
			}
		}
	}
	dups := 0
	for _, c := range seen {
		if c > 1 {
			dups += c - 1
		}
	}
	sort.Float64s(latencies)
	completed := len(seen)
	return runResult{
		Workers:         workers,
		Jobs:            n,
		Completed:       completed,
		DurationMS:      float64(elapsed.Microseconds()) / 1000.0,
		ThroughputPerS:  float64(completed) / elapsed.Seconds(),
		LatencyP50MS:    percentile(latencies, 0.50),
		LatencyP95MS:    percentile(latencies, 0.95),
		LatencyP99MS:    percentile(latencies, 0.99),
		LostJobs:        n - completed,
		DuplicateResult: dups,
	}, nil
}

func enqueue(ctx context.Context, session *runtime.Session, job verify.Job) error {
	body, err := json.Marshal(job)
	if err != nil {
		return err
	}
	inputKey := "inputs/" + job.JobID + ".json"
	if err := session.Store.Put(ctx, inputKey, body); err != nil {
		return err
	}
	env := worker.Envelope{JobID: job.JobID, InputKey: inputKey, ResultKey: "results/" + job.JobID + ".json"}
	msg, err := json.Marshal(env)
	if err != nil {
		return err
	}
	return session.Queue.Send(ctx, string(msg))
}

func reset(ctx context.Context, session *runtime.Session) error {
	_ = session.Queue.Purge(ctx)
	time.Sleep(1200 * time.Millisecond)
	_ = session.Queue.Purge(ctx)
	for _, prefix := range []string{"inputs/", "results/"} {
		keys, err := session.Store.List(ctx, prefix)
		if err != nil {
			return err
		}
		for _, key := range keys {
			_, err := session.Clients.S3.DeleteObject(ctx, &s3.DeleteObjectInput{
				Bucket: aws.String(session.Clients.Settings.Bucket),
				Key:    aws.String(key),
			})
			if err != nil {
				return err
			}
		}
	}
	time.Sleep(200 * time.Millisecond)
	return nil
}

func startWorkers(n int, workerBin string) ([]*exec.Cmd, error) {
	var cmds []*exec.Cmd
	for i := 0; i < n; i++ {
		var cmd *exec.Cmd
		if workerBin != "" {
			cmd = exec.Command(workerBin)
		} else {
			cmd = exec.Command("go", "run", "./cmd/worker")
		}
		cmd.Env = append(os.Environ(), fmt.Sprintf("WORKER_ID=bench-worker-%d", i+1))
		cmd.Stdout = os.Stdout
		cmd.Stderr = os.Stderr
		if err := cmd.Start(); err != nil {
			stopWorkers(cmds)
			return nil, err
		}
		cmds = append(cmds, cmd)
	}
	return cmds, nil
}

func stopWorkers(cmds []*exec.Cmd) {
	for _, cmd := range cmds {
		if cmd.Process != nil {
			_ = cmd.Process.Kill()
			_, _ = cmd.Process.Wait()
		}
		time.Sleep(50 * time.Millisecond)
	}
}

func percentile(sorted []float64, p float64) float64 {
	if len(sorted) == 0 {
		return 0
	}
	idx := int(math.Ceil(p*float64(len(sorted)))) - 1
	if idx < 0 {
		idx = 0
	}
	if idx >= len(sorted) {
		idx = len(sorted) - 1
	}
	return sorted[idx]
}

func markdown(rep report) string {
	out := "# Cloud worker benchmark\n\n"
	out += fmt.Sprintf("Generated %s against `%s` using %s (delay %d ms).\n\n", rep.GeneratedAt, rep.Emulator, rep.JobSet, rep.DelayMS)
	out += "| Workers | Jobs | Completed | Duration (ms) | Throughput (jobs/s) | p50 latency (ms) | p95 latency (ms) | Lost | Duplicates |\n"
	out += "|---:|---:|---:|---:|---:|---:|---:|---:|---:|\n"
	for _, r := range rep.Runs {
		out += fmt.Sprintf("| %d | %d | %d | %.1f | %.2f | %.1f | %.1f | %d | %d |\n",
			r.Workers, r.Jobs, r.Completed, r.DurationMS, r.ThroughputPerS, r.LatencyP50MS, r.LatencyP95MS, r.LostJobs, r.DuplicateResult)
	}
	return out
}

func fatal(err error) {
	fmt.Fprintln(os.Stderr, err)
	os.Exit(1)
}
