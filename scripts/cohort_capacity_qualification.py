from __future__ import annotations

import argparse
import hashlib
import json
import math
from datetime import datetime, timezone
from pathlib import Path

from scripts.cohort_release_gate import load_rollout_with_sha
from scripts.ruke_pilot_eval import (
    _read_json_and_sha256, canonical_sha256, validate_candidate_identity,
)
from scripts.staging_release_evidence import StagingReleaseEvidenceError, write_private_json

REPORT_KEYS = {
    "schema_version",
    "release_id",
    "kind",
    "generated_at",
    "duration_seconds",
    "accounts",
    "offered_concurrency",
    "submitted",
    "completed",
    "failed",
    "rejected",
    "submit_p95_ms",
    "submit_p99_ms",
    "completion_p95_ms",
    "completion_p99_ms",
    "max_queue_age_seconds",
    "provider_samples",
    "provider_failed",
    "provider_p95_latency_ms",
    "total_tokens",
}
PLAN_KEYS = {
    "release_id",
    "final_stage",
    "freshness_minutes",
    "expected_peak_concurrency",
    "min_reserve_ratio",
    "simulated",
    "live_provider",
}
SIM_KEYS = {
    "min_accounts",
    "min_submitted",
    "min_success_rate",
    "max_rejection_rate",
    "max_submit_p95_ms",
    "max_submit_p99_ms",
    "max_completion_p95_ms",
    "max_completion_p99_ms",
    "max_queue_age_seconds",
}
LIVE_KEYS = {
    "min_accounts",
    "min_submitted",
    "min_success_rate",
    "max_rejection_rate",
    "max_completion_p95_ms",
    "max_completion_p99_ms",
    "max_provider_failure_rate",
    "max_provider_p95_latency_ms",
    "max_average_tokens_per_completed_task",
}


class CapacityQualificationError(RuntimeError):
    pass


def parse_time(value: str, label: str) -> datetime:
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise CapacityQualificationError(f"{label} must be an ISO-8601 timestamp.") from None
    if result.tzinfo is None:
        raise CapacityQualificationError(f"{label} must include a timezone.")
    return result.astimezone(timezone.utc)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_json_with_sha(path: Path, label: str) -> tuple[dict, str]:
    # Bind the parsed value and its digest to the same bounded regular-file
    # snapshot, using the shared strict qualification evidence reader.
    try:
        value, digest = _read_json_and_sha256(path)
    except (OSError, ValueError) as error:
        raise CapacityQualificationError(
            f"Could not read {label}: {type(error).__name__}"
        ) from None
    if not isinstance(value, dict):
        raise CapacityQualificationError(f"{label} must contain a JSON object.")
    return value, digest


def load_json(path: Path, label: str) -> dict:
    return load_json_with_sha(path, label)[0]


def non_negative_number(value, label: str) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(float(value)) or value < 0:
        raise CapacityQualificationError(f"{label} must be a finite non-negative number.")
    return float(value)


