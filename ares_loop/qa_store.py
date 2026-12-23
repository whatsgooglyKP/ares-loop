"""Ask-once verified Q&A truth store and bypass-and-notate batch evaluator.

Implements the closed-loop honesty pattern for live job application batches:
1. Apply with verified facts only (never guess an unknown required question).
2. Pause & notate without interrupting the batch (`Paused_Needs_Input`).
3. Consolidate & deduplicate all unknown questions at the end of the run
   (rendering yes/no questions as structured `Yes` / `No` dropdowns).
4. Persist user answers once, auto-reclassify paused roles to
   `Ready_To_Submit` or `Skipped_Not_Qualified`, and emit scout exclusion
   signals so future mismatches are filtered out before resume generation.
"""

from __future__ import annotations

import html
import json
import re
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

FieldType = Literal["yes_no", "select", "multi_select", "number", "text"]
RoleStatus = Literal["Ready_To_Submit", "Paused_Needs_Input", "Skipped_Not_Qualified"]

YES_NO_OPTIONS: list[str] = ["Yes", "No"]

_YES_NO_PREFIX_RE = re.compile(
    r"^\s*(?:are|do|does|did|have|has|will|would|can|could|is|were|should)\s+you\b",
    re.IGNORECASE,
)
_YES_NO_PHRASE_RE = re.compile(
    r"\b(?:yes\s*/\s*no|require\s+sponsorship|authorized\s+to\s+work|"
    r"willing\s+to\s+(?:relocate|travel|work|commute)|"
    r"non[- ]compete|security\s+clearance|provide\s+references|"
    r"previously\s+(?:worked|employed)|18\s+years\s+of\s+age)\b",
    re.IGNORECASE,
)
_NUMBER_RE = re.compile(
    r"\b(?:how\s+many\s+years|years\s+of\s+(?:experience|hands[- ]on)|"
    r"expected\s+(?:salary|compensation)|desired\s+(?:salary|compensation|pay)|"
    r"hourly\s+rate|gpa)\b",
    re.IGNORECASE,
)

_CATEGORY_HINTS: list[tuple[str, re.Pattern[str]]] = [
    ("work_authorization", re.compile(r"authoriz|sponsorship|visa|citizen|itar", re.I)),
    ("clearance", re.compile(r"clearance|ts/sci|top\s+secret|polygraph", re.I)),
    ("references", re.compile(r"\breference(?:s)?\b", re.I)),
    ("compensation", re.compile(r"salary|compensation|pay\s+range|hourly\s+rate", re.I)),
    ("non_compete", re.compile(r"non[- ]compete|restrictive\s+covenant|nda", re.I)),
    ("prior_employment", re.compile(r"previously\s+(?:worked|employed)|former\s+employee|prior\s+employer", re.I)),
    ("travel", re.compile(r"\btravel\b", re.I)),
    ("relocation", re.compile(r"relocat|commute|onsite|on[- ]site|hybrid", re.I)),
    ("hours_availability", re.compile(r"start\s+date|available|shift|weekend|overtime|hours", re.I)),
    ("education", re.compile(r"\bsat\b|\bact\b|\bgpa\b|degree|graduat|university|enrolled", re.I)),
    ("skill_experience", re.compile(r"years\s+of|experience\s+(?:with|in)|proficien|hands[- ]on", re.I)),
]


def _utc_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", text.lower())).strip()


def slugify_question(text: str, max_len: int = 48) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return slug[:max_len].rstrip("_") or "question"


def infer_category(question_text: str, explicit: str | None = None) -> str:
    if explicit:
        return explicit.strip().lower()
    for cat, pat in _CATEGORY_HINTS:
        if pat.search(question_text):
            return cat
    return "other"


