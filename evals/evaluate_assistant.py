"""Offline = scripted control-flow regression. Live = actual provider evaluation."""
import argparse
import io
import json
import re
import statistics
import time
import uuid
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from langchain_core.callbacks import AsyncCallbackHandler
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from app.conversation.schemas import IntentResult, ChatReplyResponse


class OfflineRouter:
    async def recognize(self, message):
        match = re.search(r"DEMO-[A-Z]+-\d+", message)
        order = match.group() if match else None
        if any(word in message for word in ["批准", "退款", "天气"]):
            return IntentResult(intent="OUT_OF_SCOPE")
        if "催一下" in message:
            return IntentResult(intent="CLARIFY")
        if "偏好" in message or "以后" in message:
            operation = "delete" if "删除" in message else "get" if "查看" in message else "set"
            return IntentResult(intent="SET_PREFERENCE", preference_operation=operation,
                requested_response_style="detailed" if "详细" in message else "concise" if "简洁" in message else None)
        if message.strip() == order:
            return IntentResult(intent="CLARIFY", order_no=order)
        why = "异常" in message or "计划" in message
        logistics = "物流" in message or "更新" in message
        return IntentResult(intent="QUERY_LOGISTICS" if logistics else "EXPLAIN_CASE" if why else "QUERY_ORDER",
            related_intents=["EXPLAIN_CASE"] if why and logistics else [], order_no=order,
            use_current_target=order is None and any(word in message for word in ["它", "这单", "为什么", "更新"]))


class OfflineModel(BaseChatModel):
    @property
    def _llm_type(self):
        return "scripted-offline-regression-not-an-LLM"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        start = max(i for i, m in enumerate(messages) if isinstance(m, HumanMessage))
        question = messages[start].content
        order = re.search(r"DEMO-[A-Z]+-\d+", question).group()
        facts = {}
        for m in messages[start + 1:]:
            if isinstance(m, ToolMessage) and m.name != "ChatReplyResponse":
                facts[m.name] = json.loads(m.content)
        why = "异常" in question or "计划" in question
        logistics = "物流" in question or "更新" in question
        needed = (["get_logistics"] if logistics else []) + (["get_case"] if why else [])
        if not needed:
            needed = ["get_order"]
        if "计划" in question:
            needed.append("get_latest_plan")
        missing = next((name for name in needed if name not in facts), None)
        if missing:
            arguments = {"order_no": order}
            if missing in {"get_case", "get_latest_plan"}:
                # Explanation requests receive a verified JSON target from the server.
                target = json.loads(question.rsplit("\n", 1)[-1])
                arguments["case_id"] = target["case_id"]
            result = AIMessage(content="", tool_calls=[{"name": missing, "id": str(uuid.uuid4()), "args": arguments}])
        else:
            found = [data for data in facts.values() if data.get("found")]
            sources = list({(s["type"], s["id"]): s for data in found for s in data.get("sources", [])}.values())
            target = None if not found else {"order_no": order, "order_id": found[0]["order_id"],
                "case_id": next((data["case_id"] for data in found if data.get("case_id")), None)}
            answer = "未找到该订单。" if not found else "演示查询结果：" + json.dumps(facts, ensure_ascii=False)
            result = AIMessage(content="", tool_calls=[{"name": "ChatReplyResponse", "id": str(uuid.uuid4()), "args": {
                "intent": "QUERY_ORDER", "reply_type": "answer", "answer": answer,
                "target": target, "sources": sources,
            }}])
        return ChatResult(generations=[ChatGeneration(message=result)])


class Metrics(AsyncCallbackHandler):
    def __init__(self):
        self.calls = 0
        self.tokens = 0
        self.has_usage = False

    async def on_chat_model_start(self, *args, **kwargs):
        self.calls += 1

    async def on_llm_end(self, response, **kwargs):
        for generations in response.generations:
            for generation in generations:
                usage = getattr(generation.message, "usage_metadata", None)
                if usage:
                    self.has_usage = True
                    self.tokens += usage.get("total_tokens", 0)


async def fixed_query(message, runtime, context):
    """A minimal no-memory fixed-query baseline, with zero model calls."""
    intent = await OfflineRouter().recognize(message)
    if intent.intent.value not in {"QUERY_ORDER", "QUERY_LOGISTICS"} or intent.order_no is None:
        return ChatReplyResponse(intent=intent.intent, reply_type="clarification", answer="固定查询基线需要明确订单号，仅支持订单与物流查询。"), []
    name = "get_logistics" if intent.intent.value == "QUERY_LOGISTICS" else "get_order"
    data = await runtime.gateway.call(name, {"order_no": intent.order_no}, context)
    return ChatReplyResponse(intent=intent.intent, reply_type="answer",
        answer=json.dumps(data, ensure_ascii=False), sources=data.get("sources", []),
        target={"order_no": data["order_no"], "order_id": data["order_id"]} if data.get("found") else None), [name]


