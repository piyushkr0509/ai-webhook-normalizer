from abc import ABC, abstractmethod
from typing import Any

from app.schemas import NormalizedEventPayload


class Normalizer(ABC):
    @abstractmethod
    async def normalize(self, payload: dict[str, Any], source_hint: str | None = None) -> NormalizedEventPayload:
        raise NotImplementedError
