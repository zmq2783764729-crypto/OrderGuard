from langgraph.checkpoint.memory import InMemorySaver
from contextlib import AsyncExitStack, asynccontextmanager
from langgraph.store.memory import InMemoryStore
from langchain_core.messages import HumanMessage, RemoveMessage
from sqlalchemy.engine import make_url
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer


def build_checkpointer() -> InMemorySaver:
    return InMemorySaver()


@asynccontextmanager
async def memory_resources(settings):
    """One lifecycle for checkpoint and preference connections."""
    if settings.memory_backend == "memory":
        yield InMemorySaver(), InMemoryStore()
        return
    if settings.memory_backend != "postgres":
        raise ValueError("MEMORY_BACKEND 只允许 postgres 或 memory")
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
    from langgraph.store.postgres.aio import AsyncPostgresStore
    uri = make_url(settings.database_url).set(drivername="postgresql").render_as_string(hide_password=False)
    async with AsyncExitStack() as stack:
        serde = JsonPlusSerializer(allowed_msgpack_modules=[
            ("app.conversation.schemas", "ChatReplyResponse"),
            ("app.conversation.schemas", "IntentType"),
        ])
        saver = await stack.enter_async_context(AsyncPostgresSaver.from_conn_string(uri, serde=serde))
        store = await stack.enter_async_context(AsyncPostgresStore.from_conn_string(uri))
        await saver.setup()
        await store.setup()
        yield saver, store


def compact_history(state: dict, *, keep_turns=6, summary_chars=1200, byte_budget=48000) -> dict:
    """Trim complete user turns; the extractive summary contains requests, not facts."""
    messages = state.get("messages", [])
    starts = [i for i, item in enumerate(messages) if isinstance(item, HumanMessage)]
    if not starts:
        return {}
    keep_turns = max(1, keep_turns)
    cut = starts[-keep_turns] if len(starts) > keep_turns else 0
    # UTF-8 byte count is a conservative input-token upper bound for this model.
    while cut < starts[-1] and sum(len(str(m.content).encode("utf-8")) for m in messages[cut:]) > byte_budget:
        cut = next(i for i in starts if i > cut)
    if cut == 0:
        return {}
    requests = [m.content.split("\n\n服务端", 1)[0][:160] for m in messages[:cut] if isinstance(m, HumanMessage) and isinstance(m.content, str)]
    previous = state.get("summary", "")
    summary = (previous + "\n" + "\n".join("用户曾请求：" + item for item in requests))[-summary_chars:]
    return {
        "messages": [RemoveMessage(id=m.id) for m in messages[:cut]],
        "summary": summary,
    }
