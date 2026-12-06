import uuid

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.graph import END, START, StateGraph

from app.agent import factory
from app.conversation.memory import build_checkpointer
from app.conversation.state import ConversationState, new_conversation_state


def build_test_graph(checkpointer):
    # Model-free node: exercises the same state schema and real checkpoint runtime.
    def respond(state):
        return {"messages": [AIMessage(content="已收到：" + state["messages"][-1].content)]}

    builder = StateGraph(ConversationState)
    builder.add_node("respond", respond)
    builder.add_edge(START, "respond")
    builder.add_edge("respond", END)
    return builder.compile(checkpointer=checkpointer)


def config(thread_id):
    return {"configurable": {"thread_id": thread_id}}


def test_new_sessions_do_not_share_mutable_defaults():
    first = new_conversation_state()
    second = new_conversation_state()
    first["pending_slots"]["order_no"] = "ORDER-A"
    first["messages"].append({"role": "user", "content": "first"})
    assert second["pending_slots"] == {}
    assert second["messages"] == []
    assert second["active_order_id"] is None


async def test_same_thread_recovers_messages_and_current_object():
    graph = build_test_graph(build_checkpointer())
    state = new_conversation_state()
    state.update(
        messages=[{"role": "user", "content": "查 ORDER-A"}],
        active_order_id="order-a", active_order_no="ORDER-A",
    )
    await graph.ainvoke(state, config("session-a"))
    await graph.ainvoke(
        {"messages": [{"role": "user", "content": "它的物流呢"}]}, config("session-a"),
    )
    snapshot = await graph.aget_state(config("session-a"))
    assert [message.content for message in snapshot.values["messages"]] == [
        "查 ORDER-A", "已收到：查 ORDER-A", "它的物流呢", "已收到：它的物流呢",
    ]
    assert snapshot.values["active_order_id"] == "order-a"
    assert snapshot.values["active_order_no"] == "ORDER-A"


async def test_different_threads_do_not_inherit_order_or_history():
    graph = build_test_graph(build_checkpointer())
    first = new_conversation_state()
    first.update(active_order_id="order-a", active_order_no="ORDER-A",
                 messages=[{"role": "user", "content": "ORDER-A"}])
    await graph.ainvoke(first, config("session-a"))
    second = new_conversation_state()
    second["messages"] = [{"role": "user", "content": "它呢"}]
    result = await graph.ainvoke(second, config("session-b"))
    assert result["active_order_id"] is None
    assert result["active_order_no"] is None
    assert len(result["messages"]) == 2
    assert all("ORDER-A" not in message.content for message in result["messages"])


async def test_explicit_object_switch_can_clear_previous_case():
    graph = build_test_graph(build_checkpointer())
    state = new_conversation_state()
    state.update(active_order_id="order-a", active_order_no="ORDER-A", active_case_id="case-a",
                 messages=[{"role": "user", "content": "ORDER-A"}])
    await graph.ainvoke(state, config("session-a"))
    await graph.aupdate_state(config("session-a"), {
        "active_order_id": "order-b", "active_order_no": "ORDER-B", "active_case_id": None,
    })
    snapshot = await graph.aget_state(config("session-a"))
    assert snapshot.values["active_order_id"] == "order-b"
    assert snapshot.values["active_case_id"] is None


async def test_new_memory_saver_has_no_old_checkpoints():
    graph = build_test_graph(build_checkpointer())
    await graph.ainvoke(
        {"messages": [{"role": "user", "content": "旧会话"}]}, config("session-a"),
    )
    other_graph = build_test_graph(build_checkpointer())
    snapshot = await other_graph.aget_state(config("session-a"))
    assert snapshot.values == {}


async def test_delete_thread_removes_its_state_only():
    saver = build_checkpointer()
    graph = build_test_graph(saver)
    for thread_id in ("session-a", "session-b"):
        await graph.ainvoke(
            {"messages": [{"role": "user", "content": thread_id}]}, config(thread_id),
        )
    await saver.adelete_thread("session-a")
    assert (await graph.aget_state(config("session-a"))).values == {}
    assert (await graph.aget_state(config("session-b"))).values["messages"]


class HistoryReplyModel(BaseChatModel):
    """Offline model exposing the user messages it actually received."""

    @property
    def _llm_type(self):
        return "offline-history-check"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        history = [message.content for message in messages if isinstance(message, HumanMessage)]
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content="", tool_calls=[{
            "name": "ChatReplyResponse", "id": str(uuid.uuid4()), "args": {
                "intent": "CLARIFY", "reply_type": "clarification", "answer": " | ".join(history),
            },
        }]))])


async def test_factory_checkpointer_restores_history_to_actual_model_input(monkeypatch):
    monkeypatch.setattr(factory, "build_model", lambda: HistoryReplyModel())
    agent = factory.build_conversation_agent(checkpointer=build_checkpointer())
    first = new_conversation_state()
    first.update(messages=[{"role": "user", "content": "查 ORDER-A"}],
                 active_order_id="order-a", active_order_no="ORDER-A")
    await agent.ainvoke(first, config=config("session-a"))
    second = await agent.ainvoke(
        {"messages": [{"role": "user", "content": "它的物流呢"}]}, config=config("session-a"),
    )
    assert second["structured_response"].answer == "查 ORDER-A | 它的物流呢"
    snapshot = await agent.aget_state(config("session-a"))
    assert snapshot.values["active_order_no"] == "ORDER-A"
    other = await agent.ainvoke(
        {"messages": [{"role": "user", "content": "新会话"}]}, config=config("session-b"),
    )
    assert other["structured_response"].answer == "新会话"
    assert other.get("active_order_id") is None


async def test_factory_without_checkpointer_preserves_stateless_calls(monkeypatch):
    monkeypatch.setattr(factory, "build_model", lambda: HistoryReplyModel())
    agent = factory.build_conversation_agent()
    await agent.ainvoke({"messages": [{"role": "user", "content": "第一轮"}]})
    result = await agent.ainvoke({"messages": [{"role": "user", "content": "第二轮"}]})
    assert result["structured_response"].answer == "第二轮"
