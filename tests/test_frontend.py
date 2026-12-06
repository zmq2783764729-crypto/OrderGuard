import uuid
from dataclasses import replace
from datetime import timedelta

from httpx import ASGITransport, AsyncClient
from langchain_core.messages import AIMessage, HumanMessage

from app.main import create_app
from app.conversation.schemas import IntentResult
from app.db.repositories.chat_session_repository import ChatSessionRepository
from tests.test_conversation_sessions import setup


def app_for(service, context):
    from types import SimpleNamespace
    app = create_app()
    app.state.runtime = SimpleNamespace(assistant=service, context=context)
    return app


async def test_frontend_and_local_assets_are_served_without_a_build_step(setup):
    service, context, _, _, _ = setup
    async with AsyncClient(transport=ASGITransport(app=app_for(service, context)), base_url="http://test") as client:
        page = await client.get("/")
        assert page.status_code == 200 and 'lang="zh-CN"' in page.text
        assert page.headers["cache-control"] == "no-cache"
        for asset in ("app.js", "styles.css", "brand.svg"):
            response = await client.get("/assets/" + asset)
            assert response.status_code == 200
        assert (await client.get("/assets/../.env")).status_code == 404


async def test_session_list_is_scoped_to_both_tenant_and_actor(setup):
    service, context, _, _, _ = setup
    owned = await service.create_conversation(context)
    await service.create_conversation(replace(context, actor_id="OTHER"))
    await service.create_conversation(replace(context, tenant_id=uuid.uuid4()))
    async with AsyncClient(transport=ASGITransport(app=app_for(service, context)), base_url="http://test") as client:
        response = await client.get("/api/v1/conversations")
        assert response.status_code == 200
        assert [row["conversation_id"] for row in response.json()["conversations"]] == [str(owned)]
        assert (await client.get("/api/v1/conversations?limit=0")).status_code == 422
        status = await client.get("/api/v1/assistant/status")
        assert status.status_code == 200 and "current_time" in status.json()


async def test_restored_messages_only_include_final_answers_and_actual_activity(setup):
    service, context, _, _, _ = setup
    cid = await service.create_conversation(context)
    reply = await service.send_message(cid, "查 TEST-ORDER", context)
    async with service.conversations.access(cid, context) as config:
        # An unverified model draft must never be presented as the final answer.
        await service.agent.aupdate_state(config, {"messages": [AIMessage(id="draft", content="UNVERIFIED-DRAFT")]}, as_node="model")
    async with AsyncClient(transport=ASGITransport(app=app_for(service, context)), base_url="http://test") as client:
        response = (await client.get(f"/api/v1/conversations/{cid}")).json()
        assert all("UNVERIFIED-DRAFT" not in item["content"] for item in response["messages"])
        assert [item["role"] for item in response["messages"]] == ["user", "assistant"]
        assert response["latest_response"]["answer"] == reply.answer
        assert response["activity"] == [{"tool": "get_order", "status": "success"}]
        assert response["active_order_id"] == str(reply.target.order_id)
        assert response["messages"][-1]["response"]["sources"] == [source.model_dump() for source in reply.sources]
        assert "confirmation_token" not in response["messages"][-1]["response"]


async def test_session_update_time_changes_when_a_message_is_saved(setup):
    service, context, _, _, _ = setup
    cid = await service.create_conversation(context)
    async with context.session_factory() as session:
        row = await ChatSessionRepository(session).get_owned(cid, context.tenant_id, context.actor_id)
        row.updated_at = context.clock.now() - timedelta(days=1)
        await session.commit()
    await service.send_message(cid, "查 TEST-ORDER", context)
    async with context.session_factory() as session:
        row = await ChatSessionRepository(session).get_owned(cid, context.tenant_id, context.actor_id)
        assert row.updated_at > context.clock.now()


async def test_confirmation_is_restorable_and_cleared_after_saved_investigation(setup, monkeypatch):
    from app.services import investigation_service
    from tests.test_plan_approval_regression import make_plan
    from unittest.mock import AsyncMock
    service, context, router, model, _ = setup
    router.recognize.return_value = IntentResult(intent="INVESTIGATE_CASE", order_no="TEST-ORDER")
    monkeypatch.setattr(investigation_service, "run_investigation", AsyncMock(return_value=make_plan(
        next_check_at=context.clock.now() + timedelta(hours=12))))
    cid = await service.create_conversation(context)
    pending = await service.send_message(cid, "为 TEST-ORDER 生成处理建议", context)
    async with AsyncClient(transport=ASGITransport(app=app_for(service, context)), base_url="http://test") as client:
        restored = (await client.get(f"/api/v1/conversations/{cid}")).json()
        assert restored["latest_response"]["confirmation_token"] == pending.confirmation_token
        response = await client.post(f"/api/v1/cases/{model.case_id}/investigate", json={
            "conversation_id": str(cid), "confirmation_token": pending.confirmation_token, "confirmed": True,
        })
        assert response.status_code == 201
        refreshed = (await client.get(f"/api/v1/conversations/{cid}")).json()
        assert refreshed["latest_response"]["requires_confirmation"] is False
        assert refreshed["latest_response"]["confirmation_token"] is None
        assert any(source["type"] == "plan" for source in refreshed["latest_response"]["sources"])
        assert refreshed["messages"][-1]["id"].startswith("investigation-")
