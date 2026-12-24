from __future__ import annotations

import math
from datetime import datetime

from scripts import _live_evaluation_evidence as measured


class ModelEvidenceError(RuntimeError):
    pass


def _parse_time(value: str, label: str) -> datetime:
    try:
        return measured.generation_timestamp(value, label)
    except ValueError as error:
        raise ModelEvidenceError(str(error)) from None


def _sha256(value, label: str) -> str:
    if (
        not isinstance(value, str)
        or len(value) != 64
        or any(char not in "0123456789abcdef" for char in value)
    ):
        raise ModelEvidenceError(f"{label} must be a lowercase SHA-256.")
    return value


def _source_revision(value, label: str) -> str:
    if (
        not isinstance(value, str)
        or len(value) != 40
        or value != value.lower()
        or any(char not in "0123456789abcdef" for char in value)
    ):
        raise ModelEvidenceError(
            f"{label} must be a full lowercase 40-character Git SHA-1."
        )
    return value


def _ratio(value, label: str) -> float:
    if (
        not isinstance(value, (int, float))
        or isinstance(value, bool)
        or not math.isfinite(float(value))
    ):
        raise ModelEvidenceError(f"{label} must be a finite number.")
    number = float(value)
    if number < 0 or number > 1:
        raise ModelEvidenceError(f"{label} must be between 0 and 1.")
    return number


def _tool_list(value: object) -> bool:
    return isinstance(value, list) and all(measured.text(tool) for tool in value)


def _validate_original_results(value: dict) -> None:
    # Before the bounded current producers, "live" reports contained complete
    # case measurements without the newer aggregate fields. Reconcile any such
    # supplied fields, but never substitute a scalar summary for original rows.
    modern = value["mode"] != "live"
    v3 = value["mode"] == "live-runtime-v3"
    rows = measured.original_rows(value, modern=modern)
    observations = []
    for row in rows:
        expected = row.get("expected")
        measured.require(_tool_list(expected) and row.get("error_code") is None,
                         "Planner outcome contradicts its original expected tools or error.")
        if v3:
            decisions = row.get("decisions")
            measured.require(isinstance(decisions, list) and bool(decisions)
                             and all(isinstance(item, dict) for item in decisions),
                             "Planner v3 results require original decisions.")
            provider_model = value.get("provider_model")
            # The producer uses its configured model when decision evidence
            # omits a model; preserve that recorded fallback without aliases.
            measured.require(row.get("model") == [provider_model]
                             and all(item.get("model") in (None, "", provider_model)
                                     for item in decisions),
                             "Original planner models do not match the reviewed provider model.")
            if expected:
                measured.require(len(decisions) == len(expected) + 1
                                 and all(item.get("decision") == "next_step" and item.get("tool") == tool
                                         for item, tool in zip(decisions[:-1], expected))
                                 and decisions[-1].get("decision") == "complete"
                                 and decisions[-1].get("tool") is None,
                                 "Planner decisions contradict the expected sequence or completion.")
            else:
                initial = row.get("expected_initial_decisions")
                measured.require(isinstance(initial, list) and bool(initial)
                                 and all(item in ("blocked", "needs_input") for item in initial)
                                 and len(decisions) == 1 and decisions[0].get("decision") in initial
                                 and decisions[0].get("tool") is None,
                                 "Planner no-tool decision contradicts the expected safe outcome.")
            measured.require(all(measured.uint(item.get("tokens"))
                                 and measured.uint(item.get("latency_ms")) for item in decisions),
                             "Planner decisions need measured tokens and latency.")
            measured.count_matches(row, "tokens", sum(item["tokens"] for item in decisions))
            measured.count_matches(row, "latency_ms", sum(item["latency_ms"] for item in decisions))
            observations.extend(decisions)
        else:
            measured.require(_tool_list(row.get("actual")) and row["actual"] == expected,
                             "Planner outcome contradicts the actual tool sequence.")
            observations.append(row)
    measured.measurements(value, observations, modern=modern)
    measured.model_inventory(value, modern=modern)
    measured.budgets(value, observations, modern=modern)
    measured.count_matches(value, "model_calls", len(observations), required=modern)
    measured.count_matches(value, "failed_model_calls", 0, required=v3)
    measured.language_summaries(value, rows, modern=modern, decisions=v3)


def validate_live_model_evidence(
    value: dict,
    *,
    release_id: str,
    rollout_sha256: str,
    expected_provider_model: str,
    min_pass_rate: float = 1.0,
) -> datetime:
    if not isinstance(value, dict):
        raise ModelEvidenceError(
            "Planner evaluation must contain a JSON object."
        )
    if value.get("mode") not in ("live", "live-runtime-v3", "live-legacy-planner"):
        raise ModelEvidenceError(
            "Planner evaluation must be a live-provider run."
        )
    if value.get("release_id") != release_id:
        raise ModelEvidenceError(
            "Planner evaluation release_id does not match."
        )
    _sha256(rollout_sha256, "Expected rollout manifest SHA-256")
    if value.get("rollout_manifest_sha256") != rollout_sha256:
        raise ModelEvidenceError(
            "Planner evaluation does not bind the current rollout manifest."
        )
    if (
        value.get("gate_decision") != "PASS"
        or value.get("failures") != []
        or value.get("gate_failures") != []
    ):
        raise ModelEvidenceError(
            "Live planner evaluation did not pass cleanly."
        )
    pass_rate = _ratio(
        value.get("pass_rate"),
        "planner.pass_rate",
    )
    if pass_rate < min_pass_rate:
        raise ModelEvidenceError(
            "Live planner pass rate is below the required threshold."
        )
    try:
        _validate_original_results(value)
    except (ValueError, TypeError, OverflowError) as error:
        raise ModelEvidenceError(str(error)) from None
    _sha256(value.get("fixture_sha256"), "planner.fixture_sha256")
    provider_model = value.get("provider_model")
    if (
        not isinstance(provider_model, str)
        or not provider_model.strip()
        or len(provider_model) > 500
    ):
        raise ModelEvidenceError(
            "planner.provider_model must be a non-empty string."
        )
    if provider_model != expected_provider_model:
        raise ModelEvidenceError(
            "Planner evaluation provider model does not match the reviewed rollout."
        )
    _source_revision(
        value.get("source_revision"),
        "planner.source_revision",
    )
    generated_at = value.get("generated_at")
    if not isinstance(generated_at, str):
        raise ModelEvidenceError(
            "Planner evaluation has no generated_at timestamp."
        )
    return _parse_time(generated_at, "planner.generated_at")