def positive_int(value, label: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise CapacityQualificationError(f"{label} must be a positive integer.")
    return value


def ratio(value, label: str) -> float:
    number = non_negative_number(value, label)
    if number > 1:
        raise CapacityQualificationError(f"{label} must be between 0 and 1.")
    return number


def validate_capacity_plan(value: dict) -> None:
    """Apply the reviewed plan schema to both parsed files and in-memory callers."""
    if not isinstance(value, dict) or set(value) != PLAN_KEYS:
        raise CapacityQualificationError("Capacity plan must contain the exact documented top-level keys.")
    if not isinstance(value["release_id"], str) or not value["release_id"].strip():
        raise CapacityQualificationError("capacity plan release_id is required.")
    if not isinstance(value["final_stage"], str) or not value["final_stage"].strip():
        raise CapacityQualificationError("capacity plan final_stage is required.")
    positive_int(value["freshness_minutes"], "freshness_minutes")
    positive_int(value["expected_peak_concurrency"], "expected_peak_concurrency")
    reserve = non_negative_number(value["min_reserve_ratio"], "min_reserve_ratio")
    if reserve < 1:
        raise CapacityQualificationError("min_reserve_ratio must be at least 1.0.")
    if not isinstance(value["simulated"], dict) or set(value["simulated"]) != SIM_KEYS:
        raise CapacityQualificationError("Capacity plan simulated thresholds have an unexpected schema.")
    if not isinstance(value["live_provider"], dict) or set(value["live_provider"]) != LIVE_KEYS:
        raise CapacityQualificationError("Capacity plan live_provider thresholds have an unexpected schema.")

    for section_name, keys in (
        ("simulated", ("min_accounts", "min_submitted")),
        ("live_provider", ("min_accounts", "min_submitted")),
    ):
        section = value[section_name]
        for key in keys:
            positive_int(section[key], f"{section_name}.{key}")
        ratio(section["min_success_rate"], f"{section_name}.min_success_rate")
        ratio(section["max_rejection_rate"], f"{section_name}.max_rejection_rate")

    sim = value["simulated"]
    for key in (
        "max_submit_p95_ms",
        "max_submit_p99_ms",
        "max_completion_p95_ms",
        "max_completion_p99_ms",
        "max_queue_age_seconds",
    ):
        non_negative_number(sim[key], f"simulated.{key}")

    live = value["live_provider"]
    for key in (
        "max_completion_p95_ms",
        "max_completion_p99_ms",
        "max_provider_p95_latency_ms",
        "max_average_tokens_per_completed_task",
    ):
        non_negative_number(live[key], f"live_provider.{key}")
    ratio(live["max_provider_failure_rate"], "live_provider.max_provider_failure_rate")


def load_plan_with_sha(path: Path) -> tuple[dict, str]:
    value, digest = load_json_with_sha(path, "capacity plan")
    validate_capacity_plan(value)
    return value, digest


def load_plan(path: Path) -> dict:
    return load_plan_with_sha(path)[0]


def validate_report_consistency(report: dict, kind: str) -> None:
    # The reported reserve must be supported by actual submissions. Each
    # distinct participating account and simultaneously offered task needs at
    # least one submitted task, regardless of later completion or rejection.
    for key in ("accounts", "offered_concurrency"):
        if report[key] > report["submitted"]:
            raise CapacityQualificationError(f"{kind}.{key} cannot exceed submitted count.")
    # Percentiles describe the same observations within each latency series.
    # Equality is valid; absent values are handled by the existing thresholds.
    for prefix in ("submit", "completion"):
        p95, p99 = f"{prefix}_p95_ms", f"{prefix}_p99_ms"
        if report[p95] is not None and report[p99] is not None and report[p99] < report[p95]:
            raise CapacityQualificationError(f"{kind}.{p99} cannot be less than {p95}.")


def validate_capacity_report(value: dict, kind: str, release_id: str) -> None:
    """Apply the original file schema before any capacity threshold evaluation."""
    if kind not in ("simulated", "live_provider"):
        raise CapacityQualificationError("Unknown capacity report kind.")
    if not isinstance(value, dict) or set(value) != REPORT_KEYS:
        raise CapacityQualificationError(f"{kind} capacity report has an unexpected schema.")
    if type(value["schema_version"]) is not int or value["schema_version"] != 1:
        raise CapacityQualificationError(f"{kind} capacity report schema_version must be 1.")
    if value["release_id"] != release_id:
        raise CapacityQualificationError(f"{kind} capacity report release_id does not match.")
    if value["kind"] != kind:
        raise CapacityQualificationError(f"{kind} capacity report kind does not match.")

    parse_time(str(value["generated_at"]), f"{kind}.generated_at")
    positive_int(value["duration_seconds"], f"{kind}.duration_seconds")
    positive_int(value["accounts"], f"{kind}.accounts")
    positive_int(value["offered_concurrency"], f"{kind}.offered_concurrency")
    positive_int(value["submitted"], f"{kind}.submitted")
    for key in ("completed", "failed", "rejected", "provider_samples", "provider_failed", "total_tokens"):
        if not isinstance(value[key], int) or isinstance(value[key], bool) or value[key] < 0:
            raise CapacityQualificationError(f"{kind}.{key} must be a non-negative integer.")
    for key in (
        "submit_p95_ms",
        "submit_p99_ms",
        "completion_p95_ms",
        "completion_p99_ms",
        "max_queue_age_seconds",
        "provider_p95_latency_ms",
    ):
        if value[key] is not None:
            non_negative_number(value[key], f"{kind}.{key}")
    if value["completed"] + value["failed"] + value["rejected"] > value["submitted"]:
        raise CapacityQualificationError(
            f"{kind} terminal/rejected counts cannot exceed submitted count."
        )
    if value["provider_failed"] > value["provider_samples"]:
        raise CapacityQualificationError(
            f"{kind} provider_failed cannot exceed provider_samples."
        )
    validate_report_consistency(value, kind)


def load_report_with_sha(path: Path, kind: str, release_id: str) -> tuple[dict, str]:
    value, digest = load_json_with_sha(path, f"{kind} capacity report")
    validate_capacity_report(value, kind, release_id)
    return value, digest


def load_report(path: Path, kind: str, release_id: str) -> dict:
    return load_report_with_sha(path, kind, release_id)[0]


def success_rate(report: dict) -> float:
    return report["completed"] / report["submitted"]


def rejection_rate(report: dict) -> float:
    return report["rejected"] / report["submitted"]


def provider_failure_rate(report: dict) -> float | None:
    if report["provider_samples"] == 0:
        return None
    return report["provider_failed"] / report["provider_samples"]


def average_tokens(report: dict) -> float | None:
    if report["completed"] == 0:
        return None
    return report["total_tokens"] / report["completed"]


def require_fresh(report: dict, *, freshness_minutes: int, now: datetime) -> None:
    generated = parse_time(str(report["generated_at"]), f"{report['kind']}.generated_at")
    age_minutes = (now - generated).total_seconds() / 60
    if age_minutes < -1:
        raise CapacityQualificationError(f"{report['kind']} capacity report is from the future.")
    if age_minutes > freshness_minutes:
        raise CapacityQualificationError(
            f"{report['kind']} capacity report is stale ({age_minutes:.1f} minutes old)."
        )


def validate_final_stage(progression: dict, plan: dict, release_id: str) -> None:
    if progression.get("release_id") != release_id:
        raise CapacityQualificationError("Progression evidence release_id does not match.")
    if progression.get("current_stage") != plan["final_stage"]:
        raise CapacityQualificationError(
            "Capacity qualification requires progression evidence for the configured final_stage."
        )
    if progression.get("next_stage") is not None:
        raise CapacityQualificationError(
            "Capacity qualification progression evidence must not name a next stage."
        )

    decision = progression.get("decision")
    reasons = progression.get("reasons")
    original_final_canary = decision == "HOLD" and reasons == ["final_stage_reached"]
    dynamic_requalification = (
        decision == "ELIGIBLE_FOR_REQUALIFICATION"
        and reasons == []
        and progression.get("stage_max_users") is not None
        and progression.get("epoch_start") is not None
    )
    if not (original_final_canary or dynamic_requalification):
        raise CapacityQualificationError(
            "Capacity qualification requires final_stage_reached for the original canary "
            "or an eligible post-scale observation epoch."
        )


def validate_operator_status(
    status: dict, release_id: str, *, not_before: datetime, now: datetime,
    expected_decision: str = "CONTINUE_COHORT",
) -> None:
    if status.get("release_id") != release_id:
        raise CapacityQualificationError("Operator status release_id does not match.")
    if status.get("decision") != expected_decision or status.get("breaches") != []:
        raise CapacityQualificationError(f"Operator status must be {expected_decision} with zero breaches.")
    generated_at = status.get("generated_at")
    if not isinstance(generated_at, str):
        raise CapacityQualificationError("Operator status has no generated_at timestamp.")
    observed_at = parse_time(generated_at, "operator status generated_at")
    if observed_at > now:
        raise CapacityQualificationError("Operator status is from the future.")
    if observed_at < not_before:
        raise CapacityQualificationError(
            "Operator status must be generated after both capacity reports."
        )


def evaluate_report(report: dict, thresholds: dict, *, kind: str, plan: dict) -> list[dict]:
    # Programmatic callers must not bypass any of the file reader's validation.
    validate_capacity_plan(plan)
    validate_capacity_report(report, kind, plan["release_id"])
    if thresholds != plan[kind]:
        raise CapacityQualificationError("Capacity thresholds differ from the reviewed plan.")
    thresholds = plan[kind]
    failures: list[dict] = []

    def fail(metric: str, actual, threshold, reason: str) -> None:
        failures.append({
            "report": kind,
            "metric": metric,
            "actual": actual,
            "threshold": threshold,
            "reason": reason,
        })

    if report["accounts"] < thresholds["min_accounts"]:
        fail("accounts", report["accounts"], thresholds["min_accounts"], "Too few distinct test accounts.")
    if report["submitted"] < thresholds["min_submitted"]:
        fail("submitted", report["submitted"], thresholds["min_submitted"], "Too few submitted tasks.")
    srate = success_rate(report)
    rrate = rejection_rate(report)
    if srate < thresholds["min_success_rate"]:
        fail("success_rate", round(srate, 6), thresholds["min_success_rate"], "Task success rate is below capacity qualification.")
    if rrate > thresholds["max_rejection_rate"]:
        fail("rejection_rate", round(rrate, 6), thresholds["max_rejection_rate"], "Task rejection rate exceeds capacity qualification.")

    required_concurrency = math.ceil(
        plan["expected_peak_concurrency"] * plan["min_reserve_ratio"]
    )
    if report["offered_concurrency"] < required_concurrency:
        fail(
            "offered_concurrency",
            report["offered_concurrency"],
            required_concurrency,
            "Load report does not demonstrate the required concurrency reserve.",
        )

    if kind == "simulated":
        for metric, key in (
            ("submit_p95_ms", "max_submit_p95_ms"),
            ("submit_p99_ms", "max_submit_p99_ms"),
            ("completion_p95_ms", "max_completion_p95_ms"),
            ("completion_p99_ms", "max_completion_p99_ms"),
            ("max_queue_age_seconds", "max_queue_age_seconds"),
        ):
            actual = report[metric]
            if actual is None or actual > thresholds[key]:
                fail(metric, actual, thresholds[key], f"{metric} exceeds simulated-load threshold.")
    else:
        for metric, key in (
            ("completion_p95_ms", "max_completion_p95_ms"),
            ("completion_p99_ms", "max_completion_p99_ms"),
        ):
            actual = report[metric]
            if actual is None or actual > thresholds[key]:
                fail(metric, actual, thresholds[key], f"{metric} exceeds live-provider threshold.")

        p_failure = provider_failure_rate(report)
        if p_failure is None:
            fail(
                "provider_failure_rate",
                None,
                thresholds["max_provider_failure_rate"],
                "Live-provider report has no measured provider samples.",
            )
        elif p_failure > thresholds["max_provider_failure_rate"]:
            fail(
                "provider_failure_rate",
                round(p_failure, 6),
                thresholds["max_provider_failure_rate"],
                "Live provider failure rate exceeds threshold.",
            )
        latency = report["provider_p95_latency_ms"]
        if latency is None or latency > thresholds["max_provider_p95_latency_ms"]:
            fail(
                "provider_p95_latency_ms",
                latency,
                thresholds["max_provider_p95_latency_ms"],
                "Live provider p95 latency exceeds threshold.",
            )
        avg_tokens = average_tokens(report)
        if avg_tokens is None or avg_tokens > thresholds["max_average_tokens_per_completed_task"]:
            fail(
                "average_tokens_per_completed_task",
                None if avg_tokens is None else round(avg_tokens, 2),
                thresholds["max_average_tokens_per_completed_task"],
                "Average live-provider token use exceeds threshold.",
            )
    return failures


def qualify(
    *,
    capacity_plan: dict,
    progression: dict,
    simulated: dict,
    live: dict,
    operator_status: dict,
    now: datetime | None = None,
) -> dict:
    validate_capacity_plan(capacity_plan)
    release_id = capacity_plan["release_id"]
    validate_capacity_report(simulated, "simulated", release_id)
    validate_capacity_report(live, "live_provider", release_id)
    validate_final_stage(progression, capacity_plan, release_id)
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    require_fresh(simulated, freshness_minutes=capacity_plan["freshness_minutes"], now=now)
    require_fresh(live, freshness_minutes=capacity_plan["freshness_minutes"], now=now)
    simulated_time = parse_time(simulated["generated_at"], "simulated.generated_at")
    live_time = parse_time(live["generated_at"], "live_provider.generated_at")
    if progression["decision"] == "ELIGIBLE_FOR_REQUALIFICATION":
        epoch_start = progression["epoch_start"]
        if not isinstance(epoch_start, str):
            raise CapacityQualificationError("Post-scale activation epoch must be a timestamp.")
        epoch = parse_time(epoch_start, "post-scale activation epoch")
        # V1 reports only have a generation timestamp and elapsed test time.
        # Even using generation as the latest possible test end, the entire
        # reported duration must fit after activation. This is a necessary
        # temporal check, not independent proof of the actual test start.
        for report, generated in ((simulated, simulated_time), (live, live_time)):
            if (generated - epoch).total_seconds() < report["duration_seconds"]:
                raise CapacityQualificationError(
                    f"{report['kind']} capacity report cannot fit after the activation epoch."
                )
    validate_operator_status(
        operator_status,
        release_id,
        not_before=max(simulated_time, live_time),
        now=now,
    )

    return _capacity_result(
        capacity_plan, simulated, live, now=now,
        rollout_sha256=progression.get("rollout_manifest_sha256"),
    )


def _capacity_result(
    capacity_plan: dict, simulated: dict, live: dict, *, now: datetime,
    rollout_sha256: str | None,
) -> dict:
    """Share measured thresholds and reporting across both capacity paths."""
    release_id = capacity_plan["release_id"]
    failures = (
        evaluate_report(
            simulated,
            capacity_plan["simulated"],
            kind="simulated",
            plan=capacity_plan,
        )
        + evaluate_report(
            live,
            capacity_plan["live_provider"],
            kind="live_provider",
            plan=capacity_plan,
        )
    )
    return {
        "decision": "ELIGIBLE_FOR_CAPACITY_REVIEW" if not failures else "CAPACITY_NOT_QUALIFIED",
        "generated_at": now.isoformat(),
        "release_id": release_id,
        "final_stage": capacity_plan["final_stage"],
        **({
            "rollout_manifest_sha256": rollout_sha256,
        } if rollout_sha256 is not None else {}),
        "expected_peak_concurrency": capacity_plan["expected_peak_concurrency"],
        "required_test_concurrency": math.ceil(
            capacity_plan["expected_peak_concurrency"] * capacity_plan["min_reserve_ratio"]
        ),
        "failures": failures,
        "summary": {
            "simulated": {
                "accounts": simulated["accounts"],
                "submitted": simulated["submitted"],
                "offered_concurrency": simulated["offered_concurrency"],
                "success_rate": round(success_rate(simulated), 6),
                "rejection_rate": round(rejection_rate(simulated), 6),
                "completion_p95_ms": simulated["completion_p95_ms"],
                "completion_p99_ms": simulated["completion_p99_ms"],
                "max_queue_age_seconds": simulated["max_queue_age_seconds"],
            },
            "live_provider": {
                "accounts": live["accounts"],
                "submitted": live["submitted"],
                "offered_concurrency": live["offered_concurrency"],
                "success_rate": round(success_rate(live), 6),
                "rejection_rate": round(rejection_rate(live), 6),
                "completion_p95_ms": live["completion_p95_ms"],
                "completion_p99_ms": live["completion_p99_ms"],
                "provider_failure_rate": (
                    None if provider_failure_rate(live) is None
                    else round(provider_failure_rate(live), 6)
                ),
                "provider_p95_latency_ms": live["provider_p95_latency_ms"],
                "average_tokens_per_completed_task": (
                    None if average_tokens(live) is None
                    else round(average_tokens(live), 2)
                ),
            },
        },
    }



def validate_pilot_health(
    status: dict, *, rollout: dict, manifest: dict, rollout_sha: str, identity: dict,
) -> None:
    """Re-evaluate reviewed post-load health without operating a live environment."""
    from scripts.cohort_health_gate import CohortHealthError, evaluate, rate, validate_thresholds

    if (set(status) != {"schema_version", "release_id", "environment", "decision",
                        "generated_at", "breaches", "source_revision",
                        "rollout_manifest_sha256", "candidate_identity_sha256",
                        "snapshot", "thresholds"}
            or type(status.get("schema_version")) is not int or status["schema_version"] != 2
            or status["source_revision"] != manifest["candidate_revision"]
            or status["rollout_manifest_sha256"] != rollout_sha
            or status["candidate_identity_sha256"] != canonical_sha256(identity)):
        raise CapacityQualificationError("Pilot health must bind the frozen candidate and original snapshot.")
    try:
        snapshot = status["snapshot"]
        thresholds = validate_thresholds(status["thresholds"])
        if (not isinstance(snapshot, dict)
                or not isinstance(snapshot.get("generated_at"), str)
                or parse_time(snapshot["generated_at"], "health snapshot timestamp")
                    != parse_time(status["generated_at"], "operator health timestamp")
                or type(snapshot.get("window_minutes")) is not int
                or snapshot["window_minutes"] != thresholds["window_minutes"]):
            raise CapacityQualificationError("Pilot health observation window does not match the reviewed bounds.")

        def count(row, key):
            value = row[key]
            if type(value) is not int or value < 0:
                raise CapacityQualificationError("Pilot health count must be a nonnegative integer.")
            return value

        if count(snapshot, "cohort_members_configured") == 0:
            raise CapacityQualificationError("Pilot health requires an observed staging cohort.")
        count(snapshot["active"], "oldest_work_age_seconds")
        count(snapshot["storage"], "total_bytes")
        provider = snapshot["provider"]
        count(provider, "window_tokens")
        latency = provider["p95_latency_ms"]
        if latency is not None:
            non_negative_number(latency, "pilot health provider p95 latency")
        for group, failed_key in (
            ("tasks", "failed"), ("provider", "failed_or_unknown"),
            ("agents", "failed"), ("research", "failed"), ("actions", "failed_or_unknown"),
        ):
            row = snapshot[group]
            samples, failed = count(row, "samples"), count(row, failed_key)
            reported = row["failure_rate"]
            if (failed > samples
                    or (reported is not None and type(reported) not in (int, float))
                    or reported != rate(failed, samples)):
                raise CapacityQualificationError("Pilot health rate does not reconcile with original counts.")
        tasks = snapshot["tasks"]
        if (tasks["samples"] < max(1, thresholds["min_task_samples"])
                or provider["samples"] < max(1, thresholds["min_provider_samples"])
                or latency is None):
            raise CapacityQualificationError("Pilot post-load health requires measured task and provider samples and latency.")
        if (count(tasks, "completed") + count(tasks, "failed") + count(tasks, "needs_input")
                != tasks["samples"]):
            raise CapacityQualificationError("Pilot health task counts do not reconcile.")
        actions = snapshot["actions"]
        unknown = count(actions, "outcome_unknown")
        if unknown > actions["failed_or_unknown"]:
            raise CapacityQualificationError("Pilot health action counts do not reconcile.")
        if (rollout["capabilities"].get("actions") is True
                and count(actions, "unresolved_outcome_unknown") < unknown):
            raise CapacityQualificationError("Pilot health unresolved action count does not reconcile.")
        # Preserve the production evaluator, including persistent uncertain
        # actions, and treat its breaches as a no-go regardless of the label.
        result = evaluate(snapshot, rollout, thresholds)
        if result["decision"] != "CONTINUE_COHORT" or result["breaches"]:
            raise CapacityQualificationError("Pilot post-load snapshot breaches reviewed health thresholds.")
    except (CohortHealthError, KeyError, TypeError, ValueError, OverflowError):
        raise CapacityQualificationError("Pilot original health snapshot or thresholds are invalid.") from None


def qualify_frozen_pilot(
    *, capacity_plan: dict, rollout: dict, manifest: dict, binding: dict,
    simulated: dict, live: dict, operator_status: dict,
    artifact_sha256: dict, now: datetime | None = None,
) -> dict:
    """Evaluate safe, pre-admission synthetic staging load with existing thresholds.

    The claim must be independently reviewed; hashes bind the read snapshots,
    not the authenticity of the operator's measurements or budget approval.
    """
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    validate_capacity_plan(capacity_plan)
    release = capacity_plan["release_id"]
    validate_capacity_report(simulated, "simulated", release)
    validate_capacity_report(live, "live_provider", release)
    cohort = rollout.get("cohort")
    limit = cohort.get("max_users") if isinstance(cohort, dict) else None
    if (capacity_plan["final_stage"] != "pilot-preflight"
            or type(limit) is not int or not 5 <= limit <= 10
            or rollout.get("release_id") != release):
        raise CapacityQualificationError("Pilot capacity requires the reviewed 5–10 user pilot plan.")
    rollout_sha = artifact_sha256["rollout_manifest"]
    if (type(manifest.get("schema_version")) is not int or manifest["schema_version"] != 2
            or manifest.get("release_id") != release
            or manifest.get("rollout_manifest_sha256") != rollout_sha):
        raise CapacityQualificationError("Pilot manifest does not bind the current release and rollout.")
    identity = validate_candidate_identity(manifest)
    capabilities = rollout.get("capabilities")
    if (not isinstance(capabilities, dict) or any(type(v) is not bool for v in capabilities.values())
            or capabilities != identity["runtime_capabilities"]):
        raise CapacityQualificationError("Pilot rollout flags differ from the frozen candidate.")
    if (set(binding) != {
            "schema_version", "release_id", "source_revision", "environment", "frozen_at",
            "verified_at", "candidate_runtime_verified", "synthetic_accounts_only",
            "budget_approved", "evidence_ref", "artifact_sha256",
        }
            or type(binding.get("schema_version")) is not int or binding["schema_version"] != 1
            or binding["release_id"] != release
            or binding["source_revision"] != manifest["candidate_revision"]
            or binding["environment"] != "staging"
            or any(binding[name] is not True for name in (
                "candidate_runtime_verified", "synthetic_accounts_only", "budget_approved"))
            or not isinstance(binding["evidence_ref"], str) or not binding["evidence_ref"].strip()
            or binding["artifact_sha256"] != artifact_sha256):
        raise CapacityQualificationError("Pilot capacity binding is invalid or does not bind the original evidence.")
    if any(not isinstance(binding[k], str) for k in ("frozen_at", "verified_at")):
        raise CapacityQualificationError("Pilot capacity binding requires dated evidence.")
    frozen_at = parse_time(binding["frozen_at"], "pilot frozen_at")
    verified_at = parse_time(binding["verified_at"], "pilot verified_at")
    for report in (simulated, live):
        require_fresh(report, freshness_minutes=capacity_plan["freshness_minutes"], now=now)
        generated = parse_time(report["generated_at"], "pilot capacity generated_at")
        if generated > now or (generated - frozen_at).total_seconds() < report["duration_seconds"]:
            raise CapacityQualificationError("Pilot capacity report cannot fit after the candidate was frozen.")
    if operator_status.get("environment") != "staging":
        raise CapacityQualificationError("Pilot capacity health must be from staging.")
    validate_operator_status(
        operator_status, release, now=now, expected_decision="STAGING_HEALTHY",
        not_before=max(parse_time(r["generated_at"], "pilot generated_at") for r in (simulated, live)),
    )
    validate_pilot_health(
        operator_status, rollout=rollout, manifest=manifest, rollout_sha=rollout_sha, identity=identity,
    )
    if not parse_time(operator_status["generated_at"], "pilot health generated_at") <= verified_at <= now:
        raise CapacityQualificationError("Pilot capacity review must follow both measurements and staging health.")
    result = _capacity_result(capacity_plan, simulated, live, now=now, rollout_sha256=rollout_sha)
    if result["decision"] == "ELIGIBLE_FOR_CAPACITY_REVIEW":
        result["decision"] = "ELIGIBLE_FOR_PILOT_CAPACITY_REVIEW"
    result.update(
        source_revision=manifest["candidate_revision"],
        candidate_identity_sha256=canonical_sha256(identity),
        candidate_manifest_sha256=artifact_sha256["candidate_manifest"],
        pilot_max_users=limit,
        pilot_binding_verified_at=verified_at.isoformat(),
        mode="pre_pilot_staging",
    )
    return result



def derive_report(value: dict, *, now: datetime | None = None) -> dict:
    """Reduce private, original load measurements to the existing report schema.

    This does not operate load, authenticate source receipts, or qualify a
    candidate. Missing measurements stay unknown; never infer a successful
    submission, completion, provider response, or zero cost.
    """
    if (not isinstance(value, dict)
            or set(value) != {"schema_version", "release_id", "kind", "window_start", "window_end", "tasks"}
            or type(value["schema_version"]) is not int or value["schema_version"] != 1
            or not isinstance(value["release_id"], str) or not value["release_id"].strip()
            or value["kind"] not in ("simulated", "live_provider")
            or not isinstance(value["tasks"], list) or not value["tasks"]):
        raise CapacityQualificationError("Unexpected original capacity measurement schema.")

    def stamp(raw, label):
        if not isinstance(raw, str):
            raise CapacityQualificationError(f"{label} must be a timezone-aware timestamp.")
        return parse_time(raw, label)

    def digest(raw):
        return isinstance(raw, str) and len(raw) == 64 and all(c in "0123456789abcdef" for c in raw)

    def integer(raw):
        return type(raw) is int and raw >= 0

    def elapsed_ms(left, right):
        return (right - left).total_seconds() * 1000

    def percentile(samples, percent):
        if not samples or any(value is None for value in samples):
            return None
        ordered = sorted(samples)
        return ordered[(len(ordered) * percent + 99) // 100 - 1]

    start, end = stamp(value["window_start"], "window_start"), stamp(value["window_end"], "window_end")
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    duration = int((end - start).total_seconds())
    if not start < end <= now or duration < 1:
        raise CapacityQualificationError("Capacity measurement window must be ordered, at least one second, and not future-dated.")
    task_keys = {"task_sha256", "account_sha256", "offered_at", "submit_finished_at", "terminal_at",
                 "outcome", "max_queue_age_ms", "provider_attempts"}
    attempt_keys = {"attempt_sha256", "state", "latency_ms", "charged_tokens"}
    seen_tasks, accounts, seen_attempts = set(), set(), set()
    outcomes = dict.fromkeys(("completed", "failed", "rejected", "cancelled", "pending", "unknown"), 0)
    terminal_states = {"completed", "failed", "rejected", "cancelled"}
    edges, submit_times, completion_times, queue_ages, provider_times = [], [], [], [], []
    provider_failed = total_tokens = 0

    for row in value["tasks"]:
        if (not isinstance(row, dict) or set(row) != task_keys
                or not digest(row["task_sha256"]) or row["task_sha256"] in seen_tasks
                or not digest(row["account_sha256"]) or not isinstance(row["outcome"], str)
                or row["outcome"] not in outcomes or not isinstance(row["provider_attempts"], list)):
            raise CapacityQualificationError("Invalid or duplicate original task measurement.")
        seen_tasks.add(row["task_sha256"])
        accounts.add(row["account_sha256"])
        outcome = row["outcome"]
        offered = stamp(row["offered_at"], "offered_at")
        submitted = stamp(row["submit_finished_at"], "submit_finished_at") if row["submit_finished_at"] is not None else None
        terminal = stamp(row["terminal_at"], "terminal_at") if row["terminal_at"] is not None else None
        if (not start <= offered < end
                or (submitted is not None and not offered <= submitted <= end)
                or (outcome in terminal_states) != (terminal is not None)
                or (terminal is not None and (submitted is None or not offered < terminal <= end or submitted > terminal))
                or (outcome == "pending" and submitted is None)):
            raise CapacityQualificationError("Task measurement has invalid window or chronology.")
        if outcome == "rejected" and (terminal != submitted or row["max_queue_age_ms"] is not None or row["provider_attempts"]):
            raise CapacityQualificationError("Rejected submission cannot have admitted-work or provider evidence.")
        effective_end = terminal or end
        edges.extend(((offered, 1), (effective_end, -1)))
        outcomes[outcome] += 1
        submit_times.append(elapsed_ms(offered, submitted) if submitted is not None else None)
        if outcome == "completed":
            completion_times.append(elapsed_ms(offered, terminal))
        age = row["max_queue_age_ms"]
        if outcome != "rejected":
            if age is not None and (not integer(age) or age > elapsed_ms(offered, effective_end)):
                raise CapacityQualificationError("Queue age must be a nonnegative measured value within the attempt.")
            queue_ages.append(age)

        if value["kind"] == "simulated" and row["provider_attempts"]:
            raise CapacityQualificationError("Simulated load must not claim live-provider measurements.")
        for attempt in row["provider_attempts"]:
            if (not isinstance(attempt, dict) or set(attempt) != attempt_keys
                    or not digest(attempt["attempt_sha256"]) or attempt["attempt_sha256"] in seen_attempts
                    or attempt["state"] not in ("completed", "failed", "unknown", "reserved")
                    or not integer(attempt["charged_tokens"])):
                raise CapacityQualificationError("Invalid or duplicate provider attempt measurement.")
            seen_attempts.add(attempt["attempt_sha256"])
            latency = attempt["latency_ms"]
            if latency is not None and (not integer(latency) or latency > elapsed_ms(offered, effective_end)
                                         or attempt["state"] == "reserved"):
                raise CapacityQualificationError("Provider latency must be a measured duration within the attempt.")
            total_tokens += attempt["charged_tokens"]
            if attempt["state"] != "reserved":
                provider_times.append(latency)
                provider_failed += attempt["state"] in ("failed", "unknown")

    # Half-open offered-work intervals. End events sort before start events
    # at equal times, so back-to-back attempts do not invent concurrency.
    active = peak = 0
    for _, delta in sorted(edges):
        active += delta
        peak = max(peak, active)
    report = {
        "schema_version": 1, "release_id": value["release_id"], "kind": value["kind"],
        # Use the observation end rather than reducer execution time; an old
        # measurement cannot become fresh just by regenerating its report.
        "generated_at": end.isoformat(), "duration_seconds": duration,
        "accounts": len(accounts), "offered_concurrency": peak, "submitted": len(seen_tasks),
        "completed": outcomes["completed"], "failed": outcomes["failed"], "rejected": outcomes["rejected"],
        "submit_p95_ms": percentile(submit_times, 95), "submit_p99_ms": percentile(submit_times, 99),
        "completion_p95_ms": percentile(completion_times, 95), "completion_p99_ms": percentile(completion_times, 99),
        "max_queue_age_seconds": (max(queue_ages) / 1000
                                  if queue_ages and all(age is not None for age in queue_ages) else None),
        "provider_samples": len(provider_times), "provider_failed": provider_failed,
        "provider_p95_latency_ms": percentile(provider_times, 95), "total_tokens": total_tokens,
    }
    validate_report_consistency(report, value["kind"])
    return report


def reconcile_measurements(path: Path, report: dict, *, now: datetime | None = None) -> str:
    """Return the original snapshot digest only when its full reduction matches."""
    source, digest = load_json_with_sha(path, "original capacity measurements")
    derived = derive_report(source, now=now)
    if canonical_sha256(derived) != canonical_sha256(report):
        raise CapacityQualificationError("Capacity report differs from original measurements.")
    return digest


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Qualify measured Shuddho Coworker capacity before pilot admission or after the final cohort stage."
    )
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--rollout", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--progression", type=Path)
    mode.add_argument("--pilot-binding", type=Path)
    mode.add_argument("--measurements", type=Path, help="derive a report from private original load measurements")
    parser.add_argument("--pilot-manifest", type=Path)
    parser.add_argument("--simulated-report", type=Path)
    parser.add_argument("--live-report", type=Path)
    parser.add_argument("--simulated-measurements", type=Path)
    parser.add_argument("--live-measurements", type=Path)
    parser.add_argument("--operator-status", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    qualification_inputs = (args.plan, args.rollout, args.simulated_report, args.live_report, args.operator_status)
    raw_inputs = (args.simulated_measurements, args.live_measurements)
    if any(raw_inputs) and (not all(raw_inputs) or args.pilot_binding is None):
        parser.error("original pilot measurements require both files and --pilot-binding")
    if args.measurements is not None:
        if any(qualification_inputs) or args.pilot_manifest is not None:
            parser.error("--measurements requires only --output, not qualification inputs")
        try:
            measurements, source_sha = load_json_with_sha(args.measurements, "original load measurements")
            report = derive_report(measurements)
            write_private_json(args.output, report)
            print(json.dumps({"status": "REPORT_ONLY", "measurement_sha256": source_sha,
                              "report_sha256": sha256_file(args.output)}, indent=2))
        except (CapacityQualificationError, StagingReleaseEvidenceError, OSError, ValueError, OverflowError) as error:
            print(json.dumps({"status": "failed", "error": str(error)}, indent=2))
            raise SystemExit(1) from None
        return
    if not all(qualification_inputs):
        parser.error("qualification requires --plan, --rollout, --simulated-report, --live-report and --operator-status")
    if (args.pilot_binding is None) != (args.pilot_manifest is None):
        parser.error("--pilot-binding and --pilot-manifest must be supplied together")

    try:
        capacity_plan, plan_sha256 = load_plan_with_sha(args.plan)
        rollout, rollout_sha256 = load_rollout_with_sha(args.rollout)
        if rollout.get("release_id") != capacity_plan["release_id"]:
            raise CapacityQualificationError(
                "Rollout manifest release_id does not match the capacity plan."
            )
        simulated, simulated_sha256 = load_report_with_sha(
            args.simulated_report, "simulated", capacity_plan["release_id"],
        )
        live, live_sha256 = load_report_with_sha(
            args.live_report, "live_provider", capacity_plan["release_id"],
        )
        status, status_sha256 = load_json_with_sha(args.operator_status, "operator status")
        input_sha256 = {
            "capacity_plan": plan_sha256,
            "rollout_manifest": rollout_sha256,
            "simulated_report": simulated_sha256,
            "live_report": live_sha256,
            "operator_status": status_sha256,
        }
        if args.pilot_binding is not None:
            if all(raw_inputs):
                input_sha256.update(
                    simulated_measurements=reconcile_measurements(args.simulated_measurements, simulated),
                    live_measurements=reconcile_measurements(args.live_measurements, live),
                )
            manifest, manifest_sha = load_json_with_sha(args.pilot_manifest, "pilot manifest")
            binding, binding_sha = load_json_with_sha(args.pilot_binding, "pilot binding")
            input_sha256["candidate_manifest"] = manifest_sha
            result = qualify_frozen_pilot(
                capacity_plan=capacity_plan, rollout=rollout, manifest=manifest, binding=binding,
                simulated=simulated, live=live, operator_status=status, artifact_sha256=input_sha256,
            )
            input_sha256["pilot_binding"] = binding_sha
        else:
            progression, progression_sha256 = load_json_with_sha(args.progression, "canary progression")
            progression_rollout = progression.get("rollout_manifest_sha256")
            if progression_rollout is not None and progression_rollout != rollout_sha256:
                raise CapacityQualificationError(
                    "Progression evidence does not bind the current rollout manifest."
                )
            result = qualify(
                capacity_plan=capacity_plan, progression=progression,
                simulated=simulated, live=live, operator_status=status,
            )
            input_sha256["progression"] = progression_sha256
        result["rollout_manifest_sha256"] = rollout_sha256
        result["artifact_sha256"] = input_sha256
        write_private_json(args.output, result)
        print(json.dumps({
            "written": str(args.output),
            "decision": result["decision"],
            "failures": len(result["failures"]),
        }, indent=2))
        if result["decision"] not in {"ELIGIBLE_FOR_CAPACITY_REVIEW", "ELIGIBLE_FOR_PILOT_CAPACITY_REVIEW"}:
            raise SystemExit("Capacity qualification failed.")
    except (CapacityQualificationError, StagingReleaseEvidenceError, OSError, ValueError) as error:
        print(json.dumps({"status": "failed", "error": str(error)}, indent=2))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
