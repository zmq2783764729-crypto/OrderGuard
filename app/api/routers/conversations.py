import uuid
import json
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response, Query
from pydantic import BaseModel, ConfigDict
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.conversation.preferences import PreferenceInput
from app.conversation.schemas import ChatMessageRequest, ChatReplyResponse
from app.db.repositories.chat_session_repository import ChatSessionRepository


router = APIRouter(tags=["assistant"])


def runtime(request: Request):
    value = getattr(request.app.state, "runtime", None)
    if value is None:
        raise HTTPException(503, "助手资源尚未初始化")
    return value


@router.get("/assistant/status")
async def assistant_status(resources=Depends(runtime)):
    from app.core.config import get_settings
    settings = get_settings()
    return {"environment": settings.app_env, "demo_clock": settings.demo_clock,
            "current_time": resources.context.clock.now().isoformat()}


@router.get("/conversations")
async def list_conversations(limit: int = Query(default=50, ge=1, le=100), resources=Depends(runtime)):
    context = resources.context
    async with context.session_factory() as session:
        rows = await ChatSessionRepository(session).list_owned(context.tenant_id, context.actor_id, limit)
        return {"conversations": [{"conversation_id": row.id,
            "created_at": row.created_at, "updated_at": row.updated_at} for row in rows]}


@router.post("/conversations", status_code=201)
async def create_conversation(resources=Depends(runtime)):
    return {"conversation_id": await resources.assistant.create_conversation(resources.context)}


@router.post("/conversations/{conversation_id}/messages", response_model=ChatReplyResponse)
async def send_message(conversation_id: uuid.UUID, body: ChatMessageRequest, resources=Depends(runtime)):
    return await resources.assistant.send_message(conversation_id, body.message, resources.context)


@router.get("/conversations/{conversation_id}")
async def read_conversation(conversation_id: uuid.UUID, resources=Depends(runtime)):
    state = await resources.assistant.read_state(conversation_id, resources.context)
    visible = [{"id": m.id, "role": "user" if isinstance(m, HumanMessage) else "assistant",
                "content": m.content.split("\n\n服务端", 1)[0],
                "response": m.additional_kwargs.get("orderguard") if isinstance(m, AIMessage) else None}
               for m in state.get("messages", [])
               if isinstance(m, HumanMessage) or (
                   isinstance(m, AIMessage) and (m.id or "").startswith(("answer-", "investigation-"))
               )]
    activity = []
    readable = {"get_order", "get_logistics", "get_case", "list_cases", "get_operation_policy", "get_latest_plan"}
    for message in state.get("messages", []):
        if isinstance(message, HumanMessage):
            activity = []
        elif isinstance(message, ToolMessage) and message.name in readable:
            try:
                data = json.loads(message.content) if isinstance(message.content, str) else {}
            except (ValueError, TypeError):
                data = {}
            if not isinstance(data, dict):
                data = {}
            status = "error" if message.status == "error" else "not_found" if data.get("found") is False else "success"
            activity.append({"tool": message.name, "status": status})
    latest = state.get("structured_response")
    latest = latest.model_dump(mode="json") if isinstance(latest, ChatReplyResponse) else None
    return {"conversation_id": conversation_id, "active_order_no": state.get("active_order_no"),
            "active_order_id": state.get("active_order_id"),
            "active_case_id": state.get("active_case_id"), "summary": state.get("summary", ""),
            "messages": visible, "latest_response": latest, "activity": activity}


@router.delete("/conversations/{conversation_id}", status_code=204)
async def delete_conversation(conversation_id: uuid.UUID, resources=Depends(runtime)):
    await resources.assistant.delete_conversation(conversation_id, resources.context)
    return Response(status_code=204)


@router.get("/me/preferences")
async def get_preferences(resources=Depends(runtime)):
    return await resources.assistant.preferences.get(resources.context)


@router.put("/me/preferences")
async def set_preferences(body: PreferenceInput, resources=Depends(runtime)):
    return await resources.assistant.preferences.set(resources.context, body)


@router.delete("/me/preferences", status_code=204)
async def delete_preferences(resources=Depends(runtime)):
    await resources.assistant.preferences.delete(resources.context)
    return Response(status_code=204)


class InvestigationConfirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conversation_id: uuid.UUID
    confirmation_token: str
    confirmed: Literal[True]


@router.post("/cases/{case_id}/investigate", status_code=201)
async def investigate(case_id: uuid.UUID, body: InvestigationConfirmation, resources=Depends(runtime)):
    return await resources.assistant.confirm_investigation(
        body.conversation_id, case_id, body.confirmation_token, resources.context,
    )
