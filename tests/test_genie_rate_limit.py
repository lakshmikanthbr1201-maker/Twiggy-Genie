"""Rate-limit handling at the streaming provider boundary."""

import asyncio
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import httpx
from pydantic import SecretStr
import pytest

from backend.config import GenieSettings
from backend.genie_llm import GenieProvider, ProviderError, rate_limit_delay


SUCCESS_STREAM = 'data: {"choices":[{"delta":{"content":"Hello"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'


@pytest.fixture
def provider_case(monkeypatch):
    delays = []

    async def record_sleep(delay):
        delays.append(delay)

    monkeypatch.setattr("backend.genie_llm.sleep", record_sleep)

    def build(responses):
        calls = []
        remaining = iter(responses)

        def respond(request):
            calls.append(request.content)
            return next(remaining)

        settings = GenieSettings(genie_llm_base_url="https://api.groq.com/openai/v1",
                                 genie_llm_api_key=SecretStr("mock-key"), genie_model="fixture-model",
                                 genie_llm_timeout_seconds=20)
        return GenieProvider(settings, transport=httpx.MockTransport(respond)), calls, delays

    return build


def test_success_streams_without_retry(provider_case):
    provider, calls, delays = provider_case([httpx.Response(200, text=SUCCESS_STREAM)])
    assert asyncio.run(provider.complete([], [])).text == "Hello"
    assert len(calls) == 1 and delays == []


def test_rate_limit_honors_retry_after_then_recovers(provider_case):
    provider, calls, delays = provider_case([
        httpx.Response(429, headers={"Retry-After": "3"}),
        httpx.Response(429, headers={"Retry-After": "0"}),
        httpx.Response(200, text=SUCCESS_STREAM),
    ])
    messages = [{"role": "user", "content": "Hello"}]
    assert asyncio.run(provider.complete(messages, [])).text == "Hello"
    assert delays == [3, 2] and len(calls) == 3 and calls[0] == calls[1] == calls[2]


def test_rate_limit_exhaustion_stops_after_three_retries(provider_case):
    provider, calls, delays = provider_case([
        httpx.Response(429, headers={"Retry-After": "invalid"}, text="private provider body") for _ in range(4)
    ])
    with pytest.raises(ProviderError) as error:
        asyncio.run(provider.complete([], []))
    assert error.value.code == "provider_rate_limited"
    assert "wait a moment" in str(error.value) and "private provider body" not in str(error.value)
    assert len(calls) == 4 and delays == [1, 2, 4]


def test_retry_after_past_deadline_preserves_rate_limit_error(provider_case):
    provider, calls, delays = provider_case([httpx.Response(429, headers={"Retry-After": "60"})])
    with pytest.raises(ProviderError) as error:
        asyncio.run(provider.complete([], []))
    assert error.value.code == "provider_rate_limited"
    assert len(calls) == 1 and delays == []


def test_long_retry_after_short_circuits_followup_without_repeating_groq_request(provider_case):
    provider, calls, delays = provider_case([httpx.Response(429, headers={"Retry-After": "15"})])

    async def check():
        for _ in range(2):
            with pytest.raises(ProviderError) as error:
                await provider.complete([], [])
            assert error.value.code == "provider_rate_limited"

    asyncio.run(check())
    assert len(calls) == 1 and delays == []


def test_retry_after_accepts_http_dates():
    date = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=30), usegmt=True)
    assert 20 < rate_limit_delay(0, date) <= 30
