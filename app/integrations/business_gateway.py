"""Business reads through one discovered MCP connection; no SQL fallback."""
import asyncio
import json
import os
import sys
import concurrent.futures
from contextlib import asynccontextmanager
from pathlib import Path


class BusinessReadError(RuntimeError):
    pass


class BusinessReadGateway:
    def __init__(self, tools, tenant_id, timeout=20):
        self.tools = {tool.name: tool for tool in tools}
        self.tenant_id = tenant_id
        self.timeout = timeout
        required = {"get_order", "get_logistics", "get_case", "list_cases", "get_latest_plan", "get_operation_policy"}
        if not required.issubset(self.tools):
            raise BusinessReadError("MCP 未发现完整业务工具")

    async def call(self, name, arguments, context):
        if context.tenant_id != self.tenant_id:
            raise BusinessReadError("MCP 连接身份与请求身份不匹配")
        if name not in self.tools:
            raise BusinessReadError("不支持的业务查询")
        try:
            # The host tool already owns the user-visible trace. Avoid inheriting
            # its callbacks into the MCP adapter and counting one read twice.
            result = await asyncio.wait_for(self.tools[name].ainvoke(arguments, config={"callbacks": []}), self.timeout)
            if hasattr(result, "content"):
                if getattr(result, "status", None) == "error":
                    raise ValueError("MCP tool error")
                result = result.content
            if isinstance(result, list):
                result = "".join(block.get("text", "") for block in result if isinstance(block, dict))
            if isinstance(result, str):
                result = json.loads(result)
            if not isinstance(result, dict) or not isinstance(result.get("found"), bool):
                raise ValueError("MCP response schema mismatch")
            return result
        except Exception as exc:
            raise BusinessReadError("MCP 业务查询失败，请检查服务连接") from exc

    async def for_case(self, name, context):
        # Resolve the server-bound scope, then read actual business facts via MCP.
        from app.services.case_query_service import CaseQueryService
        async with context.session_factory() as session:
            order = await CaseQueryService(session).get_order_for_case(context.tenant_id, context.case_id)
            order_no = order.order_no
        arguments = {"order_no": order_no}
        if name in {"get_case", "get_operation_policy", "get_latest_plan"}:
            arguments["case_id"] = str(context.case_id)
        result = await self.call(name, arguments, context)
        if not result.get("found"):
            raise BusinessReadError("未找到当前调查对象")
        return result


@asynccontextmanager
async def _connected_gateway(settings, tenant_id):
    from langchain.mcp import MCPAdapter
    root = Path(__file__).resolve().parents[2]
    env = {
        "APP_ENV": settings.app_env, "DATABASE_URL": settings.database_url,
        "REDIS_URL": settings.redis_url, "LLM_MODEL": settings.llm_model,
        "ORDERGUARD_MCP_TENANT_ID": str(tenant_id),
        "DEMO_CLOCK": str(settings.demo_clock).lower(), "PYTHONUTF8": "1",
    }
    target = {"mcpServers": {"business": {
        "command": sys.executable, "args": ["-m", "app.mcp_business.server"],
        "env": env, "cwd": str(root), "transport": "stdio",
    }}}
    async with MCPAdapter(target) as adapter:
        tools = await adapter.list_tools()
        yield BusinessReadGateway(tools, tenant_id, settings.mcp_timeout_seconds)


class _WindowsGateway(BusinessReadGateway):
    """MCP uses Proactor subprocesses; database I/O stays on the host's loop."""
    def __init__(self, remote, loop):
        self.remote, self.loop = remote, loop
        self.tools, self.tenant_id, self.timeout = remote.tools, remote.tenant_id, remote.timeout

    async def call(self, name, arguments, context):
        future = asyncio.run_coroutine_threadsafe(self.remote.call(name, arguments, context), self.loop)
        return await asyncio.wrap_future(future)


@asynccontextmanager
async def business_gateway(settings, tenant_id):
    if sys.platform != "win32":
        async with _connected_gateway(settings, tenant_id) as gateway:
            yield gateway
        return
    ready = concurrent.futures.Future()
    executor = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="orderguard-mcp")

    async def worker():
        try:
            async with _connected_gateway(settings, tenant_id) as remote:
                stop = asyncio.Event()
                ready.set_result((remote, asyncio.get_running_loop(), stop))
                await stop.wait()
        except BaseException as exc:
            if not ready.done():
                ready.set_exception(exc)
            raise

    def run_worker():
        with asyncio.Runner(loop_factory=asyncio.ProactorEventLoop) as runner:
            runner.run(worker())

    running = executor.submit(run_worker)
    try:
        remote, loop, stop = await asyncio.wrap_future(ready)
        try:
            yield _WindowsGateway(remote, loop)
        finally:
            loop.call_soon_threadsafe(stop.set)
            await asyncio.wrap_future(running)
    finally:
        executor.shutdown(wait=False, cancel_futures=True)
