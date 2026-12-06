"""Unified lifecycle and Windows-compatible CLI / HTTP entry point."""
import argparse
import asyncio
import json
import sys
import uuid
from contextlib import asynccontextmanager
from types import SimpleNamespace

from app.conversation.assistant import ConversationAssistant
from app.conversation.context import ChatContext
from app.conversation.memory import memory_resources
from app.conversation.preferences import PreferenceInput
from app.conversation.tracing import ToolTraceHandler
from app.core.clock import FixedClock, SystemClock
from app.core.config import get_settings
from app.db.seed import DEMO_NOW, DEMO_TENANT_ID
from app.db.session import AsyncSessionFactory, engine
from app.integrations.business_gateway import business_gateway


@asynccontextmanager
async def application_runtime(*, trace=False):
    settings = get_settings()
    if settings.app_env not in {"local", "test"}:
        raise RuntimeError("演示身份仅支持 local/test；正式环境需接入身份认证")
    async with memory_resources(settings) as (saver, store):
        async with business_gateway(settings, DEMO_TENANT_ID) as gateway:
            context = ChatContext(tenant_id=DEMO_TENANT_ID, actor_id="DEMO:operator",
                session_factory=AsyncSessionFactory,
                clock=FixedClock(DEMO_NOW) if settings.demo_clock else SystemClock(), gateway=gateway)
            assistant = ConversationAssistant(checkpointer=saver, store=store, strict_evidence=True,
                callbacks=[ToolTraceHandler(tool_names=set(gateway.tools))] if trace else None,
                confirmation_secret=settings.confirmation_secret)
            from app.services.investigation_service import InvestigationService
            async with context.session_factory() as session:
                await InvestigationService(session, context.clock).recover_stale(context.tenant_id)
            yield SimpleNamespace(assistant=assistant, context=context, gateway=gateway)


async def chat(args):
    try:
        async with application_runtime(trace=not args.no_trace) as runtime:
            assistant, context = runtime.assistant, runtime.context
            conversation = args.conversation or await assistant.create_conversation(context)
            await assistant.read_state(conversation, context)
            print("会话 ID：", conversation, file=sys.stderr)
            if args.message:
                response = await assistant.send_message(conversation, args.message, context)
                print(response.model_dump_json(indent=2))
                return
            print("命令：/new、/resume UUID、/delete、/prefs、/style concise|detailed、/forget-style、/confirm、/quit")
            last = None
            while True:
                try:
                    message = (await asyncio.to_thread(input, "> ")).strip()
                except (EOFError, KeyboardInterrupt):
                    break
                if not message:
                    continue
                if message == "/quit":
                    break
                try:
                    if message == "/new":
                        conversation = await assistant.create_conversation(context)
                        last = None
                        print("新会话：", conversation)
                    elif message.startswith("/resume "):
                        candidate = uuid.UUID(message.split(maxsplit=1)[1])
                        state = await assistant.read_state(candidate, context)
                        conversation, last = candidate, None
                        print("已恢复：", conversation, "当前订单：", state.get("active_order_no"))
                    elif message == "/delete":
                        await assistant.delete_conversation(conversation, context)
                        conversation = await assistant.create_conversation(context)
                        last = None
                        print("已删除原会话，新会话：", conversation)
                    elif message == "/prefs":
                        print(await assistant.preferences.get(context))
                    elif message.startswith("/style "):
                        print(await assistant.preferences.set(context, PreferenceInput(response_style=message.split(maxsplit=1)[1])))
                    elif message == "/forget-style":
                        await assistant.preferences.delete(context)
                        print("已删除表达偏好")
                    elif message == "/confirm":
                        if last is None or not last.requires_confirmation:
                            print("没有待确认的调查请求")
                            continue
                        result = await assistant.confirm_investigation(conversation, last.target.case_id, last.confirmation_token, context)
                        last = None
                        print(json.dumps(result, ensure_ascii=False, indent=2))
                    else:
                        last = await assistant.send_message(conversation, message, context)
                        print(last.model_dump_json(indent=2))
                except Exception as exc:
                    print("请求失败：" + type(exc).__name__ + "；请检查配置或重试。", file=sys.stderr)
    finally:
        await engine.dispose()


def run_async(coroutine):
    if sys.platform == "win32":
        import winloop
        return winloop.run(coroutine)
    return asyncio.run(coroutine)


def cli():
    parser = argparse.ArgumentParser(description="OrderGuard 持久化多轮助手（本地演示）")
    parser.add_argument("message", nargs="?")
    parser.add_argument("--conversation", type=uuid.UUID)
    parser.add_argument("--no-trace", action="store_true")
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if args.serve:
        import uvicorn
        server = uvicorn.Server(uvicorn.Config("app.main:app", host="127.0.0.1", port=args.port, loop="none"))
        run_async(server.serve())
    else:
        run_async(chat(args))


if __name__ == "__main__":
    cli()
