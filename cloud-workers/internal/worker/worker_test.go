package worker

import (
	"context"
	"encoding/json"
	"testing"
	"time"

	"github.com/whatsgooglyKP/ares-loop/cloud-workers/internal/queue"
	"github.com/whatsgooglyKP/ares-loop/cloud-workers/internal/store"
	"github.com/whatsgooglyKP/ares-loop/cloud-workers/internal/verify"
)

func sampleJob(id string, delay int) verify.Job {
	return verify.Job{
		JobID:     id,
		ProjectID: "synth-cache-lab",
		DelayMS:   delay,
		Metrics: []verify.Metric{{
			Name:          "p50 latency",
			Value:         "1.81",
			Unit:          "us",
			EvidenceFile:  "README.md",
			EvidenceQuote: "p50 **1.810 µs**, p95 **3.564 µs**",
		}},
		Evidence: map[string]string{
			"README.md": "Jitter bench: p50 **1.810 µs**, p95 **3.564 µs**",
		},
	}
}

func enqueue(t *testing.T, q queue.Queue, st store.Store, job verify.Job) Envelope {
	t.Helper()
	env := Envelope{
		JobID:     job.JobID,
		InputKey:  "inputs/" + job.JobID + ".json",
		ResultKey: "results/" + job.JobID + ".json",
	}
	body, err := json.Marshal(job)
	if err != nil {
		t.Fatal(err)
	}
	if err := st.Put(context.Background(), env.InputKey, body); err != nil {
		t.Fatal(err)
	}
	msg, err := json.Marshal(env)
	if err != nil {
		t.Fatal(err)
	}
	if err := q.Send(context.Background(), string(msg)); err != nil {
		t.Fatal(err)
	}
	return env
}

func newWorker(q queue.Queue, st store.Store, id string) *Worker {
	return &Worker{
		Queue: q,
		Store: st,
		Config: Config{
			WorkerID:          id,
			VisibilityTimeout: 2 * time.Second,
			WaitTime:          50 * time.Millisecond,
			MaxReceiveCount:   3,
			BackoffBase:       20 * time.Millisecond,
			BackoffMax:        80 * time.Millisecond,
		},
	}
}

func TestProcessWritesResultAndDeletesMessage(t *testing.T) {
	q := queue.NewMemory(2*time.Second, 3)
	st := store.NewMemory()
	env := enqueue(t, q, st, sampleJob("job-a", 0))
	w := newWorker(q, st, "worker-1")
	handled, err := w.ProcessOne(context.Background())
	if err != nil || !handled {
		t.Fatalf("handled=%v err=%v", handled, err)
	}
	body, err := st.Get(context.Background(), env.ResultKey)
	if err != nil {
		t.Fatal(err)
	}
	var result verify.JobResult
	if err := json.Unmarshal(body, &result); err != nil {
		t.Fatal(err)
	}
	if !result.Passed || result.WorkerID != "worker-1" {
		t.Fatalf("unexpected result: %+v", result)
	}
	if q.Depth() != 0 {
		t.Fatalf("message should be deleted, depth=%d", q.Depth())
	}
}

func TestDuplicateDeliveryDoesNotOverwriteResult(t *testing.T) {
	q := queue.NewMemory(2*time.Second, 3)
	st := store.NewMemory()
	job := sampleJob("job-dup", 0)
	env := enqueue(t, q, st, job)
	w := newWorker(q, st, "worker-1")
	if _, err := w.ProcessOne(context.Background()); err != nil {
		t.Fatal(err)
	}
	first, _ := st.Get(context.Background(), env.ResultKey)

	msg, _ := json.Marshal(env)
	_ = q.Send(context.Background(), string(msg))
	w2 := newWorker(q, st, "worker-2")
	if _, err := w2.ProcessOne(context.Background()); err != nil {
		t.Fatal(err)
	}
	second, _ := st.Get(context.Background(), env.ResultKey)
	if string(first) != string(second) {
		t.Fatalf("duplicate delivery changed result:\n%s\n%s", first, second)
	}
}

func TestKilledWorkerDoesNotLoseJob(t *testing.T) {
	q := queue.NewMemory(150*time.Millisecond, 5)
	st := store.NewMemory()
	env := enqueue(t, q, st, sampleJob("job-kill", 400))

	ctx, cancel := context.WithCancel(context.Background())
	w1 := newWorker(q, st, "worker-killed")
	done := make(chan struct{})
	go func() {
		_, _ = w1.ProcessOne(ctx)
		close(done)
	}()
	time.Sleep(80 * time.Millisecond)
	cancel()
	<-done
	q.ExpireInFlight()

	if _, err := st.Get(context.Background(), env.ResultKey); err == nil {
		t.Fatal("killed worker should not have written a result")
	}

	w2 := newWorker(q, st, "worker-rescuer")
	deadline := time.Now().Add(2 * time.Second)
	for time.Now().Before(deadline) {
		handled, err := w2.ProcessOne(context.Background())
		if err != nil {
			t.Fatal(err)
		}
		if handled {
			break
		}
	}
	body, err := st.Get(context.Background(), env.ResultKey)
	if err != nil {
		t.Fatal("rescuer did not complete the job")
	}
	var result verify.JobResult
	_ = json.Unmarshal(body, &result)
	if result.WorkerID != "worker-rescuer" {
		t.Fatalf("expected rescuer to finish job, got %+v", result)
	}
	keys, _ := st.List(context.Background(), "results/")
	if len(keys) != 1 {
		t.Fatalf("expected exactly one result, got %v", keys)
	}
}

func TestMissingInputRetriesThenDeadLetters(t *testing.T) {
	q := queue.NewMemory(30*time.Millisecond, 3)
	st := store.NewMemory()
	env := Envelope{JobID: "missing", InputKey: "inputs/missing.json", ResultKey: "results/missing.json"}
	msg, _ := json.Marshal(env)
	_ = q.Send(context.Background(), string(msg))
	w := newWorker(q, st, "worker-1")
	w.Config.BackoffBase = 10 * time.Millisecond
	w.Config.BackoffMax = 20 * time.Millisecond
	deadline := time.Now().Add(2 * time.Second)
	for time.Now().Before(deadline) {
		_, _ = w.ProcessOne(context.Background())
		if len(q.DLQBodies()) > 0 {
			break
		}
		time.Sleep(15 * time.Millisecond)
	}
	if len(q.DLQBodies()) == 0 {
		t.Fatal("expected poison/missing input to reach DLQ")
	}
	if _, err := st.Get(context.Background(), env.ResultKey); err == nil {
		t.Fatal("failed job must not write a success result")
	}
}

func TestPoisonJSONGoesToDLQ(t *testing.T) {
	q := queue.NewMemory(20*time.Millisecond, 3)
	st := store.NewMemory()
	_ = q.Send(context.Background(), "{not-json")
	w := newWorker(q, st, "worker-1")
	w.Config.BackoffBase = 5 * time.Millisecond
	deadline := time.Now().Add(2 * time.Second)
	for time.Now().Before(deadline) {
		_, _ = w.ProcessOne(context.Background())
		if len(q.DLQBodies()) > 0 {
			return
		}
		time.Sleep(10 * time.Millisecond)
	}
	t.Fatal("poison json never reached DLQ")
}
