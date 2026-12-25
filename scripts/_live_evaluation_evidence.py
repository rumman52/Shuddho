"""Internal consistency checks for existing live evaluation result records.

These functions reconcile submitted rows; they do not authenticate their origin
or select a fixture, threshold, provider, budget or release policy.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import math


def generation_timestamp(value: str, label: str) -> datetime:
    """Require a representable, already-observed UTC generation instant."""
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, OverflowError):
        raise ValueError(f"{label} must be an ISO-8601 timestamp.") from None
    if parsed.tzinfo is None:
        raise ValueError(f"{label} must include a timezone.")
    try:
        observed = parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ValueError(f"{label} must be representable in UTC.") from None
    if observed > datetime.now(timezone.utc):
        raise ValueError(f"{label} is from the future.")
    return observed


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def uint(value: object) -> bool:
    return type(value) is int and value >= 0


def text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def count_matches(value: dict, key: str, expected: int, *, required: bool = True) -> None:
    if required or key in value:
        require(uint(value.get(key)) and value[key] == expected,
                f"{key} does not match the original measured results.")


def number_matches(value: dict, key: str, expected: float) -> None:
    number = value.get(key)
    require(type(number) in (int, float)
            and (type(number) is int or math.isfinite(number))
            and number == expected,
            f"{key} does not match the original measured results.")


def counts(value: dict, rows: list[dict], *, modern: bool) -> None:
    passed = sum(row["passed"] for row in rows)
    count_matches(value, "cases", len(rows))
    count_matches(value, "evaluated_cases", len(rows), required=modern)
    count_matches(value, "passed", passed)
    count_matches(value, "failed", len(rows) - passed)
    number_matches(value, "pass_rate", round(passed / len(rows), 4))
    if "evaluation_complete" in value:
        require(value["evaluation_complete"] is True, "Evaluation is incomplete.")


def original_rows(value: dict, *, modern: bool) -> list[dict]:
    rows = value.get("results")
    require(isinstance(rows, list) and bool(rows), "Complete original result rows are required.")
    ids = set()
    for row in rows:
        require(isinstance(row, dict) and text(row.get("id"))
                and text(row.get("language")) and type(row.get("passed")) is bool,
                "Every original result needs an ID, language and boolean outcome.")
        require(row["id"] not in ids, "Original result IDs must be unique.")
        ids.add(row["id"])
    counts(value, rows, modern=modern)
    require(value.get("failures") == [row["id"] for row in rows if not row["passed"]],
            "Failure inventory does not match the original results.")
    if modern or "budget_failures" in value:
        require(value.get("budget_failures") == [], "Live evaluation has budget failures.")
    return rows


def percentile(values: list[int], fraction: float) -> int:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(len(ordered) * fraction) - 1)]


def measurements(value: dict, observations: list[dict], *, modern: bool,
                 average: bool = False) -> None:
    require(bool(observations) and all(
        uint(row.get("tokens")) and uint(row.get("latency_ms")) for row in observations
    ), "Every original observation needs measured nonnegative integer tokens and latency.")
    if modern or "token_usage_complete" in value:
        require(value.get("token_usage_complete") is True, "Token usage is incomplete.")
    tokens = [row["tokens"] for row in observations]
    latencies = [row["latency_ms"] for row in observations]
    count_matches(value, "total_tokens", sum(tokens), required=modern)
    count_matches(value, "total_latency_ms", sum(latencies), required=modern)
    for key, fraction in (("p50_latency_ms", .50), ("p95_latency_ms", .95), ("p99_latency_ms", .99)):
        count_matches(value, key, percentile(latencies, fraction), required=modern)
    if average:
        number_matches(value, "average_tokens", round(sum(tokens) / len(tokens), 2))


def model_inventory(value: dict, *, modern: bool) -> None:
    if modern or "models" in value:
        require(value.get("models") == [value.get("provider_model")],
                "Model inventory does not match the reviewed provider model.")


def budgets(value: dict, observations: list[dict], *, modern: bool) -> None:
    # These are the submitted producers' existing limits and blended-rate
    # estimate, not new release caps or a claim about the provider's invoice.
    positive = ("cost_rate_microusd_per_1k_tokens", "max_total_tokens",
                "max_total_cost_microusd", "effective_token_limit")
    for key in positive:
        if modern or key in value:
            require(uint(value.get(key)) and value[key] > 0,
                    f"{key} must be a positive measured-budget integer.")
    if modern or "cost_is_estimate" in value:
        require(value.get("cost_is_estimate") is True, "Evaluation cost must remain an estimate.")
    if modern or "cost_basis" in value:
        require(text(value.get("cost_basis")), "Evaluation cost basis is missing.")
    tokens = sum(row["tokens"] for row in observations)
    rate = value.get("cost_rate_microusd_per_1k_tokens")
    cost_fields = ("estimated_cost_microusd", "max_total_cost_microusd", "effective_token_limit")
    if modern or any(key in value for key in cost_fields):
        require(uint(rate) and rate > 0, "Cost claims require the original configured rate.")
        estimated_cost = (tokens * rate + 999) // 1000
        count_matches(value, "estimated_cost_microusd", estimated_cost, required=modern)
        if modern or "max_total_cost_microusd" in value:
            require(estimated_cost <= value["max_total_cost_microusd"],
                    "Measured usage exceeds the configured cost budget.")
    if modern or "max_total_tokens" in value:
        require(tokens <= value["max_total_tokens"], "Measured usage exceeds the configured token budget.")
    if modern or "effective_token_limit" in value:
        require(all(uint(value.get(key)) and value[key] > 0 for key in positive[:3]),
                "Effective token limit requires the original rate and both budgets.")
        limit = min(value["max_total_tokens"], (value["max_total_cost_microusd"] * 1000) // rate)
        count_matches(value, "effective_token_limit", limit)
        consumed = 0
        for row in observations:
            require(consumed < limit, "A model call occurred after the configured budget was exhausted.")
            consumed += row["tokens"]
        require(consumed <= limit, "Measured usage exceeds the effective token limit.")


def language_summaries(value: dict, rows: list[dict], *, modern: bool,
                       decisions: bool = False, average: bool = False) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        grouped[row["language"]].append(row)
    if not modern and "by_language" not in value:
        return grouped
    summaries = value.get("by_language")
    require(isinstance(summaries, dict) and set(summaries) == set(grouped),
            "Language inventory does not match the original results.")
    for language, cases in grouped.items():
        summary = summaries[language]
        require(isinstance(summary, dict), "Language summary must be an object.")
        counts(summary, cases, modern=True)
        require(summary.get("evaluation_complete") is True, "Language evaluation is incomplete.")
        observations = [item for row in cases for item in row["decisions"]] if decisions else cases
        count_matches(summary, "p95_latency_ms", percentile([row["latency_ms"] for row in observations], .95))
        if average:
            number_matches(summary, "average_tokens", round(sum(row["tokens"] for row in cases) / len(cases), 2))
    return grouped
