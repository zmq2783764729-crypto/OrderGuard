from datetime import datetime

from pydantic import BaseModel, Field, model_validator

from app.domain.enums import ActionType, AnomalyType, RiskLevel


class EvidenceItem(BaseModel):      #订单问题  问题来源  问题原因
    source_type: str = Field(description="证据来源类型")
    source_id: str = Field(description="来源记录标识")
    fact: str = Field(min_length=1, max_length=500)


class ProposedAction(BaseModel):    #系统建议采取什么行动，以及为什么采取这个行动。
    action_type: ActionType     #自定义的动作类型
    reason: str = Field(min_length=1, max_length=500)
    task_type: str | None = None    #运营任务类型
    notification_template: str | None = None    #发送通知


class ActionPlan(BaseModel):
    anomaly_type: AnomalyType   #Agent当前调查的异常类型
    anomaly_still_active: bool  #如果异常已经恢复  优先关闭而不是继续处置
    diagnosis: str = Field(min_length=1, max_length=1000)   #面向运营人员的诊断摘要
    risk_level: RiskLevel   #Agent建议风险等级
    evidence: list[EvidenceItem] = Field(default_factory=list, max_length=20)   #结构化证据  上文定义
    actions: list[ProposedAction] = Field(default_factory=list, max_length=5)   #最多5个候选动作 防止无限扩张
    requires_approval: bool #是否需要人工批准 服务端仍会根据动作和风险覆盖判断。
    next_check_at: datetime | None = None   #后续复查时间
    escalation_condition: str | None = Field(default=None, max_length=500)  #什么情况下升级人工
    missing_information: list[str] = Field(default_factory=list, max_length=10) #缺少的信息  非空时弹NEED_MORE_INFORMATION

    @model_validator(mode="after")  #在 Pydantic 完成模型字段的常规验证和解析之后，执行自定义验证。
    def check_action_shape(self) -> "ActionPlan":
        for action in self.actions:
            if (
                action.action_type == ActionType.CREATE_OPERATION_TASK
                and not action.task_type
            ):
                raise ValueError("创建运营任务时必须提供task_type")

            if (
                action.action_type == ActionType.SEND_CUSTOMER_NOTIFICATION
                and not action.notification_template
            ):
                raise ValueError("发送通知时必须提供notification_template")

        return self
