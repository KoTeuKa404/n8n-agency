from __future__ import annotations

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, Optional

import httpx

from config import Settings

logger = logging.getLogger(__name__)

StatusCallback = Callable[[str], Awaitable[None]]
_status_callback: ContextVar[Optional[StatusCallback]] = ContextVar("ai_status_callback", default=None)


class AIClientError(RuntimeError):
    pass


@dataclass(frozen=True)
class AIProvider:
    name: str
    label: str
    base_url: str
    api_key: str = field(repr=False)
    models: list[str]
    timeout_seconds: int


class AIClient:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._http = httpx.AsyncClient(follow_redirects=False)

    async def aclose(self) -> None:
        await self._http.aclose()

    @asynccontextmanager
    async def status_notifications(self, callback: StatusCallback):
        token = _status_callback.set(callback)
        try:
            yield
        finally:
            _status_callback.reset(token)

    async def _notify(self, text: str) -> None:
        callback = _status_callback.get()
        if callback is None:
            logger.info(text)
            return
        try:
            await callback(text)
        except Exception:
            logger.exception("Failed to send AI status notification")

    def _primary_provider(self) -> AIProvider:
        return AIProvider(
            name="primary",
            label="основний API",
            base_url=self.settings.ai_base_url.rstrip("/"),
            api_key=self.settings.ai_api_key,
            models=self.settings.ai_model_candidates,
            timeout_seconds=self.settings.ai_timeout_seconds,
        )

    def _local_provider(self) -> AIProvider:
        return AIProvider(
            name="local",
            label="local",
            base_url=self.settings.local_ai_base_url.rstrip("/"),
            api_key=self.settings.local_ai_api_key,
            models=self.settings.local_ai_model_candidates,
            timeout_seconds=self.settings.local_ai_timeout_seconds,
        )

    async def chat_text(self, system_prompt: str, user_prompt: str, *, max_tokens: int = 900) -> str:
        primary = self._primary_provider()
        local = self._local_provider()

        try:
            return await self._chat_text_with_provider(
                provider=primary,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                max_tokens=max_tokens,
            )
        except AIClientError as primary_exc:
            if not self._can_use_local_after(str(primary_exc), primary, local):
                raise
            return await self._run_local_fallback(
                local=local,
                primary_error=str(primary_exc),
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                max_tokens=max_tokens,
            )

    async def chat_json(self, system_prompt: str, user_prompt: str, *, max_tokens: int = 900) -> Dict[str, Any]:
        primary = self._primary_provider()
        local = self._local_provider()

        try:
            return await self._chat_json_with_provider(
                provider=primary,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                max_tokens=max_tokens,
            )
        except AIClientError as primary_exc:
            primary_error = str(primary_exc)
            if not self._can_use_local_after(primary_error, primary, local, allow_json_error=True):
                raise

            await self._notify(
                "⚠️ Основний AI API не впорався або повернув обрізаний JSON. "
                f"Переходжу на local: {local.models[0] if local.models else 'local model'}..."
            )
            try:
                result = await self._chat_json_with_provider(
                    provider=local,
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    max_tokens=max_tokens,
                )
                await self._notify("✅ Local fallback спрацював. Продовжую генерацію через локальну модель.")
                return result
            except AIClientError as local_exc:
                raise AIClientError(
                    "Primary AI failed and local JSON fallback also failed. "
                    f"Primary error: {primary_error}. Local error: {local_exc}"
                ) from local_exc

    def _can_use_local_after(
        self,
        error_text: str,
        primary: AIProvider,
        local: AIProvider,
        *,
        allow_json_error: bool = False,
    ) -> bool:
        if not self.settings.ai_fallback_to_local:
            return False
        if _same_provider(primary, local):
            return False
        if allow_json_error and _looks_json_error(error_text):
            return True
        return _looks_fallback_worthy(error_text)

    async def _run_local_fallback(
        self,
        *,
        local: AIProvider,
        primary_error: str,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int,
    ) -> str:
        await self._notify(
            "⚠️ Основний AI API зараз недоступний/перевантажений. "
            f"Переходжу на local: {local.models[0] if local.models else 'local model'}..."
        )
        try:
            result = await self._chat_text_with_provider(
                provider=local,
                system_prompt=system_prompt,
                user_prompt=user_prompt,
                max_tokens=max_tokens,
            )
            await self._notify("✅ Local fallback спрацював. Продовжую генерацію через локальну модель.")
            return result
        except AIClientError as local_error:
            raise AIClientError(
                "Primary AI failed and local fallback also failed. "
                f"Primary error: {primary_error}. Local error: {local_error}"
            ) from local_error

    async def _chat_json_with_provider(
        self,
        *,
        provider: AIProvider,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int,
    ) -> Dict[str, Any]:
        text = await self._chat_text_with_provider(
            provider=provider,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            max_tokens=max_tokens,
        )
        try:
            return _extract_json_object(text)
        except AIClientError as first_error:
            # Repair with the SAME provider first. If that also fails, caller may switch to local.
            repair_prompt = (
                "Repair the following response into one valid compact JSON object. "
                "Return JSON only. No markdown fences. No explanations. "
                "If the response is cut, complete it using the original task.\n\n"
                f"Original task:\n{user_prompt[:2500]}\n\n"
                f"Broken response:\n{text[:9000]}"
            )
            repaired = await self._chat_text_with_provider(
                provider=provider,
                system_prompt="You repair malformed JSON. Output only one valid compact JSON object.",
                user_prompt=repair_prompt,
                max_tokens=max(1200, min(max_tokens + 400, 3500)),
            )
            try:
                return _extract_json_object(repaired)
            except AIClientError as second_error:
                raise AIClientError(
                    f"Invalid JSON after repair on {provider.label}. First error: {first_error}. Second error: {second_error}"
                ) from second_error

    async def _chat_text_with_provider(
        self,
        *,
        provider: AIProvider,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int,
    ) -> str:
        last_error: Optional[str] = None
        if not provider.models:
            raise AIClientError(f"No models configured for {provider.label}")

        for model in provider.models:
            try:
                return await self._chat_text_with_model(
                    provider=provider,
                    model=model,
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    max_tokens=max_tokens,
                )
            except AIClientError as exc:
                last_error = str(exc)
                if _looks_temporary_or_overloaded(last_error):
                    continue
                raise

        raise AIClientError(last_error or f"AI request failed for {provider.label}")

    async def _chat_text_with_model(
        self,
        *,
        provider: AIProvider,
        model: str,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int,
    ) -> str:
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.65,
            "max_tokens": max_tokens,
        }
        headers = {
            "Authorization": f"Bearer {provider.api_key}",
            "Content-Type": "application/json",
        }

        last_error: Optional[str] = None
        retry_statuses = {429, 500, 502, 503, 504}

        for attempt in range(5):
            try:
                async with self._http.stream(
                    "POST", f"{provider.base_url}/chat/completions",
                    headers=headers, json=payload, timeout=provider.timeout_seconds,
                ) as incoming:
                    status = incoming.status_code
                    body = bytearray()
                    if 200 <= status < 300:
                        async for chunk in incoming.aiter_bytes(chunk_size=65536):
                            if len(body) + len(chunk) > 2 * 1024 * 1024:
                                raise AIClientError("AI response exceeds size limit")
                            body.extend(chunk)
                    response = httpx.Response(status, content=bytes(body))

                if response.status_code in retry_statuses:
                    last_error = _short_response_error(response, provider=provider, model=model)
                    # For primary provider, switch to local quickly instead of burning Gemini quota/retries.
                    if provider.name == "primary" and self.settings.ai_fallback_to_local:
                        raise AIClientError(last_error)
                    if attempt < 4:
                        await asyncio.sleep(1.5 * (2 ** attempt))
                        continue
                    raise AIClientError(last_error)

                if not 200 <= response.status_code < 300:
                    raise AIClientError(_short_response_error(response, provider=provider, model=model))

                try:
                    data = response.json()
                    content = data["choices"][0]["message"]["content"]
                    if not isinstance(content, str) or not content.strip():
                        raise ValueError("Empty or invalid content")
                    return content.strip()
                except (KeyError, IndexError, TypeError, ValueError, RecursionError) as exc:
                    raise AIClientError(
                        f"Invalid JSON or unexpected AI response format from {provider.label}/{model}"
                    ) from exc

            except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError) as exc:
                last_error = f"Network/timeout error for {provider.label}/{model}"
                if provider.name == "primary" and self.settings.ai_fallback_to_local:
                    raise AIClientError(last_error) from exc
                if attempt < 4:
                    await asyncio.sleep(1.5 * (2 ** attempt))
                    continue
                raise AIClientError(last_error) from exc

        raise AIClientError(last_error or f"AI request failed for {provider.label}/{model}")


