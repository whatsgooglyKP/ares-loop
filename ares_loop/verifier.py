"""Deterministic Claim-Verifier Gate.

A metric is verified only if ALL of the following hold:
  1. No excluded term appears in the metric (name, unit, quote, file).
  2. evidence_file exists inside the repo clone (no path escape).
  3. evidence_quote appears verbatim in evidence_file (whitespace-normalized).
  4. The claimed number appears in evidence_quote as a standalone number
     (sign-aware, comma-aware), so "0.764" cannot be "verified" by "0.7649"
     and "+0.63" cannot be verified by "-0.63".
  5. If the quote states its own unit (%, µs, ms, pp), it must agree with the
     metric's unit, unless the value is a JSON fraction written as a percent.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .exclusions import find_excluded
from .schema import ProjectCard, VerifiedMetric

_NUM_RE = re.compile(r"(?<![\w.])([+\-−]?)(\d[\d,]*(?:\.\d+)?|\.\d+)")

_UNIT_ALIASES = {
    "%": "%",
    "percent": "%",
    "µs": "us",
    "us": "us",
    "ms": "ms",
    "pp": "pp",
    "percentage points": "pp",
}


@dataclass(frozen=True)
class MetricVerdict:
    metric: str
    claimed_value: float
    evidence_file: str
    passed: bool
    reasons: list[str]

    def to_dict(self) -> dict:
        return {
            "metric": self.metric,
            "claimed_value": self.claimed_value,
            "evidence_file": self.evidence_file,
            "passed": self.passed,
            "reasons": list(self.reasons),
        }


def _norm_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _to_decimal(sign: str, digits: str) -> Decimal | None:
    try:
        value = Decimal(digits.replace(",", ""))
    except InvalidOperation:
        return None
    return -value if sign in ("-", "−") else value


def numbers_in(text: str) -> list[tuple[Decimal, bool, bool]]:
    """Return (value, has_explicit_plus, followed_by_percent) for each number."""
    out = []
    for m in _NUM_RE.finditer(text):
        value = _to_decimal(m.group(1), m.group(2))
        if value is None:
            continue
        tail = text[m.end() : m.end() + 2].lstrip()
        out.append((value, m.group(1) == "+", tail.startswith("%")))
    return out


def _claimed_decimal(value: float) -> Decimal:
    return Decimal(repr(float(value))).normalize()


def _unit_key(unit: str) -> str:
    return _UNIT_ALIASES.get(unit.strip().lower() if unit.strip() != "%" else "%", unit.strip().lower())


def verify_metric(metric: VerifiedMetric, repo_root: str | Path) -> MetricVerdict:
    reasons: list[str] = []
    root = Path(repo_root).resolve()

    excluded = find_excluded(" ".join([metric.name, metric.unit, metric.evidence_file, metric.evidence_quote]))
    if excluded:
        reasons.append(f"excluded term(s) in metric: {excluded}")

    path = (root / metric.evidence_file).resolve()
    text: str | None = None
    if root not in path.parents and path != root:
        reasons.append(f"evidence_file escapes repo root: {metric.evidence_file}")
    elif not path.is_file():
        reasons.append(f"evidence_file not found: {metric.evidence_file}")
    else:
        text = path.read_text(encoding="utf-8", errors="ignore")

    quote = _norm_ws(metric.evidence_quote)
    if text is not None and quote not in _norm_ws(text):
        reasons.append(f"evidence_quote not found verbatim in {metric.evidence_file}")

    claimed = _claimed_decimal(metric.value)
    found = numbers_in(quote)
    unit = _unit_key(metric.unit)
    matches = []
    for value, plus, pct in found:
        if value.normalize() == claimed:
            matches.append((value, plus, pct, False))
        elif unit == "%" and pct is False and (value * 100).normalize() == claimed:
            # JSON fraction 0.1687 quoted for a 16.87% claim is not accepted
            # unless the quote literally shows the percent; keep strict.
            pass
    if not found:
        reasons.append("evidence_quote contains no number")
    elif not matches:
        shown = ", ".join(format(v, "f") for v, _, _ in found)
        reasons.append(
            f"claimed value {format(claimed, 'f')} does not appear in evidence_quote (quote numbers: {shown})"
        )
    else:
        # Unit agreement.
        quote_units = set()
        if any(pct for _, _, pct, _ in matches):
            quote_units.add("%")
        for token, key in (("µs", "us"), (" ms", "ms"), (" pp", "pp")):
            if token in quote:
                quote_units.add(key)
        if unit == "%" and "%" not in quote_units:
            reasons.append("unit mismatch: metric claims % but the matched number in the quote is not a percentage")
        elif quote_units and unit and unit not in quote_units and not (unit == "pp" and "%" in quote_units):
            reasons.append(f"unit mismatch: metric unit {metric.unit!r} vs unit(s) in quote {sorted(quote_units)}")

    return MetricVerdict(
        metric=metric.name,
        claimed_value=float(metric.value),
        evidence_file=metric.evidence_file,
        passed=not reasons,
        reasons=reasons,
    )


@dataclass(frozen=True)
class CardVerdict:
    project_id: str
    passed: bool
    verdicts: list[MetricVerdict]
    card_reasons: list[str]

    def to_dict(self) -> dict:
        return {
            "project_id": self.project_id,
            "passed": self.passed,
            "card_reasons": list(self.card_reasons),
            "metrics": [v.to_dict() for v in self.verdicts],
        }


def verify_card(card: ProjectCard, repo_root: str | Path) -> tuple[ProjectCard, CardVerdict]:
    """Verify every metric and the card text; return a card whose metrics carry verified flags."""
    card_reasons: list[str] = []
    from .exclusions import iter_strings

    excluded = find_excluded(
        " ".join(
            iter_strings(
                [
                    card.name,
                    card.repo_url,
                    card.live_url or "",
                    card.video_url or "",
                    card.problem,
                    card.solution,
                    card.tech_stack,
                    card.skills,
                ]
            )
        )
    )
    if excluded:
        card_reasons.append(f"excluded term(s) in project card: {excluded}")
    verdicts = [verify_metric(m, repo_root) for m in card.metrics]
    new_metrics = [replace(m, verified=v.passed) for m, v in zip(card.metrics, verdicts, strict=True)]
    passed = not card_reasons and all(v.passed for v in verdicts)
    return replace(card, metrics=new_metrics), CardVerdict(card.project_id, passed, verdicts, card_reasons)
