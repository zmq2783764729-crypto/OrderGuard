import asyncio
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from app.services import conversation_service as module


@pytest.fixture
def dependencies(monkeypatch):
    session = SimpleNamespace(commit=AsyncMock())
    manager = AsyncMock()
    manager.__aenter__.return_value = session
    context = SimpleNamespace(
        tenant_id=uuid.uuid4(), actor_id="TEST:owner",
        session_factory=Mock(return_value=manager),
    )
    repository = SimpleNamespace(create=AsyncMock(), get_owned=AsyncMock())
    monkeypatch.setattr(module, "ChatSessionRepository", Mock(return_value=repository))
    return module.ConversationService(), context, repository, session, manager


async def test_create_commits_server_owned_session(dependencies):
    service, context, repository, session, manager = dependencies
    conversation_id = uuid.uuid4()
    repository.create.return_value = SimpleNamespace(id=conversation_id)
    assert await service.create(context) == conversation_id
    repository.create.assert_awaited_once_with(
        tenant_id=context.tenant_id, actor_id=context.actor_id,
    )
    session.commit.assert_awaited_once()
    manager.__aexit__.assert_awaited_once()


async def test_failed_creation_does_not_commit(dependencies):
    service, context, repository, session, manager = dependencies
    repository.create.side_effect = RuntimeError("database unavailable")
    with pytest.raises(RuntimeError):
        await service.create(context)
    session.commit.assert_not_awaited()
    manager.__aexit__.assert_awaited_once()


async def test_access_checks_owner_before_exposing_config_and_closes_sessions(dependencies):
    service, context, repository, _, manager = dependencies
    conversation_id = uuid.uuid4()
    repository.get_owned.return_value = SimpleNamespace(id=conversation_id)
    async with service.access(conversation_id, context) as config:
        assert config == {"configurable": {"thread_id": str(conversation_id)}}
        assert manager.__aexit__.await_count == 2
    assert repository.get_owned.await_count == 2
    repository.get_owned.assert_awaited_with(
        conversation_id=conversation_id, tenant_id=context.tenant_id, actor_id=context.actor_id,
    )


async def test_denied_owner_never_gets_lock_or_checkpoint_config(dependencies):
    service, context, repository, _, _ = dependencies
    repository.get_owned.return_value = None
    with pytest.raises(module.ConversationNotFound, match="^会话不存在$"):
        async with service.access(uuid.uuid4(), context):
            pytest.fail("Unauthorized caller reached checkpoint access")
    assert service._locks == {}


async def test_same_session_requests_are_serialized():
    service = module.ConversationService()
    entered, release, second_checked = asyncio.Event(), asyncio.Event(), asyncio.Event()
    checks = 0

    async def require(*args):
        nonlocal checks
        checks += 1
        if checks == 3:
            second_checked.set()

    service.require_owned = AsyncMock(side_effect=require)
    conversation_id = uuid.uuid4()
    order = []

    async def first():
        async with service.access(conversation_id, object()):
            order.append("first-enter")
            entered.set()
            await release.wait()
            order.append("first-leave")

    async def second():
        await entered.wait()
        async with service.access(conversation_id, object()):
            order.append("second-enter")

    async def run():
        first_task = asyncio.create_task(first())
        second_task = asyncio.create_task(second())
        await second_checked.wait()
        assert order == ["first-enter"]
        release.set()
        await asyncio.gather(first_task, second_task)

    await asyncio.wait_for(run(), timeout=3)
    assert order == ["first-enter", "first-leave", "second-enter"]


async def test_distinct_sessions_do_not_block_each_other():
    service = module.ConversationService()
    service.require_owned = AsyncMock()
    first_entered, second_entered, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def first():
        async with service.access(uuid.uuid4(), object()):
            first_entered.set()
            await release.wait()

    async def second():
        await first_entered.wait()
        async with service.access(uuid.uuid4(), object()):
            second_entered.set()

    async def run():
        tasks = [asyncio.create_task(first()), asyncio.create_task(second())]
        await second_entered.wait()
        release.set()
        await asyncio.gather(*tasks)

    await asyncio.wait_for(run(), timeout=3)


async def test_owner_is_rechecked_after_waiting_for_lock():
    service = module.ConversationService()
    conversation_id = uuid.uuid4()
    service.require_owned = AsyncMock(side_effect=[None, module.ConversationNotFound("会话不存在")])
    with pytest.raises(module.ConversationNotFound):
        async with service.access(conversation_id, object()):
            pytest.fail("Owner recheck was ignored")
    assert not service._locks[conversation_id].locked()


async def test_body_failure_releases_lock_for_later_requests():
    service = module.ConversationService()
    service.require_owned = AsyncMock()
    conversation_id = uuid.uuid4()
    with pytest.raises(RuntimeError):
        async with service.access(conversation_id, object()):
            raise RuntimeError("model failed")
    assert not service._locks[conversation_id].locked()
    async with service.access(conversation_id, object()) as config:
        assert config["configurable"]["thread_id"] == str(conversation_id)
