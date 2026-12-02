"""Challenge orchestration (design.md, Prosecutor; Requirements 8.1, 8.10 to 8.17, 8.20, 8.21).

Interface for the API layer (task 14.4):

    orchestrator = ChallengeOrchestrator(
        pool=app_pool,                      # lab_app pool
        settings=settings,                  # reads settings.ai_prosecutor_enabled
        adapter=get_adapter(settings),      # None when the flag is off / no provider selected
        forbidden_figures=frozenset({reconciliation, discrepancy}),
    )
    challenge = await orchestrator.challenge(session_id, node_id)

`forbidden_figures` holds the integer Minor_Units values the AI output must never contain. The
API layer builds it once from the startup reference cache (app.case.*) and injects it, because
this package must never import app.case.* and never receives the values in a context. The
figures are used only by the output validator's backstop check; they are never sent anywhere.

Flow: load the node, its linked Execution_Records and the graph (session-scoped; another
session's node and a nonexistent node both raise NotFoundError; a status-change node raises
ValidationError) → build the ProsecutorContext → gate (flag off → `flag_off`; consent not
granted → `no_consent`; no adapter → `no_provider`; in each case the adapter is NOT called)
→ `adapter.generate(context, 15)` bounded by asyncio.wait_for (→ `timeout`; any adapter
exception → `provider_error`) → validate (→ `validation_failed:<check>`) → persist one
app.challenges row with source 'ai' or 'scripted', fallback_reason, kind, text and evidence refs
(opaque ref plus the server-side id). A challenge is always returned. Nothing here writes
assistance records, so a challenge never counts as a Hint (8.21).
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any
from uuid import UUID

from app.consent.service import ConsentService
from app.execution.repository import StoredExecutionRecord, get_execution_record
from app.prosecutor.adapter import AIAdapter
from app.prosecutor.context import ProsecutorContext, build_context
from app.prosecutor.fallback import ScriptedChallenge, pick_fallback
from app.prosecutor.repository import ChallengeRepository, StoredChallenge
from app.prosecutor.validation import ChallengeResponse, Rejection, validate_challenge
from app.reasoning.models import derive_current_status
from app.reasoning.repository import ReasoningRepository

log = logging.getLogger(__name__)

AI_TIMEOUT_S = 15.0


def _stored_refs(context: ProsecutorContext, refs: list[tuple[str, str]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for kind, ref in refs:
        mapped = context.ref_map.get(ref)
        if mapped is None:
            continue
        out.append({"type": kind, "ref": ref, "id": str(mapped[1])})
    return out


class ChallengeOrchestrator:
    def __init__(self, pool, settings, adapter: AIAdapter | None,
                 forbidden_figures: frozenset[int] = frozenset(),
                 consent: ConsentService | None = None,
                 timeout_s: float = AI_TIMEOUT_S) -> None:
        self._pool = pool
        self._settings = settings
        self._adapter = adapter
        self._forbidden = frozenset(int(f) for f in forbidden_figures)
        self._consent = consent or ConsentService(pool)
        self._timeout_s = timeout_s

    async def _load(self, session_id: UUID, node_id: UUID
                    ) -> tuple[ProsecutorContext, str | None]:
        async with self._pool.connection() as conn:
            repo = ReasoningRepository(conn, session_id)
            node = repo.require(await repo.get_node(node_id))
            records: list[StoredExecutionRecord] = []
            for link in await repo.list_evidence_links(node_id):
                rec = await get_execution_record(conn, session_id, link.execution_record_id)
                if rec is not None:
                    records.append(rec)
            nodes, edges = await repo.list_nodes(), await repo.list_edges()
        context = build_context(node, records)   # rejects non-hypothesis nodes
        return context, derive_current_status(node_id, nodes, edges)

    async def _gate(self, session_id: UUID) -> str | None:
        """Reason the AI must not be called, or None when it may be."""
        if not self._settings.ai_prosecutor_enabled:
            return "flag_off"
        if not (await self._consent.current_state(session_id)).granted:
            return "no_consent"
        if self._adapter is None:
            return "no_provider"
        return None

    async def _try_ai(self, context: ProsecutorContext
                      ) -> tuple[ChallengeResponse | None, str | None]:
        assert self._adapter is not None
        try:
            raw = await asyncio.wait_for(self._adapter.generate(context, self._timeout_s),
                                         self._timeout_s)
        except (asyncio.TimeoutError, TimeoutError):
            return None, "timeout"
        except Exception:  # noqa: BLE001 - any provider failure falls back (8.15)
            log.warning("prosecutor provider error")
            return None, "provider_error"
        checked = validate_challenge(raw, context, self._forbidden)
        if isinstance(checked, Rejection):
            return None, f"validation_failed:{checked.check}"
        return checked, None

    async def challenge(self, session_id: UUID, node_id: UUID) -> StoredChallenge:
        context, status = await self._load(session_id, node_id)
        reason = await self._gate(session_id)
        response: ChallengeResponse | None = None
        if reason is None:
            response, reason = await self._try_ai(context)

        if response is not None:
            source, kind, text = "ai", response.challenge_kind, response.question.strip()
            refs = _stored_refs(context, [(r.type, r.id) for r in response.evidence_refs])
        else:
            scripted: ScriptedChallenge = pick_fallback(context, status)
            known = context.known_refs()
            source, kind, text = "scripted", scripted.challenge_kind, scripted.text
            refs = _stored_refs(context, [(known[r], r) for r in scripted.refs if r in known])

        async with self._pool.connection() as conn, conn.transaction():
            stored = await ChallengeRepository(conn, session_id).insert(
                node_id, source, reason if source == "scripted" else None, kind, text, refs)
        log.info("prosecutor challenge source=%s reason=%s kind=%s", source, reason, kind)
        return stored
