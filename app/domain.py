import re
from typing import Annotated, Literal, Self
from datetime import UTC
from zoneinfo import ZoneInfo
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
    field_validator,
)

MOSCOW = ZoneInfo("Europe/Moscow")
Key = Annotated[
    str, Field(min_length=1, max_length=100, pattern=r"^[\p{L}\p{N}_.:@/-]+$")
]


class Event(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    v: int = Field(ge=1, le=1)
    kind: Literal["visit", "lead", "booking", "payment", "cancel"]
    source: Key
    account: Key
    external_id: Key
    occurred_at: AwareDatetime = Field(strict=False)
    parent: Key | None = None
    nights: int | None = Field(default=None, gt=0, le=2147483647)

    @field_validator("occurred_at", mode="before")
    @classmethod
    def iso(cls, value: object) -> str:
        if (
            not isinstance(value, str)
            or "T" not in value
            or re.search(r"[.,]\d{7}", value)
        ):
            raise ValueError("Нужна дата ISO 8601 с T и смещением")
        return value

    @model_validator(mode="after")
    def check_fields(self) -> Self:
        if (self.kind == "booking") != (self.nights is not None):
            raise ValueError("nights требуется только для booking")
        if self.kind != "lead" and (self.kind == "visit") != (self.parent is None):
            raise ValueError("Неверное поле parent")
        if not 2 <= self.occurred_at.year <= 9998:
            raise ValueError("Дата вне диапазона")
        self.occurred_at = self.occurred_at.astimezone(UTC)
        return self