def infer_field_type(
    question_text: str,
    options: list[str] | None = None,
    field_type: str | None = None,
) -> tuple[FieldType, list[str]]:
    clean_opts = [o.strip() for o in (options or []) if str(o).strip()]
    opt_set = {o.lower() for o in clean_opts}

    if field_type == "yes_no" or opt_set == {"yes", "no"}:
        return "yes_no", list(YES_NO_OPTIONS)

    if field_type in ("select", "multi_select", "number", "text"):
        return field_type, clean_opts  # type: ignore[return-value]

    if clean_opts:
        return "select", clean_opts

    if _NUMBER_RE.search(question_text) and not _YES_NO_PREFIX_RE.search(question_text):
        return "number", []

    if _YES_NO_PREFIX_RE.search(question_text) or _YES_NO_PHRASE_RE.search(question_text):
        return "yes_no", list(YES_NO_OPTIONS)

    return "text", []


def ui_control_for(field_type: FieldType) -> str:
    return {
        "yes_no": "dropdown",
        "select": "dropdown",
        "multi_select": "multi_select",
        "number": "number_input",
        "text": "text_input",
    }[field_type]


@dataclass
class ApplicationQuestion:
    question_text: str
    field_type: FieldType | None = None
    options: list[str] = field(default_factory=list)
    required: bool = True
    question_key: str | None = None
    category: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ApplicationQuestion:
        raw_ft = data.get("field_type")
        ft, opts = infer_field_type(
            str(data["question_text"]),
            options=data.get("options"),
            field_type=raw_ft,
        )
        return cls(
            question_text=str(data["question_text"]).strip(),
            field_type=ft,
            options=opts,
            required=bool(data.get("required", True)),
            question_key=data.get("question_key"),
            category=infer_category(str(data["question_text"]), data.get("category")),
        )


@dataclass
class VerifiedQAEntry:
    question_key: str
    canonical_question: str
    category: str
    field_type: FieldType
    options: list[str]
    answer: str
    patterns: list[str] = field(default_factory=list)
    skip_when_question_requires: bool = False
    skip_reason: str = ""
    verified_at: str = ""
    source: str = "user_confirmed"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> VerifiedQAEntry:
        ft, opts = infer_field_type(
            str(data["canonical_question"]),
            options=data.get("options"),
            field_type=data.get("field_type"),
        )
        return cls(
            question_key=str(data["question_key"]).strip(),
            canonical_question=str(data["canonical_question"]).strip(),
            category=infer_category(str(data["canonical_question"]), data.get("category")),
            field_type=ft,
            options=opts,
            answer=str(data["answer"]).strip(),
            patterns=[str(p) for p in data.get("patterns", [])],
            skip_when_question_requires=bool(data.get("skip_when_question_requires", False)),
            skip_reason=str(data.get("skip_reason", "")).strip(),
            verified_at=str(data.get("verified_at", "")).strip(),
            source=str(data.get("source", "user_confirmed")).strip(),
        )


@dataclass
class RoleQuestionEvaluation:
    job_id: str
    company: str
    title: str
    status: RoleStatus
    resolved_answers: dict[str, str] = field(default_factory=dict)
    missing_questions: list[dict[str, Any]] = field(default_factory=list)
    skip_reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class BatchEvaluationResult:
    roles: list[RoleQuestionEvaluation]
    counts: dict[str, int]
    questionnaire: list[dict[str, Any]]
    scout_exclusions: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "counts": self.counts,
            "roles": [r.to_dict() for r in self.roles],
            "questionnaire": self.questionnaire,
            "scout_exclusions": self.scout_exclusions,
        }


