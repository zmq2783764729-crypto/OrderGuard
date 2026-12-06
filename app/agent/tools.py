from langchain.tools import ToolRuntime
from langchain_core.tools import tool

from app.agent.context import AgentContext
from app.services.case_query_service import CaseQueryService
from app.domain.policies import OPERATION_POLICIES

@tool
async def query_order(
    runtime: ToolRuntime[AgentContext],
) -> dict:
    """查询当前 Case 的订单状态、金额、付款和发货时间。
        用于核实订单基本事实。时间为 ISO 8601 格式，null 表示未记录。
        查询范围由服务端固定，无需传入订单 ID。只读，不返回物流轨迹。
    """
    context = runtime.context

    if context.gateway is not None:
        return await context.gateway.for_case("get_order", context)

    async with context.session_factory() as session:
        service = CaseQueryService(session)
        order = await service.get_order_for_case(
            tenant_id=context.tenant_id,
            case_id=context.case_id,
        )

    return {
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
    }

@tool
async def query_logistics(
    runtime: ToolRuntime[AgentContext],
) -> dict:
    """查询当前 Case 订单的最新物流、脱敏运单号及未更新小时数。

    用于核实物流停滞或恢复情况。时间为 ISO 8601 格式，
    null 表示没有物流记录。查询范围由服务端固定，操作只读。
    """
    context = runtime.context

    if context.gateway is not None:
        result = await context.gateway.for_case("get_logistics", context)
        return result

    async with context.session_factory() as session:
        service = CaseQueryService(session)

        return await service.get_logistics_for_case(
            tenant_id=context.tenant_id,
            case_id=context.case_id,
            now=context.clock.now(),
        )

@tool
async def search_operation_policy(
    runtime: ToolRuntime[AgentContext],
) -> list[dict]:
    """读取当前 Case 异常类型对应的运营政策和允许动作。

    制定处理计划前调用。无匹配政策时返回空列表，
    表示缺少政策依据，不代表允许任意操作。
    """
    context = runtime.context

    if context.gateway is not None:
        result = await context.gateway.for_case("get_operation_policy", context)
        return [result["policy"]] if result.get("policy") else []

    async with context.session_factory() as session:
        service = CaseQueryService(session)
        case = await service.get_case(
            tenant_id=context.tenant_id,
            case_id=context.case_id,
        )

    policy = OPERATION_POLICIES.get(case.anomaly_type)

    if policy is None:
        return []

    return [policy]

investigation_tools = [
    query_order,
    query_logistics,
    search_operation_policy,
]
