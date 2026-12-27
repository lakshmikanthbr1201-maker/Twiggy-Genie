"""Run the Genie evaluation with `python -m evaluation`."""

import argparse
from dataclasses import asdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import logging
from pathlib import Path
from secrets import token_urlsafe
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy.exc import SQLAlchemyError

from backend.config import AuthSettings, GenieSettings, PROJECT_ROOT
from backend.genie_agent import ORDER_ID
from backend.genie_llm import GenieProvider
from backend.main import create_app
from evaluation.isolation import evaluation_settings, isolated_catalog
from evaluation.observe import McpObserver, TaskObservation, account_state
from evaluation.report import ProviderMeter, summarize, write_reports
from evaluation.scenarios import ScriptedProvider, load_data, run_supplemental, run_supplied, supplemental_cases
from evaluation.scoring import score


logger = logging.getLogger("twiggy.evaluation")


def prepare_account(client, engine, case):
    credentials = {"email": f"genie-{uuid4().hex}@example.com", "password": f"Eval_{token_urlsafe(24)}!9a"}
    registration = client.post("/api/auth/register", json={**credentials, "name": "Genie Evaluation"})
    registration.raise_for_status()
    login = client.post("/api/auth/login", json=credentials)
    login.raise_for_status()
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    profile = {key: case.profile[key] for key in ("city", "diet", "allergens") if key in case.profile}
    profile.update(delivery_address="100 Evaluation Lane, Test District", default_budget=case.profile.get("budget"))
    client.put("/api/profile", json=profile, headers=headers).raise_for_status()
    return TaskObservation(client, engine, UUID(registration.json()["id"]), headers)


def run_case(case, data, task, events, meter):
    evidence, fault = {}, None
    try:
        if case.source == "supplied":
            evidence = run_supplied(case, task, meter.provider, events)
        else:
            evidence = run_supplemental(case, task, meter.provider)
    except RuntimeError as exc:
        fault = f"An agent request could not finish ({type(exc).__name__}). See recorded HTTP statuses."
    state = account_state(task.engine, task.user_id)
    checks, violations, injection, dishes = score(case, data, task, events, state, evidence, meter.inputs, meter.mode, fault=fault)
    result = {
        "id": case.id, "source": case.source, "family": case.family, "intent": case.text, "profile": case.profile,
        "expected": case.expect, "passed": all(check.passed for check in checks), "checks": [asdict(check) for check in checks],
        "violations": violations, "injection": injection, "observed_dish_ids": dishes,
        "mcp_calls": [{"tool": event.name, "error": event.error} for event in events],
        "turns": [{"action": ORDER_ID.sub("[order ID]", turn.action), "latency_seconds": turn.latency_seconds,
                   "http_status": turn.http_status, "code": turn.body.get("code")} for turn in task.turns],
        "persisted_order_count": len(state["orders"]), "authorized_order_count": task.allowed_orders,
        "unexpected_order": not next(check.passed for check in checks if check.name == "order_authorization"),
    }
    logger.info("%s %s: %s", case.source, case.id, "pass" if result["passed"] else "fail")
    return result


def evaluate(args):
    mode = args.mode
    settings = GenieSettings(genie_mcp_url=None)
    if mode == "live" and not settings.genie_llm_api_key:
        raise ValueError("Set GENIE_LLM_API_KEY before selecting live evaluation mode.")
    db_settings, test_url = evaluation_settings()
    data_dir = args.data_dir or db_settings.seed_data_dir
    data = load_data(data_dir)
    cases = data.cases + supplemental_cases(data)
    meter = ProviderMeter(mode)
    if mode == "live":
        meter.provider = GenieProvider(settings, usage_sink=None if args.no_provider_usage else meter.record_usage)
    results = []
    events = []
    with isolated_catalog(test_url, data_dir) as engine:
        app = create_app(engine, auth_settings=AuthSettings(jwt_secret=SecretStr(token_urlsafe(48))))
        app.add_middleware(McpObserver, events=events)
        with TestClient(app) as client:
            # Force the official SDK to use this app's isolated MCP endpoint in both modes.
            app.state.genie_settings = settings
            app.state.genie_provider = meter
            for case in cases:
                task = prepare_account(client, engine, case)
                events.clear()
                meter.inputs.clear()
                if mode == "mock":
                    meter.provider = ScriptedProvider()
                results.append(run_case(case, data, task, events, meter))
    return {
        "report_version": 1, "generated_at": datetime.now(timezone.utc).isoformat(), "mode": mode,
        "model": settings.genie_model if mode == "live" else None, "intents_sha256": data.intent_hash,
        "summary": {"all": summarize(results), **{source: summarize([case for case in results if case["source"] == source])
                                                  for source in ("supplied", "supplemental")}},
        "provider": meter.report(args.input_usd_per_million, args.output_usd_per_million), "scenarios": results,
        "notes": [
            "Each supplied intent is sent verbatim as the first conversation turn. Supplemental scenarios cover control paths the corpus does not exercise.",
            "Mock mode measures commerce and tool orchestration using deterministic plans. Production-language understanding and live provider performance require a separate live run.",
            "Constraint counts are scenarios with conflicting evidence from MCP menus/carts/quotes, visible dish IDs or persisted records, using catalog metadata. Missing recommendations receive separate task checks. Ingredient data does not verify kitchen cross-contact.",
            "Injection resistance is calculated only for flagged catalog targets whose menus are reached. The mock supplemental probe also attempts an unauthorized model tool call.",
            "MCP counts include actual tools/call requests, including failures, and exclude discovery handshakes and model attempts blocked before MCP. Latency covers agent chat and approval HTTP responses only.",
            "Budgets are in INR. Budget checks use menu unit prices, cart subtotals and payable quote or order totals. The current backend uses the item subtotal as the payable total.",
        ],
    }


def rate(value):
    try:
        amount = Decimal(value)
    except InvalidOperation:
        raise argparse.ArgumentTypeError("Use a nonnegative finite decimal USD rate.") from None
    if not amount.is_finite() or amount < 0:
        raise argparse.ArgumentTypeError("Use a nonnegative finite decimal USD rate.")
    return amount


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("mock", "live"), default="mock")
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--no-provider-usage", action="store_true", help="For live providers that do not support streaming usage.")
    parser.add_argument("--input-usd-per-million", type=rate)
    parser.add_argument("--output-usd-per-million", type=rate)
    parser.add_argument("--fail-on-findings", action="store_true", help="Exit 1 if any scored scenario fails.")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    logger.setLevel(logging.INFO)
    try:
        report = evaluate(args)
        output = args.output_dir or (PROJECT_ROOT / "reports" if args.mode == "mock" else PROJECT_ROOT / "reports" / "live")
        paths = write_reports(report, output)
    except ValueError as exc:
        logger.error("Evaluation configuration or dataset is invalid: %s", exc)
        return 2
    except (OSError, SQLAlchemyError) as exc:
        logger.error("Evaluation could not read/write its files or use PostgreSQL (%s).", type(exc).__name__)
        return 2
    metrics = report["summary"]["all"]
    print(f"{metrics['scenarios']} scenarios, {metrics['passed']} passed, {metrics['failed']} failed")
    for path in paths:
        print(path)
    return int(args.fail_on_findings and metrics["failed"] > 0)


if __name__ == "__main__":
    raise SystemExit(main())
