"""Ask-once verified Q&A truth store and bypass-and-notate batch evaluator (Schema v2.0).

Implements the closed-loop honesty pattern for live job application batches:
1. Apply with verified facts only (never guess an unknown required question).
2. Fail closed on ambiguous regex matches, Yes/No polarity mismatches, stale/expired
   entries (TTL), or AI-prohibited essays (`forbids_ai_assistance`).
3. Scope answers globally or by `(intent_key, company_slug)` so company-specific
   questions ("Have you worked at X?", "Why X?") never leak across companies.
4. Pause & notate without interrupting the batch (`Paused_Needs_Input`), separating
   `Skipped_Not_Qualified` from `Skipped_User_Preference`, and supporting live
   batch statuses (`Ready_To_Submit`, `Ready_With_Essays`, `Applied`,
   `Blocked_Company_Limit`, `Blocked_Captcha`, `Blocked_Email_Code`, `Closed`).
5. Emit `submitted_qa_snapshot` records per role for downstream funnel diagnostics,
   plus helpers for pre-submit autofill diff scrubbing and listing liveness checks.
"""

from __future__ import annotations

import html
import json
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

FieldType = Literal["yes_no", "select", "multi_select", "number", "text"]
ScopeType = Literal["global", "company_specific"]
SkipCategory = Literal["not_qualified", "user_preference"]
RoleStatus = Literal[
    "Ready_To_Submit",
    "Ready_With_Essays",
    "Paused_Needs_Input",
    "Skipped_Not_Qualified",
    "Skipped_User_Preference",
    "Applied",
    "Blocked_Company_Limit",
    "Blocked_Captcha",
    "Blocked_Email_Code",
    "Closed",
]

YES_NO_OPTIONS: list[str] = ["Yes", "No"]

_YES_NO_PREFIX_RE = re.compile(
    r"^\s*(?:are|do|does|did|have|has|will|would|can|could|is|were|should)\s+you\b",
    re.IGNORECASE,
)
_YES_NO_PHRASE_RE = re.compile(
    r"\b(?:yes\s*/\s*no|require\s+sponsorship|authorized\s+to\s+work|"
    r"willing\s+to\s+(?:relocate|travel|work|commute)|"
    r"non[- ]compete|security\s+clearance|provide\s+references|"
    r"previously\s+(?:worked|employed)|18\s+years\s+of\s+age|u\.?s\.?\s+person|itar)\b",
    re.IGNORECASE,
)
_NUMBER_RE = re.compile(
    r"\b(?:how\s+many\s+years|years\s+of\s+(?:experience|hands[- ]on)|"
    r"expected\s+(?:salary|compensation)|desired\s+(?:salary|compensation|pay)|"
    r"hourly\s+rate|gpa)\b",
    re.IGNORECASE,
)
_AI_PROHIBITED_RE = re.compile(
    r"\b(?:do\s+not\s+use\s+ai|don'?t\s+use\s+ai|no\s+ai\b|without\s+(?:using\s+)?ai|"
    r"ai[- ]generated\s+(?:responses?|essays?|answers?)\s+(?:are\s+)?(?:not\s+allowed|prohibited)|"
    r"human[- ]written\s+only|prohibits?\s+ai)\b",
    re.IGNORECASE,
)
_NEGATION_RE = re.compile(
    r"\b(?:not|never|unable|decline|refuse|without|no\s+longer|do\s+not|don'?t|won'?t|cannot|can'?t)\b",
    re.IGNORECASE,
)

_CATEGORY_HINTS: list[tuple[str, re.Pattern[str]]] = [
    ("clearance", re.compile(r"clearance|ts/sci|top\s+secret|polygraph", re.I)),
    ("work_authorization", re.compile(r"authoriz|sponsorship|visa|citizen|itar|u\.?s\.?\s+person", re.I)),
    ("references", re.compile(r"\breference(?:s)?\b", re.I)),
    ("compensation", re.compile(r"salary|compensation|pay\s+range|hourly\s+rate", re.I)),
    ("non_compete", re.compile(r"non[- ]compete|restrictive\s+covenant|nda", re.I)),
    ("prior_employment", re.compile(r"previously\s+(?:worked|employed)|former\s+employee|prior\s+employer", re.I)),
    ("travel", re.compile(r"\btravel\b", re.I)),
    ("relocation", re.compile(r"relocat|commute|onsite|on[- ]site|hybrid", re.I)),
    ("hours_availability", re.compile(r"start\s+date|available|shift|weekend|overtime|hours", re.I)),
    ("education", re.compile(r"\bsat\b|\bact\b|\bgpa\b|degree|graduat|university|enrolled", re.I)),
    ("skill_experience", re.compile(r"years\s+of|experience\s+(?:with|in)|proficien|hands[- ]on", re.I)),
    ("essay_fit", re.compile(r"why\s+(?:do\s+you\s+want|are\s+you\s+interested|this\s+role|\w+\?)", re.I)),
]


