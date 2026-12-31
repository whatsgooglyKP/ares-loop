package verify

import (
	"testing"
)

func metric(overrides map[string]any) Metric {
	m := Metric{
		Name:          "p50 latency",
		Value:         "1.81",
		Unit:          "us",
		EvidenceFile:  "README.md",
		EvidenceQuote: "p50 **1.810 µs**, p95 **3.564 µs**",
	}
	if v, ok := overrides["name"].(string); ok {
		m.Name = v
	}
	if v, ok := overrides["value"].(string); ok {
		m.Value = v
	}
	if v, ok := overrides["unit"].(string); ok {
		m.Unit = v
	}
	if v, ok := overrides["evidence_file"].(string); ok {
		m.EvidenceFile = v
	}
	if v, ok := overrides["evidence_quote"].(string); ok {
		m.EvidenceQuote = v
	}
	return m
}

func evidence() map[string]string {
	return map[string]string{
		"README.md": "Jitter bench: p50 **1.810 µs**, p95 **3.564 µs**, p99 118.766 µs\n",
	}
}

func TestRealMetricPasses(t *testing.T) {
	v := VerifyMetric(metric(nil), evidence())
	if !v.Passed {
		t.Fatalf("expected pass, reasons=%v", v.Reasons)
	}
}

func TestAlteredValueRejected(t *testing.T) {
	v := VerifyMetric(metric(map[string]any{"value": "1.91"}), evidence())
	if v.Passed {
		t.Fatal("altered value should fail")
	}
	if !containsReason(v.Reasons, "does not appear") {
		t.Fatalf("expected number mismatch, got %v", v.Reasons)
	}
}

func TestMissingFileAndFakeQuoteRejected(t *testing.T) {
	if VerifyMetric(metric(map[string]any{"evidence_file": "nope.md"}), evidence()).Passed {
		t.Fatal("missing file should fail")
	}
	if VerifyMetric(metric(map[string]any{"evidence_quote": "p50 **1.810 µs**, p95 **3.564 µs** audited"}), evidence()).Passed {
		t.Fatal("altered quote should fail")
	}
}

func TestPercentUnitRequiresPercentInQuote(t *testing.T) {
	if VerifyMetric(metric(map[string]any{"unit": "%"}), evidence()).Passed {
		t.Fatal("percent unit without percent in quote should fail")
	}
}

func TestExcludedTermRejected(t *testing.T) {
	if VerifyMetric(metric(map[string]any{"name": "p50 latency ple-harness"}), evidence()).Passed {
		t.Fatal("excluded term should fail")
	}
}

func TestSignFlipRejected(t *testing.T) {
	ev := map[string]string{"README.md": "draft-year-controlled ρ = −0.47, 95% CI −0.65 to −0.24, Holm p = 0.00016"}
	ok := Metric{Name: "dl", Value: "-0.47", Unit: "rho", EvidenceFile: "README.md", EvidenceQuote: "draft-year-controlled ρ = −0.47, 95% CI −0.65 to −0.24, Holm p = 0.00016"}
	if !VerifyMetric(ok, ev).Passed {
		t.Fatalf("signed metric should pass: %v", VerifyMetric(ok, ev).Reasons)
	}
	flipped := ok
	flipped.Value = "0.47"
	if VerifyMetric(flipped, ev).Passed {
		t.Fatal("sign flip should fail")
	}
}

func TestPathEscapeRejected(t *testing.T) {
	v := VerifyMetric(metric(map[string]any{"evidence_file": "../secret.md"}), evidence())
	if v.Passed {
		t.Fatal("path escape should fail")
	}
}

func TestStandaloneNumberNotSubstring(t *testing.T) {
	ev := map[string]string{"README.md": "score 0.7649 on the holdout"}
	m := Metric{Name: "f1", Value: "0.764", Unit: "F1", EvidenceFile: "README.md", EvidenceQuote: "score 0.7649 on the holdout"}
	if VerifyMetric(m, ev).Passed {
		t.Fatal("0.764 must not match 0.7649")
	}
}

func TestJobPassesOnlyWhenEveryMetricPasses(t *testing.T) {
	job := Job{
		JobID:     "synth-001",
		ProjectID: "synth-cache-lab",
		Metrics: []Metric{
			metric(nil),
			metric(map[string]any{"value": "9.99"}),
		},
		Evidence: evidence(),
	}
	result := VerifyJob(job)
	if result.Passed {
		t.Fatal("job with one bad metric should fail")
	}
	if len(result.Metrics) != 2 || !result.Metrics[0].Passed || result.Metrics[1].Passed {
		t.Fatalf("unexpected metric verdicts: %+v", result.Metrics)
	}
}

func containsReason(reasons []string, needle string) bool {
	for _, r := range reasons {
		if len(r) >= len(needle) {
			for i := 0; i+len(needle) <= len(r); i++ {
				if r[i:i+len(needle)] == needle {
					return true
				}
			}
		}
	}
	return false
}
