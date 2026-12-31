package main

import (
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"os"

	"github.com/whatsgooglyKP/ares-loop/cloud-workers/internal/jobs"
	"github.com/whatsgooglyKP/ares-loop/cloud-workers/internal/runtime"
	"github.com/whatsgooglyKP/ares-loop/cloud-workers/internal/verify"
	"github.com/whatsgooglyKP/ares-loop/cloud-workers/internal/worker"
)

func main() {
	n := flag.Int("n", 8, "number of synthetic jobs")
	delay := flag.Int("delay-ms", 0, "optional per-job processing delay")
	prefix := flag.String("prefix", "synth", "job id prefix")
	flag.Parse()

	ctx := context.Background()
	session, err := runtime.Open(ctx)
	if err != nil {
		fmt.Fprintf(os.Stderr, "connect: %v\n", err)
		os.Exit(1)
	}
	list := jobs.Synthetic(*n)
	for i := range list {
		list[i].DelayMS = *delay
		if *prefix != "synth" {
			list[i].JobID = fmt.Sprintf("%s-%03d", *prefix, i+1)
		}
		if err := Enqueue(ctx, session, list[i]); err != nil {
			fmt.Fprintf(os.Stderr, "enqueue %s: %v\n", list[i].JobID, err)
			os.Exit(1)
		}
		fmt.Printf("enqueued %s\n", list[i].JobID)
	}
}

// Enqueue writes the job input to object storage and sends the SQS envelope.
func Enqueue(ctx context.Context, session *runtime.Session, job verify.Job) error {
	body, err := json.Marshal(job)
	if err != nil {
		return err
	}
	inputKey := "inputs/" + job.JobID + ".json"
	if err := session.Store.Put(ctx, inputKey, body); err != nil {
		return err
	}
	env := worker.Envelope{
		JobID:     job.JobID,
		InputKey:  inputKey,
		ResultKey: "results/" + job.JobID + ".json",
	}
	msg, err := json.Marshal(env)
	if err != nil {
		return err
	}
	return session.Queue.Send(ctx, string(msg))
}
