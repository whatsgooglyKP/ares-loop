package jobs

import (
	"fmt"

	"github.com/whatsgooglyKP/ares-loop/cloud-workers/internal/verify"
)

// Synthetic returns deterministic claim-verification jobs with fictional evidence.
// Half the jobs contain a mutated claim so the worker exercises both pass and fail paths.
func Synthetic(n int) []verify.Job {
	if n < 1 {
		n = 1
	}
	out := make([]verify.Job, 0, n)
	for i := 0; i < n; i++ {
		id := fmt.Sprintf("synth-%03d", i+1)
		value := "1.81"
		quote := "p50 **1.810 µs**, p95 **3.564 µs**"
		if i%2 == 1 {
			value = "9.99"
		}
		out = append(out, verify.Job{
			JobID:     id,
			ProjectID: "synth-cache-lab",
			Metrics: []verify.Metric{{
				Name:          "p50 latency",
				Value:         value,
				Unit:          "us",
				EvidenceFile:  "README.md",
				EvidenceQuote: quote,
			}},
			Evidence: map[string]string{
				"README.md": "Synthetic jitter bench: p50 **1.810 µs**, p95 **3.564 µs**, p99 12.0 µs\n",
			},
		})
	}
	return out
}
