package backoff

import (
	"testing"
	"time"
)

func TestDelayDoublesUntilCap(t *testing.T) {
	base := 200 * time.Millisecond
	max := 2 * time.Second
	if got := Delay(1, base, max); got != base {
		t.Fatalf("receive 1: got %s", got)
	}
	if got := Delay(2, base, max); got != 400*time.Millisecond {
		t.Fatalf("receive 2: got %s", got)
	}
	if got := Delay(3, base, max); got != 800*time.Millisecond {
		t.Fatalf("receive 3: got %s", got)
	}
	if got := Delay(8, base, max); got != max {
		t.Fatalf("receive 8 should cap: got %s", got)
	}
}
