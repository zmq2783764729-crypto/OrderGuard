import uuid
from app.domain.detection import calculate_detection_stall_hours
from app.domain.policies import OPERATION_POLICIES
from app.db.repositories.case_repository import CaseRepository
from langchain.tools import ToolRuntime
from langchain_core.tools import tool
from app.services.case_query_service import (
    CaseQueryError,
    CaseQueryService,
)

from app.conversation.context import ChatContext
from app.db.repositories.order_repository import OrderRepository
from app.db.repositories.plan_repository import PlanRepository


@tool
async def get_order(
    order_no: str,
    runtime: ToolRuntime[ChatContext],
) -> dict:
    """根据明确的业务订单号查询订单基本信息。

    返回订单状态、金额、付款及发货时间。
    不返回物流记录；未找到订单时返回 found=false。
    不要猜测订单号，缺少订单号时应向用户追问。
    """
    context = runtime.context

    if getattr(context, "gateway", None) is not None:
        return await context.gateway.call("get_order", {"order_no": order_no}, context)

    async with context.session_factory() as session:
        repository = OrderRepository(session)
        order = await repository.get_by_order_no(
            tenant_id=context.tenant_id,
            order_no=order_no,
        )

        if order is None:
            return {
                "found": False,
                "message": "未找到该订单",
                "sources": [],
            }

        return {
            "found": True,
            "order_id": str(order.id),
            "order_no": order.order_no,
            "status": order.status,
            "total_amount": str(order.total_amount),
            "paid_at": (
                order.paid_at.isoformat()
                if order.paid_at else None
            ),
            "shipped_at": (
                order.shipped_at.isoformat()
                if order.shipped_at else None
            ),
            "queried_at": context.clock.now().isoformat(),
            "sources": [
                {"type": "order", "id": str(order.id)}
            ],
        }

@tool
async def get_logistics(
    order_no: str,
    runtime: ToolRuntime[ChatContext],
) -> dict:
    """查询指定订单的最新物流事件、脱敏运单号和未更新小时数。

    order_no 来自用户明确提供的订单号或服务端已核验的当前对象。
    found=false 表示未找到订单。
    has_logistics=false 表示订单存在，但没有物流记录，
    不代表物流恢复，也不能解释为零小时未更新。
    """
    context = runtime.context

    if getattr(context, "gateway", None) is not None:
        return await context.gateway.call("get_logistics", {"order_no": order_no}, context)

    async with context.session_factory() as session:
        service = CaseQueryService(session)

        try:
            logistics = await service.get_logistics_by_order_no(
                tenant_id=context.tenant_id,
                order_no=order_no,
                now=context.clock.now(),
            )
        except CaseQueryError:
            return {
                "found": False,
                "message": "未找到该订单",
                "sources": [],
            }

    sources = [
        {
            "type": "order",
            "id": logistics["order_id"],
        }
    ]

    has_logistics = logistics["event_id"] is not None

    if has_logistics:
        sources.append({
            "type": "logistics",
            "id": logistics["event_id"],
        })

    return {
        **logistics,
        "found": True,
        "has_logistics": has_logistics,
        "sources": sources,
    }

@tool
async def get_case(
    order_no: str,
    case_id: uuid.UUID,
    runtime: ToolRuntime[ChatContext],
) -> dict:
    """读取指定订单下某个 Case 的状态和历史检测证据。

    case_id 应来自用户明确指定，或该订单唯一的 Case 候选。
    多个候选时应先追问，不能默认选择最新一个。
    检测证据描述当时的检测结果，不代表异常目前仍然存在。
    本工具只读，不创建计划，也不改变 Case 状态。
    """
    context = runtime.context

    if getattr(context, "gateway", None) is not None:
        return await context.gateway.call("get_case", {"order_no": order_no, "case_id": str(case_id)}, context)

    not_found = {
        "found": False,
        "message": "未找到匹配的订单和 Case",
        "sources": [],
    }

    async with context.session_factory() as session:
        order = await OrderRepository(session).get_by_order_no(
            tenant_id=context.tenant_id,
            order_no=order_no,
        )

        if order is None:
            return not_found

        case = await CaseRepository(session).get_by_id(
            tenant_id=context.tenant_id,
            case_id=case_id,
        )

        if case is None or case.order_id != order.id:
            return not_found

        # 只返回证据的指定字段，并限制数量和文本长度。
        evidence = [
            {
                "field_name": str(
                    item.get("field_name", "")
                )[:100],
                "observed_value": str(
                    item.get("observed_value", "")
                )[:500],
                "expected_condition": str(
                    item.get("expected_condition", "")
                )[:500],
            }
            for item in case.detection_evidence[:20]
            if isinstance(item, dict)
        ]

        return {
            "found": True,
            "order_id": str(order.id),
            "order_no": order.order_no,
            "case_id": str(case.id),
            "anomaly_type": case.anomaly_type.value,
            "status": case.status.value,
            "version": case.version,
            "monitor_count": case.monitor_count,
            "rule_version": case.rule_version,
            "detected_at": case.detected_at.isoformat(),
            "hours_without_update_at_detection": (
                calculate_detection_stall_hours(
                    detected_at=case.detected_at,
                    evidence=case.detection_evidence,
                )
            ),
            "detection_evidence": evidence,
            "queried_at": context.clock.now().isoformat(),
            "sources": [
                {"type": "order", "id": str(order.id)},
                {"type": "case", "id": str(case.id)},
            ],
        }

