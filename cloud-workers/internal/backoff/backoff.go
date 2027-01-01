package backoff

import "time"

// Delay returns exponential backoff for a 1-based receive count.
// receiveCount 1 -> base, 2 -> 2*base, capped at max.
func Delay(receiveCount int, base, max time.Duration) time.Duration {
	if receiveCount < 1 {
		receiveCount = 1
	}
	d := base
	for i := 1; i < receiveCount; i++ {
		if d >= max/2 {
			return max
		}
		d *= 2
	}
	if d > max {
		return max
	}
	return d
}
