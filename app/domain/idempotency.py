import hashlib
import uuid

from app.domain.enums import ActionType


def build_idempotency_key(
    case_id: uuid.UUID,
    plan_id: uuid.UUID,
    action_index: int,
    action_type: ActionType,
) -> str:
    raw = (
        f"{case_id}:{plan_id}:"
        f"{action_index}:{action_type.value}"
    )

    return hashlib.sha256(
        raw.encode("utf-8")
    ).hexdigest()