import uuid
from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field


class ApprovalRequest(BaseModel):
    model_config = ConfigDict(
        str_strip_whitespace=True,
    )

    plan_id: uuid.UUID
    plan_hash: str = Field(
        pattern=r"^[a-f0-9]{64}$",
    )
    comment: str = Field(
        min_length=1,
        max_length=1000,
    )

class ApprovalResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    case_id: uuid.UUID
    plan_id: uuid.UUID
    plan_hash: str
    actor_id: str
    decision: str
    comment: str
    created_at: datetime