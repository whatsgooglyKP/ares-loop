package queue

import (
	"context"
	"fmt"
	"sync"
	"time"
)

// Message is one SQS-style delivery.
type Message struct {
	ID           string
	Body         string
	Receipt      string
	ReceiveCount int
}

// Queue is the job transport used by workers.
type Queue interface {
	Send(ctx context.Context, body string) error
	Receive(ctx context.Context, wait time.Duration) (*Message, error)
	Delete(ctx context.Context, receipt string) error
	ChangeVisibility(ctx context.Context, receipt string, timeout time.Duration) error
	SendDLQ(ctx context.Context, body string) error
	DLQBodies() []string
}

type memItem struct {
	id           string
	body         string
	receiveCount int
	visibleAt    time.Time
	receipt      string
	inFlight     bool
}

// Memory is an in-process SQS stand-in with visibility timeouts and a DLQ.
type Memory struct {
	mu              sync.Mutex
	items           []*memItem
	dlq             []string
	seq             int
	visibility      time.Duration
	maxReceiveCount int
	now             func() time.Time
}

func NewMemory(visibility time.Duration, maxReceiveCount int) *Memory {
	if visibility <= 0 {
		visibility = 5 * time.Second
	}
	if maxReceiveCount <= 0 {
		maxReceiveCount = 3
	}
	return &Memory{
		visibility:      visibility,
		maxReceiveCount: maxReceiveCount,
		now:             time.Now,
	}
}

func (m *Memory) Send(_ context.Context, body string) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.seq++
	m.items = append(m.items, &memItem{
		id:        fmt.Sprintf("msg-%d", m.seq),
		body:      body,
		visibleAt: m.now(),
	})
	return nil
}

func (m *Memory) Receive(ctx context.Context, wait time.Duration) (*Message, error) {
	deadline := time.Now().Add(wait)
	for {
		m.mu.Lock()
		now := m.now()
		snapshot := append([]*memItem(nil), m.items...)
		kept := make([]*memItem, 0, len(snapshot))
		var picked *memItem
		for _, item := range snapshot {
			if item.inFlight && !now.Before(item.visibleAt) {
				item.inFlight = false
				item.receipt = ""
			}
			if picked == nil && !item.inFlight && !now.Before(item.visibleAt) {
				item.receiveCount++
				if item.receiveCount > m.maxReceiveCount {
					m.dlq = append(m.dlq, item.body)
					continue
				}
				m.seq++
				item.inFlight = true
				item.receipt = fmt.Sprintf("rcpt-%d", m.seq)
				item.visibleAt = now.Add(m.visibility)
				picked = item
			}
			kept = append(kept, item)
		}
		m.items = kept
		if picked != nil {
			msg := &Message{ID: picked.id, Body: picked.body, Receipt: picked.receipt, ReceiveCount: picked.receiveCount}
			m.mu.Unlock()
			return msg, nil
		}
		m.mu.Unlock()
		if wait <= 0 || time.Now().After(deadline) {
			return nil, nil
		}
		select {
		case <-ctx.Done():
			return nil, ctx.Err()
		case <-time.After(20 * time.Millisecond):
		}
	}
}

func (m *Memory) findLocked(receipt string) *memItem {
	for _, item := range m.items {
		if item.receipt == receipt {
			return item
		}
	}
	return nil
}

func (m *Memory) Delete(_ context.Context, receipt string) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	kept := m.items[:0]
	for _, item := range m.items {
		if item.receipt == receipt {
			continue
		}
		kept = append(kept, item)
	}
	m.items = kept
	return nil
}

func (m *Memory) ChangeVisibility(_ context.Context, receipt string, timeout time.Duration) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	item := m.findLocked(receipt)
	if item == nil {
		return fmt.Errorf("unknown receipt")
	}
	item.visibleAt = m.now().Add(timeout)
	if timeout == 0 {
		item.inFlight = false
		item.receipt = ""
		item.visibleAt = m.now()
	}
	return nil
}

func (m *Memory) SendDLQ(_ context.Context, body string) error {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.dlq = append(m.dlq, body)
	return nil
}

func (m *Memory) DLQBodies() []string {
	m.mu.Lock()
	defer m.mu.Unlock()
	out := make([]string, len(m.dlq))
	copy(out, m.dlq)
	return out
}

// ExpireInFlight makes every in-flight message visible again, simulating a killed worker.
func (m *Memory) ExpireInFlight() {
	m.mu.Lock()
	defer m.mu.Unlock()
	now := m.now()
	for _, item := range m.items {
		if item.inFlight {
			item.inFlight = false
			item.receipt = ""
			item.visibleAt = now
		}
	}
}

func (m *Memory) Depth() int {
	m.mu.Lock()
	defer m.mu.Unlock()
	return len(m.items)
}
