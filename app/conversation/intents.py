from langchain_core.exceptions import OutputParserException
from pydantic import ValidationError

from app.agent.factory import build_model
from app.conversation.prompts import INTENT_SYSTEM_PROMPT
from app.conversation.schemas import (
    ChatMessageRequest,
    IntentResult,
    IntentType,
)


class IntentRouter:
    def __init__(self):
        self.recognizer = build_model().with_structured_output(
            IntentResult,
            method="function_calling",
        )

    async def recognize(self, message: str) -> IntentResult:
        request = ChatMessageRequest(message=message)

        try:
            result = await self.recognizer.ainvoke(
                [
                    {
                        "role": "system",
                        "content": INTENT_SYSTEM_PROMPT,
                    },
                    {
                        "role": "user",
                        "content": request.message,
                    },
                ]
            )

            return IntentResult.model_validate(result)

        except (OutputParserException, ValidationError):
            return IntentResult(
                intent=IntentType.CLARIFY,
                needs_clarification=True,
                clarification_question=(
                    "未能识别完整请求，请提供订单号，"
                    "并说明要查询订单、物流还是解释异常。"
                ),
            )