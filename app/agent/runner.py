from datetime import timedelta

from app.agent.context import AgentContext
from app.agent.factory import build_investigation_agent
from app.agent.schemas import ActionPlan
from app.core.config import get_settings
from app.services.case_query_service import CaseQueryService


async def run_investigation(
    context: AgentContext,
) -> ActionPlan:
    settings = get_settings()

    if context.gateway is not None:
        case_info = await context.gateway.for_case("get_case", context)
        anomaly_type_value = case_info["anomaly_type"]
        escalation_allowed = case_info.get("monitor_count", 0) >= settings.max_monitor_count
    else:
        async with context.session_factory() as session:
            service = CaseQueryService(session)
            case = await service.get_case(tenant_id=context.tenant_id, case_id=context.case_id)
            anomaly_type_value = case.anomaly_type.value
            escalation_allowed = case.monitor_count >= settings.max_monitor_count
    now = context.clock.now()
    next_check_at = now + timedelta(
        hours=settings.logistics_recheck_hours,
    )

    agent = build_investigation_agent()

    result = await agent.ainvoke(
        {
            "messages": [
                {
                    "role": "user",
                    "content": (
                        f"请调查当前 Case：{context.case_id}。\n"
                        f"异常类型：{anomaly_type_value}。\n"
                        f"当前时间：{now.isoformat()}。\n"
                        "物流停滞阈值："
                        f"{settings.logistics_stalled_hours}小时。\n"
                        "如果异常仍存在且需要继续观察，"
                        f"建议复查时间：{next_check_at.isoformat()}。\n"
                        "请查询订单、物流和政策后生成 ActionPlan。"
                        f"服务端是否允许当前执行升级人工动作："
                        f"{escalation_allowed}。\n"
                    ),
                }
            ]
        },
        context=context,
    )

    plan = result.get("structured_response")

    if not isinstance(plan, ActionPlan):
        raise RuntimeError("Agent未返回有效的ActionPlan")

    return plan
