"""Run with the project's interpreter: python -m app.mcp_business.server."""
import os
import uuid
from types import SimpleNamespace

from fastmcp import FastMCP

from app.conversation.context import ChatContext
from app.conversation.tools import conversation_tools
from app.core.clock import FixedClock, SystemClock
from app.core.config import get_settings
from app.db.seed import DEMO_NOW, DEMO_TENANT_ID
from app.db.session import AsyncSessionFactory


def create_server(context):
    server = FastMCP("OrderGuard business reads")
    tools = {tool.name: tool for tool in conversation_tools}

    async def read(name, **arguments):
        return await tools[name].coroutine(runtime=SimpleNamespace(context=context), **arguments)

    @server.tool
    async def get_order(order_no: str) -> dict:
        """Read an authorized order's current facts, without creating a Case."""
        return await read("get_order", order_no=order_no)

    @server.tool
    async def get_logistics(order_no: str) -> dict:
        """Read latest authorized logistics; no event differs from query failure."""
        return await read("get_logistics", order_no=order_no)

    @server.tool
    async def list_cases(order_no: str) -> dict:
        """Discover existing Cases for an authorized order; never select implicitly."""
        return await read("list_cases", order_no=order_no)

    @server.tool
    async def get_case(order_no: str, case_id: uuid.UUID) -> dict:
        """Read a matching order/Case's historical detection evidence."""
        return await read("get_case", order_no=order_no, case_id=case_id)

    @server.tool
    async def get_operation_policy(order_no: str, case_id: uuid.UUID) -> dict:
        """Read policy for the authorized Case; a policy is not approval."""
        return await read("get_operation_policy", order_no=order_no, case_id=case_id)

    @server.tool
    async def get_latest_plan(order_no: str, case_id: uuid.UUID) -> dict:
        """Read the latest saved plan; never generate or approve it."""
        return await read("get_latest_plan", order_no=order_no, case_id=case_id)

    return server


def main():
    settings = get_settings()
    if settings.app_env not in {"local", "test"}:
        raise RuntimeError("固定演示身份的 MCP 服务仅支持 local/test")
    context = ChatContext(
        tenant_id=uuid.UUID(os.environ.get("ORDERGUARD_MCP_TENANT_ID", str(DEMO_TENANT_ID))),
        actor_id="MCP:server", session_factory=AsyncSessionFactory,
        clock=FixedClock(DEMO_NOW) if settings.demo_clock else SystemClock(),
    )
    create_server(context).run(transport="stdio", show_banner=False)


if __name__ == "__main__":
    main()
