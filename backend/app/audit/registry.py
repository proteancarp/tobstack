"""Audit rule interface and registry.

Rules live in modules named ``rules_*.py`` inside this package. Each module
registers its rules at import time with ``@register_rule`` (or
``register_rule(instance)``); the registry imports every ``rules_*`` module
on first use, so adding a rule module never requires editing core code.

A rule evaluates one query and returns a list of ``RuleResult`` objects. An
empty list means the rule does not match (NoMatch). Each result is a Match
(with the matched query part and a reason), or Inconclusive (with a reason).
"""

from __future__ import annotations

import importlib
import pkgutil
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum
from typing import Protocol, runtime_checkable

from sqlglot import exp

from .scope import QueryAnalysis

MAX_FRAGMENT_CHARS = 300


class AuditRuleId(str, Enum):
    R1_FAN_OUT = "R1"
    R2_MISSING_REFUND_STATUS = "R2"
    R3_MISSING_ORDER_STATUS = "R3"
    R4_NULL_SENSITIVE_AGG = "R4"
    R5_INNER_JOIN_DROPS_ORDERLESS = "R5"


class RuleStatus(str, Enum):
    MATCH = "match"
    INCONCLUSIVE = "inconclusive"


@dataclass(frozen=True)
class RuleResult:
    rule_id: str
    status: RuleStatus
    reason: str
    matched_part: str = ""


def match(rule_id: AuditRuleId | str, matched_part: str, reason: str) -> RuleResult:
    return RuleResult(_rid(rule_id), RuleStatus.MATCH, reason, matched_part)


def inconclusive(rule_id: AuditRuleId | str, reason: str, matched_part: str = "") -> RuleResult:
    return RuleResult(_rid(rule_id), RuleStatus.INCONCLUSIVE, reason, matched_part)


def _rid(rule_id: AuditRuleId | str) -> str:
    return rule_id.value if isinstance(rule_id, AuditRuleId) else str(rule_id)


def fragment(node: exp.Expression) -> str:
    """Deterministic, bounded SQL text of a query part for Audit_Finding.matched_part."""
    text = node.sql(dialect="postgres")
    if len(text) > MAX_FRAGMENT_CHARS:
        text = text[: MAX_FRAGMENT_CHARS - 3] + "..."
    return text


@dataclass(frozen=True)
class AuditContext:
    ast: exp.Expression
    analysis: QueryAnalysis


@runtime_checkable
class AuditRule(Protocol):
    rule_id: str

    def evaluate(self, ctx: AuditContext) -> Sequence[RuleResult]:
        """Return no results for NoMatch, otherwise Match / Inconclusive results."""
        ...


_RULES: dict[str, AuditRule] = {}
_loaded = False


def register_rule(rule):
    """Register a rule instance or class (usable as a decorator on a class)."""
    instance = rule() if isinstance(rule, type) else rule
    if not isinstance(instance, AuditRule):
        raise TypeError("rule must define rule_id and evaluate(ctx)")
    _RULES[_rid(instance.rule_id)] = instance
    return rule


def load_rule_modules() -> None:
    """Import every ``rules_*`` module in this package once."""
    global _loaded
    if _loaded:
        return
    _loaded = True
    package = importlib.import_module(__package__)
    for info in sorted(pkgutil.iter_modules(package.__path__), key=lambda i: i.name):
        if info.name.startswith("rules_"):
            importlib.import_module(f"{__package__}.{info.name}")


def get_rules() -> list[AuditRule]:
    """Registered rules in stable rule-id order."""
    load_rule_modules()
    return [_RULES[k] for k in sorted(_RULES)]


@contextmanager
def override_rules(rules: Sequence[AuditRule]) -> Iterator[None]:
    """Temporarily replace the registry contents (for tests)."""
    load_rule_modules()
    saved = dict(_RULES)
    _RULES.clear()
    for r in rules:
        _RULES[_rid(r.rule_id)] = r
    try:
        yield
    finally:
        _RULES.clear()
        _RULES.update(saved)
