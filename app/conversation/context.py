import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.clock import Clock


@dataclass(frozen=True)
class ChatContext:
    tenant_id: uuid.UUID
    actor_id: str
    session_factory: async_sessionmaker[AsyncSession]
    clock: Clock
    gateway: Any = None
    response_style: str = "concise"