@tool
async def list_cases(
    order_no: str,
    runtime: ToolRuntime[ChatContext],
) -> dict:
    """查询指定订单已有的异常 Case 列表。

    用于发现异常记录及其当前状态。
    没有 Case 不代表订单已恢复，也不得创建 Case。
    存在多个 Case 时，应让用户选择，不能默认选最新一个。
    本工具只返回摘要，不返回完整检测证据。
    """
    context = runtime.context

    if getattr(context, "gateway", None) is not None:
        return await context.gateway.call("list_cases", {"order_no": order_no}, context)

    async with context.session_factory() as session:
        order = await OrderRepository(session).get_by_order_no(
            tenant_id=context.tenant_id,
            order_no=order_no,
        )

        if order is None:
            return {
                "found": False,
                "message": "未找到该订单",
                "sources": [],
            }

        cases = await CaseRepository(session).list_cases(
            tenant_id=context.tenant_id,
            order_id=order.id,
            limit=21,
        )

        # 多取一条，用来判断结果是否还有下一页。
        visible_cases = cases[:20]

        items = [
            {
                "case_id": str(case.id),
                "anomaly_type": case.anomaly_type.value,
                "status": case.status.value,
                "detected_at": case.detected_at.isoformat(),
            }
            for case in visible_cases
        ]

        return {
            "found": True,
            "order_id": str(order.id),
            "order_no": order.order_no,
            "has_cases": bool(cases),
            "requires_case_selection": len(cases) > 1,
            "has_more": len(cases) > 20,
            "cases": items,
            "queried_at": context.clock.now().isoformat(),
            "sources": [
                {"type": "order", "id": str(order.id)},
                *[
                    {"type": "case", "id": str(case.id)}
                    for case in visible_cases
                ],
            ],
        }
@tool
async def get_operation_policy(
    order_no: str,
    case_id: uuid.UUID,
    runtime: ToolRuntime[ChatContext],
) -> dict:
    """读取指定订单和 Case 对应的当前运营政策。

    政策按数据库中 Case 的异常类型选择，
    不接受模型自行指定异常类型。
    没有匹配政策表示缺少政策依据，不代表允许任意操作。
    政策列出的动作也不构成审批或执行授权。
    """
    context = runtime.context

    if getattr(context, "gateway", None) is not None:
        return await context.gateway.call("get_operation_policy", {"order_no": order_no, "case_id": str(case_id)}, context)

    not_found = {
        "found": False,
        "message": "未找到匹配的订单和 Case",
        "sources": [],
    }

    async with context.session_factory() as session:
        order = await OrderRepository(session).get_by_order_no(
            tenant_id=context.tenant_id,
            order_no=order_no,
        )

        if order is None:
            return not_found

        case = await CaseRepository(session).get_by_id(
            tenant_id=context.tenant_id,
            case_id=case_id,
        )

        if case is None or case.order_id != order.id:
            return not_found

        policy = OPERATION_POLICIES.get(case.anomaly_type)

        sources = [
            {"type": "order", "id": str(order.id)},
            {"type": "case", "id": str(case.id)},
        ]

        if policy is not None:
            sources.append({
                "type": "policy",
                "id": policy["policy_id"],
            })

        return {
            "found": True,
            "has_policy": policy is not None,
            "order_id": str(order.id),
            "order_no": order.order_no,
            "case_id": str(case.id),
            "anomaly_type": case.anomaly_type.value,
            "policy": policy,
            "queried_at": context.clock.now().isoformat(),
            "sources": sources,
        }

@tool
async def get_latest_plan(order_no: str, case_id: uuid.UUID, runtime: ToolRuntime[ChatContext]) -> dict:
    """读取指定订单和 Case 的最新已保存计划；无计划时不生成、不审批。"""
    context = runtime.context
    if getattr(context, "gateway", None) is not None:
        return await context.gateway.call("get_latest_plan", {"order_no": order_no, "case_id": str(case_id)}, context)
    async with context.session_factory() as session:
        order = await OrderRepository(session).get_by_order_no(tenant_id=context.tenant_id, order_no=order_no)
        case = await CaseRepository(session).get_by_id(tenant_id=context.tenant_id, case_id=case_id)
        if order is None or case is None or case.order_id != order.id:
            return {"found": False, "message": "未找到匹配的订单和 Case", "sources": []}
        plan = await PlanRepository(session).get_latest_for_case(context.tenant_id, case_id)
        sources = [{"type": "order", "id": str(order.id)}, {"type": "case", "id": str(case.id)}]
        if plan is not None:
            sources.append({"type": "plan", "id": str(plan.id)})
        return {
            "found": True, "order_id": str(order.id), "order_no": order.order_no,
            "case_id": str(case.id), "has_plan": plan is not None,
            "plan": None if plan is None else {
                "id": str(plan.id), "version": plan.version, "is_valid": plan.is_valid,
                "requires_approval": plan.requires_approval, "plan_hash": plan.plan_hash,
                "content": plan.plan_json, "validation_errors": plan.validation_errors,
            }, "queried_at": context.clock.now().isoformat(), "sources": sources,
        }


conversation_tools = [
    get_order,
    get_logistics,
    list_cases,
    get_case,
    get_operation_policy,
    get_latest_plan,
]
