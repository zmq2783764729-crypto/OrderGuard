import uuid
from datetime import datetime

from sqlalchemy import DateTime, Enum, ForeignKey, Integer, String, text, Index
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin
from app.domain.enums import AnomalyType, CaseStatus, RiskLevel


class AnomalyCase(TimestampMixin, Base):        #记录发生了什么异常，以及异常目前处于什么状态。
    __tablename__ = "anomaly_cases"

    __table_args__ = (
        Index(
            "uq_active_case_per_order_anomaly",
            "tenant_id",
            "order_id",
            "anomaly_type",
            unique=True,
            postgresql_where=text(
                "status NOT IN ('RESOLVED', 'CANCELLED')"
            ),
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(          #异常的唯一编号
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(   #异常来源企业
        UUID(as_uuid=True),
        nullable=False,
        index=True,
    )
    order_id: Mapped[uuid.UUID] = mapped_column(    #异常来源订单
        UUID(as_uuid=True),
        ForeignKey("orders.id"),
        nullable=False,
        index=True,
    )
    anomaly_type: Mapped[AnomalyType] = mapped_column(
        Enum(AnomalyType, name="anomaly_type"),
        nullable=False,
    )
    status: Mapped[CaseStatus] = mapped_column(
        Enum(CaseStatus, name="case_status"),
        default=CaseStatus.DETECTED,
        nullable=False,
        index=True,
    )
    risk_level: Mapped[RiskLevel] = mapped_column(
        Enum(RiskLevel, name="risk_level"),
        default=RiskLevel.MEDIUM,
        nullable=False,
    )
    rule_version: Mapped[str] = mapped_column(String(50), nullable=False)

    detection_evidence: Mapped[list[dict]] = mapped_column(
        JSONB,
        default=list,
        server_default=text("'[]'::jsonb"),
        nullable=False,
    )

    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    next_check_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        index=True,
    )
    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    monitor_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    investigation_attempt_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    investigation_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
