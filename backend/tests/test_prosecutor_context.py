import ast
import asyncio
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from app.config import Settings
from app.execution.repository import StoredExecutionRecord
from app.prosecutor.adapter import AdapterError, get_adapter
from app.prosecutor.context import MAX_SAMPLE_ROWS, build_context
from app.prosecutor.fake import FakeAdapter
from app.reasoning.models import ReasoningNode, ValidationError

SESSION = uuid4()
PKG = Path(__file__).resolve().parents[1] / "app" / "prosecutor"
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def node(node_type="hypothesis"):
    return ReasoningNode(uuid4(), SESSION, node_type, "claim", "why", "High", "Open",
                         datetime.now(UTC))


def rec(n_rows=3, findings=None, query="SELECT 1"):
    rows = [[i, f"v{i}"] for i in range(n_rows)]
    return StoredExecutionRecord(
        id=uuid4(), session_id=SESSION, context="investigation", query_text=query,
        submitted_at=datetime.now(UTC), outcome="success", duration_ms=1,
        row_count=n_rows, truncated=False, total_row_count=n_rows, error_message=None,
        columns=["a", "b"], rows=rows, audit_outcome="Findings" if findings else "No_Findings",
        audit_unsupported_reason=None, audit_findings=findings or [], audit_inconclusive=["R2"],
        retry_after_s=None)


def test_sample_rows_capped_at_ten():
    ctx = build_context(node(), [rec(11), rec(500)])
    assert MAX_SAMPLE_ROWS == 10
    for e in ctx.to_payload()["executions"]:
        assert len(e["result_summary"]["sample_rows"]) == 10
    assert ctx.executions[0].row_count == 11


def test_only_linked_records_and_duplicates_collapsed():
    a, b = rec(query="SELECT 'linked'"), rec(query="SELECT 'other'")
    ctx = build_context(node(), [a, a])
    payload = json.dumps(ctx.to_payload())
    assert len(ctx.executions) == 1
    assert "linked" in payload and "other" not in payload
    assert b.id not in {i for _k, i in ctx.ref_map.values()}


def test_no_session_id_or_uuids_in_payload_and_refs_map_back():
    f = [{"rule_id": "R1", "matched_part": "JOIN", "reason": "fan-out"}]
    r = rec(findings=f)
    n = node()
    ctx = build_context(n, [r])
    text = json.dumps(ctx.to_payload())
    assert not UUID_RE.search(text)
    assert str(SESSION) not in text
    assert ctx.known_refs() == {"H1": "hypothesis", "E1": "execution_record",
                                "F1": "audit_finding"}
    assert ctx.ref_map["E1"] == ("execution_record", r.id)
    assert ctx.ref_map["H1"] == ("hypothesis", n.id)
    assert ctx.audit_findings[0].rule_id == "R1"


def test_status_change_node_rejected():
    with pytest.raises(ValidationError):
        build_context(node("status_change"), [])


def test_prosecutor_package_never_imports_case_modules():
    for path in PKG.glob("*.py"):
        for n in ast.walk(ast.parse(path.read_text())):
            names = []
            if isinstance(n, ast.Import):
                names = [a.name for a in n.names]
            elif isinstance(n, ast.ImportFrom):
                names = [n.module or ""]
                names += [f"{n.module}.{a.name}" for a in n.names]
            for name in names:
                assert not name.startswith("app.case"), (path.name, name)
                assert "reveal" not in name and "reference" not in name, (path.name, name)


def test_get_adapter_none_when_flag_off():
    urls = dict(db_url_app="postgresql://x/x", db_url_learner_ro="postgresql://x/x",
                db_url_reference_ro="postgresql://x/x")
    assert Settings(**urls).ai_prosecutor_enabled is False  # default off
    assert get_adapter(Settings(**urls)) is None


def test_fake_adapter_spy_script_error_and_delay():
    ctx = build_context(node(), [rec()])
    fa = FakeAdapter(["one", {"k": 1}, AdapterError("boom")])

    async def run():
        assert await fa.generate(ctx, 15) == "one"
        assert await fa.generate(ctx, 15) == {"k": 1}
        with pytest.raises(AdapterError):
            await fa.generate(ctx, 15)
        slow = FakeAdapter(["x"], delay_s=1)
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(slow.generate(ctx, 0.05), 0.05)

    asyncio.run(run())
    assert fa.call_count == 3 and fa.calls[0].timeout_s == 15
