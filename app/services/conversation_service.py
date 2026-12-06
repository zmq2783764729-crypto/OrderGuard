import asyncio
import uuid
import base64
import hashlib
import hmac
import json
import secrets
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from app.conversation.context import ChatContext
from app.db.repositories.chat_session_repository import (
    ChatSessionRepository,
)


class ConversationNotFound(LookupError):
    pass


class ConversationService:
    def __init__(self, *, confirmation_secret: str | None = None):
        self._locks: dict[uuid.UUID, asyncio.Lock] = {}
        self._confirmation_secret = (confirmation_secret or secrets.token_hex(32)).encode()

    def issue_confirmation(self, context, conversation_id, case_id, version):
        payload = json.dumps({
            "tenant": str(context.tenant_id), "actor": context.actor_id,
            "conversation": str(conversation_id), "case": str(case_id),
            "version": version, "expires": int(time.time()) + 300,
        }, sort_keys=True).encode()
        body = base64.urlsafe_b64encode(payload).decode().rstrip("=")
        signature = hmac.new(self._confirmation_secret, body.encode(), hashlib.sha256).hexdigest()
        return body + "." + signature

    def verify_confirmation(self, token, context, conversation_id, case_id):
        try:
            body, signature = token.split(".")
            expected = hmac.new(self._confirmation_secret, body.encode(), hashlib.sha256).hexdigest()
            if not hmac.compare_digest(expected, signature):
                raise ValueError()
            payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
            if any(payload.get(key) != value for key, value in {
                "tenant": str(context.tenant_id), "actor": context.actor_id,
                "conversation": str(conversation_id), "case": str(case_id),
            }.items()) or payload["expires"] < time.time():
                raise ValueError()
            return int(payload["version"])
        except (ValueError, KeyError, TypeError) as exc:
            raise ValueError("确认凭据无效或过期，请重新提出调查请求") from exc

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

            conversation_id = uuid.UUID(str(conversation.id))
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
