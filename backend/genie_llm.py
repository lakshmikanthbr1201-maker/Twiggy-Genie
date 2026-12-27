"""Streaming Chat Completions adapter for Genie's tool planner."""

import asyncio
from asyncio import sleep
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import logging
from math import isfinite

import httpx

from backend.config import GenieSettings

MAX_RATE_LIMIT_RETRIES = 3
logger = logging.getLogger("twiggy.genie.provider")


def rate_limit_delay(attempt: int, retry_after: str | None) -> float:
    backoff = float(2 ** attempt)
    if not retry_after:
        return backoff
    try:
        seconds = float(retry_after)
    except ValueError:
        try:
            date = parsedate_to_datetime(retry_after)
            if date.tzinfo is None:
                date = date.replace(tzinfo=timezone.utc)
            seconds = (date - datetime.now(timezone.utc)).total_seconds()
        except (ValueError, TypeError, OverflowError):
            return backoff
    return max(backoff, seconds) if isfinite(seconds) else backoff


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str


@dataclass(frozen=True)
class ModelReply:
    text: str = ""
    calls: tuple[ToolCall, ...] = ()


class ProviderError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class GenieProvider:
    def __init__(self, settings: GenieSettings, *, transport=None, usage_sink=None):
        self.settings = settings
        self.transport = transport
        self.usage_sink = usage_sink
        self.retry_not_before = 0.0

    @staticmethod
    def throttled() -> ProviderError:
        return ProviderError("provider_rate_limited", "Groq has limited chat requests. Please wait a moment before trying again. You can still search the catalog or view your cart.")

    async def complete(self, messages: list[dict], tools: list[dict]) -> ModelReply:
        settings = self.settings
        key = settings.genie_llm_api_key.get_secret_value().strip() if settings.genie_llm_api_key else ""
        if not key or not settings.genie_model.strip():
            raise ProviderError("provider_unconfigured", "Genie's language model is not configured.")
        loop = asyncio.get_running_loop()
        if loop.time() < self.retry_not_before:
            raise self.throttled()
        endpoint = self.completions_url(settings.genie_llm_base_url)
        headers = {"Authorization": f"Bearer {key}"}
        payload = {
            "model": settings.genie_model, "messages": messages,
            "stream": True, settings.genie_llm_token_parameter: 1800,
        }
        if tools:
            payload.update(tools=tools, parallel_tool_calls=False)
        if self.usage_sink is not None:
            payload["stream_options"] = {"include_usage": True}
        try:
            phase = "connection_or_headers"
            timeout = settings.genie_llm_timeout_seconds
            async with asyncio.timeout(timeout + settings.genie_llm_retry_window_seconds) as deadline, httpx.AsyncClient(
                timeout=httpx.Timeout(timeout, connect=min(5, timeout)), transport=self.transport, trust_env=False,
                follow_redirects=False,
            ) as client:
                retry_wait = 0.0
                for attempt in range(MAX_RATE_LIMIT_RETRIES + 1):
                    phase = "connection_or_headers"
                    async with asyncio.timeout(timeout):
                        async with client.stream("POST", endpoint, headers=headers, json=payload) as response:
                            if response.status_code != 429:
                                phase = "stream"
                                reply = await self.completion_reply(response)
                                if key in reply.text or any(key in field for call in reply.calls for field in (call.id, call.name, call.arguments)):
                                    raise ProviderError("model_response_invalid", "Genie received an invalid response from its model.")
                                return reply
                            retry_after = response.headers.get("Retry-After")
                    delay = max(rate_limit_delay(attempt, retry_after), self.retry_not_before - loop.time())
                    if attempt == MAX_RATE_LIMIT_RETRIES or retry_wait + delay > settings.genie_llm_retry_window_seconds or loop.time() + delay >= deadline.when():
                        self.retry_not_before = max(self.retry_not_before, loop.time() + delay)
                        break
                    retry_wait += delay
                    phase = "rate_limit_wait"
                    await sleep(delay)
                logger.info("Provider returned HTTP 429 after %d attempt(s)", attempt + 1)
                raise self.throttled()
        except (httpx.TimeoutException, TimeoutError):
            logger.info("Provider deadline exceeded during %s", phase)
            if phase == "rate_limit_wait":
                raise self.throttled() from None
            raise ProviderError("provider_timeout", "Genie's model took too long. Please try again.") from None
        except (httpx.HTTPError, httpx.InvalidURL):
            raise ProviderError("provider_unavailable", "Genie's model is temporarily unavailable.") from None

    async def completion_reply(self, response: httpx.Response) -> ModelReply:
        if response.status_code in {401, 403}:
            raise ProviderError("provider_authentication_failed", "Genie's model provider rejected its credentials or access.")
        if response.status_code == 402:
            raise ProviderError("provider_payment_required", "The model provider returned HTTP 402. Check provider billing or account access.")
        if response.status_code in {408, 504}:
            logger.info("Provider returned HTTP %d", response.status_code)
            raise ProviderError("provider_timeout", "Genie's model took too long. Please try again.")
        if response.status_code in {400, 422}:
            raise ProviderError("provider_request_rejected", "Genie's model provider rejected the request. Check the model and supported parameters.")
        if response.status_code == 404:
            raise ProviderError("provider_model_unavailable", "The configured model is unavailable. Check the model ID and account access.")
        response.raise_for_status()
        return await self.read_stream(response, usage_sink=self.usage_sink)

    @staticmethod
    def completions_url(base_url: str) -> httpx.URL:
        try:
            url = httpx.URL(base_url)
            local = url.scheme == "http" and url.host in {"localhost", "127.0.0.1", "::1"}
            if not url.host or not (url.scheme == "https" or local) or url.userinfo or url.query or url.fragment:
                raise ValueError
            return url.copy_with(raw_path=url.raw_path.rstrip(b"/") + b"/chat/completions")
        except (httpx.InvalidURL, ValueError):
            raise ProviderError("provider_configuration", "Genie's model endpoint is configured incorrectly.") from None

    @staticmethod
    async def read_stream(response: httpx.Response, *, usage_sink=None) -> ModelReply:
        content = []
        tools: dict[int, dict[str, str]] = {}
        finish_reason = None
        content_size = 0
        try:
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                if len(data) > 65_536:
                    raise ValueError
                event = json.loads(data)
                if usage_sink is not None:
                    metadata = event.get("x_groq")
                    usage = event.get("usage")
                    if not isinstance(usage, dict) and isinstance(metadata, dict):
                        usage = metadata.get("usage")
                    if isinstance(usage, dict):
                        usage_sink(usage)
                choices = event["choices"]
                if not isinstance(choices, list) or len(choices) > 1:
                    raise ValueError
                if not choices:
                    continue
                if finish_reason is not None:
                    raise ValueError
                choice = choices[0]
                delta = choice["delta"]
                text = delta.get("content")
                if text is not None:
                    if not isinstance(text, str):
                        raise ValueError
                    content_size += len(text)
                    if content_size > 65_536:
                        raise ValueError
                    content.append(text)
                for call in delta.get("tool_calls") or []:
                    index = call["index"]
                    if type(index) is not int or not 0 <= index < 8:
                        raise ValueError
                    saved = tools.setdefault(index, {"id": "", "name": "", "arguments": ""})
                    function = call.get("function", {})
                    for key, value in (("id", call.get("id", "")), ("name", function.get("name", "")),
                                       ("arguments", function.get("arguments", ""))):
                        if not isinstance(value, str):
                            raise ValueError
                        saved[key] += value
                        if len(saved[key]) > 16_384:
                            raise ValueError
                finish_reason = choice.get("finish_reason")
            if finish_reason != ("tool_calls" if tools else "stop") or not (tools or any(content)):
                raise ValueError
            if any(not row["id"] or not row["name"] or not row["arguments"] for row in tools.values()):
                raise ValueError
            return ModelReply("".join(content), tuple(ToolCall(**tools[index]) for index in sorted(tools)))
        except (AttributeError, KeyError, IndexError, TypeError, ValueError):
            raise ProviderError("model_response_invalid", "Genie received an invalid response from its model.") from None
