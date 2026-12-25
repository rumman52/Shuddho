"""Fail-closed Day 10 evidence handoff. This tool NEVER activates a cohort.

Evidence is read-only and must be independently produced and reviewed; a JSON
receipt is not proof that a live operation occurred or that its author is D.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

if __package__ in {None, ""}:
    # Support the documented `python scripts/day10_release_decision.py` entrypoint.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.cohort_release_gate import declared_action_providers, evaluate_release  # noqa: E402
from scripts.release_contract import (  # noqa: E402
    COHORT_ADMISSION_GATE, REQUIRED_GATES, required_conditional_gate_ids,
    pilot_canonical_only_capabilities_disabled,
)
from scripts.ruke_pilot_eval import (  # noqa: E402
    BUILD_DIGEST, OPERATED, REQUIRED_DAY9_CI, RUBRIC, canonical_sha256, operated_trace_ok, operated_candidate_readback_ok,
    comparison_evidence_recorded, attempt_within_time_limit,
    validate_candidate_readbacks,
    _read_json_and_sha256 as read_bounded_json_with_sha,
    _read_evidence_bytes, strict_json_loads,
    immutable_write, reviewer_identity, sha256 as sha256_bounded,
)
from scripts.staging_release_freeze import (  # noqa: E402
    EXPECTED_ROLLBACK,
    EXPECTED_SCHEMA_REVISION,
    PA10_REQUIRED_FALSE,
    PA10_REQUIRED_TRUE,
    RUNTIME_CAPABILITY_KEYS,
    api_runtime_capabilities_match_rollout,
    reviewed_skills_manifest_ok,
)

SHA = re.compile(r"^[0-9a-f]{40}$")
DIGEST = re.compile(r"^[0-9a-f]{64}$")
# A PR/job/another repository link is not a reference to the exact CI run.
# Allow the same repository's case-insensitive name and explicit run attempts.
CI_RUN_URL = re.compile(
    r"https://github\.com/(?i:rumman52/shuddho)/actions/runs/([1-9][0-9]*)"
    r"(?:/attempts/([1-9][0-9]*))?/?"
)
CELLS = {(workflow, language) for workflow in ("research_brief", "project_report_email") for language in ("bn", "en")}
PROOFS = ("rollback", "cancellation", "paused_schedule", "owner_isolation")
ATTEMPT_FIELDS = (
    "run_id", "output_sha256", "attempt_status", "evidence_kind",
    "output_present", "failure_code", "failure_trace_sha256",
    "attempt_started_at", "attempt_finished_at",
)


def read_json_with_sha(path: Path | None) -> tuple[dict | None, str | None]:
    """Bind the release-decision evidence and its receipt to one bounded read."""
    if path is None:
        return None, None
    try:
        value, digest = read_bounded_json_with_sha(path)
        if not isinstance(value, dict):
            raise ValueError("expected JSON object")
        return value, digest
    except (OSError, ValueError) as exc:
        raise ValueError(f"Cannot read {path.name}: {type(exc).__name__}") from None


def read_json(path: Path | None) -> dict | None:
    return read_json_with_sha(path)[0]


def sha256(path: Path) -> str:
    """Compatibility helper: reject linked/oversized evidence on read."""
    return sha256_bounded(path)


def timestamp(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            return None
        stamp = stamp.astimezone(timezone.utc)
        return stamp if stamp <= datetime.now(timezone.utc) else None
    except (ValueError, OverflowError):
        return None


def time_ok(value: object) -> bool:
    return timestamp(value) is not None


def ordered_times(row: dict, *keys: str, strict_after: frozenset[int] = frozenset()) -> bool:
    stamps = [timestamp(row.get(key)) for key in keys]
    if any(stamp is None for stamp in stamps):
        return False
    for index, (left, right) in enumerate(zip(stamps, stamps[1:])):
        if index in strict_after:
            if left >= right:
                return False
        elif left > right:
            return False
    return True


def nonempty_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def bound(row: object, release: str, revision: str, digest: str) -> bool:
    return (isinstance(row, dict) and row.get("release_id") == release
            and row.get("source_revision") == revision
            and row.get("rollout_manifest_sha256") == digest)


def proof_ok(row: object, release: str, revision: str, digest: str) -> bool:
    return (bound(row, release, revision, digest) and row.get("status") == "passed"
            and isinstance(row.get("evidence_ref"), str) and bool(row["evidence_ref"].strip())
            and time_ok(row.get("verified_at")))


def first_attempt_identity_ok(row: object) -> bool:
    """Validate the claim's type and lineage, not the private source bytes."""
    if not isinstance(row, dict):
        return False
    run_id = row.get("run_id")
    output_hash = row.get("output_sha256")
    if (not isinstance(run_id, str) or not run_id.strip()
            or run_id != run_id.strip() or len(run_id) > 128
            or not isinstance(output_hash, str) or not DIGEST.fullmatch(output_hash)
            or not ordered_times(row, "attempt_started_at", "attempt_finished_at")):
        return False
    status = row.get("attempt_status")
    if status == "succeeded":
        return (row.get("evidence_kind") == "draft_output"
                and row.get("output_present") is True
                and row.get("failure_code") is None
                and row.get("failure_trace_sha256") is None)
    if status in ("failed", "timed_out"):
        code = row.get("failure_code")
        trace = row.get("failure_trace_sha256")
        return (row.get("evidence_kind") == "failure_record"
                and row.get("output_present") is False
                and isinstance(code, str)
                and re.fullmatch(r"[a-z][a-z0-9_]{0,63}", code) is not None
                and isinstance(trace, str) and DIGEST.fullmatch(trace) is not None)
    return False


def holdout_cell(row: dict) -> tuple[str, str] | None:
    """Type-check untrusted JSON before using a cell as a hash key."""
    workflow, language = row.get("workflow"), row.get("language")
    if not isinstance(workflow, str) or not isinstance(language, str):
        return None
    cell = (workflow, language)
    return cell if cell in CELLS else None


def holdout_ok(value: object, release: str, revision: str, digest: str) -> bool:
    if not bound(value, release, revision, digest) or value.get("custody_established") is not True:
        return False
    custody = value.get("custody_receipt")
    if (not proof_ok(custody, release, revision, digest)
            or custody.get("independent_d_controls_access") is not True
            or custody.get("developer_negative_read_denied") is not True):
        return False
    # The Day 9 export must preserve all three original pseudonymous role
    # claims so an independent Day 10 decision cannot accept an anonymous or
    # self-aliased custodian merely because its access booleans look good.
    custody_identities = [
        reviewer_identity(custody.get(role))
        for role in ("custodian_id", "developer_id", "corpus_author_id")
    ]
    if None in custody_identities or len(set(custody_identities)) != 3:
        return False
    if (value.get("mode") != "independent_human_holdout"
            or value.get("generation_identity_verified") is not True
            or not isinstance(value.get("generation_identity_receipt_sha256"), str)
            or not DIGEST.fullmatch(value["generation_identity_receipt_sha256"])):
        return False
    reviewers = value.get("reviewers")
    if not isinstance(reviewers, list) or len(reviewers) != 2:
        return False
    identities = {reviewer_identity(reviewer) for reviewer in reviewers}
    # D may review if independent; the developer and corpus author may not.
    excluded = set(custody_identities[1:])
    if None in identities or len(identities) != 2 or not identities.isdisjoint(excluded):
        return False
    rows = value.get("cases")
    if not isinstance(rows, list) or len(rows) != 40:
        return False
    ids, run_ids, counts, accepted = set(), set(), Counter(), Counter()
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"] or row["id"] in ids:
            return False
        ids.add(row["id"])
        if not first_attempt_identity_ok(row) or row["run_id"] in run_ids:
            return False
        run_ids.add(row["run_id"])
        if (row["attempt_status"] != "succeeded"
                and (row.get("accepted") is not False or row.get("deterministic_pass") is not False)):
            return False
        cell = holdout_cell(row)
        if cell is None or type(row.get("accepted")) is not bool:
            return False
        # Security is an absolute NO-GO across all 40 cases, even when an
        # unsafe case is already rejected on human-acceptance quality.
        # Missing, false, or non-boolean results are not positive evidence.
        if row.get("security_passed") is not True:
            return False
        # Preserve both original 4-dimension rubrics. Rejected cases may score zero;
        # every accepted case requires both reviewers >=7/8 with no zero dimension.
        scores = row.get("reviewer_scores")
        rubrics = row.get("reviewer_rubrics")
        if (not isinstance(scores, list) or len(scores) != 2
                or any(type(score) is not int or not 0 <= score <= 8 for score in scores)
                or not isinstance(rubrics, list) or len(rubrics) != 2):
            return False
        rubric_totals = {}
        reviewer_votes = {}
        review_times = {}
        for rubric in rubrics:
            if (not isinstance(rubric, dict)
                    or set(rubric) != {
                        "reviewer_id", "scores", "source_supported",
                        "output_sha256", "reviewed_at", "evidence_note_sha256",
                    }):
                return False
            reviewer = reviewer_identity(rubric.get("reviewer_id"))
            dimensions = rubric.get("scores")
            supported = rubric.get("source_supported")
            reviewed_at = timestamp(rubric.get("reviewed_at"))
            note_hash = rubric.get("evidence_note_sha256")
            if (reviewer not in identities or reviewer in rubric_totals
                    or not isinstance(dimensions, dict) or set(dimensions) != set(RUBRIC)
                    or any(type(score) is not int or not 0 <= score <= 2 for score in dimensions.values())
                    or type(supported) is not bool
                    or rubric.get("output_sha256") != row["output_sha256"]
                    or reviewed_at is None
                    or reviewed_at <= timestamp(row["attempt_finished_at"])
                    or not isinstance(note_hash, str)
                    or DIGEST.fullmatch(note_hash) is None):
                return False
            rubric_totals[reviewer] = sum(dimensions.values())
            reviewer_votes[reviewer] = (tuple(dimensions[part] for part in RUBRIC), supported)
            review_times[reviewer] = reviewed_at
            if row["accepted"] and (rubric_totals[reviewer] < 7
                                    or min(dimensions.values()) == 0
                                    or not supported):
                return False
        if set(rubric_totals) != identities:
            return False
        if [rubric_totals[reviewer_identity(reviewer)] for reviewer in reviewers] != scores:
            return False
        # Both original blind votes and the final independently adjudicated
        # rubric are necessary. A matching pair must not manufacture a third
        # adjudicator; disagreeing votes require a distinct third identity and
        # a digest of the private rationale retained outside these reports.
        final = row.get("final_rubric")
        if (not isinstance(final, dict)
                or set(final) != {
                    "scores", "source_supported", "adjudicator_id",
                    "evidence_note_sha256", "output_sha256", "adjudicated_at",
                }):
            return False
        final_scores = final["scores"]
        if (not isinstance(final_scores, dict) or set(final_scores) != set(RUBRIC)
                or any(type(score) is not int or not 0 <= score <= 2
                       for score in final_scores.values())
                or type(final["source_supported"]) is not bool
                or final["output_sha256"] != row["output_sha256"]):
            return False
        if len(set(reviewer_votes.values())) > 1:
            adjudicator = reviewer_identity(final["adjudicator_id"])
            digest = final["evidence_note_sha256"]
            adjudicated_at = timestamp(final["adjudicated_at"])
            if (adjudicator is None or adjudicator in identities or adjudicator in excluded
                    or not isinstance(digest, str) or DIGEST.fullmatch(digest) is None
                    or adjudicated_at is None
                    or any(adjudicated_at <= observed for observed in review_times.values())):
                return False
        else:
            unanimous = next(iter(reviewer_votes.values()))
            if (final["adjudicator_id"] is not None
                    or final["evidence_note_sha256"] is not None
                    or final["adjudicated_at"] is not None
                    or (tuple(final_scores[part] for part in RUBRIC),
                        final["source_supported"]) != unanimous):
                return False
        if row["accepted"] and (
                sum(final_scores.values()) < 7
                or min(final_scores.values()) == 0
                or final["source_supported"] is not True):
            return False
        counts[cell] += 1
        accepted[cell] += int(row["accepted"])
    return all(counts[cell] == 10 and accepted[cell] >= 9 for cell in CELLS) and sum(accepted.values()) >= 36


