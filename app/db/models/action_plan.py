import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.domain.enums import RiskLevel

#保存 Agent 每一次提出的处理方案，并保证“批准的方案”和“最终执行的方案”是同一份内容。
#某个异常 Case 的某一版处理计划
class ActionPlanVersion(Base):
    __tablename__ = "action_plan_versions"
    __table_args__ = (
        UniqueConstraint(
            "case_id",
            "version",
            name="uq_action_plan_case_version",
        ),
        CheckConstraint(
            "version >= 1",
            name="ck_action_plan_version_positive",
        ),
        CheckConstraint(
            "char_length(plan_hash) = 64",
            name="ck_action_plan_hash_length",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
        index=True,
    )
    case_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("anomaly_cases.id"),
        nullable=False,
        index=True,
    )
    version: Mapped[int] = mapped_column(       #第几版计划
        Integer,
        nullable=False,
    )
    plan_json: Mapped[dict] = mapped_column(    #保存完整的结构化 ActionPlan计划内容
        JSONB,
        nullable=False,
    )
    plan_hash: Mapped[str] = mapped_column(     #完整计划的hash
        String(64),
        nullable=False,
        index=True,
    )
    risk_level: Mapped[RiskLevel] = mapped_column(
        Enum(RiskLevel, name="risk_level"),
        nullable=False,
    )
    requires_approval: Mapped[bool] = mapped_column(        #是否必须人工审批
        Boolean,
        nullable=False,
    )
    is_valid: Mapped[bool] = mapped_column(     #计划是否通过程序校验
        Boolean,
        nullable=False,
    )
    validation_errors: Mapped[list[str]] = mapped_column(       #没通过校验的原因
        JSONB,
        default=list,
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(       #计划保存时间
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )