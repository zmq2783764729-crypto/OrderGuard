from app.conversation.state import ConversationState
from app.conversation.context import ChatContext
from app.conversation.prompts import CHAT_SYSTEM_PROMPT
from app.conversation.schemas import ChatReplyResponse
from app.conversation.tools import conversation_tools
from langchain.agents import create_agent
from langchain.agents.middleware import (
    ModelCallLimitMiddleware,
    ToolCallLimitMiddleware,
)
from langchain.agents.structured_output import ToolStrategy
from langchain_deepseek import ChatDeepSeek

from app.agent.context import AgentContext
from app.agent.prompts import SYSTEM_PROMPT
from app.agent.schemas import ActionPlan
from app.agent.tools import investigation_tools
from app.core.config import get_settings


def build_model(*, max_retries: int = 1) -> ChatDeepSeek:
    """统一构建模型客户端，供意图识别、对话和调查使用。"""
    settings = get_settings()

    return ChatDeepSeek(
        model=settings.llm_model,
        api_key=settings.llm_api_key,
        temperature=0,
        timeout=30,
        max_retries=max_retries,
    )


def build_chat_response_formatter():
    """A single schema-only call; no business tools or transport retries."""
    return build_model(max_retries=0).with_structured_output(
        ChatReplyResponse,
        method="function_calling",
    )


def _build_agent(
    *,
    tools,
    system_prompt,
    context_schema,
    response_schema,
    name,
    model_call_limit,
    tool_call_limit,
    state_schema=None,
    checkpointer=None,
):
    """统一创建 Agent，各任务模式传入自己的配置。"""
    return create_agent(
        model=build_model(),
        tools=tools,
        system_prompt=system_prompt,
        context_schema=context_schema,
        state_schema=state_schema,
        checkpointer=checkpointer,
        response_format=ToolStrategy(response_schema),
        middleware=[
            ModelCallLimitMiddleware(
                run_limit=model_call_limit,
                exit_behavior="error",
            ),
            ToolCallLimitMiddleware(
                run_limit=tool_call_limit,
                exit_behavior="error",
            ),
        ],
        name=name,
    )


def build_investigation_agent():
    return _build_agent(
        tools=investigation_tools,
        system_prompt=SYSTEM_PROMPT,
        context_schema=AgentContext,
        response_schema=ActionPlan,
        name="orderguard_investigator",
        model_call_limit=8,
        tool_call_limit=12,
    )


def build_conversation_agent(*, checkpointer=None):
    return _build_agent(
        tools=conversation_tools,
        system_prompt=CHAT_SYSTEM_PROMPT,
        context_schema=ChatContext,
        response_schema=ChatReplyResponse,
        state_schema=ConversationState,
        checkpointer=checkpointer,
        name="orderguard_assistant",
        model_call_limit=6,
        tool_call_limit=6,
    )