class VerifiedQAStore:
    """Persistent ask-once verified Q&A store."""

    def __init__(self, entries: list[VerifiedQAEntry] | None = None) -> None:
        self._entries: dict[str, VerifiedQAEntry] = {}
        for entry in entries or []:
            self._entries[entry.question_key] = entry

    @classmethod
    def load(cls, path: Path) -> VerifiedQAStore:
        if not path.exists():
            return cls([])
        raw = json.loads(path.read_text(encoding="utf-8"))
        items = raw.get("entries", raw) if isinstance(raw, dict) else raw
        return cls([VerifiedQAEntry.from_dict(item) for item in items])

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": "1.0",
            "updated_at": _utc_now(),
            "entries": [e.to_dict() for e in sorted(self._entries.values(), key=lambda x: x.question_key)],
        }
        path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    def list_entries(self) -> list[VerifiedQAEntry]:
        return list(self._entries.values())

    def get(self, question_key: str) -> VerifiedQAEntry | None:
        return self._entries.get(question_key)

    def lookup(self, question: ApplicationQuestion) -> VerifiedQAEntry | None:
        if question.question_key and question.question_key in self._entries:
            return self._entries[question.question_key]

        norm_q = normalize_text(question.question_text)
        for entry in self._entries.values():
            if normalize_text(entry.canonical_question) == norm_q:
                return entry

        for entry in self._entries.values():
            for pat in entry.patterns:
                if re.search(pat, question.question_text, re.IGNORECASE):
                    return entry
        return None

    def record_answer(
        self,
        *,
        question_key: str,
        canonical_question: str,
        answer: str,
        field_type: FieldType | None = None,
        options: list[str] | None = None,
        category: str | None = None,
        patterns: list[str] | None = None,
        skip_when_question_requires: bool = False,
        skip_reason: str = "",
        source: str = "user_confirmed",
    ) -> VerifiedQAEntry:
        ft, opts = infer_field_type(canonical_question, options=options, field_type=field_type)
        clean_answer = str(answer).strip()
        if not clean_answer:
            raise ValueError(f"Empty answer for question '{question_key}'")

        if ft == "yes_no":
            lowered = clean_answer.lower()
            if lowered in ("yes", "y", "true"):
                clean_answer = "Yes"
            elif lowered in ("no", "n", "false"):
                clean_answer = "No"
            else:
                raise ValueError(
                    f"Question '{question_key}' is a yes/no dropdown; answer must be 'Yes' or 'No', got '{answer}'."
                )
        elif ft == "select" and opts:
            match = next((o for o in opts if o.lower() == clean_answer.lower()), None)
            if match is None:
                raise ValueError(
                    f"Answer '{answer}' for '{question_key}' is not in allowed dropdown options {opts}."
                )
            clean_answer = match

        existing = self._entries.get(question_key)
        merged_patterns = list(dict.fromkeys((existing.patterns if existing else []) + list(patterns or [])))
        entry = VerifiedQAEntry(
            question_key=question_key,
            canonical_question=canonical_question.strip(),
            category=infer_category(canonical_question, category or (existing.category if existing else None)),
            field_type=ft,
            options=opts,
            answer=clean_answer,
            patterns=merged_patterns,
            skip_when_question_requires=skip_when_question_requires,
            skip_reason=skip_reason.strip(),
            verified_at=_utc_now(),
            source=source,
        )
        self._entries[question_key] = entry
        return entry


