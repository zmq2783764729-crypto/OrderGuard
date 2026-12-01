import uuid

from sqlalchemy import ForeignKey, Integer, JSON, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin
from app.domain.enums import ActionType


class ActionExecution(TimestampMixin, Base):    #记录系统针对异常采取了什么动作、执行了多少次、执行结果是什么。
    __tablename__ = "action_executions"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_action_idempotency_key"),
    )

    id: Mapped[uuid.UUID] = mapped_column(      #执行记录的编号
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    case_id: Mapped[uuid.UUID] = mapped_column(     #对应异常编号
        UUID(as_uuid=True),
        ForeignKey("anomaly_cases.id"),
        nullable=False,
        index=True,
    )
    plan_id: Mapped[uuid.UUID] = mapped_column(     #处理方案编号
        UUID(as_uuid=True),
        ForeignKey("action_plan_versions.id"),
        nullable=False,
    )
    action_index: Mapped[int] = mapped_column(Integer, nullable=False)      #方案中 第几个动作
    action_type: Mapped[ActionType] = mapped_column(String(50), nullable=False)     #动作类型
    idempotency_key: Mapped[str] = mapped_column(String(64), nullable=False)        #幂等键
    status: Mapped[str] = mapped_column(String(30), nullable=False)     #执行状态
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)      #尝试执行次数
    request_json: Mapped[dict] = mapped_column(JSON, nullable=False)        #执行请求参数
    result_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)       #执行结果
