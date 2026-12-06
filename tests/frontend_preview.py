"""Local UI QA: real MCP/database with a scripted model, no external LLM calls.

Run: python -m tests.frontend_preview --port 8765
All preview-owned sessions and preferences are removed on graceful shutdown.
"""
import argparse
import json
import uuid
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
import re
from sqlalchemy import delete
from unittest.mock import patch

import uvicorn

from evals.evaluate_assistant import OfflineRouter, OfflineModel
from app.agent import factory
from app.conversation import assistant as assistant_module
from app.runtime import application_runtime, run_async
from app.main import create_app
from app.db.repositories.chat_session_repository import ChatSessionRepository
from app.db.session import engine
from app.conversation.schemas import IntentResult
from app.agent.schemas import ActionPlan
from app.services import investigation_service


class PreviewRouter(OfflineRouter):
    async def recognize(self, message):
        if "生成" in message or "调查" in message:
            order = re.search(r"DEMO-[A-Z]+-\d+", message)
            return IntentResult(intent="INVESTIGATE_CASE", order_no=order.group() if order else None,
                use_current_target=order is None)
        return await super().recognize(message)


async def preview_investigation(context):
    data = await context.gateway.for_case("get_case", context)
    return ActionPlan.model_validate({
        "anomaly_type": data["anomaly_type"], "anomaly_still_active": True,
        "diagnosis": "物流停滞超过检测阈值，建议通知客户物流延迟，并由运营跟进。此为离线联调建议。",
        "risk_level": "MEDIUM", "requires_approval": True,
        "actions": [{"action_type": "SEND_CUSTOMER_NOTIFICATION", "reason": "说明物流延迟情况", "notification_template": "LOGISTICS_DELAY_NOTICE"}],
        "next_check_at": context.clock.now() + timedelta(hours=12),
    })


class PreviewModel(OfflineModel):
    def _generate(self, *args, **kwargs):
        result = super()._generate(*args, **kwargs)
        message = result.generations[0].message
        for call in message.tool_calls:
            if call["name"] != "ChatReplyResponse":
                continue
            answer = call["args"]["answer"]
            if not answer.startswith("演示查询结果："):
                continue
            facts = json.loads(answer.split("：", 1)[1])
            pieces = []
            if "get_order" in facts:
                value = facts["get_order"]
                pieces.append(f"订单 **{value['order_no']}** 当前为 **已发货（{value['status']}）**。\n\n订单金额 **{value['total_amount']} 元**。信息来自本轮订单查询。")
            if "get_logistics" in facts:
                value = facts["get_logistics"]
                pieces.append(f"已为你查询 **{value['order_no']}** 的最新物流：\n\n- 最新节点：{value['last_event'] or '暂无物流记录'}\n- 记录时间：{value['last_event_at'] or '未记录'}\n- 未更新时长：**{value['hours_since_last_event']} 小时**\n\n以上按演示时钟计算。")
            if "get_case" in facts:
                value = facts["get_case"]
                pieces.append(f"这条异常记录属于 **物流停滞**。\n\n- 检测时未更新时长：**{value['hours_without_update_at_detection']} 小时**\n- 检测规则版本：`{value['rule_version']}`\n- Case 状态：`{value['status']}`\n\n这是历史检测证据。要确认目前是否仍异常，需要重新读取最新物流。")
            if "get_latest_plan" in facts:
                value = facts["get_latest_plan"]
                pieces = ["已有处理计划，未重新生成：\n" + json.dumps(value["plan"], ensure_ascii=False)] if value.get("has_plan") else pieces + ["该 Case 暂无已保存计划。"]
            call["args"]["answer"] = "\n\n".join(pieces)
        return result


@asynccontextmanager
async def preview_lifespan(app):
    actor = "TEST:UI:" + uuid.uuid4().hex
    order_id = uuid.uuid4()
    try:
        with patch.object(factory, "build_model", lambda **kwargs: PreviewModel()), patch.object(assistant_module, "IntentRouter", PreviewRouter), patch.object(investigation_service, "run_investigation", preview_investigation):
            async with application_runtime() as resources:
                resources.context = replace(resources.context, actor_id=actor)
                app.state.runtime = resources
                from app.db.models.order import Order
                from app.db.models.case import AnomalyCase
                from app.db.models.logistics import LogisticsEvent
                from app.db.models.action_plan import ActionPlanVersion
                from app.services.detection_service import DetectionService
                from app.domain.rules import AnomalyRuleEngine
                order_no = "DEMO-UI-" + str(int(order_id.hex[:10], 16))
                async with resources.context.session_factory() as session:
                    session.add(Order(id=order_id, tenant_id=resources.context.tenant_id, order_no=order_no,
                        status="SHIPPED", total_amount=Decimal("129.00")))
                    await session.flush()
                    session.add(LogisticsEvent(tenant_id=resources.context.tenant_id, order_id=order_id,
                        carrier="DEMO", tracking_no="UI-TEST", event_description="离线联调：快件到达转运中心",
                        event_at=resources.context.clock.now() - timedelta(hours=60)))
                    await session.flush()
                    cases = await DetectionService(session, AnomalyRuleEngine(48), resources.context.clock).scan_order(resources.context.tenant_id, order_id)
                    case_ids = [case.id for case in cases]
                print("OFFLINE_UI_ORDER=" + order_no, flush=True)
                try:
                    yield
                finally:
                    async with resources.context.session_factory() as session:
                        sessions = await ChatSessionRepository(session).list_owned(resources.context.tenant_id, actor, limit=100)
                        ids = [row.id for row in sessions]
                    for cid in ids:
                        await resources.assistant.delete_conversation(cid, resources.context)
                    await resources.assistant.preferences.delete(resources.context)
                    async with resources.context.session_factory() as session:
                        await session.execute(delete(ActionPlanVersion).where(ActionPlanVersion.case_id.in_(case_ids)))
                        await session.execute(delete(AnomalyCase).where(AnomalyCase.id.in_(case_ids)))
                        await session.execute(delete(LogisticsEvent).where(LogisticsEvent.order_id == order_id))
                        await session.execute(delete(Order).where(Order.id == order_id))
                        await session.commit()
    finally:
        await engine.dispose()


def main():
    parser = argparse.ArgumentParser(description="离线前端联调预览，不调用真实模型")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    app = create_app()
    app.router.lifespan_context = preview_lifespan
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=args.port, loop="none"))
    @app.post("/__preview/stop", include_in_schema=False)
    async def stop_preview():
        server.should_exit = True
        return {"stopping": True}
    run_async(server.serve())


if __name__ == "__main__":
    main()