def evaluate_batch(
    store: VerifiedQAStore,
    applications: list[dict[str, Any]],
) -> BatchEvaluationResult:
    """Evaluate every application in a batch without blocking or guessing.

    Roles whose required questions all resolve cleanly become `Ready_To_Submit`.
    Roles hitting a verified disqualifier become `Skipped_Not_Qualified`.
    Roles with any unknown required question become `Paused_Needs_Input` and
    their questions are consolidated into one deduplicated end-of-batch
    questionnaire (with yes/no questions typed as `Yes` / `No` dropdowns).
    """
    evaluations: list[RoleQuestionEvaluation] = []
    missing_index: dict[str, dict[str, Any]] = {}
    scout_exclusion_map: dict[str, dict[str, Any]] = {}

    for app in applications:
        job_id = str(app["job_id"])
        company = str(app.get("company", ""))
        title = str(app.get("title", ""))
        raw_questions = app.get("questions", [])

        resolved: dict[str, str] = {}
        missing: list[dict[str, Any]] = []
        skip_reasons: list[str] = []

        for raw_q in raw_questions:
            q = raw_q if isinstance(raw_q, ApplicationQuestion) else ApplicationQuestion.from_dict(raw_q)
            if not q.required:
                continue

            entry = store.lookup(q)
            if entry is not None:
                if entry.skip_when_question_requires:
                    reason = entry.skip_reason or f"Disqualified by verified rule: {entry.question_key}"
                    skip_reasons.append(reason)
                    ex = scout_exclusion_map.setdefault(
                        entry.question_key,
                        {
                            "question_key": entry.question_key,
                            "category": entry.category,
                            "reason": reason,
                            "affected_job_ids": [],
                        },
                    )
                    if job_id not in ex["affected_job_ids"]:
                        ex["affected_job_ids"].append(job_id)
                else:
                    resolved[q.question_text] = entry.answer
                continue

            ft, opts = infer_field_type(q.question_text, options=q.options, field_type=q.field_type)
            key = q.question_key or slugify_question(q.question_text)
            cat = infer_category(q.question_text, q.category)
            item = {
                "question_key": key,
                "question_text": q.question_text,
                "category": cat,
                "field_type": ft,
                "ui_control": ui_control_for(ft),
                "options": opts,
            }
            missing.append(item)

            bucket = missing_index.setdefault(
                key,
                {
                    "question_key": key,
                    "prompt": q.question_text,
                    "verbatim_examples": [],
                    "category": cat,
                    "field_type": ft,
                    "ui_control": ui_control_for(ft),
                    "options": opts,
                    "unblocks_job_ids": [],
                },
            )
            if q.question_text not in bucket["verbatim_examples"]:
                bucket["verbatim_examples"].append(q.question_text)
            if job_id not in bucket["unblocks_job_ids"]:
                bucket["unblocks_job_ids"].append(job_id)

        if skip_reasons:
            status: RoleStatus = "Skipped_Not_Qualified"
        elif missing:
            status = "Paused_Needs_Input"
        else:
            status = "Ready_To_Submit"

        evaluations.append(
            RoleQuestionEvaluation(
                job_id=job_id,
                company=company,
                title=title,
                status=status,
                resolved_answers=resolved,
                missing_questions=missing,
                skip_reasons=skip_reasons,
            )
        )

    questionnaire = []
    for item in missing_index.values():
        item["unblocks_count"] = len(item["unblocks_job_ids"])
        questionnaire.append(item)
    questionnaire.sort(key=lambda x: (-x["unblocks_count"], x["category"], x["question_key"]))

    counts = {
        "Ready_To_Submit": sum(1 for r in evaluations if r.status == "Ready_To_Submit"),
        "Paused_Needs_Input": sum(1 for r in evaluations if r.status == "Paused_Needs_Input"),
        "Skipped_Not_Qualified": sum(1 for r in evaluations if r.status == "Skipped_Not_Qualified"),
    }
    scout_exclusions = sorted(
        scout_exclusion_map.values(),
        key=lambda x: (-len(x["affected_job_ids"]), x["question_key"]),
    )
    return BatchEvaluationResult(
        roles=evaluations,
        counts=counts,
        questionnaire=questionnaire,
        scout_exclusions=scout_exclusions,
    )


def apply_user_answers(
    store: VerifiedQAStore,
    applications: list[dict[str, Any]],
    answers: list[dict[str, Any]],
) -> BatchEvaluationResult:
    """Persist user answers to the verified store and reclassify paused roles."""
    for ans in answers:
        q_text = str(ans.get("canonical_question") or ans.get("prompt") or ans["question_key"])
        q_key = str(ans.get("question_key") or slugify_question(q_text))
        store.record_answer(
            question_key=q_key,
            canonical_question=q_text,
            answer=str(ans["answer"]),
            field_type=ans.get("field_type"),
            options=ans.get("options"),
            category=ans.get("category"),
            patterns=ans.get("patterns"),
            skip_when_question_requires=bool(ans.get("skip_when_question_requires", False)),
            skip_reason=str(ans.get("skip_reason", "")),
            source=str(ans.get("source", "user_confirmed")),
        )
    return evaluate_batch(store, applications)


