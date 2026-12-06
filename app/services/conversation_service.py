import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from app.conversation.context import ChatContext
from app.db.repositories.chat_session_repository import (
    ChatSessionRepository,
)


class ConversationNotFound(LookupError):
    pass


class ConversationService:
    def __init__(self):
        self._locks: dict[uuid.UUID, asyncio.Lock] = {}

    async def create(
        self,
        context: ChatContext,
    ) -> uuid.UUID:
        async with context.session_factory() as session:
            conversation = await ChatSessionRepository(
                session
            ).create(
                tenant_id=context.tenant_id,
                actor_id=context.actor_id,
            )

            conversation_id = conversation.id
            await session.commit()
            return conversation_id

    async def require_owned(
        self,
        conversation_id: uuid.UUID,
        context: ChatContext,
    ) -> None:
        async with context.session_factory() as session:
            conversation = await ChatSessionRepository(
                session
            ).get_owned(
                conversation_id=conversation_id,
                tenant_id=context.tenant_id,
                actor_id=context.actor_id,
            )

            if conversation is None:
                raise ConversationNotFound("会话不存在")

    @asynccontextmanager
    async def access(
        self,
        conversation_id: uuid.UUID,
        context: ChatContext,
    ) -> AsyncIterator[dict]:
        # 验证通过后才分配该会话的锁。
        await self.require_owned(conversation_id, context)

        lock = self._locks.setdefault(
            conversation_id,
            asyncio.Lock(),
        )

        async with lock:
            # 等待期间会话可能被删除，因此再次检查。
            await self.require_owned(conversation_id, context)

            yield {
                "configurable": {
                    "thread_id": str(conversation_id),
                }
            }