from __future__ import annotations

import hashlib
import math
from datetime import datetime
from pathlib import Path

from scripts import _live_evaluation_evidence as measured


# Schema-valid coworker_quality_eval.score rows always include these checks.
# Research also records citation validation; additional boolean checks are allowed.
REQUIRED_QUALITY_CHECKS = frozenset({
    "schema_valid", "task_type_match", "language_match", "source_reference_valid",
    "required_source_coverage", "required_fact_preservation", "forbidden_claim_absence",
    "missing_information_contract", "empty_path_contracts",
})


class QualityEvidenceError(RuntimeError):
    pass


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_time(value: str, label: str = "generated_at") -> datetime:
    try:
        return measured.generation_timestamp(value, label)
    except ValueError as error:
        raise QualityEvidenceError(str(error)) from None


def _ratio(value, label: str) -> float:
    if (
        not isinstance(value, (int, float))
        or isinstance(value, bool)
        or not math.isfinite(float(value))
    ):
        raise QualityEvidenceError(f"{label} must be a finite number.")
    number = float(value)
    if number < 0 or number > 1:
        raise QualityEvidenceError(f"{label} must be between 0 and 1.")
    return number


def _sha256(value, label: str) -> str:
    if (
        not isinstance(value, str)
        or len(value) != 64
        or any(char not in "0123456789abcdef" for char in value)
    ):
        raise QualityEvidenceError(f"{label} must be a lowercase SHA-256.")
    return value


def _validate_original_results(value: dict) -> None:
    rows = measured.original_rows(value, modern=True)
    measured.require(value.get("evaluation_complete") is True, "Quality evaluation is incomplete.")
    for row in rows:
        generation = row.get("generation")
        measured.require(isinstance(generation, dict)
                         and generation.get("model") == value.get("provider_model"),
                         "Original generation model does not match the reviewed provider model.")
        measured.require(generation.get("validator_result") == ("passed" if row["passed"] else "failed")
                         and generation.get("error_class") == (
                             None if row["passed"] else "quality_evaluation_failed"
                         )
                         and row.get("model_error") is None and row.get("error") is None,
                         "Quality outcome contradicts its original generation or error metadata.")
        measured.count_matches(generation, "total_tokens", row.get("tokens"))
        measured.count_matches(generation, "latency_ms", row.get("latency_ms"))
        measured.require(measured.text(row.get("skill_id")),
                         "Quality results require their original skill identity.")
        checks = row.get("checks")
        measured.require(isinstance(checks, dict) and bool(checks)
                         and all(measured.text(key) and type(passed) is bool
                                 for key, passed in checks.items()),
                         "Quality results require original boolean checks.")
        required_checks = REQUIRED_QUALITY_CHECKS | (
            {"citation_validation"} if row["skill_id"] == "research" else set()
        )
        measured.require(required_checks.issubset(checks),
                         "Quality results are missing required original producer checks.")
        measured.require(row["passed"] == all(checks.values()),
                         "Quality outcome contradicts its original checks.")
        measured.require(measured.uint(row.get("facts_total"))
                         and measured.uint(row.get("facts_matched"))
                         and row["facts_matched"] <= row["facts_total"],
                         "Quality fact counts are invalid.")
        measured.require(checks["required_fact_preservation"]
                         == (row["facts_matched"] == row["facts_total"]),
                         "Quality fact counts contradict the preservation check.")
        for detail, check in (
            ("missing_required_terms", "required_fact_preservation"),
            ("found_forbidden_terms", "forbidden_claim_absence"),
            ("empty_path_failures", "empty_path_contracts"),
        ):
            failures = row.get(detail)
            measured.require(isinstance(failures, list)
                             and all(isinstance(item, str) for item in failures),
                             f"Quality {detail} must contain the original string array.")
            measured.require(checks[check] == (not failures),
                             f"Quality {detail} contradicts its original check.")
        measured.require(row["facts_total"] - row["facts_matched"]
                         == len(row["missing_required_terms"]),
                         "Quality fact counts do not match missing required terms.")
    measured.measurements(value, rows, modern=True, average=True)
    measured.model_inventory(value, modern=True)
    measured.budgets(value, rows, modern=True)
    grouped = measured.language_summaries(value, rows, modern=True, average=True)
    measured.require(value.get("languages") == sorted(grouped),
                     "Quality language inventory does not match the original results.")
    for summary, results in [(value, rows), *(
        (value["by_language"][language], results) for language, results in grouped.items()
    )]:
        total = sum(row["facts_total"] for row in results)
        matched = sum(row["facts_matched"] for row in results)
        measured.number_matches(summary, "required_fact_recall", round(matched / total, 4) if total else 1.0)


def validate_live_quality_evidence(
    value: dict,
    *,
    release_id: str,
    rollout_sha256: str,
    min_pass_rate: float,
    min_fact_recall: float,
    expected_provider_model: str | None = None,
    expected_source_revision: str | None = None,
) -> datetime:
    if not isinstance(value, dict):
        raise QualityEvidenceError(
            "Quality evaluation must contain a JSON object."
        )
    if value.get("mode") != "live":
        raise QualityEvidenceError(
            "Quality evaluation must be a live-provider run."
        )
    if value.get("release_id") != release_id:
        raise QualityEvidenceError(
            "Quality evaluation release_id does not match."
        )
    _sha256(rollout_sha256, "Expected rollout manifest SHA-256")
    if value.get("rollout_manifest_sha256") != rollout_sha256:
        raise QualityEvidenceError(
            "Quality evaluation does not bind the current rollout manifest."
        )
    if (
        value.get("gate_decision") != "PASS"
        or value.get("failures") != []
        or value.get("gate_failures") != []
    ):
        raise QualityEvidenceError(
            "Live quality evaluation did not pass cleanly."
        )
    pass_rate = _ratio(value.get("pass_rate"), "quality.pass_rate")
    fact_recall = _ratio(
        value.get("required_fact_recall"),
        "quality.required_fact_recall",
    )
    if pass_rate < min_pass_rate:
        raise QualityEvidenceError(
            "Live quality pass rate is below the required threshold."
        )
    if fact_recall < min_fact_recall:
        raise QualityEvidenceError(
            "Live quality fact recall is below the required threshold."
        )
    try:
        _validate_original_results(value)
    except (ValueError, TypeError, OverflowError) as error:
        raise QualityEvidenceError(str(error)) from None
    _sha256(value.get("fixture_sha256"), "quality.fixture_sha256")
    provider_model = value.get("provider_model")
    if (
        not isinstance(provider_model, str)
        or not provider_model.strip()
        or len(provider_model) > 500
    ):
        raise QualityEvidenceError(
            "quality.provider_model must be a non-empty string."
        )
    if expected_provider_model is not None and provider_model != expected_provider_model:
        raise QualityEvidenceError(
            "Quality evaluation provider model does not match the live planner evidence."
        )
    source_revision = value.get("source_revision")
    if (
        not isinstance(source_revision, str)
        or len(source_revision) != 40
        or source_revision != source_revision.lower()
        or any(char not in "0123456789abcdef" for char in source_revision)
    ):
        raise QualityEvidenceError(
            "quality.source_revision must be a full lowercase 40-character Git SHA-1."
        )
    if expected_source_revision is not None and source_revision != expected_source_revision:
        raise QualityEvidenceError(
            "Quality evaluation source revision does not match the live planner evidence."
        )
    generated_at = value.get("generated_at")
    if not isinstance(generated_at, str):
        raise QualityEvidenceError(
            "Quality evaluation has no generated_at timestamp."
        )
    return parse_time(generated_at, "quality.generated_at")
