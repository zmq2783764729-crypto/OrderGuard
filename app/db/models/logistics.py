import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class LogisticsEvent(TimestampMixin, Base):
    __tablename__ = "logistics_events"
    __table_args__ = (
        Index(
            "ix_logistics_order_event_at",
            "order_id",
            "event_at",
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
    order_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("orders.id"),
        nullable=False,
    )
    carrier: Mapped[str] = mapped_column(       #承运商
        String(50),
        nullable=False,
    )
    tracking_no: Mapped[str] = mapped_column(       #物流单号
        String(100),
        nullable=False,
    )
    event_description: Mapped[str] = mapped_column(     #物流事件描述
        Text,
        nullable=False,
    )
    event_at: Mapped[datetime] = mapped_column(     #物流事件实际发生时间
        DateTime(timezone=True),
        nullable=False,
    )