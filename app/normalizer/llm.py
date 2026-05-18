import json
import os
from typing import Any

from openai import AsyncOpenAI

from app.normalizer.base import Normalizer
from app.normalizer.prompts import SYSTEM_PROMPT, USER_PROMPT_TEMPLATE
from app.schemas import NormalizedEventPayload


def _strip_schema_keyword(value: Any, keyword: str) -> Any:
    if isinstance(value, dict):
        return {key: _strip_schema_keyword(item, keyword) for key, item in value.items() if key != keyword}
    if isinstance(value, list):
        return [_strip_schema_keyword(item, keyword) for item in value]
    return value


class OpenAINormalizer(Normalizer):
    def __init__(self, model: str | None = None) -> None:
        self.client = AsyncOpenAI()
        self.model = model or os.getenv("OPENAI_MODEL", "gpt-4.1-mini")

    async def normalize(self, payload: dict[str, Any], source_hint: str | None = None) -> NormalizedEventPayload:
        schema = NormalizedEventPayload.model_json_schema()
        response = await self.client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": USER_PROMPT_TEMPLATE.format(
                        source_hint=source_hint or "unknown",
                        payload_json=json.dumps(payload, sort_keys=True, ensure_ascii=False),
                    ),
                },
            ],
            response_format={
                "type": "json_schema",
                "json_schema": {
                    "name": "normalized_webhook_event",
                    "schema": schema,
                    "strict": True,
                },
            },
        )
        content = response.choices[0].message.content
        if content is None:
            raise ValueError("OpenAI returned no structured content")
        return NormalizedEventPayload.model_validate_json(content)


class GeminiNormalizer(Normalizer):
    def __init__(self, model: str | None = None, api_key: str | None = None) -> None:
        from google import genai

        resolved_api_key = api_key or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        if not resolved_api_key:
            raise ValueError("GEMINI_API_KEY or GOOGLE_API_KEY is required when LLM_PROVIDER=gemini")

        self.client = genai.Client(api_key=resolved_api_key)
        self.model = model or os.getenv("GEMINI_MODEL", "gemini-2.5-flash")

    async def normalize(self, payload: dict[str, Any], source_hint: str | None = None) -> NormalizedEventPayload:
        import asyncio

        response = await asyncio.to_thread(
            self.client.models.generate_content,
            model=self.model,
            contents=USER_PROMPT_TEMPLATE.format(
                source_hint=source_hint or "unknown",
                payload_json=json.dumps(payload, sort_keys=True, ensure_ascii=False),
            ),
            config={
                "system_instruction": SYSTEM_PROMPT,
                "response_mime_type": "application/json",
                "response_json_schema": _strip_schema_keyword(
                    NormalizedEventPayload.model_json_schema(),
                    "additionalProperties",
                ),
            },
        )
        if not response.text:
            raise ValueError("Gemini returned no structured content")
        return NormalizedEventPayload.model_validate_json(response.text)


def build_normalizer() -> Normalizer:
    provider = os.getenv("LLM_PROVIDER", "auto").lower()

    if provider == "fallback":
        from app.normalizer.fallback import FallbackNormalizer

        return FallbackNormalizer()

    if provider == "openai":
        if not os.getenv("OPENAI_API_KEY"):
            raise ValueError("OPENAI_API_KEY is required when LLM_PROVIDER=openai")
        return OpenAINormalizer()

    if provider == "gemini":
        return GeminiNormalizer()

    if provider != "auto":
        raise ValueError("LLM_PROVIDER must be one of: auto, openai, gemini, fallback")

    if os.getenv("OPENAI_API_KEY"):
        return OpenAINormalizer()

    if os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY"):
        return GeminiNormalizer()

    from app.normalizer.fallback import FallbackNormalizer

    return FallbackNormalizer()
