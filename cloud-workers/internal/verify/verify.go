// Package verify is a Go port of ares-loop's deterministic Claim-Verifier Gate.
// A metric passes only when the evidence file is present, the quote is verbatim,
// the claimed number is a standalone match, units agree, and no excluded term appears.
package verify

import (
	"math/big"
	"regexp"
	"strings"
	"unicode"
)

// Metric is one claimed measurement plus the evidence citation.
type Metric struct {
	Name          string `json:"name"`
	Value         string `json:"value"`
	Unit          string `json:"unit"`
	EvidenceFile  string `json:"evidence_file"`
	EvidenceQuote string `json:"evidence_quote"`
}

// Job is one ares-loop verification job: a project card fragment and the evidence bundle.
type Job struct {
	JobID     string            `json:"job_id"`
	ProjectID string            `json:"project_id"`
	DelayMS   int               `json:"delay_ms,omitempty"`
	Metrics   []Metric          `json:"metrics"`
	Evidence  map[string]string `json:"evidence"`
}

// MetricVerdict is the gate result for one metric.
type MetricVerdict struct {
	Metric       string   `json:"metric"`
	ClaimedValue string   `json:"claimed_value"`
	EvidenceFile string   `json:"evidence_file"`
	Passed       bool     `json:"passed"`
	Reasons      []string `json:"reasons"`
}

// JobResult is the durable verification result written to object storage.
type JobResult struct {
	JobID       string          `json:"job_id"`
	ProjectID   string          `json:"project_id"`
	Passed      bool            `json:"passed"`
	CardReasons []string        `json:"card_reasons"`
	Metrics     []MetricVerdict `json:"metrics"`
	WorkerID    string          `json:"worker_id,omitempty"`
	CompletedAt string          `json:"completed_at,omitempty"`
}

type excludedRule struct {
	term string
	pat  *regexp.Regexp
}

var excludedTerms = []excludedRule{
	{"ple-harness", regexp.MustCompile(`(?i)ple[-_ ]?harness`)},
	{"UdaPlay", regexp.MustCompile(`(?i)uda[-_ ]?play`)},
	{"Marketeq", regexp.MustCompile(`(?i)marketeq`)},
	{"SAS", regexp.MustCompile(`\bSAS\b`)},
	{"kevinpinard.studio", regexp.MustCompile(`(?i)kevinpinard\.studio`)},
	{"EasyApplier", regexp.MustCompile(`(?i)easy[-_ ]?applier`)},
	{"ApplyAgent", regexp.MustCompile(`(?i)apply[-_ ]?agent`)},
}

var knownForks = []string{
	"OpenMausBot",
	"devfest-florida-2026-webxr-voice-workshop",
	"ShadowMCP",
	"react-native-multi-tv-app-sample",
	"awesome-llm-apps",
	"hackathons-HACKUNIVERSITYWORLDWIDE",
	"i2cdevlib",
	"specs-driven-development-spring-angular",
	"realnews",
	"elephant-goldfish-model",
	"ask-my-data",
	"305HACKFIESTA-hackathon-project",
}

var (
	numRe = regexp.MustCompile(`([+\-−]?)(\d[\d,]*(?:\.\d+)?|\.\d+)`)
	wsRe  = regexp.MustCompile(`\s+`)
)

var unitAliases = map[string]string{
	"%":                 "%",
	"percent":           "%",
	"µs":                "us",
	"us":                "us",
	"ms":                "ms",
	"pp":                "pp",
	"percentage points": "pp",
}

func normWS(text string) string {
	return strings.TrimSpace(wsRe.ReplaceAllString(text, " "))
}

func unitKey(unit string) string {
	trimmed := strings.TrimSpace(unit)
	lookup := trimmed
	if trimmed != "%" {
		lookup = strings.ToLower(trimmed)
	}
	if alias, ok := unitAliases[lookup]; ok {
		return alias
	}
	return strings.ToLower(trimmed)
}

func findExcluded(text string) []string {
	var hits []string
	for _, rule := range excludedTerms {
		if rule.pat.MatchString(text) {
			hits = append(hits, rule.term)
		}
	}
	lower := strings.ToLower(text)
	for _, fork := range knownForks {
		if strings.Contains(lower, strings.ToLower(fork)) {
			hits = append(hits, "fork:"+fork)
		}
	}
	return hits
}

func isWordChar(r rune) bool {
	return r == '_' || unicode.IsLetter(r) || unicode.IsDigit(r)
}

type parsedNumber struct {
	value   *big.Rat
	plus    bool
	percent bool
}

func parseRat(sign, digits string) (*big.Rat, bool) {
	clean := strings.ReplaceAll(digits, ",", "")
	r := new(big.Rat)
	if _, ok := r.SetString(clean); !ok {
		return nil, false
	}
	if sign == "-" || sign == "−" {
		r.Neg(r)
	}
	return r, true
}

