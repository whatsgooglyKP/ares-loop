package main

import (
	"bufio"
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"time"

	"github.com/aws/aws-sdk-go-v2/aws"
	"github.com/aws/aws-sdk-go-v2/service/s3"

	"github.com/whatsgooglyKP/ares-loop/cloud-workers/internal/jobs"
	"github.com/whatsgooglyKP/ares-loop/cloud-workers/internal/runtime"
	"github.com/whatsgooglyKP/ares-loop/cloud-workers/internal/verify"
	"github.com/whatsgooglyKP/ares-loop/cloud-workers/internal/worker"
)

type killReport struct {
	GeneratedAt      string `json:"generated_at"`
	JobID            string `json:"job_id"`
	KilledWorker     string `json:"killed_worker"`
	CompletingWorker string `json:"completing_worker"`
	ResultCount      int    `json:"result_count"`
	DuplicateEnqueue bool   `json:"duplicate_enqueue_kept_one_result"`
	Lost             bool   `json:"lost"`
	Passed           bool   `json:"passed"`
	Notes            string `json:"notes"`
}

func main() {
	out := flag.String("out", "results/kill_worker.json", "result file")
	workerBin := flag.String("worker", "", "path to worker binary")
	flag.Parse()

	ctx := context.Background()
	session, err := runtime.Open(ctx)
	if err != nil {
		fatal(err)
	}
	if err := reset(ctx, session); err != nil {
		fatal(err)
	}

	job := jobs.Synthetic(1)[0]
	job.JobID = "kill-001"
	job.DelayMS = 8000
	if err := enqueue(ctx, session, job); err != nil {
		fatal(err)
	}

	w1, started, err := startWorker("kill-worker-a", *workerBin)
	if err != nil {
		fatal(err)
	}
	if err := waitForLine(started, "started job kill-001", 15*time.Second); err != nil {
		_ = w1.Process.Kill()
		fatal(fmt.Errorf("worker A did not start job: %w", err))
	}
	if err := w1.Process.Kill(); err != nil {
		fatal(err)
	}
	_, _ = w1.Process.Wait()
	fmt.Println("killed worker A mid-job")

	exists, _ := session.Store.Exists(ctx, "results/kill-001.json")
	if exists {
		fatal(fmt.Errorf("result appeared before rescue; delay was too short"))
	}

	w2, started2, err := startWorker("kill-worker-b", *workerBin)
	if err != nil {
		fatal(err)
	}
	defer func() {
		_ = w2.Process.Kill()
		_, _ = w2.Process.Wait()
	}()

	deadline := time.Now().Add(30 * time.Second)
	var result verify.JobResult
	for time.Now().Before(deadline) {
		body, err := session.Store.Get(ctx, "results/kill-001.json")
		if err == nil {
			_ = json.Unmarshal(body, &result)
			break
		}
		time.Sleep(200 * time.Millisecond)
	}
	if result.JobID == "" {
		fatal(fmt.Errorf("worker B did not complete the job; logs:\n%s", drain(started2)))
	}

	keys, _ := session.Store.List(ctx, "results/")
	firstBody, _ := session.Store.Get(ctx, "results/kill-001.json")

	// Duplicate delivery of the same job must not create a second result.
	if err := enqueueMessageOnly(ctx, session, job); err != nil {
		fatal(err)
	}
	time.Sleep(3 * time.Second)
	keysAfter, _ := session.Store.List(ctx, "results/")
	secondBody, _ := session.Store.Get(ctx, "results/kill-001.json")

	rep := killReport{
		GeneratedAt:      time.Now().UTC().Format(time.RFC3339),
		JobID:            job.JobID,
		KilledWorker:     "kill-worker-a",
		CompletingWorker: result.WorkerID,
		ResultCount:      len(keysAfter),
		DuplicateEnqueue: string(firstBody) == string(secondBody) && len(keysAfter) == 1,
		Lost:             result.JobID == "",
		Passed:           result.WorkerID == "kill-worker-b" && len(keys) == 1 && len(keysAfter) == 1 && string(firstBody) == string(secondBody),
		Notes:            "Worker A was SIGKILLed after it started the job. Visibility timeout returned the message to the queue. Worker B wrote exactly one result. A duplicate SQS delivery left that result unchanged.",
	}
	if err := os.MkdirAll(filepath.Dir(*out), 0o755); err != nil {
		fatal(err)
	}
	payload, _ := json.MarshalIndent(rep, "", "  ")
	_ = os.WriteFile(*out, append(payload, '\n'), 0o644)
	fmt.Printf("kill-worker test passed=%v completing=%s results=%d\n", rep.Passed, rep.CompletingWorker, rep.ResultCount)
	if !rep.Passed {
		os.Exit(1)
	}
}

func startWorker(id, workerBin string) (*exec.Cmd, <-chan string, error) {
	var cmd *exec.Cmd
	if workerBin != "" {
		cmd = exec.Command(workerBin)
	} else {
		cmd = exec.Command("go", "run", "./cmd/worker")
	}
	cmd.Env = append(os.Environ(), "WORKER_ID="+id)
	stdout, err := cmd.StdoutPipe()
	if err != nil {
		return nil, nil, err
	}
	cmd.Stderr = os.Stderr
	if err := cmd.Start(); err != nil {
		return nil, nil, err
	}
	lines := make(chan string, 32)
	go func() {
		sc := bufio.NewScanner(stdout)
		for sc.Scan() {
			line := sc.Text()
			fmt.Println(line)
			lines <- line
		}
		close(lines)
	}()
	return cmd, lines, nil
}

func waitForLine(lines <-chan string, needle string, timeout time.Duration) error {
	deadline := time.After(timeout)
	for {
		select {
		case <-deadline:
			return fmt.Errorf("timeout waiting for %q", needle)
		case line, ok := <-lines:
			if !ok {
				return fmt.Errorf("worker exited before %q", needle)
			}
			if strings.Contains(line, needle) {
				return nil
			}
		}
	}
}

func drain(lines <-chan string) string {
	var b strings.Builder
	for {
		select {
		case line, ok := <-lines:
			if !ok {
				return b.String()
			}
			b.WriteString(line)
			b.WriteByte('\n')
		default:
			return b.String()
		}
	}
}

func enqueue(ctx context.Context, session *runtime.Session, job verify.Job) error {
	body, err := json.Marshal(job)
	if err != nil {
		return err
	}
	if err := session.Store.Put(ctx, "inputs/"+job.JobID+".json", body); err != nil {
		return err
	}
	return enqueueMessageOnly(ctx, session, job)
}

func enqueueMessageOnly(ctx context.Context, session *runtime.Session, job verify.Job) error {
	env := worker.Envelope{
		JobID:     job.JobID,
		InputKey:  "inputs/" + job.JobID + ".json",
		ResultKey: "results/" + job.JobID + ".json",
	}
	msg, err := json.Marshal(env)
	if err != nil {
		return err
	}
	return session.Queue.Send(ctx, string(msg))
}

func reset(ctx context.Context, session *runtime.Session) error {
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
	return nil
}

func fatal(err error) {
	fmt.Fprintln(os.Stderr, err)
	os.Exit(1)
}
