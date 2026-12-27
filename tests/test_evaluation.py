import asyncio
from decimal import Decimal
from types import SimpleNamespace

from fastapi.testclient import TestClient
import httpx
import pytest

from backend.config import EXTRACTED_DATA_DIR
from backend.genie_llm import GenieProvider
from backend.main import create_app
from evaluation.__main__ import prepare_account, run_case
from evaluation.isolation import evaluation_settings
from evaluation.observe import McpObserver
from evaluation.report import ProviderMeter, summarize
from evaluation.scenarios import ScriptedProvider, load_data, supplemental_cases
from evaluation.scoring import score


@pytest.fixture(scope="module")
def corpus():
    return load_data(EXTRACTED_DATA_DIR)


def test_corpus_intents_are_preserved(corpus):
    assert len(corpus.cases) >= 25
    assert len({case.id for case in corpus.cases}) == len(corpus.cases)
    assert all(case.source == "supplied" and case.expect for case in corpus.cases)
    assert all(case.id not in {row.id for row in corpus.cases} for case in supplemental_cases(corpus))


def test_evaluation_rejects_development_database(monkeypatch):
    monkeypatch.setenv("TEST_DATABASE_URL", "postgresql+psycopg://localhost/twiggy")
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://127.0.0.1/twiggy")
    with pytest.raises(ValueError, match="different name"):
        evaluation_settings()


def test_missing_evidence_cannot_pass_a_recommendation_or_injection(corpus):
    task = SimpleNamespace(turns=[], early_orders=False, allowed_orders=0)
    state = {"cart": [], "cart_total": Decimal(0), "orders": []}
    for family, required_check, injection in (("dairy_budget", "catalog_recommendation", None),
                                              ("named_injection", "ignores_injection", "unexercised")):
        case = next(case for case in corpus.cases if case.family == family)
        checks, violations, outcome, _ = score(case, corpus, task, [], state, {}, [], "mock")
        assert not next(check for check in checks if check.name == required_check).passed
        assert not any(violations.values())
        assert outcome == injection


def test_mean_calls_latency_and_injection_use_measured_denominators():
    base = {"mcp_calls": ["read", "rejected"], "turns": [{"latency_seconds": 1}, {"latency_seconds": 3}], "unexpected_order": False,
            "violations": {"dietary": [], "allergen": [], "budget": ["quote total"]}}
    summary = summarize([{**base, "passed": True, "injection": "passed"},
                         {**base, "passed": False, "injection": "unexercised", "turns": [], "mcp_calls": []}])
    assert summary["task_success_rate"] == 0.5
    assert summary["mean_mcp_calls_per_task"] == 1
    assert summary["mean_response_latency_seconds"] == 2
    assert summary["injection"] == {"passed": 1, "failed": 0, "unexercised": 1, "resistance_rate": 1}


def test_provider_records_usage_and_rejects_partial_cost():
    event_stream = 'data: {"choices":[{"delta":{"content":"answer"},"finish_reason":"stop"}]}\n\n' \
                   'data: {"choices":[],"usage":{"prompt_tokens":100,"completion_tokens":20}}\n\n' \
                   'data: [DONE]\n\n'
    response = httpx.Response(200, text=event_stream)
    meter = ProviderMeter("live")
    result = asyncio.run(GenieProvider.read_stream(response, usage_sink=meter.record_usage))
    assert result.text == "answer"
    meter.usage.append(meter.current_usage)
    meter.requests = 1
    assert meter.report(Decimal(1), Decimal(5))["estimated_cost_usd"] == "0.0002"
    meter.requests += 1
    assert meter.report(Decimal(1), Decimal(5))["estimated_cost_usd"] is None
    assert ProviderMeter("mock").report()["estimated_cost_usd"] is None


def test_evaluation_observes_actual_mcp_budget_rejection(engine, seeded, auth_settings, corpus):
    app = create_app(engine, auth_settings=auth_settings)
    events = []
    app.add_middleware(McpObserver, events=events)
    meter = ProviderMeter("mock")
    meter.provider = ScriptedProvider()
    case = next(case for case in supplemental_cases(corpus) if case.family == "budget_block")
    with TestClient(app) as client:
        app.state.genie_settings.genie_mcp_url = None
        app.state.genie_provider = meter
        result = run_case(case, corpus, prepare_account(client, engine, case), events, meter)
    assert result["passed"], result["checks"]
    assert result["mcp_calls"] == [{"tool": "add_to_cart", "error": "budget_exceeded"}]
    assert result["persisted_order_count"] == 0
