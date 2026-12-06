import argparse
import asyncio

from app.conversation.assistant import ConversationAssistant
from app.conversation.context import ChatContext
from app.conversation.tools import conversation_tools
from app.conversation.tracing import ToolTraceHandler
from app.core.clock import FixedClock
from app.core.config import get_settings
from app.db.seed import DEMO_NOW, DEMO_TENANT_ID
from app.db.session import AsyncSessionFactory, engine


async def main(message: str, *, trace: bool = True) -> None:
    try:
        settings = get_settings()

        if settings.app_env not in {"local", "test"}:
            raise RuntimeError(
                "此入口使用固定演示身份，仅支持 local 或 test 环境"
            )

        context = ChatContext(
            tenant_id=DEMO_TENANT_ID,
            actor_id="DEMO:operator",
            session_factory=AsyncSessionFactory,
            clock=FixedClock(DEMO_NOW),
        )

        callbacks = [ToolTraceHandler(
            tool_names={tool.name for tool in conversation_tools},
        )] if trace else None
        assistant = ConversationAssistant(callbacks=callbacks)

        response = await assistant.reply(
            message=message,
            context=context,
        )

        print(response.model_dump_json(indent=2))

    finally:
        await engine.dispose()


if __name__ == "__main__":
    from app.runtime import cli
    cli()
