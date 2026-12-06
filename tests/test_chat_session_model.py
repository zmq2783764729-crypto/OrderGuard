import uuid

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.db.models.chat_session import ChatSession
from app.db.repositories.chat_session_repository import ChatSessionRepository


@pytest.fixture
async def sessions():
    engine = create_async_engine(get_settings().database_url)
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            try:
                yield async_sessionmaker(
                    bind=connection, expire_on_commit=False,
                    join_transaction_mode="create_savepoint",
                )
            finally:
                await transaction.rollback()
    finally:
        await engine.dispose()


async def test_session_metadata_survives_session_reload(sessions):
    tenant_id = uuid.uuid4()
    async with sessions() as session:
        conversation = ChatSession(tenant_id=tenant_id, actor_id="TEST:operator")
        session.add(conversation)
        await session.commit()
        conversation_id = conversation.id
        assert isinstance(conversation_id, uuid.UUID)
    async with sessions() as session:
        loaded = await session.get(ChatSession, conversation_id)
        assert loaded.tenant_id == tenant_id
        assert loaded.actor_id == "TEST:operator"
        assert loaded.created_at.utcoffset() is not None
        assert loaded.updated_at.utcoffset() is not None


async def test_one_operator_can_have_multiple_independent_conversations(sessions):
    tenant_id = uuid.uuid4()
    async with sessions() as session:
        first = ChatSession(tenant_id=tenant_id, actor_id="TEST:operator")
        second = ChatSession(tenant_id=tenant_id, actor_id="TEST:operator")
        session.add_all([first, second])
        await session.flush()
        assert first.id != second.id


async def test_repository_creates_and_reads_owned_session_after_reload(sessions):
    tenant_id = uuid.uuid4()
    async with sessions() as session:
        conversation = await ChatSessionRepository(session).create(tenant_id, "TEST:owner")
        conversation_id = conversation.id
        await session.commit()
    async with sessions() as session:
        found = await ChatSessionRepository(session).get_owned(
            conversation_id, tenant_id, "TEST:owner",
        )
        assert found.id == conversation_id
        assert found.tenant_id == tenant_id
        assert found.actor_id == "TEST:owner"


@pytest.mark.parametrize("mismatch", ["tenant", "actor", "id"])
async def test_repository_does_not_reveal_other_users_conversation(sessions, mismatch):
    tenant_id = uuid.uuid4()
    async with sessions() as session:
        conversation = await ChatSessionRepository(session).create(tenant_id, "TEST:owner")
        conversation_id = conversation.id
        await session.commit()
    async with sessions() as session:
        repository = ChatSessionRepository(session)
        denied = await repository.get_owned(
            uuid.uuid4() if mismatch == "id" else conversation_id,
            uuid.uuid4() if mismatch == "tenant" else tenant_id,
            "TEST:other" if mismatch == "actor" else "TEST:owner",
        )
        assert denied is None
        assert await repository.get_owned(conversation_id, tenant_id, "TEST:owner") is not None


async def test_repository_flush_does_not_commit_conversation(sessions):
    tenant_id = uuid.uuid4()
    async with sessions() as session:
        conversation = await ChatSessionRepository(session).create(tenant_id, "TEST:owner")
        conversation_id = conversation.id
        await session.rollback()
    async with sessions() as session:
        assert await ChatSessionRepository(session).get_owned(
            conversation_id, tenant_id, "TEST:owner",
        ) is None