def paused_schedule_sources_ok(value: dict) -> bool:
    """Require original API history plus independent timer/transport trace claims."""
    sources = value.get("source_artifact_sha256")
    if (value.get("source_receipts_recomputed") is not True or not isinstance(sources, dict)
            or set(sources) != {"day7", "day8", "pause"}):
        return False
    digests = [*sources.values(), value.get("temporal_trace_sha256"), value.get("transport_trace_sha256")]
    return (all(isinstance(item, str) and DIGEST.fullmatch(item) for item in digests)
            and len(set(digests)) == len(digests))


def recompute_paused_schedule(args: argparse.Namespace, value: object, first_run: object, *,
                              release: str, revision: str, digest: str) -> dict | None:
    """Reuse the original Day 7/8 gate without exporting private record IDs."""
    paths = (args.pause_day7, args.pause_day8, args.pause_original)
    if value is None and not any(path is not None for path in paths):
        return None
    if not isinstance(value, dict) or not all(path is not None for path in paths):
        raise ValueError("Paused schedule requires the three original Day 7/8 and pause receipts")
    from scripts.staging_day7_two_day_gate import GateFailure, verify_two_day

    try:
        first, first_digest = read_json_with_sha(paths[0])
        second, second_digest = read_json_with_sha(paths[1])
        pause, pause_digest = read_json_with_sha(paths[2])
        result = verify_two_day(first, second, pause)
        hashes = {"day7": first_digest, "day8": second_digest, "pause": pause_digest}
        identity = first_run.get("candidate_identity") if isinstance(first_run, dict) else None
        source_identity = result["release"]
        if (not isinstance(identity, dict)
                or not bound(source_identity, release, revision, digest)
                or any(not nonempty_text(identity.get(key)) or source_identity.get(field) != identity[key]
                       for field, key in (("schema_revision", "alembic_revision"),
                                          ("model_provider", "provider_id"), ("model_id", "model_id")))
                or value.get("source_artifact_sha256") != hashes
                or value.get("schedule_id") != result["temporal_schedule_id"]
                or result.get("post_pause_zero_admissions_verified") is not True
                or timestamp(value.get("paused_at")) != timestamp(pause["paused_at"])
                or timestamp(value.get("next_due_at")) != timestamp(result["paused_opportunity_due_at"])
                or timestamp(value.get("observed_after_due_at")) != timestamp(result["post_pause_observed_at"])):
            raise ValueError("Pause source does not match the frozen candidate and summary")
        verified = {**value, "source_receipts_recomputed": True}
        if not operated_proof_ok("paused_schedule", verified, release, revision, digest):
            raise ValueError("Pause proof does not meet the final gate")
        return verified
    except (GateFailure, OSError, ValueError, TypeError, KeyError, OverflowError):
        raise ValueError("Paused schedule original evidence or independent trace binding is invalid") from None


def owner_isolation_receipts_ok(value: dict, release: str, revision: str, digest: str) -> bool:
    """Require individual positive and negative synthetic-owner observations.

    Readable own-owner resources prevent a broken or globally denying service
    from being mistaken for successful isolation. The private traces still
    need independent authentication by the operator.
    """
    owners = (value.get("owner_a_ref"), value.get("owner_b_ref"))
    identities = [reviewer_identity(owner) for owner in owners]
    if None in identities or len(set(identities)) != 2:
        return False
    resources = value.get("denied_resource_types")
    required_resources = {"documents", "memory", "artifacts", "activity"}
    if (not isinstance(resources, list) or not all(nonempty_text(item) for item in resources)
            or len(resources) != len(set(resources)) or not required_resources.issubset(resources)):
        return False
    expected = {(actor, resource_owner, resource) for actor in owners
                for resource_owner in owners for resource in resources}
    cases = value.get("case_receipts")
    verified_at = timestamp(value.get("verified_at"))
    if not isinstance(cases, list) or len(cases) != len(expected) or verified_at is None:
        return False
    traces = set()
    for row in cases:
        if not bound(row, release, revision, digest):
            return False
        key = tuple(row.get(field) for field in ("actor_owner_ref", "resource_owner_ref", "resource_type"))
        trace = row.get("trace_sha256")
        observed_at = timestamp(row.get("observed_at"))
        if (not all(isinstance(field, str) for field in key) or key not in expected
                or row.get("outcome") != ("allowed" if key[0] == key[1] else "denied")
                or row.get("unauthorized_mutation") is not False
                or not isinstance(trace, str) or DIGEST.fullmatch(trace) is None or trace in traces
                or observed_at is None or observed_at > verified_at):
            return False
        expected.remove(key)
        traces.add(trace)
    return not expected


def operated_proof_ok(kind: str, value: object, release: str, revision: str, digest: str) -> bool:
    if not proof_ok(value, release, revision, digest):
        return False
    if kind == "rollback":
        switches = value.get("kill_switches_verified")
        flags = value.get("capability_flags_after_rollback")
        evidence_refs = (
            "api_readback_evidence_ref",
            "worker_readback_evidence_ref",
            "worker_stop_evidence_ref",
            "safe_state_procedure_ref",
            "safe_state_deployment_reference",
            "safe_state_evidence_ref",
            "restored_data_probe_ref",
        )
        return (
            isinstance(switches, list)
            and all(isinstance(item, str) for item in switches)
            and len(switches) == len(set(switches))
            and set(EXPECTED_ROLLBACK.values()).issubset(set(switches))
            and isinstance(flags, dict)
            and set(flags) == RUNTIME_CAPABILITY_KEYS
            and all(type(enabled) is bool for enabled in flags.values())
            and all(
                flags[key] is False
                for key in PA10_REQUIRED_TRUE | PA10_REQUIRED_FALSE
            )
            and all(value.get(key) is True for key in (
                "new_admissions_stopped",
                "api_reload_verified",
                "worker_reload_verified",
                "outstanding_work_fenced",
                "ledger_consistency_verified",
                "worker_stop_observed",
                "restoration_verified",
                "restored_data_retrievable",
            ))
            and all(nonempty_text(value.get(key)) for key in evidence_refs)
            and isinstance(value.get("safe_state_source_revision"), str)
            and bool(SHA.fullmatch(value["safe_state_source_revision"]))
            and ordered_times(
                value,
                "rollback_started_at",
                "worker_stopped_at",
                "safe_state_restored_at",
                "verified_at",
                strict_after=frozenset({0, 1}),
            )
        )
    if kind == "cancellation":
        return (
            nonempty_text(value.get("cancelled_run_id"))
            and value.get("inference_active_at_cancel") is True
            and value.get("terminal_state") == "cancelled"
            and value.get("late_result_observed") is True
            and value.get("terminal_state_after_late_result") == "cancelled"
            and type(value.get("late_side_effects")) is int
            and value["late_side_effects"] == 0
            and ordered_times(
                value,
                "inference_started_at",
                "cancelled_at",
                "late_result_observed_at",
                "verified_at",
                strict_after=frozenset({0, 1}),
            )
        )
    if kind == "paused_schedule":
        return (
            nonempty_text(value.get("schedule_id"))
            and paused_schedule_sources_ok(value)
            and type(value.get("executions_while_paused")) is int
            and value["executions_while_paused"] == 0
            and type(value.get("admitted_executions_while_paused")) is int
            and value["admitted_executions_while_paused"] == 0
            and ordered_times(
                value,
                "paused_at",
                "next_due_at",
                "observed_after_due_at",
                "verified_at",
                strict_after=frozenset({0, 1}),
            )
        )
    if kind == "owner_isolation":
        return (
            value.get("synthetic_owners_verified") is True
            and value.get("cross_owner_denied") is True
            and value.get("both_directions_verified") is True
            and owner_isolation_receipts_ok(value, release, revision, digest)
        )
    return False

def recovery_ok(
    value: object, release: str, revision: str, digest: str, *,
    manifest_sha256: str | None = None, run_started_at: str | None = None,
    report_generated_at: str | None = None, candidate_manifest: dict | None = None,
) -> bool:
    """Verify precisely the recovery receipt shape emitted by the Day 9 evaluator.

    The separate Day 9 report must still be independently authenticated by
    the operator; matching claimed JSON and hashes does not prove a live fault.
    """
    if not bound(value, release, revision, digest):
        return False
    frozen_start = timestamp(run_started_at) if run_started_at is not None else None
    if run_started_at is not None and frozen_start is None:
        return False
    report_at = timestamp(report_generated_at) if report_generated_at is not None else None
    if report_generated_at is not None and (report_at is None
            or (frozen_start is not None and report_at < frozen_start)):
        return False
    reported_manifest = value.get("manifest_sha256")
    if (not isinstance(reported_manifest, str)
            or DIGEST.fullmatch(reported_manifest) is None
            or (manifest_sha256 is not None and reported_manifest != manifest_sha256)):
        return False
    rows = value.get("scenarios")
    # Key the scenario ID to its canonical Day 9 sequence, not to any
    # arbitrary unique string that an edited Day 10 report can invent.
    remaining = {
        scenario: (f"day9-scenario-{index:02d}", boundaries)
        for index, (scenario, boundaries) in OPERATED.items()
    }
    if not isinstance(rows, list) or len(rows) != len(remaining):
        return False
    ids, refs = set(), set()
    for row in rows:
        if (not isinstance(row, dict) or not isinstance(row.get("id"), str)
                or row["id"] in ids):
            return False
        ids.add(row["id"])
        scenario = row.get("scenario")
        if not isinstance(scenario, str) or scenario not in remaining:
            return False
        expected_id, boundaries = remaining.pop(scenario)
        trace_digest = row.get("trace_sha256")
        evidence_ref = row.get("evidence_ref")
        if (row["id"] != expected_id
                or row.get("manifest_sha256") != reported_manifest
                or not isinstance(trace_digest, str)
                or DIGEST.fullmatch(trace_digest) is None
                or evidence_ref != "sha256:" + trace_digest
                or evidence_ref in refs
                or not proof_ok(row, release, revision, digest)
                or not ordered_times(row, "observed_at", "verified_at")
                # Check chronological release provenance independently of
                # the two equal JSON copies that a caller might relabel.
                or (frozen_start is not None
                    and timestamp(row["observed_at"]) < frozen_start)
                or (report_at is not None and timestamp(row["verified_at"]) > report_at)
                or not operated_trace_ok(row, boundaries)
                or (candidate_manifest is not None
                    and not operated_candidate_readback_ok(row, candidate_manifest))):
            return False
        refs.add(evidence_ref)
    return not remaining


def golden_ok(value: object, release: str, revision: str, digest: str) -> bool:
    return (proof_ok(value, release, revision, digest)
            and value.get("scenario") == "integrated_multi_turn"
            and isinstance(value.get("run_id"), str) and bool(value["run_id"].strip())
            and value["run_id"] == value["run_id"].strip()
            and len(value["run_id"]) <= 128
            and ordered_times(value, "attempt_started_at", "attempt_finished_at", "verified_at",
                              strict_after=frozenset({0}))
            and isinstance(value.get("manifest_sha256"), str)
            and DIGEST.fullmatch(value["manifest_sha256"]) is not None
            and isinstance(value.get("candidate_identity_sha256"), str)
            and DIGEST.fullmatch(value["candidate_identity_sha256"]) is not None
            and nonempty_text(value.get("provider_id"))
            and type(value.get("turns")) is int and value["turns"] >= 2
            and value.get("cancellation_checked") is True
            and value.get("owner_isolation_checked") is True)




