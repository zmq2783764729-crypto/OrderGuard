import asyncio
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.integrations.business_gateway import BusinessReadError, BusinessReadGateway


NAMES = ["get_order", "get_logistics", "get_case", "list_cases", "get_latest_plan", "get_operation_policy"]


async def test_mcp_failure_never_falls_back_to_local_sql():
    tenant = uuid.uuid4()
    tools = [SimpleNamespace(name=n, ainvoke=AsyncMock(side_effect=TimeoutError())) for n in NAMES]
    gateway = BusinessReadGateway(tools, tenant, timeout=0.1)
    context = SimpleNamespace(tenant_id=tenant)
    with pytest.raises(BusinessReadError):
        await gateway.call("get_order", {"order_no": "ORDER"}, context)
    with pytest.raises(BusinessReadError, match="身份"):
        await gateway.call("get_order", {}, SimpleNamespace(tenant_id=uuid.uuid4()))
    assert tools[0].ainvoke.await_count == 1


def run_child(code):
    result = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1],
        capture_output=True, text=True, encoding="utf-8", timeout=90,
        env={**os.environ, "PYTHONUTF8": "1"},
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0)
    assert result.returncode == 0, result.stderr[-5000:]
    return result.stdout


def test_postgres_checkpoint_and_store_survive_a_real_process_restart():
    thread = str(uuid.uuid4())
    # No model or business data writes: only an isolated checkpoint and preference.
    common = f'''
from app.runtime import run_async
from app.conversation.memory import memory_resources
from app.core.config import get_settings
from langgraph.graph import StateGraph, START, END
from app.conversation.state import ConversationState
from langchain_core.messages import HumanMessage
async def main():
 async with memory_resources(get_settings().model_copy(update={{"memory_backend":"postgres"}})) as (saver,store):
  builder=StateGraph(ConversationState)
  builder.add_node("read",lambda state: {{}})
  builder.add_edge(START,"read"); builder.add_edge("read",END)
  graph=builder.compile(checkpointer=saver)
  config={{"configurable":{{"thread_id":"{thread}"}}}}
  namespace=("TEST-RESTART","{thread}","preferences")
'''
    run_child(common + '''
  await graph.ainvoke({"messages":[HumanMessage(content="restart test")],"active_order_no":"TEST-PERSISTED"},config)
  await store.aput(namespace,"response_style",{"response_style":"detailed"})
run_async(main())
''')
    output = run_child(common + '''
  try:
   state=(await graph.aget_state(config)).values
   assert state["active_order_no"]=="TEST-PERSISTED"
   assert state["messages"][0].content=="restart test"
   assert (await store.aget(namespace,"response_style")).value["response_style"]=="detailed"
   print("RESTART_OK")
  finally:
   await saver.adelete_thread(config["configurable"]["thread_id"])
   await store.adelete(namespace,"response_style")
run_async(main())
''')
    assert "RESTART_OK" in output


def test_real_stdio_tool_discovery_and_read_only_not_found():
    output = run_child('''
from app.runtime import run_async
from app.integrations.business_gateway import business_gateway
from app.core.config import get_settings
from types import SimpleNamespace
import uuid
async def main():
 tenant=uuid.uuid4()
 async with business_gateway(get_settings(),tenant) as gateway:
  assert len(gateway.tools)==6
  result=await gateway.call("get_order",{"order_no":"TEST-NONEXISTENT"},SimpleNamespace(tenant_id=tenant))
  assert result["found"] is False and result["sources"]==[]
  print("STDIO_OK")
run_async(main())
''')
    assert "STDIO_OK" in output


def test_http_lifespan_starts_and_closes_real_resources_without_model_calls():
    output = run_child('''
from app.runtime import run_async
from app.main import create_app
from httpx import AsyncClient, ASGITransport
async def main():
 app=create_app()
 async with app.router.lifespan_context(app):
  async with AsyncClient(transport=ASGITransport(app=app),base_url="http://test") as client:
   assert (await client.get("/api/v1/health")).status_code==200
   response=await client.post("/api/v1/conversations")
   assert response.status_code==201
   cid=response.json()["conversation_id"]
   assert (await client.get("/api/v1/conversations/"+cid)).status_code==200
   assert (await client.delete("/api/v1/conversations/"+cid)).status_code==204
 print("HTTP_LIFESPAN_OK")
run_async(main())
''')
    assert "HTTP_LIFESPAN_OK" in output
