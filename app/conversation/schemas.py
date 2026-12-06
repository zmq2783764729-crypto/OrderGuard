import uuid
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class IntentType(StrEnum):
    QUERY_ORDER = "QUERY_ORDER"
    QUERY_LOGISTICS = "QUERY_LOGISTICS"
    EXPLAIN_CASE = "EXPLAIN_CASE"
    INVESTIGATE_CASE = "INVESTIGATE_CASE"
    SET_PREFERENCE = "SET_PREFERENCE"
    CLARIFY = "CLARIFY"
    OUT_OF_SCOPE = "OUT_OF_SCOPE"


class TaskMode(StrEnum):
    CONVERSATION = "CONVERSATION"
    INVESTIGATION = "INVESTIGATION"


class IntentResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    intent: IntentType

    related_intents: list[
        Literal[
            "QUERY_ORDER",
            "QUERY_LOGISTICS",
            "EXPLAIN_CASE",
        ]
    ] = Field(default_factory=list, max_length=3)

    order_no: str | None = Field(
        default=None,
        min_length=1,
        max_length=50,
    )
    case_id: uuid.UUID | None = None

    use_current_target: bool = False
    needs_clarification: bool = False
    clarification_question: str | None = Field(
        default=None,
        max_length=500,
    )

    requested_response_style: Literal[
        "concise",
        "detailed",
    ] | None = None
    preference_operation: Literal["set", "get", "delete"] = "set"


class ChatMessageRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    message: str = Field(min_length=1, max_length=2000)


class ChatTarget(BaseModel):
    order_no: str
    order_id: uuid.UUID
    case_id: uuid.UUID | None = None


class ChatSource(BaseModel):
    type: Literal["order", "logistics", "case", "plan", "policy"]
    id: str


class ChatReplyResponse(BaseModel):
    # A1 单轮命令行阶段可为空；A2 接入会话后由服务端填入。
    conversation_id: uuid.UUID | None = None
    intent: IntentType
    reply_type: Literal[
        "answer",
        "clarification",
        "confirmation_required",
        "error",
    ]
    answer: str = Field(min_length=1)
    target: ChatTarget | None = None
    sources: list[ChatSource] = Field(default_factory=list)
    requires_confirmation: bool = False
    confirmation_token: str | None = None
