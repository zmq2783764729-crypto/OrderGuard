import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.chat_session import ChatSession


class ChatSessionRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def list_owned(self, tenant_id: uuid.UUID, actor_id: str, limit: int = 50):
        return list(await self.session.scalars(
            select(ChatSession).where(
                ChatSession.tenant_id == tenant_id, ChatSession.actor_id == actor_id,
            ).order_by(ChatSession.updated_at.desc(), ChatSession.id.desc()).limit(limit)
        ))

    async def create(
        self,
        tenant_id: uuid.UUID,
        actor_id: str,
    ) -> ChatSession:
        conversation = ChatSession(
            tenant_id=tenant_id,
            actor_id=actor_id,
        )

        self.session.add(conversation)
        await self.session.flush()
        return conversation

    async def get_owned(
        self,
        conversation_id: uuid.UUID,
        tenant_id: uuid.UUID,
        actor_id: str,
    ) -> ChatSession | None:
        statement = select(ChatSession).where(
            ChatSession.id == conversation_id,
            ChatSession.tenant_id == tenant_id,
            ChatSession.actor_id == actor_id,
        )

        return await self.session.scalar(statement)