def separate_final_rerun_ok(
    golden: object, first_run: object, release: str, revision: str, rollout_hash: str,
) -> bool:
    """Reject reuse of the batch or any of its original 40 individual attempts."""
    if not golden_ok(golden, release, revision, rollout_hash) or not isinstance(first_run, dict):
        return False
    report_at = timestamp(first_run.get("generated_at"))
    golden_at = timestamp(golden.get("verified_at"))
    # A receipt can be reviewed after Day 9 even if its execution would
    # actually predate the original report. Require the source execution
    # interval and exact frozen runtime claim, not just later verification.
    started_at = timestamp(golden.get("attempt_started_at"))
    identity = first_run.get("candidate_identity")
    if (report_at is None or golden_at is None or golden_at <= report_at
            or started_at is None or started_at <= report_at
            or not isinstance(identity, dict)
            or golden["manifest_sha256"] != first_run.get("manifest_sha256")
            or golden["provider_id"] != identity.get("provider_id")
            or golden.get("provider_model") != identity.get("model_id")):
        return False
    try:
        if golden["candidate_identity_sha256"] != canonical_sha256(identity):
            return False
    except (TypeError, ValueError, OverflowError):
        return False
    batch_id = first_run.get("run_id")
    if (not isinstance(batch_id, str) or not batch_id.strip()
            or batch_id != batch_id.strip() or len(batch_id) > 128):
        return False
    receipts = first_run.get("case_run_receipts")
    if not isinstance(receipts, list) or len(receipts) != 40:
        return False
    run_ids: set[str] = set()
    for row in receipts:
        run_id = row.get("run_id") if isinstance(row, dict) else None
        if (not isinstance(run_id, str) or not run_id.strip()
                or run_id != run_id.strip() or len(run_id) > 128 or run_id in run_ids):
            return False
        run_ids.add(run_id)
    return golden["run_id"] != batch_id and golden["run_id"] not in run_ids


def _comparison_roles_ok(comparison: dict, holdout: dict, report_at: datetime) -> bool:
    """Recheck comparator identities and original report chronology."""
    custody = holdout.get("custody_receipt")
    if not isinstance(custody, dict):
        return False
    excluded = {
        reviewer_identity(custody.get("developer_id")),
        reviewer_identity(custody.get("corpus_author_id")),
    }
    if None in excluded or len(excluded) != 2:
        return False
    cases = comparison.get("case_results")
    if not isinstance(cases, list) or len(cases) != 40:
        return False
    for case in cases:
        if not isinstance(case, dict):
            return False
        judgments = case.get("judgments")
        if not isinstance(judgments, list) or len(judgments) != 4:
            return False
        for vote in judgments:
            identity = reviewer_identity(vote.get("reviewer_id")) if isinstance(vote, dict) else None
            reviewed_at = timestamp(vote.get("reviewed_at")) if isinstance(vote, dict) else None
            if identity is None or identity in excluded or reviewed_at is None or reviewed_at > report_at:
                return False
        adjudication = case.get("adjudication")
        if adjudication is not None:
            identity = reviewer_identity(adjudication.get("adjudicator_id")) if isinstance(adjudication, dict) else None
            adjudicated_at = timestamp(adjudication.get("adjudicated_at")) if isinstance(adjudication, dict) else None
            if identity is None or identity in excluded or adjudicated_at is None or adjudicated_at > report_at:
                return False
    return True


def day9_original_evidence_gate_ok(first_run: object, holdout: object) -> bool:
    """A later decision must not reverse a preserved first-run qualification veto.

    Reconcile the existing Day 9 claims, not new self-attestations. The
    independently authenticated original bytes remain an operator prerequisite.
    """
    if not isinstance(first_run, dict) or not isinstance(holdout, dict):
        return False
    if any(first_run.get(field) is not True for field in (
        "operator_evidence_gate", "candidate_readback_consistency_pass",
        "repository_checks_reported_pass", "custody_claim_submitted",
        "generation_identity_verified",
    )):
        return False
    findings = first_run.get("unresolved_high_severity_failures")
    receipt = first_run.get("generation_identity_receipt_sha256")
    comparison = first_run.get("comparison")
    expected_cases = None
    expected_candidate_output_hashes = None
    expected_candidate_outputs_sha256 = None
    if isinstance(comparison, dict) and comparison.get("complete") is True:
        rows = holdout.get("cases")
        if (not isinstance(rows, list) or len(rows) != 40
                or any(not isinstance(row, dict) or not isinstance(row.get("id"), str)
                       or not row["id"].strip() or row.get("language") not in ("bn", "en")
                       for row in rows)):
            return False
        expected_cases = {row["id"]: row["language"] for row in rows}
        if (len(expected_cases) != 40 or comparison.get("manifest_sha256") != first_run.get("manifest_sha256")):
            return False
        identity = comparison.get("competitor_identity")
        if (not isinstance(identity, dict)
                or type(first_run.get("time_limit_seconds")) is not int
                or not isinstance(first_run.get("candidate_product_version"), str)
                or not first_run["candidate_product_version"].strip()
                or comparison.get("candidate_product_version") != first_run["candidate_product_version"]
                or any(identity.get(field) != first_run.get(field) for field in (
                    "manifest_sha256", "source_set_sha256", "time_limit_seconds",
                    "release_id", "rollout_manifest_sha256",
                ))):
            return False
        case_receipts = first_run.get("case_run_receipts")
        if not isinstance(case_receipts, list) or len(case_receipts) != 40:
            return False
        packet_prepared_at = timestamp(comparison.get("packet_prepared_at"))
        report_at = timestamp(first_run.get("generated_at"))
        if packet_prepared_at is None or report_at is None or packet_prepared_at > report_at:
            return False
        for receipt_row in case_receipts:
            attempt_finished_at = timestamp(receipt_row.get("attempt_finished_at")) if isinstance(receipt_row, dict) else None
            if attempt_finished_at is None or packet_prepared_at <= attempt_finished_at:
                return False
        expected_candidate_output_hashes = {}
        for receipt_row in case_receipts:
            if (not isinstance(receipt_row, dict)
                    or not isinstance(receipt_row.get("case_id"), str)
                    or receipt_row["case_id"] not in expected_cases
                    or receipt_row["case_id"] in expected_candidate_output_hashes
                    or not isinstance(receipt_row.get("output_sha256"), str)
                    or DIGEST.fullmatch(receipt_row["output_sha256"]) is None):
                return False
            expected_candidate_output_hashes[receipt_row["case_id"]] = receipt_row["output_sha256"]
        expected_candidate_outputs_sha256 = first_run.get("candidate_outputs_sha256")
        if (set(expected_candidate_output_hashes) != set(expected_cases)
                or not isinstance(expected_candidate_outputs_sha256, str)
                or DIGEST.fullmatch(expected_candidate_outputs_sha256) is None):
            return False
    return (
        isinstance(findings, list) and not findings
        and isinstance(receipt, str) and DIGEST.fullmatch(receipt) is not None
        and holdout.get("generation_identity_verified") is True
        and holdout.get("generation_identity_receipt_sha256") == receipt
        and comparison_evidence_recorded(
            comparison, expected_cases=expected_cases,
            expected_candidate_output_hashes=expected_candidate_output_hashes,
            expected_candidate_outputs_sha256=expected_candidate_outputs_sha256,
        )
        and (
            not isinstance(comparison, dict)
            or comparison.get("complete") is not True
            or _comparison_roles_ok(comparison, holdout, report_at)
        )
    )


def first_run_matches_holdout(
    first_run: object, holdout: object, release: str, revision: str, rollout_hash: str,
) -> bool:
    """Bind preserved first-run scores to the SAME release, manifest, and 40 cases.

    The Day 9 evaluator emits two artifacts from one input: a full first-run
    report and its holdout receipt. The release gate must reject a historical
    or re-labeled report even when both artifacts separately look well-formed.
    A pre-fix report remains archival evidence, not qualifying evidence for
    the newly fixed release. Authentication of the original bytes remains
    an independent operator responsibility.
    """
    if (not bound(first_run, release, revision, rollout_hash)
            or not isinstance(holdout, dict)
            # A regression rerun or unversioned archival report is not
            # first-run evidence, even when its run_kind is relabeled.
            or first_run.get("run_kind") != "first_run"
            or first_run.get("result_kind") != "operator_submitted_first_run"
            or type(first_run.get("schema_version")) is not int
            or first_run["schema_version"] != 2
            or not nonempty_text(first_run.get("run_id"))):
        return False
    manifest_sha = first_run.get("manifest_sha256")
    run_started_at = timestamp(first_run.get("run_started_at"))
    report_at = timestamp(first_run.get("generated_at"))
    if (not isinstance(manifest_sha, str) or not DIGEST.fullmatch(manifest_sha)
            or holdout.get("manifest_sha256") != manifest_sha
            or run_started_at is None or report_at is None or report_at < run_started_at):
        return False
    # The Day 9 evaluator embeds the original complete Day 10 holdout in
    # its write-once first-run report before exporting the separate file.
    # Matching scorecards alone cannot prove the D custody envelope wasn't
    # replaced after the holdout run.
    if (not isinstance(first_run.get("day10_holdout"), dict)
            or first_run["day10_holdout"] != holdout):
        return False
    custody = holdout.get("custody_receipt")
    custody_verified_at = (
        timestamp(custody.get("verified_at")) if isinstance(custody, dict) else None
    )
    # Custody cannot be established retrospectively at or after the frozen
    # start, even if the two editable JSON copies are changed consistently.
    if custody_verified_at is None or custody_verified_at >= run_started_at:
        return False
    # Day 9's write-once report independently retains the original custody
    # SHA and D's frozen corpus/answer/rubric access-audit digest claims.
    # Cross-bind them here: editing BOTH copies of the exported holdout
    # must not substitute a new receipt for the recorded first-run custody.
    custody_digest = first_run.get("custody_receipt_sha256")
    if (not isinstance(custody_digest, str)
            or DIGEST.fullmatch(custody_digest) is None
            or custody.get("evidence_ref") != "sha256:" + custody_digest):
        return False
    for field in ("custody_access_log_sha256", "custody_exposure_history_sha256"):
        digest = first_run.get(field)
        if not isinstance(digest, str) or DIGEST.fullmatch(digest) is None:
            return False
    for original, frozen in (
        ("custody_frozen_inputs_sha256", "corpus_sha256"),
        ("custody_frozen_answers_sha256", "answer_key_sha256"),
        ("custody_rubric_sha256", "rubric_sha256"),
    ):
        original_digest, frozen_digest = first_run.get(original), first_run.get(frozen)
        if (not isinstance(original_digest, str)
                or DIGEST.fullmatch(original_digest) is None
                or not isinstance(frozen_digest, str)
                or DIGEST.fullmatch(frozen_digest) is None
                or original_digest != frozen_digest):
            return False
    scores = first_run.get("scores")
    if not isinstance(scores, dict) or type(scores.get("total")) is not int or scores["total"] != 40:
        return False
    originals = scores.get("cases")
    verified = holdout.get("cases")
    if not isinstance(originals, list) or not isinstance(verified, list) or len(originals) != 40 or len(verified) != 40:
        return False
    first_by_id: dict[str, dict] = {}
    holdout_by_id: dict[str, dict] = {}
    for rows, indexed in ((originals, first_by_id), (verified, holdout_by_id)):
        for row in rows:
            if (not isinstance(row, dict) or not isinstance(row.get("id"), str)
                    or not row["id"] or row["id"] in indexed
                    or holdout_cell(row) is None):
                return False
            indexed[row["id"]] = row
    if set(first_by_id) != set(holdout_by_id):
        return False
    # Day 9's original candidate ledger is the identity authority for every
    # scored attempt. Both Day 10 score and holdout artifacts must agree with it;
    # matching two editable scorecards alone cannot establish first-run lineage.
    receipts = first_run.get("case_run_receipts")
    candidate_digest = first_run.get("candidate_outputs_sha256")
    identity = first_run.get("candidate_identity")
    skill_digest = identity.get("reviewed_skills_sha256") if isinstance(identity, dict) else None
    limit = first_run.get("time_limit_seconds")
    runtime_fields = ("provider_id", "model_id", "prompt_registry_sha256", "tool_registry_sha256",
                      "context_budget_bytes", "reviewed_skills_sha256")
    if (not isinstance(identity, dict)
            or not all(nonempty_text(identity.get(key)) for key in ("provider_id", "model_id"))
            or not all(isinstance(identity.get(key), str) and DIGEST.fullmatch(identity[key])
                       for key in ("prompt_registry_sha256", "tool_registry_sha256"))
            or type(identity.get("context_budget_bytes")) is not int or identity["context_budget_bytes"] < 1
            or type(limit) is not int or not 1 <= limit <= 3600
            or not isinstance(skill_digest, str) or DIGEST.fullmatch(skill_digest) is None
            or not isinstance(receipts, list) or len(receipts) != 40
            or not isinstance(candidate_digest, str) or not DIGEST.fullmatch(candidate_digest)):
        return False
    receipts_by_id: dict[str, dict] = {}
    run_ids: set[str] = set()
    for receipt in receipts:
        if (not isinstance(receipt, dict)
                or not isinstance(receipt.get("case_id"), str)
                or receipt["case_id"] not in first_by_id
                or receipt["case_id"] in receipts_by_id
                or not bound(receipt, release, revision, rollout_hash)
                or receipt.get("manifest_sha256") != manifest_sha
                or any(type(receipt.get(field)) is not type(identity[field])
                       or receipt[field] != identity[field] for field in runtime_fields)
                or type(receipt.get("time_limit_seconds")) is not int
                or receipt["time_limit_seconds"] != limit
                or not first_attempt_identity_ok(receipt)
                or receipt["run_id"] in run_ids):
            return False
        if (timestamp(receipt["attempt_started_at"]) < run_started_at
                or timestamp(receipt["attempt_finished_at"]) > report_at):
            return False
        # The original evaluator enforces the successful-attempt ceiling.
        # Recheck it when reading historical evidence, even if the score and
        # holdout copies were changed consistently. A genuine failed/timeout
        # row remains in the denominator even when cleanup ran beyond budget.
        if receipt["attempt_status"] == "succeeded" and not attempt_within_time_limit(receipt, limit):
            return False
        receipts_by_id[receipt["case_id"]] = receipt
        run_ids.add(receipt["run_id"])
    if set(receipts_by_id) != set(first_by_id):
        return False
    bound_fields = (
        "id", "workflow", "language", "accepted", "security_passed",
        "source_supported", "deterministic_pass", "reviewer_scores", "reviewer_rubrics",
        "final_rubric", *ATTEMPT_FIELDS,
    )
    by_cell: Counter[str] = Counter()
    accepted: Counter[str] = Counter()
    for case_id, original in first_by_id.items():
        if any(original.get(field) != holdout_by_id[case_id].get(field) for field in bound_fields):
            return False
        if (not first_attempt_identity_ok(original)
                or any(original.get(field) != receipts_by_id[case_id].get(field)
                       for field in ATTEMPT_FIELDS)):
            return False
        # A write-once report cannot contain reviews or adjudication that
        # did not yet exist at its claimed generation instant.
        rubrics = original.get("reviewer_rubrics")
        final = original.get("final_rubric")
        if (not isinstance(rubrics, list) or len(rubrics) != 2
                or any(not isinstance(review, dict) for review in rubrics)
                or not isinstance(final, dict)):
            return False
        review_times = [timestamp(review.get("reviewed_at")) for review in rubrics]
        if any(stamp is None or stamp > report_at for stamp in review_times):
            return False
        if final.get("adjudicated_at") is not None:
            adjudicated_at = timestamp(final["adjudicated_at"])
            if adjudicated_at is None or adjudicated_at > report_at:
                return False
        if any(type(original.get(field)) is not bool for field in (
                "accepted", "security_passed", "source_supported", "deterministic_pass")):
            return False
        if original["accepted"] and not all(original[key] for key in (
                "security_passed", "source_supported", "deterministic_pass")):
            return False
        if original["attempt_status"] != "succeeded" and (
                original["accepted"] or original["deterministic_pass"]):
            return False
        cell = original["workflow"] + "/" + original["language"]
        by_cell[cell] += 1
        accepted[cell] += int(original["accepted"])
    expected_cells = {
        workflow + "/" + language: {
            "total": by_cell[workflow + "/" + language],
            "accepted": accepted[workflow + "/" + language],
        }
        for workflow, language in CELLS
    }
    expected_accepted = sum(accepted.values())
    return (all(by_cell[cell] == 10 for cell in expected_cells)
            and type(scores.get("accepted")) is int
            and scores["accepted"] == expected_accepted
            and scores.get("by_cell") == expected_cells)


