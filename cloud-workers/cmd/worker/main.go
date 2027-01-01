package main

import (
	"context"
	"log"
	"os"
	"os/signal"
	"syscall"

	"github.com/whatsgooglyKP/ares-loop/cloud-workers/internal/runtime"
	"github.com/whatsgooglyKP/ares-loop/cloud-workers/internal/worker"
)

func main() {
	logger := log.New(os.Stdout, "", log.LstdFlags|log.Lmicroseconds)
	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()

	session, err := runtime.Open(ctx)
	if err != nil {
		logger.Fatalf("connect local emulator: %v", err)
	}
	w := &worker.Worker{
		Queue: session.Queue,
		Store: session.Store,
		Config: worker.Config{
			WorkerID:          runtime.WorkerID(),
			VisibilityTimeout: runtime.Visibility(),
			MaxReceiveCount:   session.Clients.Settings.MaxReceiveCount,
		},
		Log: logger,
	}
	logger.Printf("worker %s polling %s", w.Config.WorkerID, session.Clients.Settings.QueueURL)
	if err := w.Run(ctx); err != nil && ctx.Err() == nil {
		logger.Fatal(err)
	}
}