def _same_provider(primary: AIProvider, local: AIProvider) -> bool:
    return (
        primary.base_url == local.base_url
        and primary.api_key == local.api_key
        and primary.models == local.models
    )


def _looks_json_error(error_text: str) -> bool:
    lowered = error_text.lower()
    return any(
        marker in lowered
        for marker in (
            "invalid json",
            "malformed json",
            "complete json",
            "json object",
            "after repair",
            "response length=",
        )
    )


def _looks_fallback_worthy(error_text: str) -> bool:
    lowered = error_text.lower()
    return any(
        marker in lowered
        for marker in (
            "http 429",
            "http 500",
            "http 502",
            "http 503",
            "http 504",
            "resource_exhausted",
            "unavailable",
            "high demand",
            "overloaded",
            "rate limit",
            "quota",
            "too many requests",
            "timeout",
            "network/timeout",
            "server disconnected",
        )
    )


def _looks_temporary_or_overloaded(error_text: str) -> bool:
    lowered = error_text.lower()
    return any(
        marker in lowered
        for marker in (
            "http 429",
            "http 500",
            "http 502",
            "http 503",
            "http 504",
            "resource_exhausted",
            "unavailable",
            "high demand",
            "overloaded",
            "timeout",
            "network/timeout",
            "too many requests",
        )
    )


def _short_response_error(response: httpx.Response, *, provider: AIProvider, model: str) -> str:
    return f"AI HTTP {response.status_code} on {provider.label}/{model}"


def _extract_json_object(text: str) -> Dict[str, Any]:
    cleaned = text.strip()

    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].strip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()

    json_text = _first_balanced_json_object(cleaned)
    if not json_text:
        raise AIClientError(
            f"AI did not return a complete JSON object. Response length={len(text)}"
        )

    try:
        parsed = json.loads(json_text)
    except RecursionError as exc:
        raise AIClientError("Invalid JSON: excessive nesting") from exc
    except json.JSONDecodeError as exc:
        raise AIClientError(
            f"Invalid JSON from AI. Response length={len(text)}. JSON error at position {exc.pos}"
        ) from exc

    if not isinstance(parsed, dict):
        raise AIClientError("AI JSON response must be an object")
    return parsed


def _first_balanced_json_object(text: str) -> Optional[str]:
    start = text.find("{")
    if start == -1:
        return None

    depth = 0
    nesting = 0
    in_string = False
    escape = False

    for index in range(start, len(text)):
        char = text[index]

        if in_string:
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == '"':
                in_string = False
            continue

        if char in "{[":
            nesting += 1
            if nesting > 64:
                raise AIClientError("Invalid JSON: excessive nesting")
        elif char in "}]":
            nesting -= 1
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start : index + 1]

    return None