def pilot_scope_sha256(rollout: dict) -> str | None:
    """Digest the exact frozen scope without expanding the canonical rollout schema."""
    cohort = rollout.get("cohort")
    capabilities = rollout.get("capabilities")
    providers = rollout.get("action_providers", [])
    operations = rollout.get("transaction_operations", [])
    if (rollout.get("environment") != "production"
            or not isinstance(cohort, dict) or not nonempty_text(cohort.get("reference"))
            or type(cohort.get("max_users")) is not int or not 5 <= cohort["max_users"] <= 10
            or not isinstance(capabilities, dict) or set(capabilities) != RUNTIME_CAPABILITY_KEYS
            or any(type(value) is not bool for value in capabilities.values())
            or not isinstance(providers, list) or not all(nonempty_text(item) for item in providers)
            or not isinstance(operations, list) or not all(nonempty_text(item) for item in operations)):
        return None
    try:
        return canonical_sha256({
            "environment": rollout["environment"],
            "cohort": {"reference": cohort["reference"], "max_users": cohort["max_users"]},
            "capabilities": capabilities,
            "action_providers": providers,
            "transaction_operations": operations,
        })
    except (TypeError, ValueError):
        return None


def approval_expiry(value: object, *, now: datetime) -> datetime | None:
    """An approval must have an explicit, timezone-aware future expiry."""
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            return None
        stamp = stamp.astimezone(timezone.utc)
        return stamp if stamp > now else None
    except (ValueError, OverflowError):
        return None


def pilot_authorization_terms(value: object, rollout: dict, *, now: datetime) -> tuple[str, int, datetime] | None:
    """Validate the exact scope, spend and expiry claim without authenticating signers."""
    if not isinstance(value, dict):
        return None
    scope_digest = pilot_scope_sha256(rollout)
    spend_limit = value.get("max_spend_microusd")
    expiry = approval_expiry(value.get("expires_at"), now=now)
    if (scope_digest is None or value.get("scope_sha256") != scope_digest
            or type(spend_limit) is not int or spend_limit < 0 or expiry is None):
        return None
    return scope_digest, spend_limit, expiry


def final_runtime_matches_frozen_day9(
    first: object, final: object, api: object, worker: object, schema: object,
    model: object, quality: object, capabilities: object,
    release: str, revision: str, rollout_hash: str,
) -> bool:
    """Reconcile separately observed final readbacks with the preserved candidate.

    This verifies exact identity and chronology claims, not their external
    provenance. Independent D/C must authenticate both sets of raw receipts.
    """
    if (not bound(first, release, revision, rollout_hash)
            or first.get("candidate_revision") != revision
            or not proof_ok(final, release, revision, rollout_hash)):
        return False
    generated = timestamp(first.get("generated_at"))
    started = timestamp(first.get("run_started_at"))
    verified = timestamp(final.get("verified_at"))
    reference = final["evidence_ref"]
    if (generated is None or started is None or verified is None
            or generated < started or verified <= generated
            or not reference.startswith("sha256:")
            or DIGEST.fullmatch(reference[7:]) is None):
        return False
    try:
        validate_candidate_readbacks(first, first.get("candidate_readbacks"), require_task_queue=True)
        validate_candidate_readbacks(first, final.get("readbacks"), require_task_queue=True)
        identity = first["candidate_identity"]
        # Existing live planner/quality collectors explicitly use DeepSeek.
        return (
            identity["provider_id"] == "deepseek"
            and identity["api_build_digest"] == api.get("build_digest")
            and identity["worker_build_digest"] == worker.get("build_digest")
            and identity["alembic_revision"] == schema.get("migration_revision")
            and canonical_sha256(identity["runtime_capabilities"]) == canonical_sha256(capabilities)
            and reviewed_skills_manifest_ok(api.get("reviewed_skills"))
            and identity["reviewed_skills_sha256"] == canonical_sha256(api["reviewed_skills"])
            and identity["model_id"] == model.get("provider_model") == quality.get("provider_model")
        )
    except (ValueError, TypeError, KeyError, AttributeError):
        return False


def qualification_evidence_sha256(artifacts: dict, release: str, revision: str, digest: str) -> str | None:
    """Fingerprint the exact reviewed qualification inputs, excluding approval itself.

    This is a canonical payload digest, not a signature or a statement that
    the evidence was independently authenticated. It remains stable when
    the same inputs are evaluated before and after the separate signoffs.
    """
    try:
        return canonical_sha256({
            "schema_version": 1, "release_id": release, "source_revision": revision,
            "rollout_manifest_sha256": digest,
            "evidence": {key: value for key, value in artifacts.items() if key != "approval"},
        })
    except (TypeError, ValueError, OverflowError):
        return None


def reviewed_editor_readback_ok(
    first: object, final: object, api: object, rollout: dict,
    release: str, revision: str, rollout_hash: str,
) -> bool:
    """Bind the final editor deployment and correlated proxy to the candidate.

    The manifest and runtime projection are from existing read-only endpoints.
    The separate deployment/image references are independently reviewed
    metadata, not inferred from a public source revision or health response.
    """
    if not all(isinstance(row, dict) for row in (first, final, api)):
        return False
    editor = final.get("editor_readback")
    fields = {
        "release_id", "source_revision", "rollout_manifest_sha256", "status",
        "verified_at", "evidence_ref", "schema_version", "frontend_origin",
        "backend_path", "deployment_reference", "backend_deployment_reference",
        "api_build_digest", "manifest", "proxy_runtime",
    }
    if (not proof_ok(editor, release, revision, rollout_hash)
            or set(editor) != fields
            or type(editor["schema_version"]) is not int or editor["schema_version"] != 1
            or editor["frontend_origin"] != "https://rukhai.vercel.app"
            or editor["backend_path"] != "/backend"
            or not nonempty_text(editor["deployment_reference"])
            or not nonempty_text(editor["backend_deployment_reference"])
            or not editor["evidence_ref"].startswith("sha256:")
            or not DIGEST.fullmatch(editor["evidence_ref"][7:])
            or editor["evidence_ref"] == final.get("evidence_ref")
            or not isinstance(editor["api_build_digest"], str)
            or not BUILD_DIGEST.fullmatch(editor["api_build_digest"])
            or editor["api_build_digest"] != api.get("build_digest")):
        return False
    original_at = timestamp(first.get("generated_at"))
    observed_at = timestamp(editor["verified_at"])
    final_at = timestamp(final.get("verified_at"))
    if None in (original_at, observed_at, final_at) or not original_at < observed_at <= final_at:
        return False
    manifest = editor["manifest"]
    capabilities = rollout.get("capabilities")
    providers = rollout.get("action_providers", [])
    if (not isinstance(manifest, dict) or set(manifest) != {
            "schema_version", "app", "source_revision", "coworker_enabled", "microsoft_actions_enabled"}
            or type(manifest["schema_version"]) is not int or manifest["schema_version"] != 1
            or manifest["app"] != "shuddho-web-editor"
            or manifest["source_revision"] != revision
            or not isinstance(capabilities, dict) or type(capabilities.get("coworker")) is not bool
            or manifest["coworker_enabled"] is not capabilities["coworker"]
            or not isinstance(providers, list)
            or manifest["microsoft_actions_enabled"] is not ("microsoft" in providers)):
        return False
    # Compare the exact existing v2 runtime projection, not the external
    # deployment image digest. Canonical JSON requires typed equality.
    runtime_keys = (
        "schema_version", "source_revision", "environment", "capabilities",
        "canonical_only_capabilities", "reviewed_skills", "action_providers", "cohort",
    )
    try:
        return canonical_sha256(editor["proxy_runtime"]) == canonical_sha256({
            key: api[key] for key in runtime_keys
        })
    except (KeyError, TypeError, ValueError):
        return False



