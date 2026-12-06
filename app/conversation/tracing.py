"""Local JSONL tool traces. Never log raw prompts, results or error messages."""

import json
import re
import sys
from collections.abc import Collection
from datetime import datetime, timezone
from time import perf_counter
from typing import Any, TextIO
from uuid import UUID

from langchain_core.callbacks import AsyncCallbackHandler


_SOURCE_TYPES = {"order", "logistics", "case", "plan", "policy"}
_DEMO_ORDER = re.compile(r"DEMO-(NORMAL|STALLED|RECOVERED|INJECTION)-001")


def _safe_id(value: Any, *, policy: bool = False) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return str(UUID(value))
    except ValueError:
        if policy and re.fullmatch(r"[A-Z0-9_-]{1,80}", value):
            return value
    return None


def _safe_inputs(inputs: Any) -> dict:
    if not isinstance(inputs, dict):
        return {}
    result = {}
    order_no = inputs.get("order_no")
    if isinstance(order_no, str):
        # Only the four public seed identifiers are kept verbatim.
        if _DEMO_ORDER.fullmatch(order_no):
            result["order_no"] = order_no
        elif re.fullmatch(r"[A-Za-z0-9_-]{5,50}", order_no):
            result["order_no"] = "****" + order_no[-4:]
        else:
            result["order_no"] = "[redacted]"
    for field in ("order_id", "case_id"):
        value = _safe_id(inputs.get(field))
        if value is not None:
            result[field] = value
    return result


def _payload(output: Any) -> dict | None:
    content = getattr(output, "content", output)
    if isinstance(content, list):
        content = "".join(
            block.get("text", "") for block in content
            if isinstance(block, dict) and isinstance(block.get("text"), str)
        )
    if isinstance(content, str):
        if len(content) > 65536:
            return None
        try:
            content = json.loads(content)
        except json.JSONDecodeError:
            return None
    return content if isinstance(content, dict) else None


class ToolTraceHandler(AsyncCallbackHandler):
    def __init__(
        self,
        *,
        stream: TextIO | None = None,
        tool_names: Collection[str] = ("get_order",),
    ):
        self.stream = stream
        self.tool_names = frozenset(tool_names)
        self._started: dict[UUID, tuple[str, float]] = {}

    def _emit(self, event: str, run_id: UUID, **fields: Any) -> None:
        record = {
            "event": event,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "run_id": str(run_id),
            **fields,
        }
        print(
            json.dumps(record, ensure_ascii=False),
            file=self.stream if self.stream is not None else sys.stderr,
            flush=True,
        )

    async def on_tool_start(
        self, serialized, input_str, *, run_id, parent_run_id=None, inputs=None, **kwargs,
    ):
        name = (serialized or {}).get("name")
        if name not in self.tool_names:
            return
        self._started[run_id] = (name, perf_counter())
        if inputs is None:
            inputs = _payload(input_str)
        self._emit(
            "tool_start", run_id, tool=name,
            parent_run_id=str(parent_run_id) if parent_run_id else None,
            arguments=_safe_inputs(inputs),
        )

    async def on_tool_end(self, output, *, run_id, **kwargs):
        entry = self._started.pop(run_id, None)
        if entry is None:
            return
        name, started_at = entry
        payload = _payload(output)
        if getattr(output, "status", None) == "error":
            status = "error"
        elif payload is None:
            status = "unknown"
        elif payload.get("isError") is True or payload.get("error"):
            status = "error"
        elif payload.get("found") is False:
            status = "not_found"
        else:
            status = "success"

        sources = []
        if payload is not None and status == "success":
            candidates = payload.get("sources", [])
            for source in candidates[:20] if isinstance(candidates, list) else []:
                if not isinstance(source, dict):
                    continue
                source_type = source.get("type")
                if not isinstance(source_type, str) or source_type not in _SOURCE_TYPES:
                    continue
                source_id = _safe_id(source.get("id"), policy=source["type"] == "policy")
                if source_id is not None:
                    sources.append({"type": source["type"], "id": source_id})

        self._emit(
            "tool_end", run_id, tool=name, status=status,
            elapsed_ms=round(max(0, perf_counter() - started_at) * 1000, 2),
            sources=sources,
        )

    async def on_tool_error(self, error, *, run_id, **kwargs):
        entry = self._started.pop(run_id, None)
        if entry is None:
            return
        name, started_at = entry
        self._emit(
            "tool_error", run_id, tool=name, status="error",
            elapsed_ms=round(max(0, perf_counter() - started_at) * 1000, 2),
            error_type=type(error).__name__,
        )