def render_questionnaire_markdown(questionnaire: list[dict[str, Any]]) -> str:
    """Render the deduplicated end-of-batch questionnaire as Markdown."""
    if not questionnaire:
        return "# End-of-Batch Questions\n\nNo unknown questions remain. All non-skipped roles are Ready_To_Submit.\n"

    lines = [
        "# End-of-Batch Questions (Ask-Once Verified Q&A)",
        "",
        "Answer each question once below. Every verified answer is saved permanently "
        "and immediately unblocks all listed roles.",
        "",
    ]
    for idx, q in enumerate(questionnaire, start=1):
        control = q["ui_control"]
        opts_str = f" | Options: {', '.join(q['options'])}" if q.get("options") else ""
        jobs_str = ", ".join(q["unblocks_job_ids"])
        lines.append(
            f"{idx}. **{q['prompt']}** (`{q['question_key']}` · `{q['field_type']}` / `{control}`{opts_str})"
        )
        lines.append(f"   - Unblocks {q['unblocks_count']} role(s): {jobs_str}")
    lines.append("")
    return "\n".join(lines)


def render_questionnaire_html(questionnaire: list[dict[str, Any]]) -> str:
    """Render an HTML form with real <select> dropdowns for yes/no and choice questions."""
    parts = [
        "<!doctype html>",
        "<html lang=\"en\"><head><meta charset=\"utf-8\">",
        "<title>ares-loop — End-of-Batch Verified Q&amp;A</title>",
        "<style>body{font-family:system-ui,sans-serif;max-width:760px;margin:2rem auto;padding:0 1rem;}"
        ".q{border:1px solid #e2e8f0;border-radius:8px;padding:1rem;margin-bottom:1rem;}"
        "label{display:block;font-weight:600;margin-bottom:.4rem;}"
        ".meta{font-size:.85rem;color:#475569;margin-bottom:.5rem;}"
        "select,input{padding:.45rem .6rem;font-size:1rem;border:1px solid #cbd5e1;border-radius:6px;min-width:220px;}"
        "</style></head><body>",
        "<h1>End-of-Batch Verified Q&amp;A</h1>",
        "<form id=\"ares-qa-form\">",
    ]
    if not questionnaire:
        parts.append("<p>No unknown questions remain. All non-skipped roles are Ready_To_Submit.</p>")
    for q in questionnaire:
        key = html.escape(q["question_key"])
        prompt = html.escape(q["prompt"])
        jobs = ", ".join(q["unblocks_job_ids"])
        meta = html.escape(f"Category: {q['category']} · Unblocks {q['unblocks_count']} role(s): {jobs}")
        parts.append(f"<div class=\"q\" data-question-key=\"{key}\">")
        parts.append(f"<label for=\"q-{key}\">{prompt}</label>")
        parts.append(f"<div class=\"meta\">{meta}</div>")
        if q["field_type"] in ("yes_no", "select") and q.get("options"):
            parts.append(f"<select id=\"q-{key}\" name=\"{key}\" required>")
            parts.append("<option value=\"\" disabled selected>Select an answer...</option>")
            for opt in q["options"]:
                esc = html.escape(opt)
                parts.append(f"<option value=\"{esc}\">{esc}</option>")
            parts.append("</select>")
        elif q["field_type"] == "number":
            parts.append(f"<input id=\"q-{key}\" name=\"{key}\" type=\"number\" step=\"any\" required>")
        else:
            parts.append(f"<input id=\"q-{key}\" name=\"{key}\" type=\"text\" required>")
        parts.append("</div>")
    parts.append("</form></body></html>")
    return "\n".join(parts) + "\n"