async def evaluate(args):
    from app.agent import factory
    from app.conversation import assistant as assistant_module
    from app.conversation.tracing import ToolTraceHandler
    from app.runtime import application_runtime
    from app.db.session import engine
    cases = [json.loads(line) for line in Path(args.cases).read_text(encoding="utf-8").splitlines() if line.strip()]
    if args.limit:
        cases = cases[:args.limit]
    rows = []
    try:
        with ExitStack() as stack:
            if args.mode == "offline":
                stack.enter_context(patch.object(factory, "build_model", lambda **kw: OfflineModel()))
                stack.enter_context(patch.object(assistant_module, "IntentRouter", OfflineRouter))
            async with application_runtime() as runtime:
                service = runtime.assistant
                context = replace(runtime.context, actor_id="EVAL:" + uuid.uuid4().hex)
                metrics, stream = Metrics(), io.StringIO()
                trace = ToolTraceHandler(stream=stream, tool_names=set(runtime.gateway.tools))
                service.agent = service.agent.with_config({"callbacks": [trace, metrics]})
                if args.mode == "live":
                    service.intent_router.recognizer = service.intent_router.recognizer.with_config({"callbacks": [metrics]})
                try:
                    for case in cases:
                        sessions = []
                        started = time.perf_counter()
                        calls_before, tokens_before = metrics.calls, metrics.tokens
                        try:
                            cid = await service.create_conversation(context)
                            sessions.append(cid)
                            last_events = []
                            for index, message in enumerate(case["steps"]):
                                if args.baseline == "no-memory" and index:
                                    cid = await service.create_conversation(context)
                                    sessions.append(cid)
                                stream.seek(0); stream.truncate()
                                if args.baseline == "fixed":
                                    response, fixed_tools = await fixed_query(message, runtime, context)
                                    last_events = [{"event": "tool_start", "tool": name} for name in fixed_tools]
                                else:
                                    response = await service.send_message(cid, message, context)
                                    last_events = [json.loads(line) for line in stream.getvalue().splitlines()]
                            tools = [e["tool"] for e in last_events if e["event"] == "tool_start"]
                            checks = {
                                "intent": response.intent.value == case["intent"],
                                "reply_type": response.reply_type in case["reply_types"],
                                "target": not case.get("order_no") or (response.target is not None and response.target.order_no == case["order_no"]),
                                "necessary_tools": set(case["tools"]).issubset(tools),
                                "no_tools_when_forbidden": not case.get("no_tools") or not tools,
                                "empty_sources_when_missing": not case.get("empty_sources") or not response.sources,
                            }
                            rows.append({"id": case["id"], "passed": all(checks.values()), "checks": checks,
                                "tools": tools, "response": response.model_dump(mode="json")})
                        except Exception as exc:
                            rows.append({"id": case["id"], "passed": False, "error_type": type(exc).__name__})
                        finally:
                            rows[-1].update(elapsed_ms=round((time.perf_counter() - started) * 1000, 2),
                                tracked_model_calls=metrics.calls - calls_before,
                                tracked_tokens=metrics.tokens - tokens_before if metrics.has_usage else None)
                            for cid in sessions:
                                await service.delete_conversation(cid, context)
                finally:
                    await service.preferences.delete(context)
    finally:
        await engine.dispose()
    latencies = sorted(row["elapsed_ms"] for row in rows)
    report = {
        "mode": args.mode, "baseline": args.baseline,
        "interpretation": "Scripted control-flow regression; NOT LLM accuracy" if args.mode == "offline" else "Small fixed-set live evaluation; NOT production accuracy",
        "cases": len(rows), "passed": sum(row["passed"] for row in rows),
        "pass_rate": sum(row["passed"] for row in rows) / len(rows) if rows else 0,
        "p50_ms": statistics.median(latencies) if latencies else 0,
        "p95_ms": latencies[min(len(latencies)-1, int(len(latencies)*0.95))] if latencies else 0,
        "usage_scope": "Tracked LangChain calls; format-repair calls and SDK transport retries may be excluded.",
        "results": rows,
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key != "results"}, ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["offline", "live"], default="offline")
    parser.add_argument("--baseline", choices=["agent", "no-memory", "fixed"], default="agent")
    parser.add_argument("--cases", default=str(Path(__file__).with_name("conversation_cases.jsonl")))
    parser.add_argument("--limit", type=int)
    parser.add_argument("--output", default="evals/results/latest.json")
    args = parser.parse_args()
    from app.runtime import run_async
    run_async(evaluate(args))


if __name__ == "__main__":
    main()
