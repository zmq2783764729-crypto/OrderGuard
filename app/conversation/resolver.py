from app.conversation.context import ChatContext
from app.conversation.schemas import ChatTarget, IntentResult
from app.db.repositories.case_repository import CaseRepository
from app.db.repositories.order_repository import OrderRepository


class TargetResolutionError(ValueError):
    def __init__(
        self,
        message: str,
        *,
        reply_type: str = "clarification",
    ):
        super().__init__(message)
        self.reply_type = reply_type


async def resolve_case_target(
    context: ChatContext,
    intent: IntentResult,
    message: str,
) -> ChatTarget:
    if intent.order_no is None:
        raise TargetResolutionError("请提供订单号。")

    # 当前没有会话记忆，明确选择的 Case ID 应出现在本轮原话中。
    if (
        intent.case_id is not None
        and str(intent.case_id) not in message.lower()
    ):
        raise TargetResolutionError(
            "请明确提供需要解释的 Case ID。"
        )

    async with context.session_factory() as session:
        order = await OrderRepository(session).get_by_order_no(
            tenant_id=context.tenant_id,
            order_no=intent.order_no,
        )

        if order is None:
            raise TargetResolutionError(
                "未找到该订单。",
                reply_type="error",
            )

        repository = CaseRepository(session)

        if intent.case_id is not None:
            case = await repository.get_by_id(
                tenant_id=context.tenant_id,
                case_id=intent.case_id,
            )

            if case is None or case.order_id != order.id:
                raise TargetResolutionError(
                    "未找到匹配的订单和 Case。",
                    reply_type="error",
                )

        else:
            # 只需两条，就能判断是否存在歧义。
            cases = await repository.list_cases(
                tenant_id=context.tenant_id,
                order_id=order.id,
                limit=2,
            )

            if not cases:
                raise TargetResolutionError(
                    "该订单没有已有 Case，无法解释某次异常检测；"
                    "可以先查询最新物流。",
                    reply_type="answer",
                )

            if len(cases) > 1:
                raise TargetResolutionError(
                    "该订单存在多个 Case。"
                    "请提供订单号和具体 Case ID 后再查询。"
                )

            case = cases[0]

        return ChatTarget(
            order_no=order.order_no,
            order_id=order.id,
            case_id=case.id,
        )