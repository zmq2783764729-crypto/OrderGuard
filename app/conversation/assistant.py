import uuid
import json
from dataclasses import replace
from app.conversation.targets import current_target_update
from langchain_core.messages import AIMessage, HumanMessage, RemoveMessage
from langchain.agents.middleware.model_call_limit import ModelCallLimitExceededError
from langchain.agents.middleware.tool_call_limit import ToolCallLimitExceededError
from langgraph.errors import GraphRecursionError

from app.conversation.evidence import (
    EvidenceMismatchError,
    validate_explanation_sources,
)
from app.conversation.resolver import (
    TargetResolutionError,
    resolve_case_target,
    resolve_current_order,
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
from app.conversation.memory import compact_history
from app.conversation.preferences import Preferences, PreferenceInput
from app.core.config import get_settings


class ConversationAssistant:
    def __init__(self, *, callbacks=None, checkpointer=None, store=None, strict_evidence=False, confirmation_secret=None):
        self.intent_router = IntentRouter()
        self.checkpointer = checkpointer
        self.conversations = ConversationService(confirmation_secret=confirmation_secret)
        self.preferences = Preferences(store) if store is not None else None
        self.strict_evidence = strict_evidence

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
        intent_override=None,
    ) -> ChatReplyResponse:
        request = ChatMessageRequest(message=message)

        # 第一步：识别任务和订单线索。
        intent = intent_override or await self.intent_router.recognize(
            request.message,
        )

        if intent.intent == IntentType.SET_PREFERENCE and self.preferences is not None:
            if intent.preference_operation == "delete":
                await self.preferences.delete(context)
                answer = "已删除表达偏好。"
            elif intent.preference_operation == "get":
                value = await self.preferences.get(context)
                answer = "当前表达偏好：" + value.get("response_style", "未设置")
            elif intent.requested_response_style is not None:
                await self.preferences.set(context, PreferenceInput(response_style=intent.requested_response_style))
                answer = "已保存表达偏好：" + intent.requested_response_style
            else:
                return ChatReplyResponse(intent=intent.intent, reply_type="clarification", answer="希望以后简洁回答还是详细回答？")
            return ChatReplyResponse(intent=intent.intent, reply_type="answer", answer=answer)

        if isinstance(context, ChatContext):
            saved = await self.preferences.get(context) if self.preferences is not None else {}
            context = replace(context, response_style=intent.requested_response_style or saved.get("response_style", "concise"))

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
        if config is not None:
            supported_intents.add(IntentType.INVESTIGATE_CASE.value)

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
        current_target = None
        if intent.order_no is None and intent.use_current_target:
            state = (await self.agent.aget_state(config)).values if config is not None else {}
            try:
                current_target = await resolve_current_order(context, state)
            except TargetResolutionError as exc:
                return ChatReplyResponse(intent=intent.intent, reply_type=exc.reply_type, answer=str(exc))
            intent = intent.model_copy(update={"order_no": current_target.order_no})

        # 用户明确切换对象时，先解除旧对象关联。
        # 即使新对象查询失败，也不能继续把旧对象当成“它”。
        if config is not None and intent.order_no is not None:
            snapshot = await self.agent.aget_state(config)
            state = snapshot.values

            old_order_no = state.get("active_order_no")
            old_case_id = state.get("active_case_id")

            update = {}

            if (
                old_order_no is not None
                and old_order_no != intent.order_no
            ):
                update = {
                    "active_order_id": None,
                    "active_order_no": None,
                    "active_case_id": None,
                }
            elif (
                old_case_id is not None
                and intent.case_id is not None
                and old_case_id != str(intent.case_id)
            ):
                update = {"active_case_id": None}

            if update:
                await self.agent.aupdate_state(
                    config,
                    update,
                    as_node="model",
                )

        # 订单号和当前会话对象都缺失时，追问。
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

        if current_target is not None and not needs_explanation:
            agent_message += "\n\n服务端已核验的当前订单（仅定位，必须重新查询事实）：\n" + current_target.model_dump_json()

        if needs_explanation or intent.intent == IntentType.INVESTIGATE_CASE:
            try:
                options = {"current_target": current_target} if current_target is not None else {}
                target = await resolve_case_target(
                    context=context,
                    intent=intent,
                    message=request.message,
                    **options,
                )

            except TargetResolutionError as exc:
                return ChatReplyResponse(
                    intent=intent.intent,
                    reply_type=exc.reply_type,
                    answer=str(exc),
                )

            if intent.intent == IntentType.INVESTIGATE_CASE:
                return await self._prepare_investigation(context, config, target)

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

        try:
            result = await self.agent.ainvoke(
                {"messages": [user_message]},
                **invoke_options,
            )
        except (ModelCallLimitExceededError, ToolCallLimitExceededError, GraphRecursionError):
            response = ChatReplyResponse(intent=intent.intent, reply_type="error",
                answer="本轮已达到 Agent 调用预算，请缩小问题范围后重试。")
            if config is not None and turn_id is not None:
                messages = (await self.agent.aget_state(config)).values.get("messages", [])
                start = next((i for i, m in enumerate(messages) if m.id == turn_id), None)
                # Remove the failed loop as a group: a partially executed parallel
                # tool call must not leave orphan requests in the next prompt.
                if start is not None:
                    await self.agent.aupdate_state(config, {
                        "messages": [RemoveMessage(id=m.id) for m in messages[start + 1:]]
                            + [AIMessage(id=f"answer-{turn_id}", content=response.answer)],
                        "structured_response": response,
                    }, as_node="model")
            return response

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
        if response.reply_type == "confirmation_required":
            return ChatReplyResponse(intent=intent.intent, reply_type="error", answer="本轮查询不能产生调查确认，请明确提出生成建议的请求。")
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

        if self.strict_evidence and response.reply_type == "answer":
            from app.conversation.evidence import validate_fresh_reply
            try:
                outcome = validate_fresh_reply(result, response, intent)
                if outcome == "not_found":
                    response = response.model_copy(update={"answer": "未找到匹配的订单或异常记录。"})
            except EvidenceMismatchError:
                return ChatReplyResponse(intent=intent.intent, reply_type="error", answer="本轮查询缺少所需工具结果或来源不一致，请重试。")

        # result 的 messages 已经截取为本轮消息。
        # 来源核验通过后，再保存工具确认的当前对象。
        verified_update = current_target_update(
                result=result,
                expected_order_no=intent.order_no,
            )
        if config is not None:
            if verified_update:
                await self.agent.aupdate_state(
                    config,
                    verified_update,
                    as_node="model",
                )

        if self.strict_evidence and verified_update.get("active_order_id") and not needs_explanation:
            from app.conversation.schemas import ChatTarget
            response = response.model_copy(update={"target": ChatTarget(
                order_id=verified_update["active_order_id"], order_no=verified_update["active_order_no"],
            )})

        # 当前阶段的这些响应字段由程序确定。
        return response.model_copy(
            update={
                "intent": intent.intent,
                "conversation_id": None,
                "requires_confirmation": False,
                "confirmation_token": None,
                "target": target if needs_explanation else response.target,
            }
        )

    async def _prepare_investigation(self, context, config, target):
        from types import SimpleNamespace
        from app.conversation.tools import get_case, get_latest_plan
        runtime = SimpleNamespace(context=context)
        case = await get_case.coroutine(target.order_no, target.case_id, runtime)
        if not case.get("found"):
            return ChatReplyResponse(intent=IntentType.INVESTIGATE_CASE, reply_type="error", answer="未找到匹配的订单和 Case。")
        latest = await get_latest_plan.coroutine(target.order_no, target.case_id, runtime)
        if latest.get("has_plan"):
            return ChatReplyResponse(
                intent=IntentType.INVESTIGATE_CASE, reply_type="answer", target=target,
                answer="已有处理计划，未重新生成：\n" + json.dumps(latest["plan"], ensure_ascii=False),
                sources=latest["sources"],
            )
        if case["status"] not in {"DETECTED", "MONITORING"}:
            return ChatReplyResponse(intent=IntentType.INVESTIGATE_CASE, reply_type="error", target=target, answer="当前 Case 状态不允许发起调查：" + case["status"])
        conversation_id = config["configurable"]["thread_id"]
        token = self.conversations.issue_confirmation(context, conversation_id, target.case_id, case["version"])
        return ChatReplyResponse(
            intent=IntentType.INVESTIGATE_CASE, reply_type="confirmation_required", target=target,
            answer="确认后将调查此 Case 并保存新的处理建议；不会批准计划或执行通知。确认有效期为 5 分钟。",
            sources=case["sources"], requires_confirmation=True, confirmation_token=token,
        )

    async def confirm_investigation(self, conversation_id, case_id, token, context):
        from app.agent.context import AgentContext
        from app.services.investigation_service import InvestigationService
        async with self.conversations.access(conversation_id, context) as config:
            version = self.conversations.verify_confirmation(token, context, conversation_id, case_id)
            state = (await self.agent.aget_state(config)).values
            if state.get("active_case_id") != str(case_id):
                raise ValueError("当前对象已切换，请重新确认调查对象")
            agent_context = AgentContext(case_id=case_id, tenant_id=context.tenant_id,
                session_factory=context.session_factory, clock=context.clock, gateway=context.gateway)
            async with context.session_factory() as session:
                saved = await InvestigationService(session, context.clock).investigate(agent_context, expected_version=version)
                result = {"plan_id": str(saved.id), "version": saved.version, "is_valid": saved.is_valid,
                          "requires_approval": saved.requires_approval, "plan": saved.plan_json}
            # Save only the persisted result, never replay investigation inside the graph.
            from app.conversation.schemas import ChatTarget
            answer = f"处理建议已保存（版本 {saved.version}）。\n\n" + saved.plan_json.get("diagnosis", "")
            reply = ChatReplyResponse(conversation_id=conversation_id, intent=IntentType.INVESTIGATE_CASE,
                reply_type="answer", answer=answer,
                target=ChatTarget(order_no=state["active_order_no"], order_id=state["active_order_id"], case_id=case_id),
                sources=[{"type": "order", "id": state["active_order_id"]},
                         {"type": "case", "id": str(case_id)}, {"type": "plan", "id": str(saved.id)}])
            await self.agent.aupdate_state(config, {
                "messages": [AIMessage(id=f"investigation-{saved.id}", content=answer,
                    additional_kwargs={"orderguard": reply.model_dump(mode="json", exclude={"requires_confirmation", "confirmation_token"})})],
                "structured_response": reply,
            }, as_node="model")
            return result

    async def delete_conversation(self, conversation_id, context):
        async with self.conversations.access(conversation_id, context):
            await self.checkpointer.adelete_thread(str(conversation_id))
            async with context.session_factory() as session:
                from app.db.repositories.chat_session_repository import ChatSessionRepository
                row = await ChatSessionRepository(session).get_owned(conversation_id, context.tenant_id, context.actor_id)
                await session.delete(row)
                await session.commit()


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
            before = (await self.agent.aget_state(config)).values
            intent = await self.intent_router.recognize(request.message)
            pending = before.get("pending_intent")
            if (
                pending in {"QUERY_ORDER", "QUERY_LOGISTICS", "EXPLAIN_CASE", "INVESTIGATE_CASE"}
                and intent.intent == IntentType.CLARIFY
                and (intent.order_no is not None or intent.case_id is not None)
            ):
                slots = before.get("pending_slots", {})
                intent = intent.model_copy(update={
                    "intent": IntentType(pending), "needs_clarification": False,
                    "order_no": intent.order_no or slots.get("order_no"),
                    "related_intents": json.loads(slots.get("related_intents", "[]")),
                })
            response = await self._reply(
                request.message,
                context,
                config=config,
                turn_id=turn_id,
                intent_override=intent,
            )

            response = response.model_copy(
                update={"conversation_id": conversation_id}
            )

            async with context.session_factory() as session:
                from app.db.repositories.chat_session_repository import ChatSessionRepository
                row = await ChatSessionRepository(session).get_owned(conversation_id, context.tenant_id, context.actor_id)
                from datetime import datetime, timezone
                row.updated_at = datetime.now(timezone.utc)
                await session.commit()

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
                    additional_kwargs={"orderguard": response.model_dump(mode="json", exclude={"requires_confirmation", "confirmation_token"})},
                )
            )

            await self.agent.aupdate_state(
                config,
                {
                    "messages": additions,
                    "structured_response": response,
                    "pending_intent": intent.intent.value if response.reply_type == "clarification" and intent.intent != IntentType.CLARIFY else None,
                    "pending_slots": {
                        **({"order_no": intent.order_no or before.get("active_order_no")} if intent.order_no or (intent.use_current_target and before.get("active_order_no")) else {}),
                        "related_intents": json.dumps(intent.related_intents),
                    } if response.reply_type == "clarification" else {},
                    **({
                        "active_order_id": str(response.target.order_id),
                        "active_order_no": response.target.order_no,
                        "active_case_id": str(response.target.case_id),
                    } if response.intent == IntentType.INVESTIGATE_CASE and response.reply_type in {"answer", "confirmation_required"} and response.target is not None else {}),
                },
                as_node="model",
            )

            state = (await self.agent.aget_state(config)).values
            settings = get_settings()
            compact = compact_history(state, keep_turns=settings.history_turns,
                summary_chars=settings.summary_max_chars,
                byte_budget=max(2000, settings.model_input_token_budget // 2))
            if compact:
                await self.agent.aupdate_state(config, compact, as_node="model")

            return response
