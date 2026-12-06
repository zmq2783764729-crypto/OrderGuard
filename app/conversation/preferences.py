from typing import Literal

from pydantic import BaseModel, ConfigDict


class PreferenceInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    response_style: Literal["concise", "detailed"]


class Preferences:
    def __init__(self, store):
        self.store = store

    @staticmethod
    def namespace(context):
        return (str(context.tenant_id), context.actor_id, "preferences")

    async def get(self, context) -> dict:
        item = await self.store.aget(self.namespace(context), "response_style")
        return {} if item is None else PreferenceInput.model_validate(item.value).model_dump()

    async def set(self, context, value: PreferenceInput) -> dict:
        await self.store.aput(self.namespace(context), "response_style", value.model_dump())
        return value.model_dump()

    async def delete(self, context) -> None:
        await self.store.adelete(self.namespace(context), "response_style")
