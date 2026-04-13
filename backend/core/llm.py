import json
import logging
from collections.abc import AsyncIterator

import httpx

from core.config import settings


logger = logging.getLogger(__name__)


class OllamaClient:
    def __init__(self) -> None:
        self._base_url = settings.ollama_base_url.rstrip("/")
        self._model = settings.ollama_model
        self._timeout = settings.ollama_timeout_seconds
        self._max_retries = settings.ollama_max_retries

    async def _post_generate(
        self,
        payload: dict,
        stream: bool = False,
        timeout_seconds: int | None = None,
        max_retries: int | None = None,
    ) -> httpx.Response:
        payload = {**payload, "model": self._model, "stream": stream}
        timeout_value = timeout_seconds if timeout_seconds is not None else self._timeout
        retry_count = max_retries if max_retries is not None else self._max_retries

        for attempt in range(1, retry_count + 1):
            try:
                async with httpx.AsyncClient(timeout=timeout_value) as client:
                    response = await client.post(f"{self._base_url}/api/generate", json=payload)
                    response.raise_for_status()
                    return response
            except httpx.TimeoutException:
                logger.warning("Ollama request timed out on attempt %s", attempt)
            except httpx.HTTPStatusError as exc:
                body = exc.response.text
                if "context canceled" in body.lower():
                    logger.warning("Ollama context canceled on attempt %s", attempt)
                else:
                    logger.warning("Ollama status error (%s): %s", exc.response.status_code, body)
            except httpx.HTTPError as exc:
                logger.warning("Ollama connection error on attempt %s: %s", attempt, exc)

        raise RuntimeError("Unable to contact Ollama after retries")

    async def generate_text(
        self,
        prompt: str,
        system: str | None = None,
        temperature: float = 0.3,
        timeout_seconds: int | None = None,
        max_retries: int | None = None,
    ) -> str:
        payload: dict[str, object] = {"prompt": prompt, "options": {"temperature": temperature}}
        if system:
            payload["system"] = system

        response = await self._post_generate(
            payload=payload,
            stream=False,
            timeout_seconds=timeout_seconds,
            max_retries=max_retries,
        )
        data = response.json()
        return (data.get("response") or "").strip()

    async def generate_json(
        self,
        prompt: str,
        system: str | None = None,
        temperature: float = 0.2,
        timeout_seconds: int | None = None,
        max_retries: int | None = None,
    ) -> dict:
        raw = await self.generate_text(
            prompt=prompt,
            system=system,
            temperature=temperature,
            timeout_seconds=timeout_seconds,
            max_retries=max_retries,
        )
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            start = raw.find("{")
            end = raw.rfind("}")
            if start != -1 and end != -1 and end > start:
                return json.loads(raw[start : end + 1])
            raise

    async def stream_text(
        self,
        prompt: str,
        system: str | None = None,
        temperature: float = 0.3,
    ) -> AsyncIterator[str]:
        payload: dict[str, object] = {"prompt": prompt, "options": {"temperature": temperature}}
        if system:
            payload["system"] = system

        for attempt in range(1, self._max_retries + 1):
            try:
                async with httpx.AsyncClient(timeout=self._timeout) as client:
                    async with client.stream(
                        "POST",
                        f"{self._base_url}/api/generate",
                        json={**payload, "model": self._model, "stream": True},
                    ) as response:
                        response.raise_for_status()
                        async for line in response.aiter_lines():
                            if not line:
                                continue
                            try:
                                part = json.loads(line)
                            except json.JSONDecodeError:
                                continue

                            token = part.get("response")
                            if token:
                                yield token

                            if part.get("done"):
                                return
                return
            except httpx.TimeoutException:
                logger.warning("Ollama stream timeout on attempt %s", attempt)
            except httpx.HTTPError as exc:
                logger.warning("Ollama stream error on attempt %s: %s", attempt, exc)

        raise RuntimeError("Unable to stream from Ollama after retries")


ollama_client = OllamaClient()