def _utc_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_iso_utc(ts: str) -> datetime | None:
    if not ts:
        return None
    cleaned = ts.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


def normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", text.lower())).strip()


def slugify_question(text: str, max_len: int = 48) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return slug[:max_len].rstrip("_") or "question"


def slugify_company(company: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", company.lower()).strip("_")


def has_negation_polarity(text: str) -> bool:
    return bool(_NEGATION_RE.search(text))


def detects_ai_prohibited(text: str, explicit: bool | None = None) -> bool:
    if explicit is not None:
        return bool(explicit)
    return bool(_AI_PROHIBITED_RE.search(text))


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

    if field_type in ("yes_no", "boolean_dropdown") or opt_set == {"yes", "no"}:
        return "yes_no", list(YES_NO_OPTIONS)

    if field_type in ("select", "single_select"):
        return "select", clean_opts
    if field_type == "multi_select":
        return "multi_select", clean_opts
    if field_type in ("number", "numeric"):
        return "number", clean_opts
    if field_type in ("text", "short_text", "date_range"):
        return "text", clean_opts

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
    intent_key: str | None = None
    category: str | None = None
    scope: ScopeType = "global"
    company_slug: str = ""
    forbids_ai_assistance: bool = False

    def __post_init__(self) -> None:
        if self.intent_key and not self.question_key:
            self.question_key = self.intent_key
        elif self.question_key and not self.intent_key:
            self.intent_key = self.question_key
        self.company_slug = slugify_company(self.company_slug) if self.company_slug else ""
        if not self.forbids_ai_assistance and detects_ai_prohibited(self.question_text):
            self.forbids_ai_assistance = True

    @classmethod
    def from_dict(cls, data: dict[str, Any], company: str = "") -> ApplicationQuestion:
        q_text = str(data["question_text"]).strip()
        raw_ft = data.get("field_type") or data.get("answer_type")
        ft, opts = infer_field_type(q_text, options=data.get("options"), field_type=raw_ft)
        key = data.get("intent_key") or data.get("question_key")
        ai_flag = data.get("forbids_ai_assistance")
        if ai_flag is None:
            ai_flag = data.get("ai_prohibited")
        scope_val = str(data.get("scope", "global")).strip().lower()
        scope: ScopeType = "company_specific" if scope_val == "company_specific" else "global"
        c_slug = str(data.get("company_slug") or (company if scope == "company_specific" else ""))
        return cls(
            question_text=q_text,
            field_type=ft,
            options=opts,
            required=bool(data.get("required", True)),
            question_key=key,
            intent_key=key,
            category=infer_category(q_text, data.get("category")),
            scope=scope,
            company_slug=slugify_company(c_slug) if c_slug else "",
            forbids_ai_assistance=detects_ai_prohibited(q_text, explicit=ai_flag),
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
    intent_key: str = ""
    scope: ScopeType = "global"
    company_slug: str = ""
    skip_category: SkipCategory = "not_qualified"
    disqualifier_on: list[str] = field(default_factory=list)
    ttl_days: int | None = None
    expires_at: str = ""
    provenance: str = "user_confirmed"
    source_prompts: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.intent_key:
            self.intent_key = self.question_key
        if not self.question_key:
            self.question_key = self.intent_key
        self.company_slug = slugify_company(self.company_slug) if self.company_slug else ""
        if self.provenance == "user_confirmed" and self.source and self.source != "user_confirmed":
            self.provenance = self.source

    @property
    def store_id(self) -> tuple[str, str]:
        return (self.intent_key, self.company_slug if self.scope == "company_specific" else "")

    def is_expired(self, as_of: datetime | None = None) -> bool:
        now = as_of or datetime.now(UTC)
        if self.expires_at:
            exp = _parse_iso_utc(self.expires_at)
            if exp is not None and now >= exp:
                return True
        if self.ttl_days is not None and self.verified_at:
            ver = _parse_iso_utc(self.verified_at)
            if ver is not None and now >= ver + timedelta(days=self.ttl_days):
                return True
        return False

    def triggers_skip(self) -> bool:
        if self.skip_when_question_requires:
            return True
        if self.disqualifier_on:
            norm_ans = self.answer.strip().lower()
            return any(norm_ans == d.strip().lower() for d in self.disqualifier_on)
        return False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> VerifiedQAEntry:
        q_text = str(data["canonical_question"]).strip()
        ft, opts = infer_field_type(
            q_text,
            options=data.get("options"),
            field_type=data.get("field_type") or data.get("answer_type"),
        )
        key = str(data.get("intent_key") or data["question_key"]).strip()
        scope_raw = str(data.get("scope", "global")).strip().lower()
        scope: ScopeType = "company_specific" if scope_raw == "company_specific" else "global"
        skip_cat_raw = str(data.get("skip_category", "not_qualified")).strip().lower()
        skip_cat: SkipCategory = "user_preference" if skip_cat_raw == "user_preference" else "not_qualified"
        raw_ttl = data.get("ttl_days")
        ttl_days = int(raw_ttl) if raw_ttl is not None else None
        raw_prompts = data.get("source_prompts") or data.get("raw_prompts") or []
        disq = data.get("disqualifier_on") or data.get("auto_skip_on") or []
        source = str(data.get("source", "user_confirmed")).strip()
        provenance = str(data.get("provenance", source)).strip()
        return cls(
            question_key=key,
            intent_key=key,
            canonical_question=q_text,
            category=infer_category(q_text, data.get("category")),
            field_type=ft,
            options=opts,
            answer=str(data["answer"]).strip(),
            patterns=[str(p) for p in data.get("patterns", [])],
            skip_when_question_requires=bool(data.get("skip_when_question_requires", False)),
            skip_reason=str(data.get("skip_reason", "")).strip(),
            verified_at=str(data.get("verified_at", "")).strip(),
            source=source,
            scope=scope,
            company_slug=slugify_company(str(data.get("company_slug", ""))),
            skip_category=skip_cat,
            disqualifier_on=[str(x) for x in disq],
            ttl_days=ttl_days,
            expires_at=str(data.get("expires_at", "")).strip(),
            provenance=provenance,
            source_prompts=[str(p) for p in raw_prompts],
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
    submitted_qa_snapshot: list[dict[str, Any]] = field(default_factory=list)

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


def _polarity_compatible(entry: VerifiedQAEntry, question_text: str) -> bool:
    if entry.field_type != "yes_no":
        return True
    return has_negation_polarity(entry.canonical_question) == has_negation_polarity(question_text)


class VerifiedQAStore:
    """Persistent ask-once verified Q&A store with company scoping and fail-closed lookup."""

    def __init__(self, entries: list[VerifiedQAEntry] | None = None) -> None:
        self._entries: dict[tuple[str, str], VerifiedQAEntry] = {}
        for entry in entries or []:
            self._entries[entry.store_id] = entry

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
            "schema_version": "2.0",
            "updated_at": _utc_now(),
            "entries": [
                e.to_dict()
                for e in sorted(self._entries.values(), key=lambda x: (x.intent_key, x.company_slug))
            ],
        }
        path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    def list_entries(self) -> list[VerifiedQAEntry]:
        return list(self._entries.values())

    def get(self, question_key: str, company_slug: str = "") -> VerifiedQAEntry | None:
        c_slug = slugify_company(company_slug) if company_slug else ""
        if c_slug and (question_key, c_slug) in self._entries:
            return self._entries[(question_key, c_slug)]
        return self._entries.get((question_key, ""))

    def lookup(
        self,
        question: ApplicationQuestion,
        *,
        company: str = "",
        as_of: datetime | None = None,
    ) -> VerifiedQAEntry | None:
        """Fail-closed lookup with company scoping, TTL check, polarity guard, and AI-prohibited guard."""
        c_slug = question.company_slug or (slugify_company(company) if company else "")

        def _eligible(entry: VerifiedQAEntry) -> bool:
            if entry.is_expired(as_of=as_of):
                return False
            if entry.scope == "company_specific" and entry.company_slug != c_slug:
                return False
            if question.forbids_ai_assistance:
                # Only allow an explicitly human-authored answer scoped to this exact company.
                if entry.provenance != "human_authored" or entry.scope != "company_specific":
                    return False
            if not _polarity_compatible(entry, question.question_text):
                return False
            return True

        # 1. Exact intent_key / question_key match (company-specific first, then global).
        key = question.intent_key or question.question_key
        if key:
            if c_slug and (key, c_slug) in self._entries:
                cand = self._entries[(key, c_slug)]
                return cand if _eligible(cand) else None
            if (key, "") in self._entries:
                cand = self._entries[(key, "")]
                return cand if _eligible(cand) else None

        # 2. Normalized canonical question or recorded source_prompts match.
        norm_q = normalize_text(question.question_text)
        exact_matches: list[VerifiedQAEntry] = []
        for entry in self._entries.values():
            if not _eligible(entry):
                continue
            prompts = [entry.canonical_question, *entry.source_prompts]
            if any(normalize_text(p) == norm_q for p in prompts):
                exact_matches.append(entry)
        if exact_matches:
            # Prefer company-specific over global if both match.
            scoped = [e for e in exact_matches if e.scope == "company_specific"]
            chosen = scoped if scoped else exact_matches
            return chosen[0] if len(chosen) == 1 else None

        # 3. Regex pattern match — fail closed if ambiguous (multiple distinct intent_keys match).
        regex_matches: list[VerifiedQAEntry] = []
        for entry in self._entries.values():
            if not _eligible(entry):
                continue
            if any(re.search(pat, question.question_text, re.IGNORECASE) for pat in entry.patterns):
                regex_matches.append(entry)
        if not regex_matches:
            return None
        scoped = [e for e in regex_matches if e.scope == "company_specific"]
        chosen = scoped if scoped else regex_matches
        distinct_keys = {e.intent_key for e in chosen}
        if len(distinct_keys) > 1:
            return None  # Fail closed on ambiguous fuzzy match.
        return chosen[0]

    def record_answer(
        self,
        *,
        question_key: str,
        canonical_question: str,
        answer: str | list[str],
        field_type: FieldType | None = None,
        options: list[str] | None = None,
        category: str | None = None,
        patterns: list[str] | None = None,
        skip_when_question_requires: bool = False,
        skip_reason: str = "",
        skip_category: SkipCategory = "not_qualified",
        disqualifier_on: list[str] | None = None,
        source: str = "user_confirmed",
        provenance: str | None = None,
        scope: ScopeType = "global",
        company_slug: str = "",
        ttl_days: int | None = None,
        expires_at: str = "",
        source_prompts: list[str] | None = None,
    ) -> VerifiedQAEntry:
        ft, opts = infer_field_type(canonical_question, options=options, field_type=field_type)
        if isinstance(answer, list):
            if ft != "multi_select":
                raise ValueError(f"List answer only supported for multi_select, got '{ft}' for '{question_key}'.")
            cleaned_items = [str(x).strip() for x in answer if str(x).strip()]
            if not cleaned_items:
                raise ValueError(f"Empty multi_select answer for question '{question_key}'")
            if opts:
                validated: list[str] = []
                for item in cleaned_items:
                    match = next((o for o in opts if o.lower() == item.lower()), None)
                    if match is None:
                        raise ValueError(
                            f"Answer '{item}' for '{question_key}' is not in allowed options {opts}."
                        )
                    validated.append(match)
                cleaned_items = validated
            clean_answer = ", ".join(cleaned_items)
        else:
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
                        f"Question '{question_key}' is a yes/no dropdown; "
                        f"answer must be 'Yes' or 'No', got '{answer}'."
                    )
            elif ft == "select" and opts:
                match = next((o for o in opts if o.lower() == clean_answer.lower()), None)
                if match is None:
                    raise ValueError(
                        f"Answer '{answer}' for '{question_key}' is not in allowed dropdown options {opts}."
                    )
                clean_answer = match
            elif ft == "multi_select" and opts:
                parts = [p.strip() for p in clean_answer.split(",") if p.strip()]
                validated = []
                for part in parts:
                    match = next((o for o in opts if o.lower() == part.lower()), None)
                    if match is None:
                        raise ValueError(
                            f"Answer '{part}' for '{question_key}' is not in allowed options {opts}."
                        )
                    validated.append(match)
                clean_answer = ", ".join(validated)

        c_slug = slugify_company(company_slug) if (scope == "company_specific" and company_slug) else ""
        sid = (question_key, c_slug)
        existing = self._entries.get(sid)
        merged_patterns = list(dict.fromkeys((existing.patterns if existing else []) + list(patterns or [])))
        merged_prompts = list(
            dict.fromkeys(
                (existing.source_prompts if existing else [])
                + [canonical_question.strip()]
                + [str(p).strip() for p in (source_prompts or []) if str(p).strip()]
            )
        )
        entry = VerifiedQAEntry(
            question_key=question_key,
            intent_key=question_key,
            canonical_question=canonical_question.strip(),
            category=infer_category(canonical_question, category or (existing.category if existing else None)),
            field_type=ft,
            options=opts,
            answer=clean_answer,
            patterns=merged_patterns,
            skip_when_question_requires=skip_when_question_requires,
            skip_reason=skip_reason.strip(),
            skip_category=skip_category,
            disqualifier_on=list(disqualifier_on or (existing.disqualifier_on if existing else [])),
            verified_at=_utc_now(),
            source=source,
            provenance=provenance or source,
            scope=scope,
            company_slug=c_slug,
            ttl_days=ttl_days if ttl_days is not None else (existing.ttl_days if existing else None),
            expires_at=expires_at or (existing.expires_at if existing else ""),
            source_prompts=merged_prompts,
        )
        self._entries[sid] = entry
        return entry


def diff_autofill_submission(
    expected_answers: dict[str, str],
    observed_form_values: dict[str, str],
) -> list[dict[str, str]]:
    """Pre-submit autofill scrub helper: return any field where browser state drifted from verified truth."""
    drifts: list[dict[str, str]] = []
    for field_label, expected in expected_answers.items():
        observed = str(observed_form_values.get(field_label, "")).strip()
        if normalize_text(observed) != normalize_text(expected):
            drifts.append(
                {
                    "field": field_label,
                    "expected": expected,
                    "observed": observed,
                }
            )
    return drifts


def check_listing_liveness(
    url: str,
    fetcher: Callable[[str], tuple[int, str]] | None = None,
) -> tuple[bool, str]:
    """Check whether a paused job listing is still open before resuming it."""
    if not url:
        return True, "no_url"
    if fetcher is None:
        return True, "unchecked"
    status_code, body = fetcher(url)
    if status_code in (404, 410):
        return False, f"http_{status_code}"
    closed_re = re.compile(
        r"no\s+longer\s+accepting\s+applications|position\s+has\s+been\s+filled|"
        r"job\s+(?:not\s+found|is\s+closed|has\s+expired)",
        re.IGNORECASE,
    )
    if closed_re.search(body or ""):
        return False, "listing_closed"
    return True, f"http_{status_code}"


def evaluate_batch(
    store: VerifiedQAStore,
    applications: list[dict[str, Any]],
    *,
    as_of: datetime | None = None,
    liveness_fetcher: Callable[[str], tuple[int, str]] | None = None,
) -> BatchEvaluationResult:
    """Evaluate every application in a batch without blocking or guessing."""
    evaluations: list[RoleQuestionEvaluation] = []
    missing_index: dict[str, dict[str, Any]] = {}
    scout_exclusion_map: dict[str, dict[str, Any]] = {}

    for app in applications:
        job_id = str(app["job_id"])
        company = str(app.get("company", ""))
        title = str(app.get("title", ""))
        url = str(app.get("url", ""))
        raw_questions = app.get("questions", [])

        # Optional liveness check before resuming paused roles.
        if liveness_fetcher is not None and url:
            is_live, live_reason = check_listing_liveness(url, fetcher=liveness_fetcher)
            if not is_live:
                evaluations.append(
                    RoleQuestionEvaluation(
                        job_id=job_id,
                        company=company,
                        title=title,
                        status="Closed",
                        skip_reasons=[f"Listing closed ({live_reason})"],
                    )
                )
                continue

        resolved: dict[str, str] = {}
        missing: list[dict[str, Any]] = []
        skip_reasons: list[str] = []
        skip_categories: set[str] = set()
        snapshot: list[dict[str, Any]] = []
        has_human_essay = False

        for raw_q in raw_questions:
            q = (
                raw_q
                if isinstance(raw_q, ApplicationQuestion)
                else ApplicationQuestion.from_dict(raw_q, company=company)
            )
            if not q.required:
                continue

            entry = store.lookup(q, company=company, as_of=as_of)
            if entry is not None:
                if entry.triggers_skip():
                    reason = entry.skip_reason or f"Disqualified by verified rule: {entry.intent_key}"
                    skip_reasons.append(reason)
                    skip_categories.add(entry.skip_category)
                    ex = scout_exclusion_map.setdefault(
                        entry.intent_key,
                        {
                            "question_key": entry.intent_key,
                            "intent_key": entry.intent_key,
                            "category": entry.category,
                            "skip_category": entry.skip_category,
                            "reason": reason,
                            "affected_job_ids": [],
                        },
                    )
                    if job_id not in ex["affected_job_ids"]:
                        ex["affected_job_ids"].append(job_id)
                else:
                    resolved[q.question_text] = entry.answer
                    if q.forbids_ai_assistance or entry.category == "essay_fit":
                        has_human_essay = True
                    snapshot.append(
                        {
                            "intent_key": entry.intent_key,
                            "question_text": q.question_text,
                            "answer": entry.answer,
                            "scope": entry.scope,
                            "company_slug": entry.company_slug,
                            "provenance": entry.provenance,
                            "verified_at": entry.verified_at,
                            "forbids_ai_assistance": q.forbids_ai_assistance,
                        }
                    )
                continue

            ft, opts = infer_field_type(q.question_text, options=q.options, field_type=q.field_type)
            base_key = q.intent_key or q.question_key or slugify_question(q.question_text)
            is_scoped = q.scope == "company_specific" or q.forbids_ai_assistance
            c_slug = q.company_slug or (slugify_company(company) if is_scoped else "")
            bucket_key = f"{base_key}__{c_slug}" if c_slug else base_key
            cat = infer_category(q.question_text, q.category)
            effective_scope: ScopeType = (
                "company_specific" if (q.scope == "company_specific" or q.forbids_ai_assistance) else "global"
            )
            item = {
                "question_key": base_key,
                "intent_key": base_key,
                "question_text": q.question_text,
                "category": cat,
                "field_type": ft,
                "ui_control": ui_control_for(ft),
                "options": opts,
                "scope": effective_scope,
                "company_slug": c_slug,
                "forbids_ai_assistance": q.forbids_ai_assistance,
            }
            missing.append(item)

            bucket = missing_index.setdefault(
                bucket_key,
                {
                    "question_key": base_key,
                    "intent_key": base_key,
                    "prompt": q.question_text,
                    "verbatim_examples": [],
                    "category": cat,
                    "field_type": ft,
                    "ui_control": ui_control_for(ft),
                    "options": opts,
                    "scope": effective_scope,
                    "company_slug": c_slug,
                    "forbids_ai_assistance": q.forbids_ai_assistance,
                    "unblocks_job_ids": [],
                },
            )
            if q.question_text not in bucket["verbatim_examples"]:
                bucket["verbatim_examples"].append(q.question_text)
            if job_id not in bucket["unblocks_job_ids"]:
                bucket["unblocks_job_ids"].append(job_id)

        if skip_reasons:
            if "not_qualified" in skip_categories:
                status: RoleStatus = "Skipped_Not_Qualified"
            else:
                status = "Skipped_User_Preference"
        elif missing:
            status = "Paused_Needs_Input"
        elif has_human_essay:
            status = "Ready_With_Essays"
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
                submitted_qa_snapshot=snapshot,
            )
        )

    questionnaire = []
    for item in missing_index.values():
        item["unblocks_count"] = len(item["unblocks_job_ids"])
        questionnaire.append(item)
    questionnaire.sort(key=lambda x: (-x["unblocks_count"], x["category"], x["question_key"]))

    counts = {
        "Ready_To_Submit": sum(1 for r in evaluations if r.status == "Ready_To_Submit"),
        "Ready_With_Essays": sum(1 for r in evaluations if r.status == "Ready_With_Essays"),
        "Paused_Needs_Input": sum(1 for r in evaluations if r.status == "Paused_Needs_Input"),
        "Skipped_Not_Qualified": sum(1 for r in evaluations if r.status == "Skipped_Not_Qualified"),
        "Skipped_User_Preference": sum(1 for r in evaluations if r.status == "Skipped_User_Preference"),
        "Closed": sum(1 for r in evaluations if r.status == "Closed"),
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
    *,
    as_of: datetime | None = None,
) -> BatchEvaluationResult:
    """Persist user answers to the verified store and reclassify paused roles."""
    for ans in answers:
        q_text = str(ans.get("canonical_question") or ans.get("prompt") or ans.get("intent_key") or ans["question_key"])
        q_key = str(ans.get("intent_key") or ans.get("question_key") or slugify_question(q_text))
        scope_raw = str(ans.get("scope", "global")).strip().lower()
        scope: ScopeType = "company_specific" if scope_raw == "company_specific" else "global"
        skip_cat_raw = str(ans.get("skip_category", "not_qualified")).strip().lower()
        skip_cat: SkipCategory = "user_preference" if skip_cat_raw == "user_preference" else "not_qualified"
        store.record_answer(
            question_key=q_key,
            canonical_question=q_text,
            answer=ans["answer"],
            field_type=ans.get("field_type"),
            options=ans.get("options"),
            category=ans.get("category"),
            patterns=ans.get("patterns"),
            skip_when_question_requires=bool(ans.get("skip_when_question_requires", False)),
            skip_reason=str(ans.get("skip_reason", "")),
            skip_category=skip_cat,
            disqualifier_on=ans.get("disqualifier_on"),
            source=str(ans.get("source", "user_confirmed")),
            provenance=ans.get("provenance"),
            scope=scope,
            company_slug=str(ans.get("company_slug", "")),
            ttl_days=ans.get("ttl_days"),
            expires_at=str(ans.get("expires_at", "")),
            source_prompts=ans.get("source_prompts"),
        )
    return evaluate_batch(store, applications, as_of=as_of)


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
        scope_str = f" | Scope: {q['scope']} ({q['company_slug']})" if q.get("company_slug") else ""
        ai_str = " | HUMAN-ONLY (AI prohibited)" if q.get("forbids_ai_assistance") else ""
        jobs_str = ", ".join(q["unblocks_job_ids"])
        lines.append(
            f"{idx}. **{q['prompt']}** (`{q['question_key']}` · `{q['field_type']}` / `{control}`"
            f"{opts_str}{scope_str}{ai_str})"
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
        ".badge{display:inline-block;background:#fef2f2;color:#b91c1c;font-size:.75rem;"
        "padding:.15rem .45rem;border-radius:4px;margin-left:.4rem;font-weight:600;}"
        "select,input,textarea{padding:.45rem .6rem;font-size:1rem;border:1px solid #cbd5e1;"
        "border-radius:6px;min-width:220px;}"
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
        scope_note = f" · Company: {q['company_slug']}" if q.get("company_slug") else ""
        meta = html.escape(f"Category: {q['category']}{scope_note} · Unblocks {q['unblocks_count']} role(s): {jobs}")
        badge = "<span class=\"badge\">HUMAN ONLY — NO AI</span>" if q.get("forbids_ai_assistance") else ""
        parts.append(f"<div class=\"q\" data-question-key=\"{key}\">")
        parts.append(f"<label for=\"q-{key}\">{prompt}{badge}</label>")
        parts.append(f"<div class=\"meta\">{meta}</div>")
        if q["field_type"] in ("yes_no", "select") and q.get("options"):
            parts.append(f"<select id=\"q-{key}\" name=\"{key}\" required>")
            parts.append("<option value=\"\" disabled selected>Select an answer...</option>")
            for opt in q["options"]:
                esc = html.escape(opt)
                parts.append(f"<option value=\"{esc}\">{esc}</option>")
            parts.append("</select>")
        elif q["field_type"] == "multi_select" and q.get("options"):
            parts.append(f"<select id=\"q-{key}\" name=\"{key}\" multiple required>")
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
