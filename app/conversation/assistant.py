import uuid

from langchain_core.messages import AIMessage, HumanMessage

from app.conversation.evidence import (
    EvidenceMismatchError,
    validate_explanation_sources,
)
from app.conversation.resolver import (
    TargetResolutionError,
    resolve_case_target,
)
from app.agent.factory import build_conversation_agent
from app.conversation.context import ChatContext
from app.conversation.formatting import repair_chat_response
from app.conversation.intents import IntentRouter
from app.conversation.schemas import (
    ChatMessageRequest,
    ChatReplyResponse,
    IntentType,
)

from app.services.conversation_service import ConversationService


class ConversationAssistant:
    def __init__(self, *, callbacks=None, checkpointer=None):
        self.intent_router = IntentRouter()
        self.checkpointer = checkpointer
        self.conversations = ConversationService()

        if checkpointer is None:
            self.agent = build_conversation_agent()
        else:
            self.agent = build_conversation_agent(
                checkpointer=checkpointer,
            )

        if callbacks:
            self.agent = self.agent.with_config(
                {"callbacks": list(callbacks)}
            )

    async def _reply(
        self,
        message: str,
        context: ChatContext,
        *,
        config: dict | None = None,
        turn_id: str | None = None,
    ) -> ChatReplyResponse:
        request = ChatMessageRequest(message=message)

        # 第一步：识别任务和订单线索。
        intent = await self.intent_router.recognize(
            request.message,
        )

        # 第二步：处理需要澄清的请求。
        if (
            intent.needs_clarification
            or intent.intent == IntentType.CLARIFY
        ):
            return ChatReplyResponse(
                intent=intent.intent,
                reply_type="clarification",
                answer=(
                    intent.clarification_question
                    or "请提供订单号，并说明需要查询什么。"
                ),
            )

        # 第三步：处理范围之外的请求。
        if intent.intent == IntentType.OUT_OF_SCOPE:
            return ChatReplyResponse(
                intent=intent.intent,
                reply_type="answer",
                answer=(
                    "当前助手支持订单查询，"
                    "不能直接批准计划、退款或发送通知。"
                ),
            )

        # 当前支持订单和物流查询，包括两者的组合需求。
        supported_intents = {
            IntentType.QUERY_ORDER.value,
            IntentType.QUERY_LOGISTICS.value,
            IntentType.EXPLAIN_CASE.value,
        }

        if (
            intent.intent.value not in supported_intents
            or any(
                item not in supported_intents
                for item in intent.related_intents
            )
        ):
            return ChatReplyResponse(
                intent=intent.intent,
                reply_type="error",
                answer=(
                    "当前支持订单、物流查询和异常解释；"
                    "偏好与调查功能尚未接入。"
                ),
            )

        # A1 尚无会话记忆，必须有明确订单号。
        if intent.order_no is None:
            return ChatReplyResponse(
                intent=intent.intent,
                reply_type="clarification",
                answer="请提供需要查询的订单号。",
            )

        needs_explanation = (
            intent.intent == IntentType.EXPLAIN_CASE
            or IntentType.EXPLAIN_CASE.value in intent.related_intents
        )

        target = None
        agent_message = request.message

        if needs_explanation:
            try:
                target = await resolve_case_target(
                    context=context,
                    intent=intent,
                    message=request.message,
                )
            except TargetResolutionError as exc:
                return ChatReplyResponse(
                    intent=intent.intent,
                    reply_type=exc.reply_type,
                    answer=str(exc),
                )

            agent_message += (
                "\n\n服务端已核验的对象标识如下，"
                "仅用于定位，业务事实仍需调用工具读取：\n"
                + target.model_dump_json()
            )

        # 第四步：由 Agent 决定工具调用并组织回答。
        user_message = {
            "role": "user",
            "content": agent_message,
        }

        if turn_id is not None:
            user_message["id"] = turn_id

        invoke_options = {"context": context}
        if config is not None:
            invoke_options["config"] = config

        result = await self.agent.ainvoke(
            {"messages": [user_message]},
            **invoke_options,
        )

        # 检查点结果包含历史；来源核验只能使用本轮工具结果。
        if turn_id is not None:
            messages = result.get("messages", [])
            start = next(
                (
                    index
                    for index, item in enumerate(messages)
                    if item.id == turn_id
                ),
                None,
            )

            if start is None:
                raise RuntimeError("未找到本轮消息边界")

            result = {
                **result,
                "messages": messages[start:],
            }

        # 第五步：检查结构化输出。
        response = result.get("structured_response")

        if not isinstance(response, ChatReplyResponse):
            response = await repair_chat_response(
                result=result,
                message=request.message,
                intent=intent,
                target=target,
            )
        if needs_explanation:
            try:
                validate_explanation_sources(
                    result=result,
                    response=response,
                    target=target,
                )
            except EvidenceMismatchError:
                return ChatReplyResponse(
                    intent=intent.intent,
                    reply_type="error",
                    answer="本次解释缺少可核验的证据，请重试。",
                )
        # 当前阶段的这些响应字段由程序确定。
        return response.model_copy(
            update={
                "intent": intent.intent,
                "conversation_id": None,
                "requires_confirmation": False,
                "target": target if needs_explanation else response.target,
            }
        )


    async def reply(
        self,
        message: str,
        context: ChatContext,
    ) -> ChatReplyResponse:
        """保留原来的单轮入口。"""
        if self.checkpointer is not None:
            raise RuntimeError("会话模式请使用 send_message()")

        return await self._reply(message, context)


    def _require_memory(self) -> None:
        if self.checkpointer is None:
            raise RuntimeError("创建助手时需要传入 checkpointer")


    async def create_conversation(
        self,
        context: ChatContext,
    ) -> uuid.UUID:
        self._require_memory()
        return await self.conversations.create(context)


    async def read_state(
        self,
        conversation_id: uuid.UUID,
        context: ChatContext,
    ) -> dict:
        self._require_memory()

        async with self.conversations.access(
            conversation_id, context
        ) as config:
            snapshot = await self.agent.aget_state(config)
            return snapshot.values


    async def send_message(
        self,
        conversation_id: uuid.UUID,
        message: str,
        context: ChatContext,
    ) -> ChatReplyResponse:
        self._require_memory()
        request = ChatMessageRequest(message=message)
        turn_id = str(uuid.uuid4())

        async with self.conversations.access(
            conversation_id, context
        ) as config:
            response = await self._reply(
                request.message,
                context,
                config=config,
                turn_id=turn_id,
            )

            response = response.model_copy(
                update={"conversation_id": conversation_id}
            )

            snapshot = await self.agent.aget_state(config)
            messages = snapshot.values.get("messages", [])
            additions = []

            # 澄清等提前返回的路径没有运行 Agent，也要保存本轮。
            if not any(item.id == turn_id for item in messages):
                additions.append(
                    HumanMessage(
                        id=turn_id,
                        content=request.message,
                    )
                )

            # 保存程序最终返回的回答，包括格式修复后的结果。
            additions.append(
                AIMessage(
                    id=f"answer-{turn_id}",
                    content=response.answer,
                )
            )

            await self.agent.aupdate_state(
                config,
                {
                    "messages": additions,
                    "structured_response": response,
                },
                as_node="model",
            )

            return response