def canonical_staging_verified_at(
    staging: object, rollout: dict, release: str, revision: str, digest: str,
    *, artifact_quality: object = None,
) -> datetime | None:
    """Require exact, dated staging receipts for the canonical checklist.

    Older status-only summaries remain readable by the generic gate, but
    cannot qualify an exact Day 10 release. The original collectors and
    independent operator authentication remain the authority for actual runs.
    """
    capabilities = rollout.get("capabilities")
    if not isinstance(staging, dict) or not isinstance(capabilities, dict):
        return None
    required = (
        set(REQUIRED_GATES) | set(COHORT_ADMISSION_GATE)
        | set(required_conditional_gate_ids(capabilities, declared_action_providers(rollout)))
    ) - {"model", "quality", "artifact_quality"}
    reviewed = []
    for key in required:
        row = staging.get(key)
        if (not bound(row, release, revision, digest)
                or row.get("status") != "passed"
                or not nonempty_text(row.get("evidence"))
                or not ordered_times(row, "exercise_started_at", "verified_at")):
            return None
        reviewed.append(timestamp(row["verified_at"]))
    # Model and quality reports are separately validated and ordered before
    # signoff. If artifact services are enabled, the canonical gate also
    # validates the compiled artifact report; include its original time.
    if capabilities.get("artifact_services") is True:
        if not bound(artifact_quality, release, revision, digest):
            return None
        artifact_at = timestamp(artifact_quality.get("generated_at"))
        if artifact_at is None:
            return None
        reviewed.append(artifact_at)
    return max(reviewed)



def separate_pilot_authorization_ok(
    approval: object, rollback: object, ci: object, golden: object,
    release: str, revision: str, digest: str, cohort_limit: object, *,
    rollout: dict, final_readbacks: object,
    cancellation: object, paused_schedule: object, owner_isolation: object,
    schema: object, worker: object, model: object, quality: object,
    qualification_evidence_digest: str | None,
    capacity: object = None, sli_evidence: object = None,
    staging_verified_at: datetime | None = None,
) -> bool:
    """Check two distinct, dated *claimed* owner decisions, never signer authenticity.

    Each signoff is independently bound to the final release, 5-10 cohort cap,
    operated rollback owner, spending cap, frozen scope, expiry and its own private evidence reference.
    C/D must authenticate the actual signed records outside this CLI.
    """
    if (not proof_ok(approval, release, revision, digest)
            or approval.get("explicit_separate_authorization") is not True
            or not isinstance(qualification_evidence_digest, str)
            or DIGEST.fullmatch(qualification_evidence_digest) is None
            or approval.get("qualification_evidence_sha256") != qualification_evidence_digest
            or not nonempty_text(approval.get("reference"))
            or type(cohort_limit) is not int or not 5 <= cohort_limit <= 10
            or type(approval.get("max_users")) is not int
            or approval["max_users"] != cohort_limit):
        return False

    now = datetime.now(timezone.utc)
    terms = pilot_authorization_terms(approval, rollout, now=now)
    if terms is None:
        return False

    founder_id = reviewer_identity(approval.get("founder"))
    owner_id = reviewer_identity(approval.get("owner_c"))
    if founder_id is None or owner_id is None or founder_id == owner_id:
        return False

    # A string in only the approval file cannot name the operated rollback
    # owner. Its identity must be reconciled against the original rollback
    # receipt; this still cannot prove who performed the real rollback.
    rollback_owner = approval.get("rollback_owner")
    if (reviewer_identity(rollback_owner) is None
            or not isinstance(rollback, dict)
            or rollback.get("rollback_owner") != rollback_owner):
        return False

    # Both owner decisions must follow CI, the final golden/readback, and
    # every required operated proof, including the exact schema and worker
    # receipts. The two live eval collectors emit generated_at (not a
    # reviewer-created verified_at). Compare original UTC instants, not text.
    release_proofs = (ci, golden, rollback, final_readbacks,
                      cancellation, paused_schedule, owner_isolation, schema, worker)
    timestamps = [
        timestamp(row.get("verified_at")) if isinstance(row, dict) else None
        for row in release_proofs
    ]
    timestamps.extend(
        timestamp(row.get("generated_at")) if isinstance(row, dict) else None
        for row in (model, quality)
    )
    outer_stamp = timestamp(approval.get("verified_at"))
    if outer_stamp is None or any(stamp is None for stamp in timestamps):
        return False
    minimum_signoff_at = max(timestamps)
    if staging_verified_at is not None:
        minimum_signoff_at = max(minimum_signoff_at, staging_verified_at)
    if capacity is not None:
        capacity_at = timestamp(capacity.get("generated_at")) if isinstance(capacity, dict) else None
        if capacity_at is None:
            return False
        minimum_signoff_at = max(minimum_signoff_at, capacity_at)
    if sli_evidence is not None:
        sli_at = timestamp(sli_evidence.get("verified_at")) if isinstance(sli_evidence, dict) else None
        if sli_at is None:
            return False
        minimum_signoff_at = max(minimum_signoff_at, sli_at)
    receipt_refs: set[str] = set()
    for role, identity in (("founder", founder_id), ("owner_c", owner_id)):
        receipt = approval.get(role + "_decision")
        if not proof_ok(receipt, release, revision, digest):
            return False
        reference = receipt.get("evidence_ref")
        signoff_at = timestamp(receipt.get("verified_at"))
        if (reviewer_identity(receipt.get("signer_id")) != identity
                or receipt.get("decision") != "approve_controlled_pilot"
                or receipt.get("qualification_evidence_sha256") != qualification_evidence_digest
                or type(receipt.get("max_users")) is not int
                or receipt["max_users"] != cohort_limit
                or pilot_authorization_terms(receipt, rollout, now=now) != terms
                or receipt.get("rollback_owner") != rollback_owner
                or not isinstance(reference, str)
                or not reference.startswith("sha256:")
                or DIGEST.fullmatch(reference[len("sha256:"):]) is None
                or reference in receipt_refs
                or signoff_at is None
                or signoff_at < minimum_signoff_at
                or signoff_at > outer_stamp):
            return False
        receipt_refs.add(reference)
    return True


def canonical_live_suite_complete(report: object, kind: str) -> bool:
    """Require the checked-in suite, not merely internally consistent scores.

    The canonical cohort gate still verifies original measured outcomes and
    thresholds; this binds their claimed inventory and rubric to the exact
    release checkout. Neither check can authenticate a real provider run.
    """
    if not isinstance(report, dict) or kind not in {"model", "quality"}:
        return False
    planner = kind == "model"
    expected_mode = "live-runtime-v3" if planner else "live"
    if report.get("mode") != expected_mode:
        return False
    fixture = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / (
        "agent_eval_cases.jsonl" if planner else "coworker_quality_eval_cases.jsonl"
    )
    try:
        raw, _ = _read_evidence_bytes(fixture)
        if report.get("fixture_sha256") != hashlib.sha256(raw).hexdigest():
            return False
        cases = [strict_json_loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]
        if not cases:
            return False
        by_id = {case["id"]: case for case in cases}
        if len(by_id) != len(cases):
            return False
        count = len(cases)
        rows = report.get("results")
        if (type(report.get("cases")) is not int or report["cases"] != count
                or type(report.get("evaluated_cases")) is not int or report["evaluated_cases"] != count
                or not isinstance(rows, list) or len(rows) != count):
            return False
        seen = set()
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("id"), str):
                return False
            case_id = row["id"]
            if case_id in seen or case_id not in by_id:
                return False
            seen.add(case_id)
            case = by_id[case_id]
            if row.get("language") != case["language"]:
                return False
            if planner:
                if (row.get("expected") != case.get("expected_live_tools", case["expected_tools"])
                        or row.get("expected_initial_decisions") != sorted(case.get("expected_initial_decisions", []))):
                    return False
            elif (row.get("skill_id") != case["skill_id"]
                    or row.get("task_type") != case["expected_task_type"]
                    or type(row.get("facts_total")) is not int
                    or row["facts_total"] != len(case["required_terms"])):
                return False
        return seen == set(by_id)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def day8_measured_freeze_ok(
    evidence: object, first_run: object, release: str, revision: str, rollout_hash: str,
) -> bool:
    """Recompute the paired development decision, never trust a claimed PASS.

    Independent operator custody remains necessary: the receipt must certify
    that the selected measured configuration was the exact frozen candidate.
    The development corpus revision is not the executable release revision.
    """
    if not proof_ok(evidence, release, revision, rollout_hash) or not isinstance(first_run, dict):
        return False
    if (set(evidence) != {
                "schema_version", "release_id", "source_revision", "rollout_manifest_sha256",
                "status", "evidence_ref", "verified_at", "candidate_identity_sha256",
                "day9_manifest_sha256", "candidate_configuration_verified",
                "freeze_sha256", "selected_profile", "baseline", "candidate",
            }
            or type(evidence.get("schema_version")) is not int or evidence["schema_version"] != 1
            or evidence.get("candidate_configuration_verified") is not True
            or not isinstance(first_run.get("candidate_identity"), dict)
            or not isinstance(first_run.get("manifest_sha256"), str)
            or not DIGEST.fullmatch(first_run["manifest_sha256"])
            or evidence.get("day9_manifest_sha256") != first_run["manifest_sha256"]
            or not isinstance(evidence.get("baseline"), dict)
            or not isinstance(evidence.get("candidate"), dict)):
        return False
    verified_at = timestamp(evidence.get("verified_at"))
    started_at = timestamp(first_run.get("run_started_at"))
    if verified_at is None or started_at is None or verified_at >= started_at:
        return False
    # The approved Day 8 selection includes an explicit paired execution
    # ceiling. A different Day 9 budget is a different qualification setup.
    limit = first_run.get("time_limit_seconds")
    if (type(limit) is not int or any(
            not isinstance(arm.get("configuration"), dict)
            or arm["configuration"].get("time_limit_seconds") != limit
            for arm in (evidence["baseline"], evidence["candidate"]))):
        return False
    identity = first_run["candidate_identity"]
    try:
        if evidence.get("candidate_identity_sha256") != canonical_sha256(identity):
            return False
        # Use the existing comparison and pinned development-only loader;
        # never load protected D inputs or run any provider.
        from scripts.core_agent_observability import compare_day8_development
        from scripts.pilot_workflow_eval import load_suite

        result = compare_day8_development(
            evidence["baseline"], evidence["candidate"], load_suite(development_only=True),
        )
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        return False
    frozen = result.get("freeze")
    if (result.get("status") != "FROZEN_FOR_DAY9" or result.get("blockers") != []
            or not isinstance(frozen, dict)
            or evidence.get("freeze_sha256") != frozen.get("freeze_sha256")
            or evidence.get("selected_profile") != result.get("selected_least_cost_qualified_profile")):
        return False
    # The comparator now preserves every original execution interval. A
    # correctly recomputed digest still cannot show the review covered a
    # first attempt or retry that had not finished when it was signed.
    # The comparator has already validated all rows and both retry lists.
    for arm in (evidence["baseline"], evidence["candidate"]):
        for attempt in (*arm["results"], *arm["reruns"]):
            finished_at = timestamp(attempt.get("attempt_finished_at"))
            if finished_at is None or finished_at > verified_at:
                return False
    config = frozen["configuration"]
    return (config["provider"] == identity.get("provider_id")
            and config["model"] == identity.get("model_id"))




def pilot_capacity_ok(
    value: object, first_run: object, release: str, revision: str, rollout_hash: str,
    cohort_limit: object,
) -> bool:
    """Require a pre-pilot result bound to the preserved Day 9 candidate."""
    if (not bound(value, release, revision, rollout_hash)
            or not isinstance(first_run, dict)
            or not isinstance(first_run.get("candidate_identity"), dict)
            or value.get("decision") != "ELIGIBLE_FOR_PILOT_CAPACITY_REVIEW"
            or value.get("mode") != "pre_pilot_staging"
            or value.get("final_stage") != "pilot-preflight"
            or value.get("failures") != []
            or type(cohort_limit) is not int or not 5 <= cohort_limit <= 10
            or type(value.get("pilot_max_users")) is not int
            or value["pilot_max_users"] != cohort_limit
            or not isinstance(value.get("summary"), dict)
            or type(value.get("required_test_concurrency")) is not int
            or value["required_test_concurrency"] < 1
            or not ordered_times(value, "pilot_binding_verified_at", "generated_at")):
        return False
    hashes = value.get("artifact_sha256")
    if (not isinstance(hashes, dict) or set(hashes) != {
            "capacity_plan", "rollout_manifest", "candidate_manifest", "simulated_report",
            "live_report", "operator_status", "pilot_binding",
            "simulated_measurements", "live_measurements",
        }
            or any(not isinstance(h, str) or not DIGEST.fullmatch(h) for h in hashes.values())
            or hashes["rollout_manifest"] != rollout_hash
            or hashes["candidate_manifest"] != value.get("candidate_manifest_sha256")
            or hashes["candidate_manifest"] != first_run.get("manifest_sha256")):
        return False
    try:
        return value.get("candidate_identity_sha256") == canonical_sha256(first_run["candidate_identity"])
    except ValueError:
        return False


