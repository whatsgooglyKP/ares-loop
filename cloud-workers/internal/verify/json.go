package verify

import (
	"encoding/json"
	"fmt"
)

// UnmarshalJSON accepts metric values as JSON numbers or strings so producers can emit either form.
func (m *Metric) UnmarshalJSON(data []byte) error {
	type raw Metric
	var aux struct {
		raw
		Value json.RawMessage `json:"value"`
	}
	if err := json.Unmarshal(data, &aux); err != nil {
		return err
	}
	*m = Metric(aux.raw)
	if len(aux.Value) == 0 || string(aux.Value) == "null" {
		return fmt.Errorf("metric value is required")
	}
	if aux.Value[0] == '"' {
		var s string
		if err := json.Unmarshal(aux.Value, &s); err != nil {
			return err
		}
		m.Value = s
		return nil
	}
	m.Value = string(aux.Value)
	return nil
}