func numbersIn(text string) []parsedNumber {
	indexes := numRe.FindAllStringSubmatchIndex(text, -1)
	var out []parsedNumber
	for _, loc := range indexes {
		start := loc[0]
		// Reject matches that are not standalone: previous rune is a word char or '.'.
		if start > 0 {
			prev := []rune(text[:start])
			if len(prev) > 0 {
				p := prev[len(prev)-1]
				if isWordChar(p) || p == '.' {
					continue
				}
			}
		}
		sign := text[loc[2]:loc[3]]
		digits := text[loc[4]:loc[5]]
		value, ok := parseRat(sign, digits)
		if !ok {
			continue
		}
		tail := strings.TrimLeft(text[loc[1]:], " \t")
		out = append(out, parsedNumber{
			value:   value,
			plus:    sign == "+",
			percent: strings.HasPrefix(tail, "%"),
		})
	}
	return out
}

func claimedRat(value string) (*big.Rat, bool) {
	r := new(big.Rat)
	if _, ok := r.SetString(strings.TrimSpace(value)); !ok {
		return nil, false
	}
	return r, true
}

func ratsEqual(a, b *big.Rat) bool {
	return a.Cmp(b) == 0
}

func safeEvidencePath(name string) bool {
	if name == "" || strings.HasPrefix(name, "/") || strings.Contains(name, "\\") {
		return false
	}
	for _, part := range strings.Split(name, "/") {
		if part == ".." {
			return false
		}
	}
	return true
}

// VerifyMetric applies the five claim-verifier checks to one metric.
func VerifyMetric(metric Metric, evidence map[string]string) MetricVerdict {
	var reasons []string
	excluded := findExcluded(strings.Join([]string{metric.Name, metric.Unit, metric.EvidenceFile, metric.EvidenceQuote}, " "))
	if len(excluded) > 0 {
		reasons = append(reasons, "excluded term(s) in metric: "+strings.Join(excluded, ", "))
	}

	var text *string
	if !safeEvidencePath(metric.EvidenceFile) {
		reasons = append(reasons, "evidence_file escapes repo root: "+metric.EvidenceFile)
	} else if body, ok := evidence[metric.EvidenceFile]; !ok {
		reasons = append(reasons, "evidence_file not found: "+metric.EvidenceFile)
	} else {
		text = &body
	}

	quote := normWS(metric.EvidenceQuote)
	if text != nil && !strings.Contains(normWS(*text), quote) {
		reasons = append(reasons, "evidence_quote not found verbatim in "+metric.EvidenceFile)
	}

	claimed, claimedOK := claimedRat(metric.Value)
	found := numbersIn(quote)
	unit := unitKey(metric.Unit)
	var matches []parsedNumber
	if claimedOK {
		for _, n := range found {
			if ratsEqual(n.value, claimed) {
				matches = append(matches, n)
			}
		}
	}
	if len(found) == 0 {
		reasons = append(reasons, "evidence_quote contains no number")
	} else if len(matches) == 0 {
		shown := make([]string, 0, len(found))
		for _, n := range found {
			shown = append(shown, n.value.FloatString(decimalPlaces(n.value)))
		}
		reasons = append(reasons, "claimed value "+metric.Value+" does not appear in evidence_quote (quote numbers: "+strings.Join(shown, ", ")+")")
	} else {
		quoteUnits := map[string]struct{}{}
		for _, m := range matches {
			if m.percent {
				quoteUnits["%"] = struct{}{}
			}
		}
		if strings.Contains(quote, "µs") {
			quoteUnits["us"] = struct{}{}
		}
		if strings.Contains(quote, " ms") {
			quoteUnits["ms"] = struct{}{}
		}
		if strings.Contains(quote, " pp") {
			quoteUnits["pp"] = struct{}{}
		}
		_, hasPct := quoteUnits["%"]
		if unit == "%" && !hasPct {
			reasons = append(reasons, "unit mismatch: metric claims % but the matched number in the quote is not a percentage")
		} else if len(quoteUnits) > 0 && unit != "" {
			_, unitOK := quoteUnits[unit]
			_, pctOK := quoteUnits["%"]
			if !unitOK && !(unit == "pp" && pctOK) {
				reasons = append(reasons, "unit mismatch: metric unit "+metric.Unit+" vs unit(s) in quote")
			}
		}
	}

	if reasons == nil {
		reasons = []string{}
	}
	return MetricVerdict{
		Metric:       metric.Name,
		ClaimedValue: metric.Value,
		EvidenceFile: metric.EvidenceFile,
		Passed:       len(reasons) == 0,
		Reasons:      reasons,
	}
}

func decimalPlaces(r *big.Rat) int {
	s := r.FloatString(12)
	s = strings.TrimRight(s, "0")
	s = strings.TrimRight(s, ".")
	if i := strings.IndexByte(s, '.'); i >= 0 {
		return len(s) - i - 1
	}
	return 0
}

// VerifyJob verifies every metric on a job. The job passes only when all metrics pass.
func VerifyJob(job Job) JobResult {
	verdicts := make([]MetricVerdict, 0, len(job.Metrics))
	passed := true
	for _, m := range job.Metrics {
		v := VerifyMetric(m, job.Evidence)
		verdicts = append(verdicts, v)
		if !v.Passed {
			passed = false
		}
	}
	if len(job.Metrics) == 0 {
		passed = false
	}
	return JobResult{
		JobID:       job.JobID,
		ProjectID:   job.ProjectID,
		Passed:      passed,
		CardReasons: []string{},
		Metrics:     verdicts,
	}
}
