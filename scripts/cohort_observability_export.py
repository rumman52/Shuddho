from __future__ import annotations

import argparse
import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from scripts.cohort_health_gate import collect_snapshot, evaluate, load_thresholds
from scripts.cohort_release_gate import load_rollout
from services.coworker.config import Settings


class CohortObservabilityError(RuntimeError):
    pass


def metric_value(value) -> str:
    if value is None:
        return "NaN"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return format(value, ".12g")
    raise CohortObservabilityError(f"Unsupported metric value type: {type(value).__name__}")


def sample(name: str, help_text: str, value, metric_type: str = "gauge") -> list[str]:
    return [
        f"# HELP {name} {help_text}",
        f"# TYPE {name} {metric_type}",
        f"{name} {metric_value(value)}",
    ]


def render_openmetrics(result: dict) -> str:
    snapshot = result["snapshot"]
    generated = datetime.fromisoformat(snapshot["generated_at"].replace("Z", "+00:00"))
    lines: list[str] = []
    add = lines.extend

    add(sample(
        "shuddho_coworker_cohort_continue",
        "1 when the current controlled cohort health decision is CONTINUE_COHORT, else 0.",
        result["decision"] == "CONTINUE_COHORT",
    ))
    add(sample(
        "shuddho_coworker_cohort_stop",
        "1 when the current controlled cohort health decision is STOP_ROLLOUT, else 0.",
        result["decision"] == "STOP_ROLLOUT",
    ))
    add(sample(
        "shuddho_coworker_cohort_breaches",
        "Number of currently breached controlled-cohort stop conditions.",
        len(result["breaches"]),
    ))
    add(sample(
        "shuddho_coworker_cohort_snapshot_timestamp_seconds",
        "Unix timestamp when the controlled-cohort health snapshot was generated.",
        int(generated.timestamp()),
    ))
    add(sample(
        "shuddho_coworker_cohort_window_minutes",
        "Observation window used for the controlled-cohort health snapshot.",
        snapshot["window_minutes"],
    ))
    add(sample(
        "shuddho_coworker_cohort_members_configured",
        "Number of backend-enforced controlled-cohort members.",
        snapshot["cohort_members_configured"],
    ))

    active = snapshot["active"]
    add(sample("shuddho_coworker_cohort_active_tasks", "Number of active Coworker tasks.", active["tasks"]))
    add(sample("shuddho_coworker_cohort_active_agent_runs", "Number of active Agent runs.", active["agent_runs"]))
    add(sample("shuddho_coworker_cohort_active_provider_actions", "Number of active consequential provider actions.", active["provider_actions"]))
    add(sample("shuddho_coworker_cohort_oldest_active_work_age_seconds", "Age in seconds of the oldest active task, Agent run, or provider action.", active["oldest_work_age_seconds"]))

    tasks = snapshot["tasks"]
    add(sample("shuddho_coworker_cohort_task_samples", "Measured terminal task samples in the current observation window.", tasks["samples"]))
    add(sample("shuddho_coworker_cohort_tasks_completed", "Completed task count in the current observation window.", tasks["completed"]))
    add(sample("shuddho_coworker_cohort_tasks_failed", "Failed task count in the current observation window.", tasks["failed"]))
    add(sample("shuddho_coworker_cohort_tasks_needs_input", "Needs-input task count in the current observation window.", tasks["needs_input"]))
    add(sample("shuddho_coworker_cohort_task_success_ratio", "Task success ratio in the current observation window.", tasks["success_rate"]))
    add(sample("shuddho_coworker_cohort_task_failure_ratio", "Task failure ratio in the current observation window.", tasks["failure_rate"]))

    provider = snapshot["provider"]
    add(sample("shuddho_coworker_cohort_model_samples", "Measured model/provider attempts in the current observation window.", provider["samples"]))
    add(sample("shuddho_coworker_cohort_model_failed_or_unknown", "Failed or unknown-outcome model/provider attempts in the current observation window.", provider["failed_or_unknown"]))
    add(sample("shuddho_coworker_cohort_model_failure_ratio", "Model/provider failed-or-unknown ratio in the current observation window.", provider["failure_rate"]))
    add(sample("shuddho_coworker_cohort_model_p95_latency_ms", "Observed p95 model/provider latency in milliseconds.", provider["p95_latency_ms"]))
    add(sample("shuddho_coworker_cohort_model_window_tokens", "Conservative token allocation from the window start, including in-flight reservations and post-window writes.", provider["window_tokens"]))
    add(sample("shuddho_coworker_provider_active_leases", "Active shared provider-capacity leases across Coworker workers.", provider.get("active_leases")))
    add(sample("shuddho_coworker_provider_reserved_lease_tokens", "Tokens reserved by active shared provider-capacity leases.", provider.get("reserved_lease_tokens")))
    add(sample("shuddho_coworker_provider_oldest_lease_age_seconds", "Age in seconds of the oldest active provider-capacity lease.", provider.get("oldest_lease_age_seconds")))
    add(sample("shuddho_coworker_provider_daily_allocated_tokens", "Conservatively allocated provider tokens for the current UTC day across all workspaces.", provider.get("daily_allocated_tokens")))
    add(sample("shuddho_coworker_cohort_model_reserved_attempts", "In-flight reserved model attempts from the window start, including post-window writes.", provider["reserved_attempts"]))
    add(sample("shuddho_coworker_cohort_model_post_window_tokens", "Subset of conservative model token allocation from attempts at or after the observation end.", provider.get("post_window_tokens")))
    add(sample("shuddho_coworker_cohort_model_post_window_reserved_attempts", "Subset of reserved attempts at or after the observation end.", provider.get("post_window_reserved_attempts")))

    dispatch = snapshot.get("dispatch", {})
    for kind, prefix in (("tasks", "task"), ("agents", "agent")):
        values = dispatch.get(kind, {})
        for field, help_text in (
            ("admissions", "Cohort outbox-backed admissions in the observation window."),
            ("samples", "Admissions with a valid first durable dispatch claim."),
            ("unobserved", "Admissions without a recorded claim on the configured queue."),
            ("invalid_clock", "Admissions with a claim outside the valid time interval."),
            ("p50_ms", "Observed median admission-to-first-claim delay in milliseconds."),
            ("p95_ms", "Observed p95 admission-to-first-claim delay in milliseconds."),
        ):
            add(sample(f"shuddho_coworker_cohort_{prefix}_dispatch_{field}", help_text, values.get(field)))

    completion = snapshot.get("admitted_completion_ledger", {})
    for kind, prefix in (("tasks", "task"), ("agents", "agent")):
        values = completion.get(kind, {})
        for field, help_text in (
            ("admissions", "Retained cohort outbox-backed admissions in the observation window."),
            ("completed_on_time", "Admissions with matching completed event at or before the durable deadline."),
            ("completed_late", "Admissions with matching completed event after the durable deadline."),
            ("failed", "Admissions with a matching failed terminal event."),
            ("cancelled", "Admissions with a matching cancelled terminal event."),
            ("needs_input", "Admissions with a matching needs-input terminal event; not successful deliverables."),
            ("blocked", "Admissions with a matching blocked terminal event."),
            ("overdue_active", "Verified active admissions whose durable deadline is at or before observation time."),
            ("right_censored", "Verified active admissions whose durable deadline has not elapsed."),
            ("unverified", "Admissions with missing or mismatched state event evidence or unrecognized state."),
            ("invalid_clock", "Admissions with invalid deadline or event chronology."),
        ):
            add(sample(f"shuddho_coworker_cohort_{prefix}_completion_ledger_{field}", help_text, values.get(field)))

    scheduled = snapshot.get("scheduled_ledger", {})
    for field, help_text in (
        ("observed_rows", "Durable automation occurrence records due in the observation window; excludes unseen firings."),
        ("time_triggered", "Observed occurrences bound to immutable time schedule revisions."),
        ("non_time_triggered", "Observed occurrences of other recognized trigger kinds."),
        ("unclassified", "Observed occurrences without verified schedule lineage."),
        ("run_samples", "Time-triggered records with valid linked Agent admission timestamps."),
        ("reminder_samples", "Time-triggered records with valid linked reminder enqueue timestamps."),
        ("invalid_binding", "Time-triggered records with inconsistent or missing admission/notification binding."),
        ("invalid_clock", "Time-triggered records with invalid admission chronology."),
        ("skipped", "Observed time-triggered skipped records, not a qualified exclusion."),
        ("blocked", "Observed time-triggered blocked records."),
        ("buffered", "Observed time-triggered buffered records."),
        ("accepting", "Observed time-triggered records still accepting."),
        ("other_state", "Observed time-triggered records with an unclassified state."),
        ("run_p50_ms", "Observed median due-to-Agent-admission delay in milliseconds."),
        ("run_p95_ms", "Observed p95 due-to-Agent-admission delay in milliseconds."),
        ("reminder_p50_ms", "Observed median due-to-reminder-enqueue delay, not delivery, in milliseconds."),
        ("reminder_p95_ms", "Observed p95 due-to-reminder-enqueue delay, not delivery, in milliseconds."),
    ):
        add(sample(f"shuddho_coworker_cohort_scheduled_ledger_{field}", help_text, scheduled.get(field)))

    workers = snapshot.get("workers", {})
    for field, help_text in (
        ("active_rows", "Active worker inventory rows on the configured queue."),
        ("fresh_running", "Running worker rows within the configured heartbeat TTL."),
        ("stale", "Active worker rows with a heartbeat older than the TTL."),
        ("invalid_clock", "Active worker rows with invalid heartbeat chronology."),
        ("starting", "Worker inventory rows in starting state."),
        ("draining", "Worker inventory rows in draining state."),
        ("oldest_valid_heartbeat_age_seconds", "Age of the oldest valid active heartbeat in seconds."),
    ):
        add(sample(f"shuddho_coworker_queue_worker_{field}", help_text, workers.get(field)))

    agents = snapshot["agents"]
    add(sample("shuddho_coworker_cohort_agent_samples", "Completed or failed Agent runs in the current observation window.", agents["samples"]))
    add(sample("shuddho_coworker_cohort_agents_failed", "Failed Agent runs in the current observation window.", agents["failed"]))
    for state in ("completed", "cancelled", "needs_input", "blocked"):
        add(sample(f"shuddho_coworker_cohort_agents_{state}", f"Agent runs with terminal outcome {state} in the current observation window.", agents.get(state)))
    add(sample("shuddho_coworker_cohort_agent_failure_ratio", "Agent failure ratio in the current observation window.", agents["failure_rate"]))

    research = snapshot["research"]
    add(sample("shuddho_coworker_cohort_research_samples", "Measured Research tasks in the current observation window.", research["samples"]))
    add(sample("shuddho_coworker_cohort_research_failed", "Failed Research tasks in the current observation window.", research["failed"]))
    add(sample("shuddho_coworker_cohort_research_failure_ratio", "Research task failure ratio in the current observation window.", research["failure_rate"]))

    actions = snapshot["actions"]
    add(sample("shuddho_coworker_cohort_action_samples", "Measured consequential actions in the current observation window.", actions["samples"]))
    add(sample("shuddho_coworker_cohort_actions_failed_or_unknown", "Failed or unknown-outcome consequential actions in the current observation window.", actions["failed_or_unknown"]))
    add(sample("shuddho_coworker_cohort_actions_outcome_unknown", "Consequential actions with uncertain provider outcome in the current observation window.", actions["outcome_unknown"]))
    add(sample("shuddho_coworker_cohort_actions_unresolved_outcome_unknown", "All currently unresolved consequential provider outcomes for cohort accounts, independent of observation window.", actions.get("unresolved_outcome_unknown")))
    add(sample("shuddho_coworker_cohort_action_failure_ratio", "Consequential action failed-or-unknown ratio in the current observation window.", actions["failure_rate"]))

    add(sample("shuddho_coworker_cohort_storage_bytes", "Total Coworker storage bytes held by configured cohort accounts.", snapshot["storage"]["total_bytes"]))
    lines.append("# EOF")
    return "\n".join(lines) + "\n"


