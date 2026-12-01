import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import DateTime, Numeric, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class Order(TimestampMixin, Base):
    __tablename__ = "orders"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "order_no",
            name="uq_order_tenant_order_no",
        ),
        UniqueConstraint(
            "tenant_id",
            "demo_scenario",
            name="uq_order_tenant_demo_scenario",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(      #内部关联的 外键编号
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
        index=True,
    )
    order_no: Mapped[str] = mapped_column(  #订单编号
        String(50),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(    #状态
        String(30),
        nullable=False,
        index=True,
    )
    total_amount: Mapped[Decimal] = mapped_column(  #订单金额
        Numeric(12, 2),
        nullable=False,
    )
    paid_at: Mapped[datetime | None] = mapped_column(   #付款时间
        DateTime(timezone=True),
        nullable=True,
    )
    shipped_at: Mapped[datetime | None] = mapped_column(    #发货时间
        DateTime(timezone=True),
        nullable=True,
    )
    customer_note: Mapped[str | None] = mapped_column(  #客户备注
        Text,
        nullable=True,
    )
    demo_scenario: Mapped[str | None] = mapped_column(  #模拟数据场景
        String(50),
        nullable=True,
        index=True,
    )