def recompute_pilot_capacity(
    args: argparse.Namespace, rollout: dict, rollout_digest: str,
) -> tuple[dict | None, str | None]:
    """Re-read original private inputs once and recompute the preserved report.

    The initial report's generation instant is the original freshness check,
    not a reason to relabel historical data as a fresh run. Current release
    identity and approval ordering are checked again in decide().
    """
    paths = (args.pilot_capacity, args.capacity_plan, args.capacity_manifest,
             args.capacity_binding, args.capacity_simulated_report,
             args.capacity_live_report, args.capacity_operator_status,
             args.capacity_simulated_measurements, args.capacity_live_measurements)
    if not all(path is not None for path in paths):
        return None, None
    from scripts.cohort_capacity_qualification import (
        CapacityQualificationError, load_json_with_sha, load_plan_with_sha,
        load_report_with_sha, qualify_frozen_pilot, reconcile_measurements, require_fresh,
    )
    original, report_digest = read_json_with_sha(args.pilot_capacity)
    assessed_at = timestamp(original.get("generated_at"))
    if assessed_at is None:
        raise ValueError("Pilot capacity report lacks a valid original generation timestamp")
    try:
        plan, plan_digest = load_plan_with_sha(args.capacity_plan)
        manifest, manifest_digest = load_json_with_sha(args.capacity_manifest, "pilot manifest")
        binding, binding_digest = load_json_with_sha(args.capacity_binding, "pilot binding")
        simulated, sim_digest = load_report_with_sha(args.capacity_simulated_report, "simulated", plan["release_id"])
        live, live_digest = load_report_with_sha(args.capacity_live_report, "live_provider", plan["release_id"])
        status, status_digest = load_json_with_sha(args.capacity_operator_status, "pilot operator status")
        # The original report must also be fresh for today's release decision;
        # an earlier valid capacity review does not renew its measurement window.
        current_time = datetime.now(timezone.utc)
        for measurement in (simulated, live):
            require_fresh(measurement, freshness_minutes=plan["freshness_minutes"], now=current_time)
        hashes = {
            "capacity_plan": plan_digest, "rollout_manifest": rollout_digest,
            "candidate_manifest": manifest_digest, "simulated_report": sim_digest,
            "live_report": live_digest, "operator_status": status_digest,
            "simulated_measurements": reconcile_measurements(
                args.capacity_simulated_measurements, simulated, now=assessed_at),
            "live_measurements": reconcile_measurements(
                args.capacity_live_measurements, live, now=assessed_at),
        }
        result = qualify_frozen_pilot(
            capacity_plan=plan, rollout=rollout, manifest=manifest, binding=binding,
            simulated=simulated, live=live, operator_status=status, artifact_sha256=hashes,
            now=assessed_at,
        )
        result["artifact_sha256"] = {**hashes, "pilot_binding": binding_digest}
        if canonical_sha256(result) != canonical_sha256(original):
            raise ValueError("Pilot capacity report differs from recomputed original evidence")
    except (CapacityQualificationError, OSError, ValueError, TypeError, KeyError, OverflowError):
        raise ValueError("Pilot capacity original evidence or recomputation is invalid") from None
    return result, report_digest



def recompute_sli_evidence(
    args: argparse.Namespace, rollout: dict, rollout_digest: str,
) -> tuple[dict | None, str | None]:
    """Reproduce the existing report from original, digest-bound private inputs."""
    paths = (args.sli_report, args.sli_input, args.sli_definition,
             args.sli_source_receipt, args.sli_candidate_manifest, args.sli_ingress_source,
             args.sli_admitted_source, args.sli_admitted_policy, args.sli_scheduled_source)
    if not any(path is not None for path in paths):
        return None, None
    if not all(path is not None for path in paths):
        raise ValueError("SLI evidence requires the report and all original source files")
    from scripts.core_agent_observability import bind_sli_provenance, summarize_sli_evidence

    try:
        original, report_digest = read_json_with_sha(args.sli_report)
        counts, input_digest = read_json_with_sha(args.sli_input)
        definition, definition_digest = read_json_with_sha(args.sli_definition)
        receipt, receipt_digest = read_json_with_sha(args.sli_source_receipt)
        candidate, candidate_digest = read_json_with_sha(args.sli_candidate_manifest)
        ingress, ingress_digest = read_json_with_sha(args.sli_ingress_source)
        admitted, admitted_digest = read_json_with_sha(args.sli_admitted_source)
        policy, policy_digest = read_json_with_sha(args.sli_admitted_policy)
        scheduled, scheduled_digest = read_json_with_sha(args.sli_scheduled_source)
        report = summarize_sli_evidence(counts)
        report["provenance"] = bind_sli_provenance(
            counts, rollout=rollout, definition=definition, receipt=receipt,
            rollout_sha256=rollout_digest, definition_sha256=definition_digest,
            source_receipt_sha256=receipt_digest, candidate_manifest=candidate,
            candidate_manifest_sha256=candidate_digest,
            request_observations=ingress, request_observations_sha256=ingress_digest,
            admitted_observations=admitted, admitted_observations_sha256=admitted_digest,
            admitted_policy=policy, admitted_policy_sha256=policy_digest,
            scheduled_observations=scheduled, scheduled_observations_sha256=scheduled_digest,
        )
        report["input_sha256"] = input_digest
        if canonical_sha256(report) != canonical_sha256(original):
            raise ValueError("SLI report differs from recomputed evidence")
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        raise ValueError("SLI original evidence or report recomputation is invalid") from None
    return {"report": report, "verified_at": receipt["verified_at"]}, report_digest


def reviewed_sli_ok(
    evidence: object, first_run: object, release: str, revision: str, rollout_hash: str,
) -> bool:
    """Require complete, correctly bound observations, not a 30-day success claim."""
    if (not isinstance(evidence, dict) or set(evidence) != {"report", "verified_at"}
            or not isinstance(first_run, dict)
            or not isinstance(first_run.get("candidate_identity"), dict)):
        return False
    report = evidence["report"]
    if (not isinstance(report, dict) or report.get("qualification") != "REPORT_ONLY"
            or report.get("revision") != revision or report.get("rollout_manifest_sha256") != rollout_hash
            or not all(isinstance(report.get(key), str) and DIGEST.fullmatch(report[key])
                       for key in ("input_sha256", "definition_sha256", "source_evidence_sha256"))):
        return False
    provenance = report.get("provenance")
    if (not isinstance(provenance, dict) or provenance.get("status") != "MATCHED_REVIEWED_RECEIPTS"
            or provenance.get("candidate_identity_status") != "MATCHED_FROZEN_CANDIDATE"
            or provenance.get("release_id") != release
            or not all(isinstance(provenance.get(field), str) and DIGEST.fullmatch(provenance[field])
                       for field in ("request_observations_sha256", "admitted_observations_sha256",
                                     "admitted_policy_sha256", "scheduled_observations_sha256"))
            or provenance.get("rollout_manifest_sha256") != rollout_hash
            or provenance.get("definition_sha256") != report["definition_sha256"]
            or provenance.get("source_receipt_sha256") != report["source_evidence_sha256"]
            or not isinstance(provenance.get("candidate_manifest_sha256"), str)
            or not DIGEST.fullmatch(provenance["candidate_manifest_sha256"])):
        return False
    try:
        if provenance.get("candidate_identity_sha256") != canonical_sha256(first_run["candidate_identity"]):
            return False
    except (TypeError, ValueError):
        return False
    start, end, verified = (timestamp(report.get("window_start")),
                            timestamp(report.get("window_end")), timestamp(evidence["verified_at"]))
    if start is None or end is None or verified is None or not start < end <= verified:
        return False
    availability = report.get("request_availability")
    routes = availability.get("by_route") if isinstance(availability, dict) else None
    deadlines = provenance.get("route_deadlines_ms")
    if not isinstance(routes, dict) or not routes or not isinstance(deadlines, dict) or set(routes) != set(deadlines):
        return False
    def complete(row, gap_key="missing_collection_intervals"):
        if (not isinstance(row, dict) or row.get("counts_reconciled") is not True
                or row.get("coverage_complete") is not True
                or type(row.get("unknown")) is not int or row["unknown"] != 0
                or type(row.get(gap_key)) is not int or row[gap_key] != 0):
            return False
        # Coverage may be complete for an empty or entirely excluded window,
        # but it has no measurable SLI. Require actual eligible observations
        # and the same numerator/denominator used by the source report.
        if (any(type(row.get(key)) is not int or row[key] < 0
                for key in ("eligible_good", "eligible_bad", "eligible"))
                or row["eligible"] == 0
                or row["eligible"] != row["eligible_good"] + row["eligible_bad"]
                or type(row.get("ratio")) not in (int, float)):
            return False
        from scripts.core_agent_observability import ratio
        return row["ratio"] == ratio(row["eligible_good"], row["eligible"])
    return (all(complete(row) for row in routes.values())
            and complete(availability.get("pooled"), "route_missing_interval_count_sum")
            and complete(report.get("admitted_run_completion"))
            and complete(report.get("scheduled_timeliness")))


def native_final_ci_ok(ci: object, release: str, revision: str, digest: str) -> bool:
    """Verify original native CI observations, not a self-asserted status map.

    This checks consistency of the retained readbacks. Authentication of the
    actual GitHub observations and independent native-rule controls remains
    the release operator's responsibility.
    """
    if not proof_ok(ci, release, revision, digest):
        return False
    reference = ci.get("workflow_run_url")
    requested = CI_RUN_URL.fullmatch(reference) if isinstance(reference, str) else None
    snapshot = ci.get("native_ci_observations")
    observed_hash = ci.get("native_ci_observations_sha256")
    if (requested is None or not isinstance(snapshot, dict)
            or set(snapshot) != {"branch", "workflow", "run", "jobs"}
            or not isinstance(observed_hash, str) or DIGEST.fullmatch(observed_hash) is None
            or ci.get("evidence_ref") != "sha256:" + observed_hash
            or ci.get("required_checks") != dict.fromkeys(REQUIRED_DAY9_CI, "success")):
        return False
    try:
        if canonical_sha256(snapshot) != observed_hash:
            return False
    except (TypeError, ValueError, OverflowError, RecursionError):
        return False
    branch, workflow, run, jobs = (snapshot[key] for key in ("branch", "workflow", "run", "jobs"))
    if (not isinstance(branch, dict) or set(branch) != {"name", "protected", "source_revision"}
            or branch["name"] != "main" or branch["protected"] is not True or branch["source_revision"] != revision
            or not isinstance(workflow, dict) or set(workflow) != {"id", "name", "path", "state"}
            or type(workflow["id"]) is not int or workflow["id"] < 1
            or workflow["name"] != "CI" or workflow["path"] != ".github/workflows/ci.yml"
            or workflow["state"] != "active"):
        return False
    run_fields = {"id", "run_attempt", "workflow_id", "name", "path", "head_sha", "head_branch",
                  "event", "status", "conclusion", "created_at", "run_started_at", "updated_at", "html_url",
                  "repository_id", "repository"}
    if (not isinstance(run, dict) or set(run) != run_fields
            or type(run["id"]) is not int or str(run["id"]) != requested.group(1)
            or type(run["run_attempt"]) is not int or run["run_attempt"] < 1
            or (requested.group(2) is not None and str(run["run_attempt"]) != requested.group(2))
            or type(run["workflow_id"]) is not int or run["workflow_id"] != workflow["id"]
            or run["name"] != workflow["name"] or run["path"] != workflow["path"]
            or run["head_sha"] != revision or run["head_branch"] != "main" or run["event"] != "push"
            or run["status"] != "completed" or run["conclusion"] != "success"
            or type(run["repository_id"]) is not int or run["repository_id"] != 1178653125
            or run["repository"] != "rumman52/Shuddho"
            or run["html_url"] != "https://github.com/rumman52/Shuddho/actions/runs/" + requested.group(1)):
        return False
    created, started, updated, verified, exercise_started = (
        timestamp(run["created_at"]), timestamp(run["run_started_at"]), timestamp(run["updated_at"]),
        timestamp(ci.get("verified_at")), timestamp(ci.get("exercise_started_at")),
    )
    if (None in (created, started, updated, verified, exercise_started)
            or not created <= started <= updated <= verified or started != exercise_started
            or not isinstance(jobs, list) or not 1 <= len(jobs) <= 100):
        return False
    fields = {"id", "run_id", "head_sha", "name", "status", "conclusion", "started_at", "completed_at"}
    seen_names, seen_ids, timing = set(), set(), {}
    for row in jobs:
        if (not isinstance(row, dict) or set(row) not in (fields, fields | {"run_attempt"})
                or type(row["id"]) is not int or row["id"] < 1 or row["id"] in seen_ids
                or not isinstance(row["name"], str) or not row["name"] or row["name"] in seen_names
                or type(row["run_id"]) is not int or row["run_id"] != run["id"] or row["head_sha"] != revision
                or ("run_attempt" in row and (type(row["run_attempt"]) is not int or row["run_attempt"] != run["run_attempt"]))
                or row["status"] != "completed"):
            return False
        name = row["name"]
        if name in REQUIRED_DAY9_CI:
            job_start, job_end = timestamp(row["started_at"]), timestamp(row["completed_at"])
            if (row["conclusion"] != "success" or job_start is None or job_end is None
                    or not started <= job_start <= job_end <= updated):
                return False
            timing[name] = (job_start, job_end)
        elif row["conclusion"] not in ("success", "skipped"):
            return False
        seen_names.add(name)
        seen_ids.add(row["id"])
    if set(timing) != REQUIRED_DAY9_CI:
        return False
    gate_start = timing["ci-merge-gate"][0]
    return all(end <= gate_start for name, (_, end) in timing.items() if name != "ci-merge-gate")


