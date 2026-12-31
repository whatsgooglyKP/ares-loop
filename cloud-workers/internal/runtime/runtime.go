package runtime

import (
	"context"
	"fmt"
	"os"
	"time"

	"github.com/whatsgooglyKP/ares-loop/cloud-workers/internal/awsx"
	"github.com/whatsgooglyKP/ares-loop/cloud-workers/internal/queue"
	"github.com/whatsgooglyKP/ares-loop/cloud-workers/internal/store"
)

// Session is a connected local-emulator session.
type Session struct {
	Clients *awsx.Clients
	Queue   *awsx.SQSQueue
	Store   *awsx.ObjectStore
}

func Open(ctx context.Context) (*Session, error) {
	settings := awsx.LoadSettings()
	clients, err := awsx.Connect(ctx, settings)
	if err != nil {
		return nil, err
	}
	if err := clients.EnsureResources(ctx); err != nil {
		return nil, err
	}
	wait := int32(1)
	q := &awsx.SQSQueue{
		Client:          clients.SQS,
		QueueURL:        clients.Settings.QueueURL,
		DLQURL:          clients.Settings.DLQURL,
		Visibility:      clients.Settings.Visibility,
		WaitTimeSeconds: wait,
	}
	st := &awsx.ObjectStore{Client: clients.S3, Bucket: clients.Settings.Bucket}
	return &Session{Clients: clients, Queue: q, Store: st}, nil
}

func WorkerID() string {
	if v := os.Getenv("WORKER_ID"); v != "" {
		return v
	}
	host, _ := os.Hostname()
	return fmt.Sprintf("%s-%d", host, os.Getpid())
}

func Visibility() time.Duration {
	return awsx.LoadSettings().Visibility
}

// Ensure compile-time interface checks.
var (
	_ queue.Queue = (*awsx.SQSQueue)(nil)
	_ store.Store = (*awsx.ObjectStore)(nil)
)
