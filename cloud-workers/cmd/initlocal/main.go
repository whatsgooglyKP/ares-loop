package main

import (
	"context"
	"fmt"
	"os"

	"github.com/whatsgooglyKP/ares-loop/cloud-workers/internal/runtime"
)

func main() {
	session, err := runtime.Open(context.Background())
	if err != nil {
		fmt.Fprintf(os.Stderr, "init failed: %v\n", err)
		os.Exit(1)
	}
	fmt.Printf("ready bucket=%s queue=%s dlq=%s endpoint=%s\n",
		session.Clients.Settings.Bucket,
		session.Clients.Settings.QueueURL,
		session.Clients.Settings.DLQURL,
		session.Clients.Settings.Endpoint,
	)
}