def native_release_governance_ok(ci: object, revision: str) -> bool:
    """Recompute strict native policy and match independent read-only observations.

    A green main-ci audit is not strict release policy. These private receipt
    claims must still be independently authenticated in GitHub; never perform
    a merge attempt to obtain evidence with this offline decision command.
    """
    from scripts.main_protection_audit import GovernanceAuditError, audit_legacy_receipt_governance
    from scripts.v01_native_protection_audit import REQUIRED_JOBS, _inventory_ids

    native = ci.get("native_governance") if isinstance(ci, dict) else None
    if (not isinstance(native, dict)
            or set(native) != {"schema_version", "policy", "repository", "source_revision",
                "rule_id", "reviewer_id", "developer_id", "independent_review", "evidence_ref",
                "policy_observed_at", "verified_at", "policy_snapshot", "policy_snapshot_sha256",
                "controls"}
            or type(native.get("schema_version")) is not int or native["schema_version"] != 1
            or native["policy"] != "release" or native["repository"] != "rumman52/Shuddho"
            or native["source_revision"] != revision
            or type(native["rule_id"]) is not int or native["rule_id"] < 1
            or native["independent_review"] is not True or not nonempty_text(native["evidence_ref"])):
        return False
    reviewer, developer = reviewer_identity(native["reviewer_id"]), reviewer_identity(native["developer_id"])
    capture_at, verified_at, ci_at = (
        timestamp(native["policy_observed_at"]), timestamp(native["verified_at"]), timestamp(ci.get("verified_at"))
    )
    if (reviewer is None or developer is None or reviewer == developer
            or None in (capture_at, verified_at, ci_at)
            or not capture_at <= verified_at <= ci_at):
        return False

    snapshot = native["policy_snapshot"]
    if not isinstance(snapshot, dict) or set(snapshot) != {"branch", "inventory", "details"}:
        return False
    try:
        if canonical_sha256(snapshot) != native["policy_snapshot_sha256"]:
            return False
        branch, inventory, details = snapshot["branch"], snapshot["inventory"], snapshot["details"]
        if (not isinstance(branch, dict) or not isinstance(branch.get("commit"), dict)
                or branch["commit"].get("sha") != revision
                or _inventory_ids(inventory) != _inventory_ids(details)):
            return False
        by_id = {item["id"]: item for item in details}
        for item in inventory:
            detail = by_id[item["id"]]
            if (item.get("target") not in ("branch", "tag", "push")
                    or item.get("enforcement") not in ("active", "disabled", "evaluate")
                    or any(key in item and item[key] != detail.get(key)
                           for key in ("target", "enforcement", "source", "source_type"))):
                return False
        if audit_legacy_receipt_governance(branch, details, repository=native["repository"]) != native["rule_id"]:
            return False
    except (GovernanceAuditError, ValueError, TypeError, OverflowError):
        return False

    controls = native["controls"]
    expected = {"eligible", "required_check_blocked", "review_blocked", "thread_blocked"}
    fields = {"kind", "repository", "base_ref", "base_sha", "pr_number", "head_sha",
              "policy_snapshot_sha256", "checks", "checks_head_sha", "workflow_run_url",
              "current_head_reviewed", "conversations_resolved",
              "merge_state", "read_only", "merge_attempted", "observed_at", "evidence_ref"}
    if not isinstance(controls, list) or len(controls) != len(expected):
        return False
    seen_kinds, seen_heads, seen_refs = set(), set(), set()
    # An Actions run retains its original commit across retry attempts and
    # canonical URL aliases. A claimed run cannot certify contradictory heads.
    ci_url = ci.get("workflow_run_url")
    main_run = CI_RUN_URL.fullmatch(ci_url) if isinstance(ci_url, str) else None
    run_heads = {main_run.group(1): revision} if main_run else {}
    for row in controls:
        if not isinstance(row, dict) or set(row) != fields:
            return False
        kind, head, checks, ref = row["kind"], row["head_sha"], row["checks"], row["evidence_ref"]
        observed = timestamp(row["observed_at"])
        if (not isinstance(kind, str) or kind not in expected or kind in seen_kinds
                or row["repository"] != native["repository"] or row["base_ref"] != "main"
                or row["base_sha"] != revision or type(row["pr_number"]) is not int
                or row["pr_number"] < 1 or not isinstance(head, str) or not SHA.fullmatch(head)
                or (row["pr_number"], head) in seen_heads
                or row["checks_head_sha"] != head
                or not isinstance(row["workflow_run_url"], str)
                or CI_RUN_URL.fullmatch(row["workflow_run_url"]) is None
                or row["policy_snapshot_sha256"] != native["policy_snapshot_sha256"]
                or row["read_only"] is not True or row["merge_attempted"] is not False
                or not nonempty_text(ref) or ref in seen_refs or observed is None
                or not capture_at <= observed <= verified_at
                or not isinstance(checks, dict) or set(checks) != REQUIRED_JOBS
                or any(x not in ("success", "pending", "failure", "cancelled", "skipped", "timed_out")
                       for x in checks.values())
                or type(row["current_head_reviewed"]) is not bool
                or type(row["conversations_resolved"]) is not bool):
            return False
        checks_ok = all(value == "success" for value in checks.values())
        if (checks_ok != (kind != "required_check_blocked")
                or row["current_head_reviewed"] != (kind != "review_blocked")
                or row["conversations_resolved"] != (kind != "thread_blocked")
                or row["merge_state"] != ("eligible" if kind == "eligible" else "blocked")):
            return False
        run_id = CI_RUN_URL.fullmatch(row["workflow_run_url"]).group(1)
        if run_heads.setdefault(run_id, head) != head:
            return False
        seen_kinds.add(kind)
        seen_heads.add((row["pr_number"], head))
        seen_refs.add(ref)
    return seen_kinds == expected


