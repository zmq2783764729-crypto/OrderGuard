import uuid

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.schemas import ProposedAction
from app.db.models.execution import ActionExecution
from app.domain.idempotency import build_idempotency_key


class ExecutionRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def claim_execution(
        self,
        case_id: uuid.UUID,
        plan_id: uuid.UUID,
        action_index: int,
        action: ProposedAction,
    ) -> tuple[uuid.UUID | None, str]:
        key = build_idempotency_key(
            case_id=case_id,
            plan_id=plan_id,
            action_index=action_index,
            action_type=action.action_type,
        )

        statement = (
            insert(ActionExecution)
            .values(
                id=uuid.uuid4(),
                case_id=case_id,
                plan_id=plan_id,
                action_index=action_index,
                action_type=action.action_type.value,
                idempotency_key=key,
                status="RUNNING",
                attempt_count=1,
                request_json=action.model_dump(mode="json"),
                result_json=None,
            )
            .on_conflict_do_nothing(
                index_elements=["idempotency_key"],
            )
            .returning(ActionExecution.id)
        )

        execution_id = await self.session.scalar(statement)
        return execution_id, key