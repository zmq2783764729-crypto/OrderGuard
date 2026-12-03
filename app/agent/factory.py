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


def build_investigation_agent():
    settings = get_settings()

    model = ChatDeepSeek(
        model=settings.llm_model,
        api_key=settings.llm_api_key,
        temperature=0,
        timeout=30,
        max_retries=1,
    )

    return create_agent(
        model=model,
        tools=investigation_tools,
        system_prompt=SYSTEM_PROMPT,
        context_schema=AgentContext,
        response_format=ToolStrategy(ActionPlan),
        middleware=[
            ModelCallLimitMiddleware(
                run_limit=8,
                exit_behavior="error",
            ),
            ToolCallLimitMiddleware(
                run_limit=12,
                exit_behavior="error",
            ),
        ],
        name="orderguard_investigator",
    )