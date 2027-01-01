package worker

import (
	"context"
	"encoding/json"
	"fmt"
	"log"
	"time"

	"github.com/whatsgooglyKP/ares-loop/cloud-workers/internal/backoff"
	"github.com/whatsgooglyKP/ares-loop/cloud-workers/internal/queue"
	"github.com/whatsgooglyKP/ares-loop/cloud-workers/internal/store"
	"github.com/whatsgooglyKP/ares-loop/cloud-workers/internal/verify"
)

// Envelope is the SQS message body. Inputs and results live in object storage.
type Envelope struct {
	JobID     string `json:"job_id"`
	InputKey  string `json:"input_key"`
	ResultKey string `json:"result_key"`
}

// Config controls reliability behavior.
type Config struct {
	WorkerID          string
	VisibilityTimeout time.Duration
	HeartbeatEvery    time.Duration
	WaitTime          time.Duration
	MaxReceiveCount   int
	BackoffBase       time.Duration
	BackoffMax        time.Duration
	Now               func() time.Time
}

// Worker pulls verification jobs, writes idempotent results, and acks messages.
type Worker struct {
	Queue  queue.Queue
	Store  store.Store
	Config Config
	Log    *log.Logger
}

func (w *Worker) now() time.Time {
	if w.Config.Now != nil {
		return w.Config.Now()
	}
	return time.Now().UTC()
}

func (w *Worker) logf(format string, args ...any) {
	if w.Log != nil {
		w.Log.Printf(format, args...)
	}
}

// Run polls until ctx is cancelled.
func (w *Worker) Run(ctx context.Context) error {
	wait := w.Config.WaitTime
	if wait <= 0 {
		wait = 2 * time.Second
	}
	for {
		if err := ctx.Err(); err != nil {
			return err
		}
		if _, err := w.ProcessOne(ctx); err != nil {
			w.logf("process error: %v", err)
		}
		select {
		case <-ctx.Done():
			return ctx.Err()
		default:
		}
		_ = wait
	}
}

// ProcessOne receives at most one message and handles it. Returns handled=false when the queue is empty.
func (w *Worker) ProcessOne(ctx context.Context) (bool, error) {
	wait := w.Config.WaitTime
	if wait <= 0 {
		wait = 200 * time.Millisecond
	}
	msg, err := w.Queue.Receive(ctx, wait)
	if err != nil {
		return false, err
	}
	if msg == nil {
		return false, nil
	}
	if err := w.handle(ctx, msg); err != nil {
		return true, err
	}
	return true, nil
}

func (w *Worker) handle(ctx context.Context, msg *queue.Message) error {
	var env Envelope
	if err := json.Unmarshal([]byte(msg.Body), &env); err != nil || env.JobID == "" || env.InputKey == "" || env.ResultKey == "" {
		w.logf("poison message %s: %v", msg.ID, err)
		if msg.ReceiveCount >= w.maxReceive() {
			_ = w.Queue.SendDLQ(ctx, msg.Body)
			return w.Queue.Delete(ctx, msg.Receipt)
		}
		return w.nack(ctx, msg)
	}

	exists, err := w.Store.Exists(ctx, env.ResultKey)
	if err != nil {
		return w.retry(ctx, msg, err)
	}
	if exists {
		w.logf("duplicate-safe skip job %s", env.JobID)
		return w.Queue.Delete(ctx, msg.Receipt)
	}

	stopHeartbeat := w.startHeartbeat(ctx, msg.Receipt)
	defer stopHeartbeat()

	body, err := w.Store.Get(ctx, env.InputKey)
	if err != nil {
		return w.retry(ctx, msg, err)
	}
	var job verify.Job
	if err := json.Unmarshal(body, &job); err != nil {
		if msg.ReceiveCount >= w.maxReceive() {
			_ = w.Queue.SendDLQ(ctx, msg.Body)
			return w.Queue.Delete(ctx, msg.Receipt)
		}
		return w.nack(ctx, msg)
	}
	if job.JobID == "" {
		job.JobID = env.JobID
	}

	w.logf("started job %s", env.JobID)
	if job.DelayMS > 0 {
		timer := time.NewTimer(time.Duration(job.DelayMS) * time.Millisecond)
		select {
		case <-ctx.Done():
			timer.Stop()
			return ctx.Err()
		case <-timer.C:
		}
	}

	result := verify.VerifyJob(job)
	result.WorkerID = w.Config.WorkerID
	result.CompletedAt = w.now().Format(time.RFC3339Nano)
	payload, err := json.Marshal(result)
	if err != nil {
		return w.retry(ctx, msg, err)
	}

	created, err := w.Store.PutIfAbsent(ctx, env.ResultKey, payload)
	if err != nil {
		return w.retry(ctx, msg, err)
	}
	if !created {
		w.logf("lost race for job %s; keeping existing result", env.JobID)
	} else {
		w.logf("completed job %s passed=%v", env.JobID, result.Passed)
	}
	return w.Queue.Delete(ctx, msg.Receipt)
}

func (w *Worker) maxReceive() int {
	if w.Config.MaxReceiveCount > 0 {
		return w.Config.MaxReceiveCount
	}
	return 3
}

func (w *Worker) retry(ctx context.Context, msg *queue.Message, cause error) error {
	w.logf("retry job receipt=%s count=%d: %v", msg.Receipt, msg.ReceiveCount, cause)
	if msg.ReceiveCount >= w.maxReceive() {
		_ = w.Queue.SendDLQ(ctx, msg.Body)
		_ = w.Queue.Delete(ctx, msg.Receipt)
		return fmt.Errorf("moved to DLQ after %d receives: %w", msg.ReceiveCount, cause)
	}
	return w.nack(ctx, msg)
}

func (w *Worker) nack(ctx context.Context, msg *queue.Message) error {
	base := w.Config.BackoffBase
	if base <= 0 {
		base = 200 * time.Millisecond
	}
	max := w.Config.BackoffMax
	if max <= 0 {
		max = 5 * time.Second
	}
	delay := backoff.Delay(msg.ReceiveCount, base, max)
	return w.Queue.ChangeVisibility(ctx, msg.Receipt, delay)
}

func (w *Worker) startHeartbeat(ctx context.Context, receipt string) func() {
	every := w.Config.HeartbeatEvery
	timeout := w.Config.VisibilityTimeout
	if timeout <= 0 {
		timeout = 10 * time.Second
	}
	if every <= 0 {
		every = timeout / 3
		if every < 200*time.Millisecond {
			every = 200 * time.Millisecond
		}
	}
	done := make(chan struct{})
	go func() {
		ticker := time.NewTicker(every)
		defer ticker.Stop()
		for {
			select {
			case <-done:
				return
			case <-ctx.Done():
				return
			case <-ticker.C:
				_ = w.Queue.ChangeVisibility(ctx, receipt, timeout)
			}
		}
	}()
	return func() { close(done) }
}
