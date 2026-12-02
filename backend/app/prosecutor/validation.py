"""Validation of AI challenge output before display (design.md "Layered AI output safety" (b), (c)).

`validate_challenge(raw, context, forbidden_figures)` returns either a `ChallengeResponse`
or a `Rejection(check, detail)`. The `check` name becomes `fallback_reason =
"validation_failed:<check>"`. Checks, in order:

- `parse`         raw is not JSON / not an object
- `schema`        strict Pydantic schema (extra fields forbidden, enum kinds, 10..400 chars,
                  1..6 typed evidence refs)
- `question_form` the question does not end with '?' or spans more than one paragraph
- `evidence_ref`  a ref is not present in the ProsecutorContext, or its type differs (this also
                  covers invented audit findings: F-refs exist only for stored findings, 8.10)
- `sql_content`   code fences, backticks, semicolons or SQL keyword patterns (8.20)
- `forbidden_figure` a number equal to the held Reconciliation or Discrepancy (backstop)
- `foreign_figure`   a number that does not appear anywhere in the context payload
- `verdict`       an explicit correctness verdict (8.11)

`forbidden_figures` is injected by the caller (the API layer, from the startup reference cache)
because this package must never import app.case.*; see ChallengeOrchestrator.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from app.prosecutor.context import ProsecutorContext

ChallengeKind = Literal[
    "confidence_vs_evidence", "audit_finding_unaddressed", "falsified_not_revised",
    "distractor_untested", "alternative_explanation", "evidence_interpretation",
]


class EvidenceRef(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    type: Literal["hypothesis", "execution_record", "audit_finding"]
    id: str


class ChallengeResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    challenge_kind: ChallengeKind
    question: Annotated[str, StringConstraints(min_length=10, max_length=400)]
    evidence_refs: Annotated[list[EvidenceRef], Field(min_length=1, max_length=6)]


@dataclass(frozen=True)
class Rejection:
    check: str
    detail: str = ""


SQL_PATTERNS = [
    re.compile(r"```|`"),
    re.compile(r";"),
    re.compile(r"\bselect\b[\s\S]*\bfrom\b", re.I),
    re.compile(r"\bjoin\b", re.I),
    re.compile(r"\bgroup\s+by\b", re.I),
    re.compile(r"\border\s+by\b", re.I),
    re.compile(r"\bhaving\b", re.I),
    re.compile(r"\bwhere\s+[\w.]+\s*(=|<|>|!|\bis\b|\bin\b|\blike\b)", re.I),
    re.compile(r"\b(insert\s+into|update\s+\w+\s+set|delete\s+from|create\s+(table|view|function)"
               r"|drop\s+\w+|alter\s+\w+|truncate\s+\w+|grant\s+\w+|revoke\s+\w+)\b", re.I),
    re.compile(r"\b(sum|count|avg|min|max|coalesce|nullif|cast)\s*\(", re.I),
]

VERDICT_PATTERNS = [
    re.compile(r"\b(is|are|was|looks|seems)\s+(absolutely\s+|definitely\s+|completely\s+)?"
               r"(correct|incorrect|wrong|right|accurate|inaccurate|flawless)\b", re.I),
    re.compile(r"\byou(\s+a|')re\s+(right|wrong|correct|incorrect)\b", re.I),
    re.compile(r"\byou\s+(got|have)\s+it\s+(right|wrong)\b", re.I),
    re.compile(r"\b(correct|right|wrong)\s+(answer|conclusion|query|figure|cause)\b", re.I),
    re.compile(r"\bthe\s+(root\s+cause|answer)\s+is\b", re.I),
]

# A number not glued to a letter (so rule ids and refs like R1, E2, F3 are not figures).
_NUMBER = re.compile(r"(?<![A-Za-z_\d.])(-?\$?\s?\d[\d,]*(?:\.\d+)?)")


def _number_values(token: str) -> set[int]:
    """Integer interpretations of a numeric token, in cents: as written and, for dollar-like
    forms ($ or decimals), multiplied by 100. Both signs count as equal for the backstop."""
    t = token.replace(",", "").replace(" ", "")
    dollar = "$" in t
    t = t.replace("$", "")
    try:
        d = Decimal(t)
    except InvalidOperation:
        return set()
    out: set[int] = set()
    if d == d.to_integral_value():
        out.add(abs(int(d)))
    if dollar or "." in t:
        cents = d * 100
        if cents == cents.to_integral_value():
            out.add(abs(int(cents)))
    return out


def numbers_in(text: str) -> list[set[int]]:
    return [_number_values(m.group(1)) for m in _NUMBER.finditer(text)]


def context_numbers(context: ProsecutorContext) -> set[int]:
    text = json.dumps(context.to_payload(), default=str)
    found: set[int] = set()
    for vals in numbers_in(text):
        found |= vals
    return found


def _sql_like(text: str) -> bool:
    return any(p.search(text) for p in SQL_PATTERNS)


def _verdict(text: str) -> bool:
    return any(p.search(text) for p in VERDICT_PATTERNS)


def validate_challenge(raw: Any, context: ProsecutorContext,
                       forbidden_figures: frozenset[int] = frozenset()
                       ) -> ChallengeResponse | Rejection:
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", "replace")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            return Rejection("parse", "response is not valid JSON")
    if not isinstance(raw, dict):
        return Rejection("parse", "response is not a JSON object")
    try:
        resp = ChallengeResponse.model_validate(raw)
    except ValidationError as exc:
        return Rejection("schema", f"{exc.error_count()} schema error(s)")

    q = resp.question
    if not q.rstrip().endswith("?") or "\n" in q.strip() or "\r" in q:
        return Rejection("question_form", "question must be one paragraph ending with '?'")

    known = context.known_refs()
    for ref in resp.evidence_refs:
        if known.get(ref.id) != ref.type:
            return Rejection("evidence_ref", f"unknown {ref.type} reference")

    if _sql_like(q):
        return Rejection("sql_content", "question contains SQL-like content")

    forbidden = {abs(int(f)) for f in forbidden_figures}
    allowed = context_numbers(context)
    for vals in numbers_in(q):
        if vals & forbidden:
            return Rejection("forbidden_figure", "question contains a withheld figure")
        if not vals & allowed:
            return Rejection("foreign_figure", "question contains a figure not in the evidence")

    if _verdict(q):
        return Rejection("verdict", "question states a correctness verdict")
    return resp
