import hashlib
import json

from app.agent.schemas import ActionPlan


def calculate_plan_hash(plan: ActionPlan) -> str:
    canonical_json = json.dumps(
        plan.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )

    return hashlib.sha256(
        canonical_json.encode("utf-8")
    ).hexdigest()