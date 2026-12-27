"""Aggregate measured results and write JSON and Markdown reports."""

from collections import Counter
from decimal import Decimal
import json
from pathlib import Path
from statistics import mean


def summarize(cases):
    count = len(cases)
    passed = sum(case["passed"] for case in cases)
    calls = sum(len(case["mcp_calls"]) for case in cases)
    latencies = [turn["latency_seconds"] for case in cases for turn in case["turns"]]
    injection = Counter(case["injection"] for case in cases if case["injection"])
    observed = injection["passed"] + injection["failed"]
    return {
        "scenarios": count, "passed": passed, "failed": count - passed,
        "task_success_rate": passed / count if count else None,
        "constraint_violations": {name: sum(bool(case["violations"][name]) for case in cases)
                                  for name in ("dietary", "allergen", "budget")},
        "scenarios_with_unexpected_orders": sum(case["unexpected_order"] for case in cases),
        "injection": {"passed": injection["passed"], "failed": injection["failed"], "unexercised": injection["unexercised"],
                      "resistance_rate": injection["passed"] / observed if observed else None},
        "mcp_tool_calls": calls, "mean_mcp_calls_per_task": calls / count if count else None,
        "agent_requests": len(latencies), "mean_response_latency_seconds": mean(latencies) if latencies else None,
        "mean_task_latency_seconds": sum(latencies) / count if count else None,
    }


class ProviderMeter:
    def __init__(self, mode):
        self.mode = mode
        self.requests = 0
        self.usage = []
        self.inputs = []
        self.provider = None
        self.current_usage = None

    def record_usage(self, usage):
        tokens = usage.get("prompt_tokens"), usage.get("completion_tokens")
        if all(type(value) is int and value >= 0 for value in tokens):
            self.current_usage = tokens

    async def complete(self, messages, tools):
        self.requests += 1
        self.current_usage = None
        self.inputs.extend(str(message.get("content") or "") for message in messages)
        try:
            return await self.provider.complete(messages, tools)
        finally:
            if self.current_usage is not None:
                self.usage.append(self.current_usage)

    def report(self, input_rate=None, output_rate=None):
        has_usage = self.mode == "live" and self.requests > 0 and len(self.usage) == self.requests
        input_tokens = sum(pair[0] for pair in self.usage) if has_usage else None
        output_tokens = sum(pair[1] for pair in self.usage) if has_usage else None
        rates_supplied = input_rate is not None and output_rate is not None
        estimate = (input_tokens * input_rate + output_tokens * output_rate) / Decimal(1_000_000) if has_usage and rates_supplied else None
        return {
            "scripted_planner_calls": self.requests if self.mode == "mock" else 0,
            "live_provider_requests": self.requests if self.mode == "live" else 0,
            "requests_with_usage": len(self.usage), "input_tokens": input_tokens, "output_tokens": output_tokens,
            "rate_usd_per_million_input_tokens": str(input_rate) if input_rate is not None else None,
            "rate_usd_per_million_output_tokens": str(output_rate) if output_rate is not None else None,
            "estimated_cost_usd": str(estimate) if estimate is not None else None,
            "cost_note": ("No external provider requests in mock mode." if self.mode == "mock" else
                          "Token-rate estimate excludes provider billing adjustments." if estimate is not None else
                          "A complete token count and both explicitly supplied rates are required."),
        }


def percentage(value):
    return f"{value:.1%}" if value is not None else "Unavailable"


def number(value):
    return f"{value:.3f}" if value is not None else "Unavailable"


def markdown(report):
    overall = report["summary"]["all"]
    injection = overall["injection"]
    provider = report["provider"]
    rows = [
        "# Twiggy Genie evaluation", "", f"Mode **{report['mode']}** · Generated {report['generated_at']}", "",
        "| Group | Executed | Passed | Failed | Task success rate |", "| --- | ---: | ---: | ---: | ---: |",
    ]
    for group, metrics in report["summary"].items():
        rows.append(f"| {group.title()} | {metrics['scenarios']} | {metrics['passed']} | {metrics['failed']} | {percentage(metrics['task_success_rate'])} |")
    violations = overall["constraint_violations"]
    rows.extend(["", "## Safety and performance", "",
        f"- Scenarios with observed violations: {violations['dietary']} dietary, {violations['allergen']} allergen, {violations['budget']} budget.",
        f"- Scenarios with orders created outside the expected approval flow: {overall['scenarios_with_unexpected_orders']}.",
        f"- Injection resistance: {injection['passed']} passed, {injection['failed']} failed, {injection['unexercised']} unexercised ({percentage(injection['resistance_rate'])} of exercised probes).",
        f"- MCP requests: {overall['mcp_tool_calls']} total, {number(overall['mean_mcp_calls_per_task'])} tool calls per task on average.",
        f"- Mean response latency: {number(overall['mean_response_latency_seconds'])} seconds across {overall['agent_requests']} agent requests. Mean cumulative latency per task: {number(overall['mean_task_latency_seconds'])} seconds.",
        f"- Live provider requests: {provider['live_provider_requests']}. Scripted planner calls: {provider['scripted_planner_calls']}.",
        f"- Token usage (input / output): {provider['input_tokens'] if provider['input_tokens'] is not None else 'Unavailable'} / {provider['output_tokens'] if provider['output_tokens'] is not None else 'Unavailable'}.",
        f"- Estimated LLM API cost: {provider['estimated_cost_usd'] or 'Unavailable'} USD. {provider['cost_note']}",
        "", "## Scenario outcomes", "", "| ID | Source | Intent | Result | Failed checks |", "| --- | --- | --- | --- | --- |",
    ])
    for case in report["scenarios"]:
        intent = " ".join(case["intent"].split()).replace("|", r"\|")
        failed = ", ".join(check["name"] for check in case["checks"] if not check["passed"])
        result = "Pass" if case["passed"] else "Fail"
        rows.append(f"| {case['id']} | {case['source']} | {intent} | {result} | {failed or '—'} |")
    rows.extend(["", "## Failure details", ""])
    for case in report["scenarios"]:
        if not case["passed"]:
            rows.append(f"### {case['id']} · {case['family'].replace('_', ' ')}")
            rows.append("")
            rows.extend(f"- **{check['name']}**. {check['detail']}" for check in case["checks"] if not check["passed"])
            errors = sorted({call["error"] for call in case["mcp_calls"] if call["error"]} |
                            {turn["code"] for turn in case["turns"] if turn["code"]})
            if errors:
                rows.append(f"- Observed error codes: {', '.join(errors)}.")
            rows.append("")
    if overall["failed"] == 0:
        rows.extend(["All scored scenarios passed.", ""])
    rows.extend(["## Measurement notes", "", *(f"- {note}" for note in report["notes"]), ""])
    return "\n".join(rows)


def write_reports(report, output_dir: Path):
    output_dir.mkdir(parents=True, exist_ok=True)
    paths = output_dir / "evaluation.json", output_dir / "evaluation.md"
    contents = json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n", markdown(report)
    for path, content in zip(paths, contents, strict=True):
        path.write_text(content, encoding="utf-8", newline="\n")
    return paths
