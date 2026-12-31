package awsx

import "testing"

func TestRewriteQueueURLUsesEmulatorEndpoint(t *testing.T) {
	got := rewriteQueueURL(
		"http://sqs.us-east-1.localhost.localstack.cloud:4566/000000000000/ares-verify",
		"http://127.0.0.1:4566",
	)
	want := "http://127.0.0.1:4566/000000000000/ares-verify"
	if got != want {
		t.Fatalf("got %s want %s", got, want)
	}
}