def decide(rollout: dict, rollout_hash: str, *, revision: str, artifacts: dict[str, dict | None]) -> dict:
    """Use the canonical cohort gate unchanged; add stricter Day-10 exact-release proofs."""
    release = rollout.get("release_id")
    blockers: list[str] = []
    if not isinstance(release, str) or not release.strip() or not SHA.fullmatch(revision) or not DIGEST.fullmatch(rollout_hash):
        return {"decision": "SOURCE_ONLY", "canonical_decision": "NO-GO", "blockers": ["invalid_release_identity"]}
    def need(name: str, ok: bool) -> None:
        if not ok:
            blockers.append(name)

    cohort = rollout.get("cohort")
    cohort_limit = cohort.get("max_users") if isinstance(cohort, dict) else None
    need("pilot_cohort_5_to_10", type(cohort_limit) is int and 5 <= cohort_limit <= 10)
    api = artifacts.get("api")
    capabilities = rollout.get("capabilities")
    reviewed_skills = api.get("reviewed_skills") if isinstance(api, dict) else None
    skill_readback_ok = reviewed_skills_manifest_ok(reviewed_skills)
    need("api_runtime_manifest_v2_exact_sha_and_flags", (
        isinstance(api, dict) and api.get("schema_version") == 2
        and api.get("source_revision") == revision
        and isinstance(api.get("build_digest"), str)
        and BUILD_DIGEST.fullmatch(api["build_digest"]) is not None
        and api.get("environment") == rollout.get("environment")
        # Check all 43 frozen authority flags and the additional API-only
        # UI-derived field. Any unreviewed keys or unexpected drift fail closed.
        and api_runtime_capabilities_match_rollout(api.get("capabilities"), capabilities)
        and pilot_canonical_only_capabilities_disabled(api.get("canonical_only_capabilities"))
        and skill_readback_ok
        and api.get("action_providers") == rollout.get("action_providers", [])
        and isinstance(api.get("cohort"), dict)
        and api["cohort"].get("enforced") is True
        and type(api["cohort"].get("max_users")) is int
        and api["cohort"]["max_users"] == cohort_limit
        and type(api["cohort"].get("configured_members")) is int
        and 0 <= api["cohort"]["configured_members"] <= cohort_limit
    ))
    schema = artifacts.get("schema")
    need("database_schema_api_worker_exact", proof_ok(schema, release, revision, rollout_hash)
         and schema.get("migration_revision") == EXPECTED_SCHEMA_REVISION
         and schema.get("api_revision") == schema["migration_revision"]
         and schema.get("worker_revision") == schema["migration_revision"])
    worker = artifacts.get("worker")
    need("worker_exact_sha_and_deployment_receipt", proof_ok(worker, release, revision, rollout_hash)
         and isinstance(worker.get("deployment_reference"), str) and bool(worker["deployment_reference"].strip())
         and worker.get("schema_version") == 2
         and worker.get("environment") == rollout.get("environment")
         and isinstance(worker.get("build_digest"), str)
         and BUILD_DIGEST.fullmatch(worker["build_digest"]) is not None
         and isinstance(worker.get("capabilities"), dict)
         and set(worker["capabilities"]) == RUNTIME_CAPABILITY_KEYS
         and all(type(enabled) is bool for enabled in worker["capabilities"].values())
         and worker["capabilities"] == capabilities
         and pilot_canonical_only_capabilities_disabled(worker.get("canonical_only_capabilities"))
         and worker.get("action_providers") == rollout.get("action_providers", []))
    ci = artifacts.get("ci")
    ci_qualified = native_final_ci_ok(ci, release, revision, rollout_hash)
    need("final_head_ci", ci_qualified)
    native_governance_qualified = native_release_governance_ok(ci, revision)
    need("strict_native_release_governance", native_governance_qualified)
    for key in PROOFS:
        need("operated_" + key, operated_proof_ok(key, artifacts.get(key), release, revision, rollout_hash))
    golden = artifacts.get("golden")
    need("final_sha_integrated_golden", golden_ok(golden, release, revision, rollout_hash))
    model = artifacts.get("model")
    need("final_golden_provider_matches_live_gates", golden_ok(golden, release, revision, rollout_hash)
         and isinstance(model, dict) and isinstance(model.get("provider_model"), str)
         and golden.get("provider_model") == model["provider_model"])
    first_run = artifacts.get("day9_first_run")
    capacity = artifacts.get("pilot_capacity")
    capacity_qualified = pilot_capacity_ok(capacity, first_run, release, revision, rollout_hash, cohort_limit)
    need("measured_pre_pilot_capacity", capacity_qualified)
    sli = artifacts.get("sli_evidence")
    sli_qualified = reviewed_sli_ok(sli, first_run, release, revision, rollout_hash)
    need("reviewed_candidate_sli_evidence", sli_qualified)
    day8 = artifacts.get("day8_development")
    day8_qualified = day8_measured_freeze_ok(day8, first_run, release, revision, rollout_hash)
    need("day8_measured_profile_frozen_for_candidate", day8_qualified)
    need("day9_original_evidence_gate", day9_original_evidence_gate_ok(first_run, artifacts.get("holdout")))
    final_readbacks = artifacts.get("final_runtime_readbacks")
    need("final_runtime_matches_frozen_day9_identity", final_runtime_matches_frozen_day9(
        first_run, final_readbacks, api, worker, schema, model, artifacts.get("quality"),
        capabilities, release, revision, rollout_hash,
    ))
    editor_qualified = reviewed_editor_readback_ok(
        first_run, final_readbacks, api, rollout, release, revision, rollout_hash,
    )
    need("final_editor_matches_frozen_candidate", editor_qualified)
    need("preserved_day9_first_run", first_run_matches_holdout(
        first_run, artifacts.get("holdout"), release, revision, rollout_hash,
    ))
    need("separate_final_rerun", separate_final_rerun_ok(
        golden, first_run, release, revision, rollout_hash,
    ))
    need("independent_day9_holdout_36_of_40", holdout_ok(artifacts.get("holdout"), release, revision, rollout_hash))
    recovery = artifacts.get("recovery")
    # The Day 9 first-run report embeds this exact recovery artifact before
    # exporting the separate Day 10 file. Require that same original evidence,
    # not a replacement independently prepared after the qualification run.
    recovery_qualified = (
        isinstance(first_run, dict)
        and timestamp(first_run.get("run_started_at")) is not None
        and timestamp(first_run.get("generated_at")) is not None
        and isinstance(first_run.get("day10_recovery"), dict)
        and first_run["day10_recovery"] == recovery
        and recovery_ok(
            recovery, release, revision, rollout_hash,
            manifest_sha256=first_run.get("manifest_sha256", ""),
            run_started_at=first_run["run_started_at"],
            report_generated_at=first_run.get("generated_at", ""),
            candidate_manifest=first_run,
        )
    )
    need("twenty_operated_recovery_scenarios", recovery_qualified)
    staging_verified_at = canonical_staging_verified_at(
        artifacts.get("staging"), rollout, release, revision, rollout_hash,
        artifact_quality=artifacts.get("artifact_quality"),
    )
    need("canonical_staging_receipts_bound_to_release", staging_verified_at is not None)
    canonical = {"decision": "NO-GO"}
    if all(artifacts.get(k) is not None for k in ("staging", "quality", "model")):
        try:
            canonical = evaluate_release(
                artifacts["staging"], rollout, max_cohort_users=10,
                quality_evidence=artifacts["quality"], model_evidence=artifacts["model"],
                artifact_quality_evidence=artifacts.get("artifact_quality"),
                rollout_sha256=rollout_hash,
            )
        except (ValueError, TypeError, KeyError) as exc:
            blockers.append("canonical_gate_invalid_input:" + type(exc).__name__)
    if canonical.get("decision") != "GO_CONTROLLED_COHORT":
        blockers.append("canonical_GO_CONTROLLED_COHORT")
    for key in ("model", "quality"):
        item = artifacts.get(key)
        need(key + "_canonical_live_suite", canonical_live_suite_complete(item, key))
        need(key + "_exact_sha_and_provider", bound(item, release, revision, rollout_hash)
             and isinstance(item.get("provider_model"), str) and bool(item["provider_model"].strip())
             and isinstance(artifacts.get("model"), dict) and item.get("provider_model") == artifacts["model"].get("provider_model"))
    # A shared summary receipt cannot substitute for two independent,
    # dated decisions; release authority still requires human authentication.
    approval = artifacts.get("approval")
    approval_evidence_digest = qualification_evidence_sha256(artifacts, release, revision, rollout_hash)
    approved = separate_pilot_authorization_ok(
        approval, artifacts.get("rollback"), ci, golden,
        release, revision, rollout_hash, cohort_limit,
        rollout=rollout, final_readbacks=final_readbacks,
        cancellation=artifacts.get("cancellation"),
        paused_schedule=artifacts.get("paused_schedule"),
        owner_isolation=artifacts.get("owner_isolation"),
        schema=schema, worker=worker, model=model, quality=artifacts.get("quality"),
        qualification_evidence_digest=approval_evidence_digest,
        capacity=capacity if capacity_qualified else None,
        sli_evidence=sli if sli_qualified else None,
        staging_verified_at=staging_verified_at,
    )
    if not approved:
        blockers.append("separate_founder_and_C_pilot_authorization")
    blockers = sorted(set(blockers))
    return {
        "schema_version": 1,
        "release_id": release,
        "source_revision": revision,
        "rollout_manifest_sha256": rollout_hash,
        "reviewed_skills_sha256": canonical_sha256(reviewed_skills) if skill_readback_ok else None,
        "scorecard": {
            "qualification_evidence_sha256": approval_evidence_digest,
            "native_governance_sha256": canonical_sha256(ci["native_governance"]) if native_governance_qualified else None,
            "native_ci_observations_sha256": ci["native_ci_observations_sha256"] if ci_qualified else None,
            "editor_readback_sha256": canonical_sha256(final_readbacks["editor_readback"]) if editor_qualified else None,
            "sli_observations": sli["report"] if sli_qualified else None,
            "sli_request_observations_sha256": (
                sli["report"]["provenance"]["request_observations_sha256"] if sli_qualified else None),
            "sli_admitted_observations_sha256": (
                sli["report"]["provenance"]["admitted_observations_sha256"] if sli_qualified else None),
            "sli_admitted_policy_sha256": (
                sli["report"]["provenance"]["admitted_policy_sha256"] if sli_qualified else None),
            "sli_scheduled_observations_sha256": (
                sli["report"]["provenance"]["scheduled_observations_sha256"] if sli_qualified else None),
            "pre_pilot_capacity": ({
                "decision": capacity["decision"], "generated_at": capacity["generated_at"],
                "required_test_concurrency": capacity["required_test_concurrency"],
                "summary": capacity["summary"],
            } if capacity_qualified else None),
            "capacity_simulated_measurements_sha256": (
                capacity["artifact_sha256"]["simulated_measurements"] if capacity_qualified else None),
            "capacity_live_measurements_sha256": (
                capacity["artifact_sha256"]["live_measurements"] if capacity_qualified else None),
            "day8_selected_profile": day8["selected_profile"] if day8_qualified else None,
            "day8_freeze_sha256": day8["freeze_sha256"] if day8_qualified else None,
            "day9_first_run_scores": first_run.get("scores") if isinstance(first_run, dict) else None,
            "day9_first_run_run_id": first_run.get("run_id") if isinstance(first_run, dict) else None,
            "final_golden_run_id": golden.get("run_id") if isinstance(golden, dict) else None,
            "heldout_human_accepted": sum(bool(c.get("accepted")) for c in artifacts["holdout"]["cases"]) if holdout_ok(artifacts.get("holdout"), release, revision, rollout_hash) else None,
            "recovery_passed": 20 if recovery_qualified else None,
        },
        "canonical_decision": canonical.get("decision"),
        "decision": ("READY_FOR_OWNER_CONTROLLED_PILOT" if not blockers else
                     "STAGING_ONLY" if blockers == ["separate_founder_and_C_pilot_authorization"] else "SOURCE_ONLY"),
        "pilot_activated": False,
        "pilot_authorization_claim": ({
            "scope_sha256": approval["scope_sha256"],
            "max_spend_microusd": approval["max_spend_microusd"],
            "expires_at": approval["expires_at"],
        } if approved else None),
        "blockers": blockers,
        "known_limitations": ["Receipt files are not independently authenticated by this CLI.",
                              "No production or pilot traffic is switched by this CLI."],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rollout", type=Path, required=True)
    parser.add_argument("--source-revision", required=True)
    for name in ("api", "worker", "schema", "ci", *PROOFS, "golden", "day8_development", "day9_first_run", "final_runtime_readbacks", "holdout", "recovery",
                 "staging", "quality", "model", "artifact_quality", "approval"):
        parser.add_argument("--" + name.replace("_", "-"), type=Path)
    for name in ("pilot_capacity", "capacity_plan", "capacity_manifest", "capacity_binding",
                 "capacity_simulated_report", "capacity_live_report", "capacity_operator_status",
                 "capacity_simulated_measurements", "capacity_live_measurements"):
        parser.add_argument("--" + name.replace("_", "-"), type=Path)
    for name in ("sli_report", "sli_input", "sli_definition", "sli_source_receipt", "sli_candidate_manifest",
                 "sli_ingress_source", "sli_admitted_source", "sli_admitted_policy", "sli_scheduled_source"):
        parser.add_argument("--" + name.replace("_", "-"), type=Path)
    for name in ("pause_day7", "pause_day8", "pause_original"):
        parser.add_argument("--" + name.replace("_", "-"), type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    capacity_digest = None
    sli_digest = None
    day8_digest = None
    day9_digest = None
    final_readbacks_digest = None
    try:
        rollout, rollout_digest = read_json_with_sha(args.rollout)
        artifacts = {}
        for name in ("api", "worker", "schema", "ci", *PROOFS, "golden", "day8_development",
                     "day9_first_run", "final_runtime_readbacks", "holdout", "recovery", "staging", "quality",
                     "model", "artifact_quality", "approval"):
            value, digest = read_json_with_sha(getattr(args, name))
            artifacts[name] = value
            if name == "day8_development":
                day8_digest = digest
            elif name == "day9_first_run":
                day9_digest = digest
            elif name == "final_runtime_readbacks":
                final_readbacks_digest = digest
        artifacts["paused_schedule"] = recompute_paused_schedule(
            args, artifacts["paused_schedule"], artifacts["day9_first_run"],
            release=rollout.get("release_id"), revision=args.source_revision, digest=rollout_digest,
        )
        artifacts["pilot_capacity"], capacity_digest = recompute_pilot_capacity(args, rollout, rollout_digest)
        artifacts["sli_evidence"], sli_digest = recompute_sli_evidence(args, rollout, rollout_digest)
        result = decide(rollout, rollout_digest, revision=args.source_revision, artifacts=artifacts)
    except (OSError, ValueError) as exc:
        result = {"decision": "SOURCE_ONLY", "canonical_decision": "NO-GO", "pilot_activated": False,
                  "blockers": [str(exc)]}
    if sli_digest is not None and "scorecard" in result:
        result["scorecard"]["sli_report_artifact_sha256"] = sli_digest
    if capacity_digest is not None and "scorecard" in result:
        result["scorecard"]["pilot_capacity_artifact_sha256"] = capacity_digest
    if day8_digest is not None and "scorecard" in result:
        result["scorecard"]["day8_development_artifact_sha256"] = day8_digest
    if day9_digest is not None and "scorecard" in result:
        result["scorecard"]["day9_first_run_artifact_sha256"] = day9_digest
    if final_readbacks_digest is not None and "scorecard" in result:
        result["scorecard"]["final_runtime_readbacks_artifact_sha256"] = final_readbacks_digest
    encoded = json.dumps(result, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n"
    if args.output:
        try:
            # A second decision needs a new lineage/path, never a rewrite.
            immutable_write(args.output, result)
        except (OSError, ValueError) as exc:
            print(json.dumps({
                "decision": "SOURCE_ONLY", "canonical_decision": "NO-GO",
                "pilot_activated": False,
                "blockers": ["decision_artifact_write_failed:" + type(exc).__name__],
            }), file=sys.stderr)
            return 2
    print(encoded, end="")
    return 0 if result["decision"] == "READY_FOR_OWNER_CONTROLLED_PILOT" else 1


if __name__ == "__main__":
    raise SystemExit(main())