def operator_status(result: dict) -> dict:
    snapshot = result["snapshot"]
    return {
        "schema_version": 1,
        "decision": result["decision"],
        "release_id": result.get("release_id"),
        "generated_at": snapshot["generated_at"],
        "window_minutes": snapshot["window_minutes"],
        "cohort_members_configured": snapshot["cohort_members_configured"],
        "breaches": [
            {
                "metric": item["metric"],
                "actual": item["actual"],
                "threshold": item["threshold"],
                "reason": item["reason"],
            }
            for item in result["breaches"]
        ],
        "rollback": result.get("rollback"),
    }


def atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix="." + path.name + ".", dir=str(path.parent))
    temp_path = Path(temporary)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
    except BaseException:
        temp_path.unlink(missing_ok=True)
        raise


def reconcile_admitted_observations(value: dict, definition: dict, policy: dict, *,
                                    definition_sha256: str, policy_sha256: str) -> dict:
    """Derive report-only admitted completion counts from private source receipts."""
    from scripts.core_agent_observability import SLI_WORK_EXCLUSIONS

    def digest(raw):
        return isinstance(raw, str) and len(raw) == 64 and all(c in "0123456789abcdef" for c in raw)

    def stamp(raw):
        if not isinstance(raw, str):
            raise ValueError("Admission evidence timestamps must be timezone-aware")
        at = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if at.tzinfo is None:
            raise ValueError("Admission evidence timestamps must be timezone-aware")
        return at.astimezone(timezone.utc)

    identity = {"release_id", "revision", "rollout_manifest_sha256"}
    required = identity | {"schema_version", "definition_sha256", "policy_sha256", "window_start",
                           "window_end", "observed_through", "coverage", "expected", "observed"}
    if (not isinstance(value, dict) or set(value) != required
            or type(value["schema_version"]) is not int or value["schema_version"] != 1
            or not isinstance(value["release_id"], str) or not value["release_id"].strip()
            or not isinstance(value["revision"], str) or len(value["revision"]) != 40
            or not all(c in "0123456789abcdef" for c in value["revision"])
            or not digest(value["rollout_manifest_sha256"])
            or not digest(definition_sha256) or value["definition_sha256"] != definition_sha256
            or not digest(policy_sha256) or value["policy_sha256"] != policy_sha256
            or not isinstance(definition, dict) or not isinstance(policy, dict)
            or set(policy) != identity | {"schema_version", "definition_sha256", "approved_at", "workflows"}
            or type(policy["schema_version"]) is not int or policy["schema_version"] != 1
            or any(artifact.get(key) != value[key] for artifact in (definition, policy) for key in identity)
            or policy["definition_sha256"] != definition_sha256):
        raise ValueError("Admission evidence must bind the reviewed release, definition and workflow policy")
    start, end, through = (stamp(value[key]) for key in ("window_start", "window_end", "observed_through"))
    now = datetime.now(timezone.utc)
    if not stamp(definition.get("approved_at")) <= stamp(policy["approved_at"]) <= start < end <= through <= now:
        raise ValueError("Admission workflow policy must precede the window and observations must cover its end")
    workflows = policy["workflows"]
    useful = {"completed", "needs_input", "blocked", "cancelled"}
    if not isinstance(workflows, dict) or not workflows:
        raise ValueError("Admission evidence requires a reviewed workflow deadline policy")
    for key, row in workflows.items():
        if (not digest(key) or not isinstance(row, dict) or set(row) != {"deadline_ms", "accepted_states"}
                or type(row["deadline_ms"]) is not int or row["deadline_ms"] < 1
                or not isinstance(row["accepted_states"], list) or not row["accepted_states"]
                or any(not isinstance(state, str) or state not in useful for state in row["accepted_states"])
                or len(set(row["accepted_states"])) != len(row["accepted_states"])):
            raise ValueError("Invalid reviewed workflow deadline or accepted-state policy")
    coverage = value["coverage"]
    if (not isinstance(coverage, dict) or set(coverage) != {"missing_collection_intervals", "incidents"}
            or any(type(n) is not int or n < 0 for n in coverage.values())
            or not isinstance(value["expected"], list) or not isinstance(value["observed"], list)):
        raise ValueError("Admission source requires coverage counts and original record lists")
    expected = {}
    exclusions = SLI_WORK_EXCLUSIONS["admitted_run_completion"]
    for row in value["expected"]:
        if (not isinstance(row, dict)
                or set(row) != {"admission_sha256", "entry_at", "deadline_at", "workflow_sha256",
                                "admission_state", "exclusion", "evidence_sha256"}
                or not digest(row["admission_sha256"]) or row["admission_sha256"] in expected
                or row["admission_state"] not in ("admitted", "not_admitted", "unknown")
                or not digest(row["evidence_sha256"])):
            raise ValueError("Invalid or duplicate original admission evidence")
        at = stamp(row["entry_at"])
        if not start <= at < end:
            raise ValueError("Admission inventory entry must lie inside its measured window")
        state = row["admission_state"]
        exclusion = row["exclusion"]
        deadline = None
        allowed = ()
        if state == "admitted":
            workflow = row["workflow_sha256"]
            if (not digest(workflow) or workflow not in workflows
                    or exclusion is not None and (not isinstance(exclusion, str)
                        or exclusion not in exclusions or exclusion == "not_admitted")):
                raise ValueError("Admitted run requires an approved workflow and exclusion policy")
            rule = workflows[workflow]
            deadline = stamp(row["deadline_at"])
            if deadline != at + timedelta(milliseconds=rule["deadline_ms"]):
                raise ValueError("Durable admission deadline does not match the reviewed workflow policy")
            allowed = rule["accepted_states"]
        elif (row["workflow_sha256"] is not None or row["deadline_at"] is not None
                or exclusion != ("not_admitted" if state == "not_admitted" else None)):
            raise ValueError("Unknown or non-admitted records cannot claim a durable deadline or other exclusion")
        expected[row["admission_sha256"]] = (row, at, deadline, allowed)

    observed = {}
    for row in value["observed"]:
        if (not isinstance(row, dict)
                or set(row) != {"admission_sha256", "state", "observed_at", "review", "reviewed_at",
                                "review_evidence_sha256", "evidence_sha256"}
                or not digest(row["admission_sha256"]) or row["admission_sha256"] not in expected
                or row["admission_sha256"] in observed or not digest(row["evidence_sha256"])
                or row["state"] not in ("completed", "failed", "cancelled", "needs_input", "blocked", "unknown")
                or row["review"] not in ("accepted", "rejected", "unreviewed")):
            raise ValueError("Invalid, duplicate or unrelated terminal observation")
        entry, at, _, allowed = expected[row["admission_sha256"]]
        terminal_at = stamp(row["observed_at"])
        if entry["admission_state"] != "admitted" or not at <= terminal_at <= through:
            raise ValueError("Terminal observation must match a durable admission and valid chronology")
        if row["review"] == "unreviewed":
            if row["review_evidence_sha256"] is not None or row["reviewed_at"] is not None:
                raise ValueError("Unreviewed observation cannot claim a review receipt")
        elif not digest(row["review_evidence_sha256"]) or not terminal_at <= stamp(row["reviewed_at"]) <= now:
            raise ValueError("Terminal acceptance or rejection requires original dated review evidence")
        if row["review"] == "accepted" and row["state"] not in allowed:
            raise ValueError("Accepted terminal state is not allowed by the frozen workflow policy")
        observed[row["admission_sha256"]] = (row, terminal_at)

    counts = {**coverage, "eligible_good": 0, "eligible_bad": 0, "unknown": 0,
              "excluded": {}, "total_observed": len(expected)}
    missing = 0
    for key, (row, _, deadline, allowed) in expected.items():
        event = observed.get(key)
        if row["admission_state"] == "admitted" and event is None:
            missing += 1
        exclusion = row["exclusion"]
        if exclusion is not None:
            counts["excluded"][exclusion] = counts["excluded"].get(exclusion, 0) + 1
            continue
        if row["admission_state"] == "unknown":
            bucket = "unknown"
        elif event is None:
            bucket = "unknown" if coverage["missing_collection_intervals"] or through < deadline else "eligible_bad"
        elif event[0]["state"] == "unknown":
            bucket = "unknown"
        elif (event[1] > deadline or event[0]["state"] not in allowed or event[0]["review"] == "rejected"):
            bucket = "eligible_bad"
        elif event[0]["review"] == "accepted":
            bucket = "eligible_good"
        else:
            bucket = "unknown"
        counts[bucket] += 1

    return {
        "schema_version": 1, "qualification": "REPORT_ONLY",
        **{key: value[key] for key in (*sorted(identity), "definition_sha256", "policy_sha256")},
        "window_start": start.isoformat(), "window_end": end.isoformat(), "observed_through": through.isoformat(),
        "admitted_run_completion": counts, "missing_admitted_observations": missing,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Export sanitized controlled-cohort health metrics and operator status."
    )
    parser.add_argument("--rollout", type=Path)
    parser.add_argument("--thresholds", type=Path)
    parser.add_argument("--prom-output", type=Path)
    parser.add_argument("--status-output", type=Path)
    parser.add_argument("--admission-observations", type=Path)
    parser.add_argument("--admission-definition", type=Path)
    parser.add_argument("--admission-policy", type=Path)
    parser.add_argument("--admission-counts", type=Path)
    args = parser.parse_args()
    source_paths = (args.admission_observations, args.admission_definition, args.admission_policy, args.admission_counts)
    health_paths = (args.rollout, args.thresholds, args.prom_output, args.status_output)
    if any(source_paths):
        if not all(source_paths) or any(health_paths):
            parser.error("Admission count mode requires observations, definition, policy and output only")
        from scripts.ruke_pilot_eval import _read_json_and_sha256
        from scripts.staging_release_evidence import StagingReleaseEvidenceError, write_private_json
        try:
            value, input_sha = _read_json_and_sha256(args.admission_observations)
            definition, definition_sha = _read_json_and_sha256(args.admission_definition)
            policy, policy_sha = _read_json_and_sha256(args.admission_policy)
            report = reconcile_admitted_observations(value, definition, policy,
                                                       definition_sha256=definition_sha, policy_sha256=policy_sha)
            report["input_sha256"] = input_sha
            write_private_json(args.admission_counts, report)
        except (ValueError, OSError, OverflowError, StagingReleaseEvidenceError):
            parser.error("Invalid admission evidence or existing count output; preserve original private receipt")
        print(json.dumps({"qualification": "REPORT_ONLY", "admission_counts": str(args.admission_counts)}))
        return
    if not all(health_paths):
        parser.error("Health export requires --rollout, --thresholds, --prom-output and --status-output")

    settings = Settings.from_env()
    rollout = load_rollout(args.rollout)
    thresholds = load_thresholds(args.thresholds)
    snapshot = collect_snapshot(settings, window_minutes=thresholds["window_minutes"])
    result = evaluate(snapshot, rollout, thresholds)

    atomic_write(args.prom_output, render_openmetrics(result))
    atomic_write(args.status_output, json.dumps(operator_status(result), indent=2) + "\n")
    print(json.dumps({
        "decision": result["decision"],
        "prom_output": str(args.prom_output),
        "status_output": str(args.status_output),
        "breaches": len(result["breaches"]),
    }, indent=2))
    if result["decision"] != "CONTINUE_COHORT":
        raise SystemExit("Cohort observability export says STOP_ROLLOUT.")


if __name__ == "__main__":
    main()
