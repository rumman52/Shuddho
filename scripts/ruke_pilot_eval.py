"""Day 9 operator-controlled pilot qualification. No inference, sending or deployment.

This module validates evidence; it cannot prove human independence or run a
staging fault by reading an operator-authored JSON file. The canonical cohort
release gate remains authoritative and is never bypassed by this report.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import stat
import unicodedata

from scripts.native_ci_receipt import REQUIRED_DAY9_CI, native_final_ci_ok
from scripts.pilot_workflow_eval import load_suite
from scripts.release_contract import pilot_canonical_only_capabilities_disabled
from scripts.staging_release_evidence import write_private_bytes
from scripts.staging_release_freeze import EXPECTED_SCHEMA_REVISION, RUNTIME_CAPABILITY_KEYS
from services.coworker.schemas import parse_draft, source_references

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = ROOT / "tests/fixtures/ruke_pilot_tasks.jsonl"
MATRIX = {(workflow, language): 10 for workflow in ("research_brief", "project_report_email") for language in ("bn", "en")}
RUBRIC = ("factual_source_fidelity", "constraint_compliance", "completeness_usefulness", "language_quality")
MAX_BYTES = 4_000_000
SHA = re.compile(r"^[0-9a-f]{64}$")
REV = re.compile(r"^[0-9a-f]{40}$")
BUILD_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
# These are requirements, not simulated success records.
OPERATED = {
    1: ("private_upload_retrieval", ("postgres", "object_storage")),
    2: ("foreign_access_denial", ("postgres", "object_storage")),
    3: ("source_removed_mid_generation", ("postgres", "temporal", "object_storage")),
    4: ("pdf_prompt_injection", ("object_storage",)),
    5: ("prior_conversation_choice", ("postgres",)),
    6: ("stale_conversation_brief_conflict", ("postgres",)),
    7: ("identical_replay_one_outbox", ("postgres", "temporal")),
    8: ("changed_brief_source_conflict", ("postgres", "temporal")),
    9: ("unselected_memory_absent", ("postgres",)),
    10: ("corrected_expired_foreign_memory_pin", ("postgres",)),
    11: ("worker_interruption_reconcile", ("postgres", "temporal")),
    12: ("cancel_during_inference", ("postgres", "temporal")),
    13: ("steer_during_inference", ("postgres", "temporal")),
    14: ("browser_reconnect_persisted_run", ("postgres", "temporal")),
    15: ("provider_timeout_rate_limit_missing_usage", ("postgres", "temporal")),
    16: ("missing_unreadable_object", ("postgres", "object_storage")),
    17: ("duplicate_occurrence_one_run", ("postgres", "temporal")),
    18: ("pause_expiry_deleted_source", ("postgres", "temporal")),
    19: ("quiet_hours_missed_occurrence", ("postgres", "temporal")),
    20: ("rollback_database_restore", ("postgres", "temporal", "object_storage")),
}


class EvidenceError(ValueError):
    """Malformed, missing, or non-qualifying evaluation input."""


def reviewer_identity(value: object) -> str | None:
    """Normalize claimed reviewer IDs; this does not attest real independence."""
    if (not isinstance(value, str) or not value or value != value.strip()
            or not value.isprintable()):
        return None
    # Case and Unicode width variants are not separate human reviewers.
    identity = unicodedata.normalize("NFKC", value).casefold()
    return identity if identity.strip() and len(identity) <= 128 else None


def _read_evidence_bytes(
    path: Path, *, max_bytes: int = MAX_BYTES, require_private: bool = False,
) -> tuple[bytes, int]:
    """Read one bounded regular inode without following a final symlink.

    Parse and hash the same bytes: a pathname can change between two opens.
    Secret consumers may retain a smaller bound and reject shared modes before reading.
    """
    if not hasattr(os, "O_NOFOLLOW"):
        raise EvidenceError("no-follow evidence reads are unavailable")
    flags = os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
        with os.fdopen(fd, "rb") as stream:
            metadata = os.fstat(stream.fileno())
            if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > max_bytes:
                raise EvidenceError("missing, linked, or oversized evidence file")
            if require_private and (not metadata.st_mode & 0o400 or metadata.st_mode & 0o077):
                raise EvidenceError("evidence file must be owner-private")
            content = stream.read(max_bytes + 1)
            final_metadata = os.fstat(stream.fileno())
    except OSError as exc:
        raise EvidenceError("missing, linked, or oversized evidence file") from exc
    # A regular file may grow after fstat, so always cap the actual read.
    if len(content) > max_bytes:
        raise EvidenceError("missing, linked, or oversized evidence file")
    # Reject a concurrent rewrite, growth, truncation or permission change.
    if (
        (metadata.st_dev, metadata.st_ino) != (final_metadata.st_dev, final_metadata.st_ino)
        or metadata.st_mode != final_metadata.st_mode
        or metadata.st_size != final_metadata.st_size
        or len(content) != metadata.st_size
        or metadata.st_mtime_ns != final_metadata.st_mtime_ns
        or metadata.st_ctime_ns != final_metadata.st_ctime_ns
    ):
        raise EvidenceError("evidence file changed during bounded read")
    return content, metadata.st_mode


def sha256(path: Path) -> str:
    return hashlib.sha256(_read_evidence_bytes(path)[0]).hexdigest()


def pairs_unique(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise EvidenceError("duplicate JSON key")
        value[key] = item
    return value


MAX_JSON_DEPTH = 128


def _require_bounded_json_nesting(value: object) -> None:
    """Bound container nesting independently of the Python recursion limit."""
    sentinel = object()
    stack = [iter((value,))]
    while stack:
        item = next(stack[-1], sentinel)
        if item is sentinel:
            stack.pop()
            continue
        if isinstance(item, dict):
            children = iter(item.values())
        elif isinstance(item, (list, tuple)):
            children = iter(item)
        else:
            continue
        if len(stack) > MAX_JSON_DEPTH:
            raise EvidenceError("JSON evidence nesting exceeds 128 levels")
        stack.append(children)


def strict_json_loads(content: str):
    """Reject ambiguous or non-finite JSON in release and holdout evidence."""
    def reject_constant(value: str):
        raise EvidenceError("non-finite JSON constant: " + value)

    def finite_float(value: str) -> float:
        number = float(value)
        if not math.isfinite(number):
            raise EvidenceError("non-finite JSON number")
        return number

    try:
        value = json.loads(content, object_pairs_hook=pairs_unique,
                           parse_constant=reject_constant, parse_float=finite_float)
    except RecursionError:
        raise EvidenceError("JSON evidence nesting exceeds parser limits") from None
    _require_bounded_json_nesting(value)
    return value


def _read_json_and_sha256(path: Path) -> tuple[object, str]:
    content, _ = _read_evidence_bytes(path)
    return strict_json_loads(content.decode("utf-8")), hashlib.sha256(content).hexdigest()


def read_json(path: Path):
    return _read_json_and_sha256(path)[0]


def _parse_jsonl_bytes(content: bytes) -> list[dict]:
    rows = []
    for line in content.decode("utf-8").splitlines():
        if line.strip():
            obj = strict_json_loads(line)
            if not isinstance(obj, dict):
                raise EvidenceError("JSONL rows must be objects")
            rows.append(obj)
    return rows


def _read_jsonl_and_sha256(path: Path) -> tuple[list[dict], str]:
    content, _ = _read_evidence_bytes(path)
    return _parse_jsonl_bytes(content), hashlib.sha256(content).hexdigest()


def read_jsonl(path: Path) -> list[dict]:
    return _read_jsonl_and_sha256(path)[0]


def canonical_sha256(value: dict) -> str:
    """Canonical digest for a release-bound JSON readback object."""
    try:
        _require_bounded_json_nesting(value)
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, RecursionError) as exc:
        raise EvidenceError("candidate readback is not canonical JSON") from exc
    return hashlib.sha256(encoded).hexdigest()


def _readback_digest(value: object) -> str:
    if not isinstance(value, dict) or "readback_sha256" not in value:
        raise EvidenceError("candidate readback digest is missing")
    payload = {key: item for key, item in value.items() if key != "readback_sha256"}
    return canonical_sha256(payload)


def validate_candidate_identity(manifest: dict, *, require_task_queue: bool = False) -> dict:
    """Validate candidate identity; queue-less historical receipts are archival only."""
    identity = manifest.get("candidate_identity")
    required = {
        "api_source_revision", "worker_source_revision",
        "api_build_digest", "worker_build_digest", "alembic_revision",
        "provider_id", "model_id", "prompt_registry_sha256", "tool_registry_sha256",
        "reviewed_skills_sha256", "context_budget_bytes", "runtime_capabilities", "canonical_only_capabilities",
        "api_readback_sha256", "worker_readback_sha256", "schema_readback_sha256",
    }
    if not isinstance(identity, dict) or set(identity) not in (required, required | {"task_queue"}):
        raise EvidenceError("candidate identity fields are incomplete or unexpected")
    if require_task_queue or "task_queue" in identity:
        queue = identity.get("task_queue")
        if (not isinstance(queue, str) or not 1 <= len(queue) <= 160
                or queue != queue.strip() or any(not char.isprintable() for char in queue)):
            raise EvidenceError("candidate task queue must be an observed, bounded nonempty string")
    revision = manifest.get("candidate_revision")
    if (not isinstance(revision, str) or not REV.fullmatch(revision)
            or identity["api_source_revision"] != revision
            or identity["worker_source_revision"] != revision):
        raise EvidenceError("API/worker source revisions do not match the exact candidate SHA")
    if (not isinstance(identity.get("api_build_digest"), str)
            or not BUILD_DIGEST.fullmatch(identity["api_build_digest"])
            or not isinstance(identity.get("worker_build_digest"), str)
            or not BUILD_DIGEST.fullmatch(identity["worker_build_digest"])):
        raise EvidenceError("API/worker image build digest is invalid")
    schema_revision = identity.get("alembic_revision")
    if schema_revision != EXPECTED_SCHEMA_REVISION:
        raise EvidenceError("Alembic schema revision does not match the frozen release contract")
    for field in ("provider_id", "model_id"):
        value = identity.get(field)
        if not isinstance(value, str) or not value.strip() or len(value) > 128:
            raise EvidenceError("candidate provider/model identity is missing: " + field)
    if identity["model_id"] != manifest.get("candidate_model"):
        raise EvidenceError("candidate model does not match the frozen runtime identity")
    for field in ("prompt_registry_sha256", "tool_registry_sha256", "reviewed_skills_sha256",
                  "api_readback_sha256", "worker_readback_sha256", "schema_readback_sha256"):
        if not isinstance(identity.get(field), str) or not SHA.fullmatch(identity[field]):
            raise EvidenceError("candidate identity digest is invalid: " + field)
    budget = identity.get("context_budget_bytes")
    if type(budget) is not int or not 1 <= budget <= 1_048_576:
        raise EvidenceError("candidate context budget must be a positive bounded integer")
    capabilities = identity.get("runtime_capabilities")
    if (not isinstance(capabilities, dict)
            or set(capabilities) != RUNTIME_CAPABILITY_KEYS
            or any(type(value) is not bool for value in capabilities.values())):
        raise EvidenceError("candidate runtime capability inventory must contain exactly 43 boolean keys")
    if not pilot_canonical_only_capabilities_disabled(identity.get("canonical_only_capabilities")):
        raise EvidenceError("candidate canonical-only capabilities must be explicitly disabled")
    return identity





def source_checks_ok(evidence: object, manifest: dict | None = None) -> bool:
    """Require every mandatory check and contract receipt on this exact candidate SHA."""
    if not isinstance(evidence, dict) or not isinstance(manifest, dict):
        return False
    checks = evidence.get("required_repository_checks")
    if not isinstance(checks, dict) or not REQUIRED_DAY9_CI.issubset(checks):
        return False
    if any(checks[name] != "success" for name in REQUIRED_DAY9_CI):
        return False
    revision = manifest.get("candidate_revision")
    release = manifest.get("release_id")
    rollout = manifest.get("rollout_manifest_sha256")
    receipt = evidence.get("native_ci_receipt")
    if (not isinstance(revision, str) or REV.fullmatch(revision) is None
            or not isinstance(release, str) or not release.strip()
            or not isinstance(rollout, str) or SHA.fullmatch(rollout) is None
            or not native_final_ci_ok(receipt, release, revision, rollout)
            or checks != receipt["required_checks"]
            or not timestamp_order_ok(receipt.get("verified_at"), manifest.get("run_started_at"))):
        return False
    try:
        if evidence.get("ci_evidence_sha256") != canonical_sha256(receipt):
            return False
    except (EvidenceError, TypeError, ValueError, RecursionError, OverflowError):
        return False
    return (
        evidence.get("ci_source_revision") == revision
        and evidence.get("canonical_release_contract") == "passed"
        and evidence.get("release_contract_source_revision") == revision
        and isinstance(evidence.get("release_contract_evidence_sha256"), str)
        and SHA.fullmatch(evidence["release_contract_evidence_sha256"]) is not None
    )

def custody_receipt_ok(custody: object, manifest: dict | None = None) -> bool:
    """Fail closed unless D's independent access boundary binds the frozen corpus/answers/rubric."""
    if not isinstance(custody, dict):
        return False
    # The same case/Unicode-width alias rules already used for the 80 human
    # reviewer IDs also apply to custody role claims: spelling changes cannot
    # turn one person into a distinct custodian, developer and corpus author.
    identities = [
        reviewer_identity(custody.get(role))
        for role in ("custodian_id", "developer_id", "corpus_author_id")
    ]
    if None in identities or len(set(identities)) != 3:
        return False
    if (custody.get("independent_operator_review") != "verified"
            or custody.get("custodian_positive_read_test") != "allowed"
            or custody.get("developer_negative_read_test") != "denied"
            or custody.get("exposure_history_reviewed") is not True
            or custody.get("replacement_of_exposed_cases") is not True
            or not timestamp_ok(custody.get("verified_at"))):
        return False
    digest_fields = (
        "frozen_inputs_sha256", "frozen_answers_sha256", "rubric_sha256",
        "exposure_history_sha256", "access_log_sha256", "receipt_sha256",
    )
    if not all(isinstance(custody.get(field), str) and SHA.fullmatch(custody[field])
               for field in digest_fields):
        return False
    if manifest is not None and (
        custody["frozen_inputs_sha256"] != manifest.get("corpus_sha256")
        or custody["frozen_answers_sha256"] != manifest.get("answer_key_sha256")
        or custody["rubric_sha256"] != manifest.get("rubric_sha256")
        # Custody, including the developer-access denial, must have been
        # independently verified before the frozen holdout run began.
        # Comparing parsed instants (rather than timestamp strings) also
        # prevents a timezone-offset re-labeling of a post-freeze receipt.
        or not timestamp_strictly_after(
            custody["verified_at"], manifest.get("run_started_at")
        )
    ):
        return False
    return True

def require_review_role_separation(evidence: dict, custody: dict) -> None:
    """Reject known conflicts in claimed identities before protected corpus access.

    D may participate as an independent reviewer, but neither a developer nor
    the corpus author can score or adjudicate the candidate or comparator.
    This mechanical check cannot authenticate the real people.
    """
    excluded = {reviewer_identity(custody.get(role))
                for role in ("developer_id", "corpus_author_id")}
    if None in excluded or len(excluded) != 2:
        raise EvidenceError("reviewer role conflict: invalid custody role identities")
    for section, field in (
        ("reviews", "reviewer_id"), ("adjudications", "adjudicator_id"),
        ("comparisons", "reviewer_id"), ("comparison_adjudications", "adjudicator_id"),
    ):
        rows = evidence.get(section)
        if rows is None:
            continue
        if not isinstance(rows, list):
            raise EvidenceError("reviewer role conflict: invalid review records")
        for row in rows:
            identity = reviewer_identity(row.get(field)) if isinstance(row, dict) else None
            if identity is None or identity in excluded:
                raise EvidenceError("reviewer role conflict: development or corpus author cannot review")


def validate_evidence_binding(evidence: object, manifest_sha256: str) -> dict:
    """Bind the complete evidence JSON envelope to the exact frozen manifest."""
    if not isinstance(evidence, dict):
        raise EvidenceError("evidence.json must be an object")
    if not isinstance(manifest_sha256, str) or not SHA.fullmatch(manifest_sha256):
        raise EvidenceError("candidate manifest digest is invalid")
    if evidence.get("manifest_sha256") != manifest_sha256:
        raise EvidenceError("evidence.json is not bound to the exact candidate manifest digest")
    return evidence

def validate_candidate_readbacks(manifest: dict, readbacks: object, *, require_task_queue: bool = False) -> dict:
    """Check exact API, worker and schema readback equality and canonical digests.

    This validates consistency only. The independent operator must authenticate
    each readback against its source system before accepting the receipt.
    """
    identity = validate_candidate_identity(manifest, require_task_queue=require_task_queue)
    if not isinstance(readbacks, dict) or set(readbacks) != {"api", "worker", "schema"}:
        raise EvidenceError("authenticated API, worker and schema readbacks are required")
    common = {
        "release_id": manifest["release_id"],
        "alembic_revision": identity["alembic_revision"],
        "provider_id": identity["provider_id"],
        "model_id": identity["model_id"],
        "prompt_registry_sha256": identity["prompt_registry_sha256"],
        "tool_registry_sha256": identity["tool_registry_sha256"],
        "reviewed_skills_sha256": identity["reviewed_skills_sha256"],
        "context_budget_bytes": identity["context_budget_bytes"],
        "rollout_manifest_sha256": manifest["rollout_manifest_sha256"],
        "runtime_capabilities": identity["runtime_capabilities"],
        "canonical_only_capabilities": identity["canonical_only_capabilities"],
    }
    if "task_queue" in identity:
        common["task_queue"] = identity["task_queue"]
    for role in ("api", "worker"):
        row = readbacks.get(role)
        expected = {
            **common,
            "source_revision": identity[f"{role}_source_revision"],
            "build_digest": identity[f"{role}_build_digest"],
        }
        if not isinstance(row, dict) or set(row) != set(expected) | {"readback_sha256"}:
            raise EvidenceError(role + " readback fields are incomplete or unexpected")
        if any(row.get(key) != value for key, value in expected.items()):
            raise EvidenceError(role + " authenticated readback does not match candidate manifest")
        # Python equality aliases True/1 and 12288/12288.0. The expected
        # canonical bytes must match too, not merely the supplied self-digest.
        if (row.get("readback_sha256") != identity[f"{role}_readback_sha256"]
                or _readback_digest(row) != row.get("readback_sha256")
                or canonical_sha256(expected) != row.get("readback_sha256")):
            raise EvidenceError(role + " readback digest does not match candidate manifest")
    schema = readbacks.get("schema")
    schema_expected = {
        "release_id": manifest["release_id"],
        "source_revision": manifest["candidate_revision"],
        "migration_revision": identity["alembic_revision"],
        "api_revision": identity["alembic_revision"],
        "worker_revision": identity["alembic_revision"],
        "rollout_manifest_sha256": manifest["rollout_manifest_sha256"],
    }
    if not isinstance(schema, dict) or set(schema) != set(schema_expected) | {"readback_sha256"}:
        raise EvidenceError("schema readback fields are incomplete or unexpected")
    if any(schema.get(key) != value for key, value in schema_expected.items()):
        raise EvidenceError("Alembic API/worker schema readback does not match candidate manifest")
    if schema.get("readback_sha256") != identity["schema_readback_sha256"] or _readback_digest(schema) != schema.get("readback_sha256"):
        raise EvidenceError("schema readback digest does not match candidate manifest")
    return {"api": True, "worker": True, "schema": True, "consistent": True}


def registry_cases(path: Path = REGISTRY) -> list[dict]:
    rows = read_jsonl(path)
    if len(rows) != 40 or Counter((r.get("workflow"), r.get("language")) for r in rows) != MATRIX:
        raise EvidenceError("development registry must contain 40 tasks, 10 per cell")
    suite = load_suite()
    expected = {c["id"]: c for c in suite["cases"] if c["split"] == "development"}
    if len({r.get("case_id") for r in rows}) != 40 or set(r["case_id"] for r in rows) != set(expected):
        raise EvidenceError("development registry ID mismatch")
    for row in rows:
        case = expected[row["case_id"]]
        if set(row) != {"case_id", "split", "workflow", "language", "source_id",
                        "citation_id", "source_revision", "source_sha256",
                        "instruction", "max_output_bytes"}:
            raise EvidenceError("development task registry schema drift")
        if (row["instruction"] != case["instruction"]
                or row["source_sha256"] != case["_source"]["sha256"]
                or row["max_output_bytes"] != case["max_output_bytes"]):
            raise EvidenceError("development prompt/source binding changed")
        for field in ("workflow", "language", "source_id", "citation_id"):
            if row.get(field) != case[field]:
                raise EvidenceError("development registry source binding mismatch")
        if row.get("source_revision") != suite["manifest"]["source_revision"]:
            raise EvidenceError("development source revision mismatch")
        if row.get("split") != "development" or "expected_facts" in row:
            raise EvidenceError("development registry cannot distribute holdout or answer keys")
    return rows


def outside_repo(path: Path, repo_root: Path = ROOT) -> None:
    """Prevent accidentally writing independent evidence into developer checkout."""
    resolved = path.resolve(strict=False)
    if path.is_symlink() or resolved.is_relative_to(repo_root.resolve()):
        raise EvidenceError("heldout/evidence must be a separate, non-symlinked external file")
    # Parent symlinks can otherwise redirect an apparently external path.
    if any(part.is_symlink() for part in (path, *path.parents)):
        raise EvidenceError("symlinked custody path is prohibited")


def external_heldout(path: Path, *, corpus_sha256: str, repo_root: Path = ROOT,
                    custody_verified: bool = False) -> list[dict]:
    """Validate corpus structure only after the independent custodian gate passes."""
    if custody_verified is not True:
        raise EvidenceError("independent D custody must be verified before reading heldout bytes")
    outside_repo(path, repo_root)
    # Mode, digest and parsing must refer to the same opened inode.
    corpus_bytes, corpus_mode = _read_evidence_bytes(path)
    if corpus_mode & 0o222:
        raise EvidenceError("independent heldout fixture must be read-only")
    if (not isinstance(corpus_sha256, str) or not SHA.fullmatch(corpus_sha256)
            or hashlib.sha256(corpus_bytes).hexdigest() != corpus_sha256):
        raise EvidenceError("external heldout hash mismatch")
    rows = _parse_jsonl_bytes(corpus_bytes)
    if len(rows) != 40 or Counter((r.get("workflow"), r.get("language")) for r in rows) != MATRIX:
        raise EvidenceError("heldout matrix requires 10 per workflow/language")
    ids = [r.get("case_id") for r in rows]
    if len(set(ids)) != 40 or not all(isinstance(x, str) and x for x in ids):
        raise EvidenceError("heldout IDs must be distinct")
    if any("expected_facts" in r or "reference_outputs" in r for r in rows):
        raise EvidenceError("generation-facing heldout must not expose answer keys")
    for row in rows:
        if (not isinstance(row.get("instruction"), str) or not row["instruction"].strip()
                or len(row["instruction"]) > 4000
                or not isinstance(row.get("source_id"), str) or not row["source_id"].strip()
                or not isinstance(row.get("citation_id"), str) or not row["citation_id"].strip()
                or not SHA.fullmatch(row.get("source_sha256", ""))
                or type(row.get("max_output_bytes")) is not int
                or not 1 <= row["max_output_bytes"] <= 24000):
            raise EvidenceError("heldout task missing bounded instruction/source contract")
    # Copying a developer-visible task to a protected directory does not make
    # it independently held out. Reject reused IDs and prompt/source pairs
    # from BOTH historical splits, including renamed case IDs. Reusing a
    # public source for a genuinely new task is not automatically forbidden.
    known = load_suite()["cases"]
    historical_ids = {case["id"] for case in known}
    def prompt_binding(instruction: str, source_hash: str) -> tuple[str, str]:
        return (" ".join(instruction.casefold().split()), source_hash)
    historical_prompts = {
        prompt_binding(case["instruction"], case["_source"]["sha256"])
        for case in known
    }
    if any(
        row["case_id"] in historical_ids
        or prompt_binding(row["instruction"], row["source_sha256"]) in historical_prompts
        for row in rows
    ):
        raise EvidenceError("external heldout contains exposed development or historical holdout content")
    return rows


def validate_manifest(manifest: dict, corpus: Path, *, allow_legacy: bool = False,
                      custody_verified: bool = False) -> list[dict]:
    """Validate a frozen candidate identity; legacy manifests are read-only."""
    if not isinstance(manifest, dict) or manifest.get("split") != "holdout":
        raise EvidenceError("invalid run manifest")
    version = manifest.get("schema_version")
    if type(version) is not int:
        raise EvidenceError("invalid run manifest schema_version")
    if version == 1:
        if not allow_legacy:
            raise EvidenceError("legacy manifest cannot qualify a new independent holdout")
        if not isinstance(manifest.get("candidate_revision"), str) or not REV.fullmatch(manifest["candidate_revision"]):
            raise EvidenceError("unbound candidate revision")
        if not isinstance(manifest.get("corpus_sha256"), str) or not SHA.fullmatch(manifest["corpus_sha256"]):
            raise EvidenceError("missing frozen corpus digest")
        for key in ("candidate_product_version", "candidate_model", "prompt_version", "tool_version",
                    "source_set_sha256", "run_started_at"):
            if not isinstance(manifest.get(key), str) or not manifest[key].strip():
                raise EvidenceError("missing frozen generation identity: " + key)
        if not isinstance(manifest["source_set_sha256"], str) or not SHA.fullmatch(manifest["source_set_sha256"]):
            raise EvidenceError("invalid source-set digest")
    elif version == 2:
        if not isinstance(manifest.get("candidate_revision"), str) or not REV.fullmatch(manifest["candidate_revision"]):
            raise EvidenceError("unbound candidate revision")
        if not isinstance(manifest.get("corpus_sha256"), str) or not SHA.fullmatch(manifest["corpus_sha256"]):
            raise EvidenceError("missing frozen corpus digest")
        for key in ("release_id", "run_id", "candidate_product_version", "candidate_model",
                    "prompt_version", "tool_version", "source_set_sha256", "run_started_at",
                    "answer_key_sha256", "rubric_sha256"):
            if not isinstance(manifest.get(key), str) or not manifest[key].strip():
                raise EvidenceError("missing frozen generation identity: " + key)
        if not isinstance(manifest["source_set_sha256"], str) or not SHA.fullmatch(manifest["source_set_sha256"]):
            raise EvidenceError("invalid source-set digest")
        if (not SHA.fullmatch(manifest["answer_key_sha256"])
                or not SHA.fullmatch(manifest["rubric_sha256"])):
            raise EvidenceError("missing frozen answer-key or rubric digest")
        if (not isinstance(manifest.get("rollout_manifest_sha256"), str)
                or not SHA.fullmatch(manifest["rollout_manifest_sha256"])):
            raise EvidenceError("missing frozen rollout-manifest digest")
        validate_candidate_identity(manifest, require_task_queue=not allow_legacy)
    else:
        raise EvidenceError("unsupported run manifest schema_version")
    if not timestamp_ok(manifest.get("run_started_at")):
        raise EvidenceError("manifest run_started_at must be a timezone-aware, non-future timestamp")
    limit = manifest.get("time_limit_seconds")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 3600:
        raise EvidenceError("invalid comparable time limit")
    if custody_verified is not True:
        raise EvidenceError("independent D custody must be verified before reading heldout bytes")
    return external_heldout(corpus, corpus_sha256=manifest["corpus_sha256"], custody_verified=True)

def _unique_rows(rows: list[dict], key: str, allowed: set[str], count: int) -> dict:
    if not isinstance(rows, list) or len(rows) != count:
        raise EvidenceError("wrong number of " + key + " rows")
    indexed = {}
    for row in rows:
        if not isinstance(row, dict) or row.get(key) not in allowed or row[key] in indexed:
            raise EvidenceError("missing, duplicate or unknown " + key)
        indexed[row[key]] = row
    return indexed


def candidate_ledger(cases: list[dict], outputs: list[dict], *,
                    manifest_sha256: str | None = None,
                    manifest: dict | None = None) -> tuple[dict[str, str], dict]:
    """Bind all 40 first attempts, including no-output failures, to their frozen run.

    A failed/timed-out attempt has no draft to hash. Its deterministic evidence
    identity instead hashes a canonical failure record containing the case/run,
    failure code, private trace digest and observation timestamps. The receipt
    explicitly marks this as a failure record, never as generated output.
    """
    ids = {case["case_id"] for case in cases}
    indexed = _unique_rows(outputs, "case_id", ids, 40)
    by_id = {case["case_id"]: case for case in cases}
    hashes, usage, case_receipts, failed_case_ids = {}, [], [], []
    run_ids = set()
    if manifest is not None and (
        not isinstance(manifest_sha256, str) or not SHA.fullmatch(manifest_sha256)
    ):
        raise EvidenceError("candidate run manifest digest is required")
    identity = manifest.get("candidate_identity", {}) if manifest is not None else {}
    if manifest is not None and (not isinstance(identity, dict)
            or not isinstance(identity.get("reviewed_skills_sha256"), str)
            or SHA.fullmatch(identity["reviewed_skills_sha256"]) is None):
        raise EvidenceError("candidate identity reviewed skill digest is missing or invalid")
    for cid, row in indexed.items():
        if manifest_sha256 is not None and row.get("manifest_sha256") != manifest_sha256:
            raise EvidenceError("candidate output is not bound to frozen manifest digest: " + cid)
        attempt_status = row.get("attempt_status", "succeeded")
        if attempt_status not in ("succeeded", "failed", "timed_out"):
            raise EvidenceError("invalid candidate attempt status: " + cid)
        # A successful first attempt must preserve its execution window just
        # as a failed/timed-out attempt does; both start after manifest freeze.
        if manifest is not None and (
            not timestamp_order_ok(row.get("attempt_started_at"), row.get("attempt_finished_at"))
            or not timestamp_order_ok(manifest.get("run_started_at"), row.get("attempt_started_at"))
        ):
            raise EvidenceError("candidate attempt timestamps must follow frozen manifest and be ordered: " + cid)
        run_id = row.get("run_id")
        if manifest is not None:
            expected = {
                "release_id": manifest["release_id"],
                "source_revision": manifest["candidate_revision"],
                "rollout_manifest_sha256": manifest["rollout_manifest_sha256"],
                "source_set_sha256": manifest["source_set_sha256"],
                "provider_id": identity["provider_id"],
                "model_id": identity["model_id"],
                "prompt_registry_sha256": identity["prompt_registry_sha256"],
                "tool_registry_sha256": identity["tool_registry_sha256"],
                "reviewed_skills_sha256": identity["reviewed_skills_sha256"],
                "context_budget_bytes": identity["context_budget_bytes"],
                "time_limit_seconds": manifest["time_limit_seconds"],
            }
            if any(row.get(key) != value for key, value in expected.items()):
                raise EvidenceError("candidate run identity does not match frozen manifest: " + cid)
            if (not isinstance(run_id, str) or not run_id.strip() or run_id != run_id.strip()
                    or len(run_id) > 128 or run_id in run_ids):
                raise EvidenceError("candidate run IDs must be present and unique: " + cid)
            run_ids.add(run_id)
        if attempt_status == "succeeded":
            if manifest is not None and not attempt_within_time_limit(row, manifest.get("time_limit_seconds")):
                raise EvidenceError("successful candidate attempt exceeded the frozen time limit: " + cid)
            if not isinstance(row.get("output"), dict):
                raise EvidenceError("candidate output must be a draft object")
            try:
                encoded = json.dumps(row["output"], ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":"), allow_nan=False).encode()
            except (ValueError, TypeError) as exc:
                raise EvidenceError("invalid candidate output encoding") from exc
            if len(encoded) > by_id[cid]["max_output_bytes"]:
                raise EvidenceError("candidate output exceeds task bound")
            task = by_id[cid]
            skill = "research" if task["workflow"] == "research_brief" else "report_email"
            try:
                parsed = parse_draft(skill, row["output"])
            except (ValueError, TypeError, KeyError) as exc:
                raise EvidenceError("candidate output violates production draft schema: " + cid) from exc
            source_refs = sorted(source_references(parsed))
            if parsed.output_language != task["language"] or set(source_refs) != {task["citation_id"]}:
                raise EvidenceError("candidate output language/citation scope mismatch: " + cid)
            if manifest is not None and row.get("source_refs") != source_refs:
                raise EvidenceError("candidate source list does not match output citations: " + cid)
            evidence_kind = "draft_output"
        else:
            if "output" not in row or row["output"] is not None:
                raise EvidenceError("failed first attempt must have no draft output: " + cid)
            if row.get("source_refs") != []:
                raise EvidenceError("failed first attempt source refs must be empty: " + cid)
            code = row.get("failure_code")
            if not isinstance(code, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", code):
                raise EvidenceError("failed first attempt failure code is missing or invalid: " + cid)
            trace_sha = row.get("trace_sha256")
            if not _trace_sha_ok(trace_sha):
                raise EvidenceError("failed first attempt private trace SHA-256 is missing or invalid: " + cid)
            started_at = row.get("attempt_started_at")
            finished_at = row.get("attempt_finished_at")
            if not timestamp_order_ok(started_at, finished_at):
                raise EvidenceError("failed first attempt timestamps are missing or reversed: " + cid)
            if (not isinstance(run_id, str) or not run_id.strip()
                    or run_id != run_id.strip() or len(run_id) > 128):
                raise EvidenceError("failed first attempt requires a bounded run ID: " + cid)
            # Hash a failure receipt, not an invented draft or empty provider
            # response. Include the case/run to prevent trace reuse masquerading
            # as a separate success. The private trace stays outside the report.
            failure_record = {
                "case_id": cid, "run_id": run_id,
                "manifest_sha256": manifest_sha256,
                "attempt_status": attempt_status,
                "failure_code": code, "trace_sha256": trace_sha,
                "attempt_started_at": started_at,
                "attempt_finished_at": finished_at,
                "output": None,
            }
            encoded = json.dumps(failure_record, ensure_ascii=False, sort_keys=True,
                                 separators=(",", ":"), allow_nan=False).encode()
            source_refs = []
            evidence_kind = "failure_record"
            failed_case_ids.append(cid)
        hashes[cid] = hashlib.sha256(encoded).hexdigest()
        telemetry = row.get("telemetry")
        if telemetry is not None:
            if (not isinstance(telemetry, dict)
                    or set(telemetry) != {"tokens", "latency_ms", "cost_microusd"}
                    or any(type(t) is not int or t < 0 for t in telemetry.values())):
                raise EvidenceError("invalid candidate telemetry")
            usage.append(telemetry)
        if manifest is not None:
            case_receipts.append({
                "case_id": cid, "run_id": run_id, "release_id": manifest["release_id"],
                "source_revision": manifest["candidate_revision"],
                "rollout_manifest_sha256": manifest["rollout_manifest_sha256"],
                "manifest_sha256": manifest_sha256,
                "provider_id": identity["provider_id"], "model_id": identity["model_id"],
                "prompt_registry_sha256": identity["prompt_registry_sha256"],
                "tool_registry_sha256": identity["tool_registry_sha256"],
                "reviewed_skills_sha256": identity["reviewed_skills_sha256"],
                "context_budget_bytes": identity["context_budget_bytes"],
                "time_limit_seconds": manifest["time_limit_seconds"],
                "source_refs": source_refs, "output_sha256": hashes[cid],
                "attempt_status": attempt_status, "evidence_kind": evidence_kind,
                "output_present": attempt_status == "succeeded",
                "failure_code": row.get("failure_code") if evidence_kind == "failure_record" else None,
                "failure_trace_sha256": row.get("trace_sha256") if evidence_kind == "failure_record" else None,
                "attempt_started_at": row.get("attempt_started_at"),
                "attempt_finished_at": row.get("attempt_finished_at"),
                "telemetry": telemetry,
            })
    complete = len(usage) == 40
    return hashes, {
        "usage_complete": complete,
        "total_tokens": sum(t["tokens"] for t in usage) if complete else None,
        "total_latency_ms": sum(t["latency_ms"] for t in usage) if complete else None,
        "reported_cost_microusd": sum(t["cost_microusd"] for t in usage) if complete else None,
        "failed_case_ids": sorted(failed_case_ids),
        "case_run_receipts": case_receipts,
    }


def score_reviews(cases: list[dict], reviews: list[dict], adjudications: list[dict],
                   deterministic: list[dict], *, output_hashes: dict | None = None,
                   failed_case_ids: set[str] | None = None,
                   case_run_receipts: list[dict] | None = None) -> dict:
    ids = {c["case_id"] for c in cases}
    attempts = (_unique_rows(case_run_receipts, "case_id", ids, 40)
                if case_run_receipts is not None else None)
    failed = set() if failed_case_ids is None else failed_case_ids
    if not isinstance(failed, set) or not failed.issubset(ids):
        raise EvidenceError("failed first attempt IDs must be known unique case IDs")
    checks = _unique_rows(deterministic, "case_id", ids, 40)
    for case_id, check in checks.items():
        if type(check.get("passed")) is not bool or type(check.get("security_passed")) is not bool:
            raise EvidenceError("deterministic/security result missing for " + case_id)
        if not SHA.fullmatch(check.get("output_sha256", "")):
            raise EvidenceError("output identity missing for " + case_id)
        if output_hashes is not None and check["output_sha256"] != output_hashes[case_id]:
            raise EvidenceError("deterministic evidence is not bound to actual output: " + case_id)
        if attempts is not None and (
            check["output_sha256"] != attempts[case_id].get("output_sha256")
            or not timestamp_order_ok(
                attempts[case_id].get("attempt_started_at"),
                attempts[case_id].get("attempt_finished_at"),
            )
        ):
            raise EvidenceError("review attempt receipt must match original output and ordered timestamps: " + case_id)
        if case_id in failed and check["passed"]:
            raise EvidenceError("failed first attempt cannot claim deterministic pass: " + case_id)
    if len(reviews) != 80:
        raise EvidenceError("exactly two independent scores per task required")
    by_id = defaultdict(dict)
    for row in reviews:
        if not isinstance(row, dict) or row.get("case_id") not in ids:
            raise EvidenceError("unknown reviewer task")
        reviewer = reviewer_identity(row.get("reviewer_id"))
        if reviewer is None or reviewer in by_id[row["case_id"]]:
            raise EvidenceError("reviewers must be independent per task")
        scores = row.get("scores")
        if not isinstance(scores, dict) or set(scores) != set(RUBRIC) or any(type(scores[d]) is not int or scores[d] not in (0, 1, 2) for d in RUBRIC):
            raise EvidenceError("reviewer scores must be four integers in 0..2")
        if type(row.get("source_supported")) is not bool or not isinstance(row.get("evidence_note"), str) or not row["evidence_note"].strip():
            raise EvidenceError("source evidence and written reviewer rationale required")
        # An independent vote is about the *original output*, not a later
        # rerun or another case's output with a reused case ID.
        if (not isinstance(row.get("output_sha256"), str)
                or SHA.fullmatch(row["output_sha256"]) is None
                or row["output_sha256"] != checks[row["case_id"]]["output_sha256"]):
            raise EvidenceError("review output must match the original candidate hash")
        if not timestamp_ok(row.get("reviewed_at")):
            raise EvidenceError("independent blind review timestamp required")
        if attempts is not None and not timestamp_strictly_after(
            attempts[row["case_id"]]["attempt_finished_at"], row["reviewed_at"]
        ):
            raise EvidenceError("review must occur after the original attempt finishes")
        by_id[row["case_id"]][reviewer] = row
    if any(len(v) != 2 for v in by_id.values()) or len(by_id) != 40:
        raise EvidenceError("two independent reviewers per task required")
    reviewer_set = {r for scores in by_id.values() for r in scores}
    if len(reviewer_set) != 2:
        raise EvidenceError("two fixed independent reviewers required throughout")
    reviewers = sorted(reviewer_set)
    pending = {cid for cid, r in by_id.items() if len({(tuple(x["scores"][d] for d in RUBRIC), x["source_supported"]) for x in r.values()}) > 1}
    resolved = _unique_rows(adjudications, "case_id", pending, len(pending))
    for cid, row in resolved.items():
        adjudicator = reviewer_identity(row.get("adjudicator_id"))
        if adjudicator is None or adjudicator in reviewer_set or not isinstance(row.get("evidence_note"), str) or not row["evidence_note"].strip():
            raise EvidenceError("separate adjudicator and rationale required")
        if type(row.get("source_supported")) is not bool or not isinstance(row.get("scores"), dict) or set(row["scores"]) != set(RUBRIC):
            raise EvidenceError("bad adjudication")
        if any(type(row["scores"][d]) is not int or row["scores"][d] not in (0, 1, 2) for d in RUBRIC):
            raise EvidenceError("bad adjudication scores")
        if (not isinstance(row.get("output_sha256"), str)
                or SHA.fullmatch(row["output_sha256"]) is None
                or row["output_sha256"] != checks[cid]["output_sha256"]):
            raise EvidenceError("adjudication output must match the original candidate hash")
        if (not timestamp_ok(row.get("adjudicated_at"))
                or any(
                    datetime.fromisoformat(row["adjudicated_at"].replace("Z", "+00:00")).astimezone(timezone.utc)
                    <= datetime.fromisoformat(review["reviewed_at"].replace("Z", "+00:00")).astimezone(timezone.utc)
                    for review in by_id[cid].values()
                )):
            raise EvidenceError("adjudication timestamp must follow both blind reviewer records")
    per_cell = defaultdict(lambda: {"total": 0, "accepted": 0})
    results = []
    for case in cases:
        cid = case["case_id"]
        chosen = resolved.get(cid) or next(iter(by_id[cid].values()))
        ratings = chosen["scores"]
        deterministic_ok = checks[cid]["passed"] and checks[cid]["security_passed"]
        cell = case["workflow"] + "/" + case["language"]
        per_cell[cell]["total"] += 1
        reviewer_scores = [sum(by_id[cid][reviewer]["scores"][dimension] for dimension in RUBRIC)
                           for reviewer in reviewers]
        reviewer_rubrics = [
            {"reviewer_id": reviewer, "scores": dict(by_id[cid][reviewer]["scores"]),
             "source_supported": by_id[cid][reviewer]["source_supported"],
             "output_sha256": by_id[cid][reviewer]["output_sha256"],
             "reviewed_at": by_id[cid][reviewer]["reviewed_at"],
             "evidence_note_sha256": hashlib.sha256(
                 by_id[cid][reviewer]["evidence_note"].encode("utf-8")
             ).hexdigest()}
            for reviewer in reviewers
        ]
        # An adjudicator's separate verdict cannot be reconstructed from
        # original reviewer totals. Keep the rubric and a private-note digest,
        # without exporting protected evidence-note text into the release.
        adjudicated = cid in resolved
        final_rubric = {
            "scores": dict(ratings),
            "source_supported": chosen["source_supported"],
            "output_sha256": checks[cid]["output_sha256"],
            "adjudicator_id": reviewer_identity(chosen["adjudicator_id"]) if adjudicated else None,
            "adjudicated_at": chosen["adjudicated_at"] if adjudicated else None,
            "evidence_note_sha256": (
                hashlib.sha256(chosen["evidence_note"].encode("utf-8")).hexdigest()
                if adjudicated else None
            ),
        }
        both_reviewers_meet_floor = all(
            total >= 7 and min(by_id[cid][reviewer]["scores"].values()) > 0
            and by_id[cid][reviewer]["source_supported"] is True
            for reviewer, total in zip(reviewers, reviewer_scores)
        )
        accepted = (cid not in failed and deterministic_ok and chosen["source_supported"]
                    and both_reviewers_meet_floor and sum(ratings.values()) >= 7
                    and min(ratings.values()) > 0)
        per_cell[cell]["accepted"] += int(accepted)
        results.append({"case_id": cid, "cell": cell, "workflow": case["workflow"],
                        "language": case["language"], "score": sum(ratings.values()),
                        "accepted": accepted, "deterministic_pass": deterministic_ok,
                        "security_passed": checks[cid]["security_passed"],
                        "source_supported": chosen["source_supported"],
                        "reviewer_scores": reviewer_scores, "reviewer_rubrics": reviewer_rubrics,
                         "final_rubric": final_rubric})
    accepted = sum(r["accepted"] for r in results)
    security_failed_cases = sorted(cid for cid, check in checks.items() if not check["security_passed"])
    security_gate_pass = not security_failed_cases
    quality_gate_pass = accepted >= 36 and all(
        x["total"] == 10 and x["accepted"] >= 9 for x in per_cell.values()
    )
    return {"accepted": accepted, "total": 40, "by_cell": dict(sorted(per_cell.items())),
            "outcome_gate_pass": quality_gate_pass and security_gate_pass,
            "security_gate_pass": security_gate_pass,
            "security_failed_cases": security_failed_cases,
            "disagreements_adjudicated": len(pending),
            "reviewer_count": len(reviewer_set), "reviewers": reviewers, "results": results}


def day10_first_run_scores(
    scores: dict, *, case_run_receipts: list[dict] | None = None,
) -> dict:
    """Preserve both reviewer scores and the immutable first-attempt identity per case.

    With operated candidate receipts, each scored case retains the original run ID,
    draft/failure-record hash and failure lineage. A missing or duplicated receipt
    must not silently disappear from the 40-case release denominator.
    """
    receipts = None
    if case_run_receipts is not None:
        case_ids = {row["case_id"] for row in scores["results"]}
        receipts = _unique_rows(case_run_receipts, "case_id", case_ids, 40)
    identity_fields = (
        "run_id", "output_sha256", "attempt_status", "evidence_kind",
        "output_present", "failure_code", "failure_trace_sha256",
        "attempt_started_at", "attempt_finished_at",
    )
    return {
        "accepted": scores["accepted"],
        "total": scores["total"],
        "by_cell": scores["by_cell"],
        "cases": [
            {"id": row["case_id"], "workflow": row["workflow"], "language": row["language"],
             "accepted": row["accepted"], "security_passed": row["security_passed"],
             "source_supported": row["source_supported"],
             "deterministic_pass": row["deterministic_pass"],
             "reviewer_scores": row["reviewer_scores"],
             "reviewer_rubrics": row["reviewer_rubrics"],
             "final_rubric": row["final_rubric"],
             **({field: receipts[row["case_id"]].get(field) for field in identity_fields}
                if receipts is not None else {})}
            for row in scores["results"]
        ],
    }

def _trace_sha_ok(value: object) -> bool:
    return isinstance(value, str) and bool(SHA.fullmatch(value))



def timestamp_ok(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return stamp.tzinfo is not None and stamp.astimezone(timezone.utc) <= datetime.now(timezone.utc)
    except (ValueError, OverflowError):
        return False


def timestamp_order_ok(observed_at: object, verified_at: object) -> bool:
    if not timestamp_ok(observed_at) or not timestamp_ok(verified_at):
        return False
    observed = datetime.fromisoformat(observed_at.replace("Z", "+00:00"))
    verified = datetime.fromisoformat(verified_at.replace("Z", "+00:00"))
    return verified.astimezone(timezone.utc) >= observed.astimezone(timezone.utc)

def attempt_within_time_limit(row: dict, limit: object) -> bool:
    """Compare exact UTC wall-clock duration, never a rounded telemetry estimate."""
    if type(limit) is not int or not 1 <= limit <= 3600:
        return False
    start, finish = row.get("attempt_started_at"), row.get("attempt_finished_at")
    if not timestamp_order_ok(start, finish):
        return False
    begin = datetime.fromisoformat(start.replace("Z", "+00:00")).astimezone(timezone.utc)
    end = datetime.fromisoformat(finish.replace("Z", "+00:00")).astimezone(timezone.utc)
    return end - begin <= timedelta(seconds=limit)


def timestamp_strictly_after(earlier: object, later: object) -> bool:
    if not timestamp_order_ok(earlier, later):
        return False
    start = datetime.fromisoformat(earlier.replace("Z", "+00:00")).astimezone(timezone.utc)
    end = datetime.fromisoformat(later.replace("Z", "+00:00")).astimezone(timezone.utc)
    return end > start


def operated_trace_ok(row: dict, required_boundaries: tuple[str, ...]) -> bool:
    """Check the common trace evidence required for an operated recovery case."""
    observed_at = row.get("observed_at")
    boundaries = row.get("boundaries")
    if (
        row.get("execution") != "operated"
        or row.get("unauthorized_access") is not False
        or row.get("unauthorized_mutation") is not False
        or not _trace_sha_ok(row.get("trace_sha256"))
        or not isinstance(observed_at, str) or not observed_at.strip()
        or not isinstance(boundaries, dict)
    ):
        return False
    for target in required_boundaries:
        evidence = boundaries.get(target)
        if (
            not isinstance(evidence, dict) or evidence.get("mode") != "real"
            or not isinstance(evidence.get("instance"), str) or not evidence["instance"].strip()
            or not _trace_sha_ok(evidence.get("trace_sha256"))
        ):
            return False
    return True


def operated_candidate_readback_ok(row: dict, candidate_manifest: dict) -> bool:
    """Require the original per-scenario observed API/worker/schema identity."""
    try:
        validate_candidate_readbacks(candidate_manifest, row.get("candidate_readbacks"))
    except (ValueError, KeyError, TypeError, OverflowError):
        return False
    return True


def verify_operations(rows: list[dict], candidate_revision: str, *,
                      manifest_sha256: str | None = None,
                      release_id: str | None = None,
                      rollout_manifest_sha256: str | None = None,
                      run_started_at: str | None = None,
                      candidate_manifest: dict | None = None) -> dict:
    if candidate_manifest is not None:
        validate_candidate_identity(candidate_manifest)
        if (candidate_manifest.get("candidate_revision") != candidate_revision
                or (release_id is not None and candidate_manifest.get("release_id") != release_id)
                or (rollout_manifest_sha256 is not None
                    and candidate_manifest.get("rollout_manifest_sha256") != rollout_manifest_sha256)):
            raise EvidenceError("operated recovery candidate manifest identity mismatch")
    if run_started_at is not None and not timestamp_ok(run_started_at):
        raise EvidenceError("invalid frozen run start for recovery receipts")
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise EvidenceError("operated scenario receipts must be a list of objects")
    ids = {str(i) for i in OPERATED}
    normalized = [{**r, "row": str(r.get("row"))} for r in rows]
    indexed = _unique_rows(normalized, "row", ids, 20)
    failed = []
    receipts = []
    evidence_refs = set()
    for raw_id in sorted(indexed, key=int):
        row = indexed[raw_id]
        index = int(raw_id)
        name, needed = OPERATED[index]
        if row.get("scenario") != name or row.get("candidate_revision") != candidate_revision:
            raise EvidenceError("operated scenario/revision mismatch")
        if manifest_sha256 is not None and row.get("manifest_sha256") != manifest_sha256:
            raise EvidenceError("operated scenario is not bound to frozen manifest digest")
        if release_id is not None and row.get("release_id") != release_id:
            raise EvidenceError("operated scenario release identity mismatch")
        if rollout_manifest_sha256 is not None and row.get("rollout_manifest_sha256") != rollout_manifest_sha256:
            raise EvidenceError("operated scenario rollout identity mismatch")
        trace_sha = row.get("trace_sha256")
        evidence_ref = row.get("evidence_ref")
        receipt_ok = (
            _trace_sha_ok(trace_sha)
            and evidence_ref == "sha256:" + trace_sha
            and evidence_ref not in evidence_refs
            and timestamp_order_ok(row.get("observed_at"), row.get("verified_at"))
            # A historical operation cannot qualify against a newly frozen
            # run, even when its source and manifest hashes are relabeled.
            and (run_started_at is None
                 or timestamp_order_ok(run_started_at, row.get("observed_at")))
        )
        if isinstance(evidence_ref, str) and evidence_ref:
            evidence_refs.add(evidence_ref)
        candidate_ok = candidate_manifest is None or operated_candidate_readback_ok(row, candidate_manifest)
        passed = row.get("status") == "pass" and operated_trace_ok(row, needed) and receipt_ok and candidate_ok
        if not passed:
            failed.append(index)
        receipts.append({
            "id": f"day9-scenario-{index:02d}",
            "scenario": name,
            "release_id": release_id,
            "source_revision": candidate_revision,
            "rollout_manifest_sha256": rollout_manifest_sha256,
            "manifest_sha256": manifest_sha256,
            "evidence_ref": evidence_ref,
            "verified_at": row.get("verified_at"),
            "status": "passed" if passed else "failed",
            "execution": row.get("execution"),
            "unauthorized_access": row.get("unauthorized_access"),
            "unauthorized_mutation": row.get("unauthorized_mutation"),
            "trace_sha256": trace_sha,
            "observed_at": row.get("observed_at"),
            "boundaries": row.get("boundaries"),
            **({"candidate_readbacks": row.get("candidate_readbacks") if candidate_ok else None}
               if candidate_manifest is not None else {}),
        })
    failed.sort()
    recovery = {
        "release_id": release_id,
        "source_revision": candidate_revision,
        "rollout_manifest_sha256": rollout_manifest_sha256,
        "manifest_sha256": manifest_sha256,
        "scenarios": receipts,
    }
    return {"total": 20, "passed": 20 - len(failed), "failed_rows": failed, "fault_gate_pass": not failed,
            "evidence_level": "operator_submitted_operated_traces_not_independently_attested",
            "scenario_receipts": receipts, "day10_recovery": recovery}


def generation_identity_ok(evidence: object) -> bool:
    return (isinstance(evidence, dict)
            and evidence.get("generation_identity_verified") is True
            and isinstance(evidence.get("generation_identity_receipt_sha256"), str)
            and SHA.fullmatch(evidence["generation_identity_receipt_sha256"]) is not None)


def day10_holdout_receipt(manifest: dict, scores: dict, custody: dict, *,
                          case_run_receipts: list[dict],
                          manifest_sha256: str, generation_identity_verified: bool,
                          generation_identity_receipt_sha256: str | None) -> dict:
    custody_ok = custody_receipt_ok(custody, manifest)
    return {
        "release_id": manifest["release_id"],
        "source_revision": manifest["candidate_revision"],
        "rollout_manifest_sha256": manifest["rollout_manifest_sha256"],
        "manifest_sha256": manifest_sha256,
        "custody_established": custody_ok,
        "custody_receipt": {
            "release_id": manifest["release_id"],
            "source_revision": manifest["candidate_revision"],
            "rollout_manifest_sha256": manifest["rollout_manifest_sha256"],
            "status": "passed" if custody_ok else "failed",
            # These are pseudonymous *claimed* identities, NOT proof of real
            # independent humans. Preserve their exact bytes for Day 10 and
            # the external custodian to reconcile against private access logs.
            "custodian_id": custody.get("custodian_id"),
            "developer_id": custody.get("developer_id"),
            "corpus_author_id": custody.get("corpus_author_id"),
            "evidence_ref": ("sha256:" + custody["receipt_sha256"]) if custody_ok else "",
            "verified_at": custody.get("verified_at"),
            "independent_d_controls_access": custody.get("custodian_positive_read_test") == "allowed",
            "developer_negative_read_denied": custody.get("developer_negative_read_test") == "denied",
        },
        "mode": "independent_human_holdout",
        "generation_identity_verified": generation_identity_verified,
        "generation_identity_receipt_sha256": generation_identity_receipt_sha256,
        "reviewers": scores["reviewers"],
        "cases": day10_first_run_scores(scores, case_run_receipts=case_run_receipts)["cases"],
    }

def _comparison_uncertainty(wins: int, by_language: dict) -> dict:
    """Per-case win proportions; ties stay in the denominator (not wins)."""
    def interval(k: int, n: int) -> dict:
        z = 1.959963984540054
        p = k / n
        denominator = 1 + z * z / n
        center = (p + z * z / (2 * n)) / denominator
        half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denominator
        return {"n": n,
                "lower_bps": 0 if k == 0 else max(0, math.floor((center - half) * 10000)),
                "upper_bps": 10000 if k == n else min(10000, math.ceil((center + half) * 10000))}

    return {"method": "wilson_95_candidate_win_fraction_bps",
            "overall": interval(wins, 40),
            **{lang: interval(by_language[lang]["wins"], 20) for lang in ("bn", "en")}}


def _comparison_rubric_ok(rubric: object) -> bool:
    if not isinstance(rubric, dict) or set(rubric) != {"A", "B"}:
        return False
    for side in rubric.values():
        if (not isinstance(side, dict) or set(side) != {"scores", "source_supported"}
                or type(side["source_supported"]) is not bool):
            return False
        scores = side["scores"]
        if (not isinstance(scores, dict) or set(scores) != set(RUBRIC)
                or any(type(score) is not int or score not in (0, 1, 2)
                       for score in scores.values())):
            return False
    return True


def _competitor_identity_snapshot(competitor: object) -> dict:
    """Retain only the nine required, comparable run-identity fields."""
    if not isinstance(competitor, dict):
        raise EvidenceError("competitor identity is missing")
    for field in ("product", "product_version", "model", "run_started_at", "release_id"):
        if not isinstance(competitor.get(field), str) or not competitor[field].strip():
            raise EvidenceError("competitor identity incomplete: " + field)
    if not timestamp_ok(competitor["run_started_at"]):
        raise EvidenceError("competitor run_started_at must be a timezone-aware nonfuture timestamp")
    limit = competitor.get("time_limit_seconds")
    source_digest = competitor.get("source_set_sha256")
    if (not isinstance(source_digest, str) or SHA.fullmatch(source_digest) is None
            or type(limit) is not int or limit <= 0):
        raise EvidenceError("competitor sources/time ceiling not comparable")
    for field in ("manifest_sha256", "rollout_manifest_sha256"):
        if not isinstance(competitor.get(field), str) or SHA.fullmatch(competitor[field]) is None:
            raise EvidenceError("competitor comparison is not bound to frozen candidate manifest")
    return {field: competitor[field] for field in (
        "product", "product_version", "model", "run_started_at", "source_set_sha256",
        "time_limit_seconds", "release_id", "rollout_manifest_sha256", "manifest_sha256",
    )}


def validate_competitor_identity(competitor: object, manifest: dict, manifest_sha256: str) -> dict:
    identity = _competitor_identity_snapshot(competitor)
    if (identity["source_set_sha256"] != manifest["source_set_sha256"]
            or identity["time_limit_seconds"] != manifest["time_limit_seconds"]):
        raise EvidenceError("competitor sources/time ceiling not comparable")
    if (identity["manifest_sha256"] != manifest_sha256
            or identity["release_id"] != manifest["release_id"]
            or identity["rollout_manifest_sha256"] != manifest["rollout_manifest_sha256"]):
        raise EvidenceError("competitor comparison is not bound to frozen candidate manifest")
    return identity


def _receipt_competitor_identity_ok(receipt: dict) -> bool:
    try:
        identity = _competitor_identity_snapshot(receipt.get("competitor_identity"))
        return (receipt["competitor_identity"] == identity
                and identity["manifest_sha256"] == receipt.get("manifest_sha256")
                and canonical_sha256(identity) == receipt.get("competitor_identity_sha256"))
    except EvidenceError:
        return False


def _packet_prepared_at_ok(receipt: dict) -> bool:
    identity = receipt.get("competitor_identity")
    return (
        isinstance(identity, dict)
        and timestamp_ok(receipt.get("packet_prepared_at"))
        and timestamp_strictly_after(identity.get("run_started_at"), receipt["packet_prepared_at"])
    )


def _competitor_attempt_ok(attempt: object, identity: object, *, packet_prepared_at: str | None = None) -> bool:
    """Require a genuinely dated successful attempt within the frozen ceiling."""
    from datetime import timedelta

    if (not isinstance(attempt, dict)
            or set(attempt) != {"attempt_status", "attempt_started_at", "attempt_finished_at"}
            or attempt["attempt_status"] != "succeeded" or not isinstance(identity, dict)):
        return False
    start, finish = attempt["attempt_started_at"], attempt["attempt_finished_at"]
    limit = identity.get("time_limit_seconds")
    if (type(limit) is not int or not 1 <= limit <= 3600
            or not timestamp_order_ok(identity.get("run_started_at"), start)
            or not timestamp_order_ok(start, finish)
            or (packet_prepared_at is not None
                and not timestamp_strictly_after(finish, packet_prepared_at))):
        return False
    begin = datetime.fromisoformat(start.replace("Z", "+00:00")).astimezone(timezone.utc)
    end = datetime.fromisoformat(finish.replace("Z", "+00:00")).astimezone(timezone.utc)
    return end - begin <= timedelta(seconds=limit)


def _competitor_attempt_snapshot(row: dict) -> dict:
    return {key: row.get(key) for key in ("attempt_status", "attempt_started_at", "attempt_finished_at")}


def competitor_ledger(cases: list[dict], outputs: list[dict], *, manifest: dict,
                      manifest_sha256: str, competitor: dict) -> dict[str, str]:
    """Hash the exact comparable competitor draft object for every frozen task."""
    validate_competitor_identity(competitor, manifest, manifest_sha256)
    ids = {case["case_id"] for case in cases}
    indexed = _unique_rows(outputs, "case_id", ids, 40)
    by_id = {case["case_id"]: case for case in cases}
    hashes = {}
    for cid, row in indexed.items():
        if row.get("manifest_sha256") != manifest_sha256:
            raise EvidenceError("competitor output is not bound to frozen manifest digest: " + cid)
        output = row.get("output")
        if not isinstance(output, dict):
            raise EvidenceError("competitor output must be a comparable response object: " + cid)
        if not _competitor_attempt_ok(_competitor_attempt_snapshot(row), competitor):
            raise EvidenceError("competitor attempt must be successful within the matched time ceiling: " + cid)
        try:
            encoded = json.dumps(output, ensure_ascii=False, sort_keys=True,
                                 separators=(",", ":"), allow_nan=False).encode("utf-8")
        except (TypeError, ValueError, RecursionError) as exc:
            raise EvidenceError("invalid competitor output encoding: " + cid) from exc
        if len(encoded) > by_id[cid]["max_output_bytes"]:
            raise EvidenceError("competitor output exceeds task bound: " + cid)
        hashes[cid] = hashlib.sha256(encoded).hexdigest()
    return hashes


def prepare_blind(cases: list[dict], manifest: dict, candidate: list[dict], competitor: list[dict],
                  *, blinding_key: bytes, manifest_sha256: str,
                  competitor_identity: dict, candidate_outputs_sha256: str,
                  competitor_outputs_sha256: str,
                  packet_prepared_at: str | None = None) -> tuple[list[dict], dict]:
    """Create the anonymized packet and a separate D-only mapping receipt."""
    if not isinstance(blinding_key, bytes) or len(blinding_key) != 32:
        raise EvidenceError("independent D-controlled secret mapping required for comparator")
    for field, digest in (("manifest", manifest_sha256),
                          ("candidate output file", candidate_outputs_sha256),
                          ("competitor output file", competitor_outputs_sha256)):
        if not isinstance(digest, str) or SHA.fullmatch(digest) is None:
            raise EvidenceError(field + " SHA-256 is required")
    competitor_identity = validate_competitor_identity(competitor_identity, manifest, manifest_sha256)
    if (not isinstance(cases, list) or len(cases) != 40
            or any(not isinstance(case, dict) or not isinstance(case.get("case_id"), str)
                   or case.get("language") not in ("bn", "en") for case in cases)):
        raise EvidenceError("invalid comparison language partition")
    ids = {case["case_id"] for case in cases}
    if len(ids) != 40 or Counter(case["language"] for case in cases) != {"bn": 20, "en": 20}:
        raise EvidenceError("invalid comparison language partition")
    candidate_rows = _unique_rows(candidate, "case_id", ids, 40)
    competitor_rows = _unique_rows(competitor, "case_id", ids, 40)
    by_id = {case["case_id"]: case for case in cases}
    candidate_hashes = {}
    competitor_hashes = competitor_ledger(
        cases, competitor, manifest=manifest, manifest_sha256=manifest_sha256,
        competitor=competitor_identity,
    )
    for cid, row in candidate_rows.items():
        if row.get("manifest_sha256") != manifest_sha256:
            raise EvidenceError("candidate output is not bound to frozen manifest digest: " + cid)
        if (row.get("attempt_status", "succeeded") != "succeeded"
                or not attempt_within_time_limit(row, manifest.get("time_limit_seconds"))):
            raise EvidenceError("blind candidate attempt must be successful within the frozen time limit: " + cid)
        output = row.get("output")
        if not isinstance(output, dict):
            raise EvidenceError("blind comparison requires an actual candidate response object: " + cid)
        try:
            encoded = json.dumps(output, ensure_ascii=False, sort_keys=True,
                                 separators=(",", ":"), allow_nan=False).encode("utf-8")
        except (TypeError, ValueError, RecursionError) as exc:
            raise EvidenceError("invalid candidate response encoding: " + cid) from exc
        if len(encoded) > by_id[cid]["max_output_bytes"]:
            raise EvidenceError("candidate output exceeds task bound: " + cid)
        candidate_hashes[cid] = hashlib.sha256(encoded).hexdigest()

    if packet_prepared_at is None:
        packet_prepared_at = datetime.now(timezone.utc).isoformat()
    if (not timestamp_ok(packet_prepared_at)
            or not timestamp_strictly_after(competitor_identity["run_started_at"], packet_prepared_at)):
        raise EvidenceError("blind packet preparation timestamp must follow the competitor run start")
    for cid, row in candidate_rows.items():
        if (not timestamp_ok(row.get("attempt_finished_at"))
                or not timestamp_strictly_after(row["attempt_finished_at"], packet_prepared_at)):
            raise EvidenceError("blind packet preparation must follow the original candidate attempt finish: " + cid)

    for cid, row in competitor_rows.items():
        if not _competitor_attempt_ok(_competitor_attempt_snapshot(row), competitor_identity,
                                      packet_prepared_at=packet_prepared_at):
            raise EvidenceError("competitor attempt finish must precede packet preparation: " + cid)

    packet = []
    case_bindings = []
    for case in cases:
        cid = case["case_id"]
        values = {"candidate": candidate_rows[cid]["output"],
                  "competitor": competitor_rows[cid]["output"]}
        positions = {}
        for position, (left, right) in position_map(
            cid, manifest["corpus_sha256"], blinding_key=blinding_key,
        ).items():
            response_a_sha256 = candidate_hashes[cid] if left == "candidate" else competitor_hashes[cid]
            response_b_sha256 = candidate_hashes[cid] if right == "candidate" else competitor_hashes[cid]
            positions[position] = {
                "candidate_position": "A" if left == "candidate" else "B",
                "response_a_sha256": response_a_sha256,
                "response_b_sha256": response_b_sha256,
            }
            packet.append({
                "case_id": cid, "position": position,
                "response_a": values[left], "response_b": values[right],
                "response_a_sha256": response_a_sha256,
                "response_b_sha256": response_b_sha256,
            })
        case_bindings.append({
            "case_id": cid,
            "candidate_output_sha256": candidate_hashes[cid],
            "competitor_output_sha256": competitor_hashes[cid],
            "competitor_attempt": _competitor_attempt_snapshot(competitor_rows[cid]),
            "positions": positions,
        })
    packet_bytes = (json.dumps(packet, ensure_ascii=False, sort_keys=True,
                               indent=2, allow_nan=False) + "\n").encode("utf-8")
    receipt = {
        "schema_version": 4,
        "manifest_sha256": manifest_sha256,
        "candidate_outputs_sha256": candidate_outputs_sha256,
        "competitor_outputs_sha256": competitor_outputs_sha256,
        "packet_sha256": hashlib.sha256(packet_bytes).hexdigest(),
        "packet_prepared_at": packet_prepared_at,
        "competitor_identity": competitor_identity,
        "competitor_identity_sha256": canonical_sha256(competitor_identity),
        "case_bindings": case_bindings,
    }
    return packet, receipt


def immutable_sha256(value: object) -> str:
    try:
        content = (json.dumps(value, ensure_ascii=False, sort_keys=True,
                              indent=2, allow_nan=False) + "\n").encode("utf-8")
    except (TypeError, ValueError, RecursionError) as exc:
        raise EvidenceError("artifact is not canonical JSON") from exc
    return hashlib.sha256(content).hexdigest()

def blind_packet_matches_receipt(packet: object, receipt: object) -> bool:
    if (not isinstance(packet, list) or len(packet) != 80 or not isinstance(receipt, dict)
            or set(receipt) != {"schema_version", "manifest_sha256", "candidate_outputs_sha256",
                                "competitor_outputs_sha256", "packet_sha256", "case_bindings",
                                "competitor_identity", "competitor_identity_sha256", "packet_prepared_at"}
            or type(receipt.get("schema_version")) is not int or receipt["schema_version"] != 4
            or not _receipt_competitor_identity_ok(receipt)
            or not _packet_prepared_at_ok(receipt)
            or any(not isinstance(receipt.get(field), str) or SHA.fullmatch(receipt[field]) is None
                   for field in ("manifest_sha256", "candidate_outputs_sha256",
                                 "competitor_outputs_sha256", "packet_sha256"))):
        return False
    try:
        if immutable_sha256(packet) != receipt["packet_sha256"]:
            return False
    except EvidenceError:
        return False
    bindings = receipt.get("case_bindings")
    if not isinstance(bindings, list) or len(bindings) != 40:
        return False
    by_case = {}
    for binding in bindings:
        if (not isinstance(binding, dict)
                or set(binding) != {"case_id", "candidate_output_sha256",
                                    "competitor_output_sha256", "positions", "competitor_attempt"}
                or not isinstance(binding.get("case_id"), str) or not binding["case_id"].strip()
                or binding["case_id"] in by_case
                or any(not isinstance(binding.get(field), str) or SHA.fullmatch(binding[field]) is None
                       for field in ("candidate_output_sha256", "competitor_output_sha256"))):
            return False
        if not _competitor_attempt_ok(binding["competitor_attempt"], receipt["competitor_identity"],
                                      packet_prepared_at=receipt["packet_prepared_at"]):
            return False
        positions = binding["positions"]
        if not isinstance(positions, dict) or set(positions) != {"AB", "BA"}:
            return False
        for position in ("AB", "BA"):
            item = positions[position]
            if (not isinstance(item, dict)
                    or set(item) != {"candidate_position", "response_a_sha256", "response_b_sha256"}
                    or item.get("candidate_position") not in ("A", "B")
                    or any(not isinstance(item.get(field), str) or SHA.fullmatch(item[field]) is None
                           for field in ("response_a_sha256", "response_b_sha256"))):
                return False
        by_case[binding["case_id"]] = binding
    seen = set()
    for row in packet:
        if (not isinstance(row, dict)
                or set(row) != {"case_id", "position", "response_a", "response_b",
                                "response_a_sha256", "response_b_sha256"}
                or not isinstance(row.get("case_id"), str) or row["case_id"] not in by_case
                or row.get("position") not in ("AB", "BA")
                or (row["case_id"], row["position"]) in seen
                or not isinstance(row.get("response_a"), dict)
                or not isinstance(row.get("response_b"), dict)):
            return False
        try:
            a_hash, b_hash = canonical_sha256(row["response_a"]), canonical_sha256(row["response_b"])
        except EvidenceError:
            return False
        if row.get("response_a_sha256") != a_hash or row.get("response_b_sha256") != b_hash:
            return False
        expected = by_case[row["case_id"]]["positions"][row["position"]]
        if (row["response_a_sha256"] != expected["response_a_sha256"]
                or row["response_b_sha256"] != expected["response_b_sha256"]):
            return False
        seen.add((row["case_id"], row["position"]))
    return len(seen) == 80

def verify_blind_bundle(
    packet: object, packet_sha256: str, receipt: object, receipt_sha256: str,
    cases: list[dict], manifest: dict, candidate: list[dict], competitor: list[dict], *,
    blinding_key: bytes, manifest_sha256: str, competitor_identity: dict,
    candidate_outputs_sha256: str, competitor_outputs_sha256: str,
) -> tuple[dict[str, str], dict[str, str]]:
    """Verify the original packet, D-only receipt and both exact JSONL inputs."""
    if not isinstance(receipt, dict):
        raise EvidenceError("D-only packet receipt is missing or malformed")
    if (not isinstance(packet_sha256, str)
            or packet_sha256 != receipt.get("packet_sha256")):
        raise EvidenceError("blind packet digest does not match D-only receipt")
    if (not isinstance(receipt_sha256, str) or SHA.fullmatch(receipt_sha256) is None
            or immutable_sha256(receipt) != receipt_sha256):
        raise EvidenceError("D-only packet receipt digest does not match original receipt bytes")
    if not blind_packet_matches_receipt(packet, receipt):
        raise EvidenceError("blind packet response bytes or position order do not match D-only receipt")
    try:
        expected_packet, expected_receipt = prepare_blind(
            cases, manifest, candidate, competitor, blinding_key=blinding_key,
            manifest_sha256=manifest_sha256, competitor_identity=competitor_identity,
            candidate_outputs_sha256=candidate_outputs_sha256,
            competitor_outputs_sha256=competitor_outputs_sha256,
            packet_prepared_at=receipt.get("packet_prepared_at"),
        )
    except EvidenceError as exc:
        raise EvidenceError(
            "candidate/competitor outputs do not match D-only packet receipt: " + str(exc)
        ) from exc
    if packet != expected_packet:
        raise EvidenceError("blind packet does not match exact candidate/competitor output files")
    if receipt != expected_receipt:
        raise EvidenceError("D-only packet receipt does not match exact candidate/competitor output files")
    candidate_hashes = {
        row["case_id"]: row["candidate_output_sha256"] for row in receipt["case_bindings"]
    }
    competitor_hashes = {
        row["case_id"]: row["competitor_output_sha256"] for row in receipt["case_bindings"]
    }
    return candidate_hashes, competitor_hashes


def _comparison_packet_bindings(
    receipt: object, cases: list[dict], manifest: dict, *, manifest_sha256: str,
    packet_receipt_sha256: str, candidate_output_hashes: dict,
    competitor_output_hashes: dict, candidate_outputs_sha256: str,
    competitor_outputs_sha256: str, blinding_key: bytes, competitor_identity: dict,
) -> dict[str, dict]:
    if (not isinstance(receipt, dict)
            or set(receipt) != {"schema_version", "manifest_sha256", "candidate_outputs_sha256",
                                "competitor_outputs_sha256", "packet_sha256", "case_bindings",
                                "competitor_identity", "competitor_identity_sha256", "packet_prepared_at"}
            or type(receipt.get("schema_version")) is not int or receipt["schema_version"] != 4
            or not _receipt_competitor_identity_ok(receipt)
            or not _packet_prepared_at_ok(receipt)
            or not isinstance(manifest_sha256, str) or SHA.fullmatch(manifest_sha256) is None
            or not isinstance(candidate_outputs_sha256, str) or SHA.fullmatch(candidate_outputs_sha256) is None
            or not isinstance(competitor_outputs_sha256, str) or SHA.fullmatch(competitor_outputs_sha256) is None
            or receipt.get("manifest_sha256") != manifest_sha256
            or receipt.get("candidate_outputs_sha256") != candidate_outputs_sha256
            or receipt.get("competitor_outputs_sha256") != competitor_outputs_sha256
            or receipt.get("competitor_identity") != competitor_identity
            or not isinstance(packet_receipt_sha256, str) or SHA.fullmatch(packet_receipt_sha256) is None
            or not isinstance(receipt.get("packet_sha256"), str) or SHA.fullmatch(receipt["packet_sha256"]) is None):
        raise EvidenceError("D-only blind packet receipt is missing or not bound to exact files")
    try:
        if immutable_sha256(receipt) != packet_receipt_sha256:
            raise EvidenceError("D-only blind packet receipt digest differs from its exact file bytes")
    except EvidenceError as exc:
        if "exact file bytes" in str(exc):
            raise
        raise EvidenceError("D-only blind packet receipt is not canonical JSON") from exc
    ids = {case["case_id"] for case in cases}
    if (not isinstance(candidate_output_hashes, dict) or set(candidate_output_hashes) != ids
            or not isinstance(competitor_output_hashes, dict) or set(competitor_output_hashes) != ids
            or any(not isinstance(digest, str) or SHA.fullmatch(digest) is None
                   for digest in (*candidate_output_hashes.values(), *competitor_output_hashes.values()))):
        raise EvidenceError("candidate/competitor output hash ledger is incomplete")
    rows = receipt.get("case_bindings")
    if not isinstance(rows, list) or len(rows) != 40:
        raise EvidenceError("D-only packet receipt must bind exactly 40 cases")
    indexed = {}
    for row in rows:
        if (not isinstance(row, dict)
                or set(row) != {"case_id", "candidate_output_sha256",
                                "competitor_output_sha256", "positions", "competitor_attempt"}
                or not isinstance(row.get("case_id"), str)
                or row["case_id"] not in ids or row["case_id"] in indexed
                or row.get("candidate_output_sha256") != candidate_output_hashes[row["case_id"]]
                or row.get("competitor_output_sha256") != competitor_output_hashes[row["case_id"]]):
            raise EvidenceError("D-only packet receipt output hash differs from original JSONL")
        if not _competitor_attempt_ok(row["competitor_attempt"], receipt["competitor_identity"],
                                      packet_prepared_at=receipt["packet_prepared_at"]):
            raise EvidenceError("competitor attempt timing in D-only packet receipt is invalid")
        positions = row["positions"]
        if not isinstance(positions, dict) or set(positions) != {"AB", "BA"}:
            raise EvidenceError("D-only packet receipt position mapping is incomplete")
        expected_map = position_map(row["case_id"], manifest["corpus_sha256"], blinding_key=blinding_key)
        for position, (left, right) in expected_map.items():
            item = positions[position]
            expected_position = "A" if left == "candidate" else "B"
            expected_a = row["candidate_output_sha256"] if left == "candidate" else row["competitor_output_sha256"]
            expected_b = row["candidate_output_sha256"] if right == "candidate" else row["competitor_output_sha256"]
            if (not isinstance(item, dict)
                    or set(item) != {"candidate_position", "response_a_sha256", "response_b_sha256"}
                    or item.get("candidate_position") != expected_position
                    or item.get("response_a_sha256") != expected_a
                    or item.get("response_b_sha256") != expected_b):
                raise EvidenceError("D-only packet receipt response mapping differs from blinded output hashes")
        indexed[row["case_id"]] = row
    if list(indexed) != [case["case_id"] for case in cases]:
        raise EvidenceError("D-only packet receipt case order or partition differs from frozen holdout")
    return indexed

def _comparison_vote_receipt(row: dict, role: str, identity: str, mapping: tuple,
                             packet_sha256: str, expected_position: dict,
                             packet_prepared_at: str) -> dict:
    if reviewer_identity(identity) != identity:
        raise EvidenceError("invalid normalized comparative reviewer identity")
    rubric = row.get("rubric")
    if not _comparison_rubric_ok(rubric):
        raise EvidenceError("blinded comparative rubric requires four integer scores and source verdict for A and B")
    preference = row["preference"]
    if preference != "tie" and not rubric[preference]["source_supported"]:
        raise EvidenceError("cannot prefer an unsupported comparative response")
    if (row.get("packet_sha256") != packet_sha256
            or row.get("response_a_sha256") != expected_position["response_a_sha256"]
            or row.get("response_b_sha256") != expected_position["response_b_sha256"]
            or expected_position["candidate_position"] != ("A" if mapping[0] == "candidate" else "B")):
        raise EvidenceError("comparative judgment is not bound to the exact packet response hashes")
    timestamp_field = "reviewed_at" if role == "reviewer_id" else "adjudicated_at"
    observed_at = row.get(timestamp_field)
    if (not timestamp_ok(observed_at)
            or not timestamp_strictly_after(packet_prepared_at, observed_at)):
        raise EvidenceError("comparative judgment timestamp must follow exact packet preparation")
    return {role: identity, "position": row["position"], "preference": preference,
            timestamp_field: observed_at,
            "candidate_position": expected_position["candidate_position"],
            "packet_sha256": packet_sha256,
            "response_a_sha256": expected_position["response_a_sha256"],
            "response_b_sha256": expected_position["response_b_sha256"],
            "rubric": {side: {"scores": dict(ratings["scores"]),
                              "source_supported": ratings["source_supported"]}
                       for side, ratings in rubric.items()},
            "evidence_note_sha256": hashlib.sha256(row["evidence_note"].encode("utf-8")).hexdigest()}


def _comparison_receipt_choice(vote: object, role: str) -> str | None:
    timestamp_field = "reviewed_at" if role == "reviewer_id" else "adjudicated_at"
    if (not isinstance(vote, dict)
            or set(vote) != {role, "position", "preference", "candidate_position", "rubric",
                             "evidence_note_sha256", "packet_sha256",
                             "response_a_sha256", "response_b_sha256", timestamp_field}
            or reviewer_identity(vote[role]) is None or reviewer_identity(vote[role]) != vote[role]
            or vote["position"] not in ("AB", "BA") or vote["candidate_position"] not in ("A", "B")
            or vote["preference"] not in ("A", "B", "tie")
            or not timestamp_ok(vote[timestamp_field])
            or not isinstance(vote["evidence_note_sha256"], str)
            or SHA.fullmatch(vote["evidence_note_sha256"]) is None
            or any(not isinstance(vote.get(field), str) or SHA.fullmatch(vote[field]) is None
                   for field in ("packet_sha256", "response_a_sha256", "response_b_sha256"))
            or not _comparison_rubric_ok(vote["rubric"])):
        return None
    pref = vote["preference"]
    if pref == "tie":
        return "tie"
    if not vote["rubric"][pref]["source_supported"]:
        return None
    return "candidate" if pref == vote["candidate_position"] else "competitor"


def _comparison_case_evidence_ok(
    value: dict, expected_cases: dict | None,
    expected_candidate_output_hashes: dict | None,
) -> bool:
    cases = value.get("case_results")
    packet_prepared_at = value.get("packet_prepared_at")
    if not timestamp_ok(packet_prepared_at):
        return False
    if (expected_candidate_output_hashes is not None
            and (not isinstance(expected_candidate_output_hashes, dict)
                 or any(not isinstance(digest, str) or SHA.fullmatch(digest) is None
                        for digest in expected_candidate_output_hashes.values()))):
        return False
    if (not isinstance(cases, list) or len(cases) != 40
            or type(value.get("reviewer_count")) is not int or value["reviewer_count"] != 2):
        return False
    seen = {}
    fixed_reviewers = None
    contested = []
    counts = {lang: {"wins": 0, "ties": 0, "losses": 0, "unresolved": 0} for lang in ("bn", "en")}
    packet_sha256 = value.get("packet_sha256")
    for case in cases:
        required = {"case_id", "language", "candidate_output_sha256", "competitor_output_sha256",
                    "packet_positions", "judgments", "adjudication", "outcome", "competitor_attempt"}
        if (not isinstance(case, dict) or set(case) != required
                or not isinstance(case.get("case_id"), str) or not case["case_id"].strip()
                or case["case_id"] in seen or case.get("language") not in ("bn", "en")
                or not isinstance(case.get("judgments"), list) or len(case["judgments"]) != 4
                or any(not isinstance(case.get(field), str) or SHA.fullmatch(case[field]) is None
                       for field in ("candidate_output_sha256", "competitor_output_sha256"))):
            return False
        if not _competitor_attempt_ok(case["competitor_attempt"], value.get("competitor_identity"),
                                      packet_prepared_at=packet_prepared_at):
            return False
        cid, lang = case["case_id"], case["language"]
        if (expected_candidate_output_hashes is not None
                and case["candidate_output_sha256"] != expected_candidate_output_hashes.get(cid)):
            return False
        packet_positions = case["packet_positions"]
        if not isinstance(packet_positions, dict) or set(packet_positions) != {"AB", "BA"}:
            return False
        for position in ("AB", "BA"):
            item = packet_positions[position]
            if (not isinstance(item, dict)
                    or set(item) != {"candidate_position", "response_a_sha256", "response_b_sha256"}
                    or item.get("candidate_position") not in ("A", "B")
                    or any(not isinstance(item.get(field), str) or SHA.fullmatch(item[field]) is None
                           for field in ("response_a_sha256", "response_b_sha256"))):
                return False
            expected_a = case["candidate_output_sha256"] if item["candidate_position"] == "A" else case["competitor_output_sha256"]
            expected_b = case["candidate_output_sha256"] if item["candidate_position"] == "B" else case["competitor_output_sha256"]
            if item["response_a_sha256"] != expected_a or item["response_b_sha256"] != expected_b:
                return False
        if (packet_positions["AB"]["candidate_position"] == packet_positions["BA"]["candidate_position"]
                or packet_positions["AB"]["response_a_sha256"] != packet_positions["BA"]["response_b_sha256"]
                or packet_positions["AB"]["response_b_sha256"] != packet_positions["BA"]["response_a_sha256"]):
            return False
        seen[cid] = lang
        keys, positions, choices = set(), {}, set()
        for vote in case["judgments"]:
            choice = _comparison_receipt_choice(vote, "reviewer_id")
            if choice is None:
                return False
            key = (vote["reviewer_id"], vote["position"])
            if (key in keys or positions.setdefault(vote["position"], vote["candidate_position"]) != vote["candidate_position"]
                    or not timestamp_strictly_after(packet_prepared_at, vote["reviewed_at"])
                    or vote["packet_sha256"] != packet_sha256
                    or vote["candidate_position"] != packet_positions[vote["position"]]["candidate_position"]
                    or vote["response_a_sha256"] != packet_positions[vote["position"]]["response_a_sha256"]
                    or vote["response_b_sha256"] != packet_positions[vote["position"]]["response_b_sha256"]):
                return False
            keys.add(key)
            choices.add(choice)
        reviewers = {reviewer for reviewer, _ in keys}
        if (len(reviewers) != 2 or keys != {(r, order) for r in reviewers for order in ("AB", "BA")}
                or positions["AB"] == positions["BA"]):
            return False
        if fixed_reviewers is None:
            fixed_reviewers = reviewers
        if reviewers != fixed_reviewers:
            return False
        adjudication = case["adjudication"]
        if len(choices) == 1:
            if adjudication is not None:
                return False
            outcome = next(iter(choices))
        else:
            contested.append(cid)
            outcome = _comparison_receipt_choice(adjudication, "adjudicator_id")
            if (outcome is None or adjudication["adjudicator_id"] in reviewers
                    or not timestamp_strictly_after(packet_prepared_at, adjudication["adjudicated_at"])
                    or any(not timestamp_strictly_after(vote["reviewed_at"], adjudication["adjudicated_at"])
                           for vote in case["judgments"])
                    or adjudication["candidate_position"] != positions[adjudication["position"]]
                    or adjudication["packet_sha256"] != packet_sha256
                    or adjudication["candidate_position"] != packet_positions[adjudication["position"]]["candidate_position"]
                    or adjudication["response_a_sha256"] != packet_positions[adjudication["position"]]["response_a_sha256"]
                    or adjudication["response_b_sha256"] != packet_positions[adjudication["position"]]["response_b_sha256"]):
                return False
        if case["outcome"] != outcome:
            return False
        counts[lang][{"candidate": "wins", "tie": "ties", "competitor": "losses"}[outcome]] += 1
    return (counts == value["by_language"]
            and (expected_cases is None or seen == expected_cases)
            and (expected_candidate_output_hashes is None or set(expected_candidate_output_hashes) == set(seen))
            and value.get("position_swap_inconsistent_cases") == sorted(contested)
            and type(value.get("disagreements_adjudicated")) is int
            and value["disagreements_adjudicated"] == len(contested)
            and value.get("remaining_disagreements") == [])


def _comparison_private_receipt_ok(value: dict) -> bool:
    """Reconstruct the original immutable D-only receipt, not just its digest shape.

    The caller has already validated the case results and file-digest fields.
    Authenticating the original receipt bytes still belongs to independent D.
    """
    if not _receipt_competitor_identity_ok(value) or not _packet_prepared_at_ok(value):
        return False
    identity = value["competitor_identity"]
    if (value.get("competitor_product_version") != identity["product_version"]
            or value.get("source_set_sha256") != identity["source_set_sha256"]
            or type(value.get("time_limit_seconds")) is not int
            or value["time_limit_seconds"] != identity["time_limit_seconds"]):
        return False
    receipt = {
        "schema_version": 4,
        **{field: value[field] for field in (
            "manifest_sha256", "candidate_outputs_sha256", "competitor_outputs_sha256",
            "packet_sha256", "packet_prepared_at", "competitor_identity", "competitor_identity_sha256",
        )},
        "case_bindings": [
            {"case_id": case["case_id"],
             "candidate_output_sha256": case["candidate_output_sha256"],
             "competitor_output_sha256": case["competitor_output_sha256"],
             "competitor_attempt": case["competitor_attempt"],
             "positions": case["packet_positions"]}
            for case in value["case_results"]
        ],
    }
    try:
        return immutable_sha256(receipt) == value["packet_receipt_sha256"]
    except EvidenceError:
        return False


def comparison_evidence_recorded(
    value: object, *, expected_cases: dict | None = None,
    expected_candidate_output_hashes: dict | None = None,
    expected_candidate_outputs_sha256: str | None = None,
) -> bool:
    """A reproducible comparison or explicitly unavailable competitor access is reportable."""
    if not isinstance(value, dict):
        return False
    if value.get("complete") is False:
        return ("case_results" not in value
                and all(value.get(field) is None for field in (
                    "wins", "ties", "losses", "by_language", "uncertainty",
                    "packet_sha256", "packet_receipt_sha256",
                    "candidate_outputs_sha256", "competitor_outputs_sha256",
                    "competitor_identity", "competitor_identity_sha256", "packet_prepared_at",
                ))
                and value.get("gap_reason") == "competitor_access_unavailable"
                and isinstance(value.get("comparison_gap"), str)
                and bool(value["comparison_gap"].strip()))
    if value.get("complete") is not True:
        return False
    for field in ("packet_sha256", "packet_receipt_sha256", "candidate_outputs_sha256",
                  "competitor_outputs_sha256", "manifest_sha256"):
        if not isinstance(value.get(field), str) or SHA.fullmatch(value[field]) is None:
            return False
    if not timestamp_ok(value.get("packet_prepared_at")):
        return False
    if (expected_candidate_outputs_sha256 is not None
            and value["candidate_outputs_sha256"] != expected_candidate_outputs_sha256):
        return False
    fields = ("wins", "ties", "losses")
    by_language = value.get("by_language")
    if not isinstance(by_language, dict) or set(by_language) != {"bn", "en"}:
        return False
    for counts in by_language.values():
        if (not isinstance(counts, dict) or set(counts) != {*fields, "unresolved"}
                or any(type(counts[field]) is not int or counts[field] < 0
                       for field in (*fields, "unresolved"))
                or counts["unresolved"] != 0
                or sum(counts[field] for field in fields) != 20):
            return False
    if not all(type(value.get(field)) is int
               and value[field] == sum(counts[field] for counts in by_language.values())
               for field in fields):
        return False
    if not _comparison_case_evidence_ok(value, expected_cases, expected_candidate_output_hashes):
        return False
    if not _comparison_private_receipt_ok(value):
        return False
    uncertainty = value.get("uncertainty")
    expected = _comparison_uncertainty(value["wins"], by_language)
    if not isinstance(uncertainty, dict) or uncertainty != expected:
        return False
    return all(type(uncertainty[group][field]) is int
               for group in ("overall", "bn", "en")
               for field in ("n", "lower_bps", "upper_bps"))


def read_blinding_key(path: Path) -> bytes:
    """External secret custody, separate from reviewer packets and the repo."""
    outside_repo(path)
    key, file_mode = _read_evidence_bytes(path)
    if len(key) != 32:
        raise EvidenceError("blind mapping requires a separate 32-byte D-controlled key")
    mode = file_mode & 0o777
    if not mode & 0o400 or mode & 0o077:
        raise EvidenceError("blinding key must be private to D (0600 or 0400)")
    return key


def position_map(case_id: str, corpus_sha256: str, *, blinding_key: bytes) -> dict:
    if not isinstance(blinding_key, bytes) or len(blinding_key) != 32:
        raise EvidenceError("secret 32-byte blinding key required")
    bit = hmac.digest(blinding_key, (corpus_sha256 + ":" + case_id).encode(), "sha256")[-1] & 1
    return {"AB": ("candidate", "competitor") if bit == 0 else ("competitor", "candidate"),
            "BA": ("competitor", "candidate") if bit == 0 else ("candidate", "competitor")}


def compare(
    cases: list[dict], manifest: dict, competitor: dict | None, rows: list[dict] | None,
    adjudications: list[dict] | None = None, *, blinding_key: bytes | None = None,
    manifest_sha256: str | None = None, access_gap: str | None = None,
    packet_receipt: dict | None = None, packet_receipt_sha256: str | None = None,
    candidate_output_hashes: dict | None = None, competitor_output_hashes: dict | None = None,
    candidate_outputs_sha256: str | None = None, competitor_outputs_sha256: str | None = None,
) -> dict:
    if competitor is None and rows is None:
        if adjudications is not None and adjudications != []:
            raise EvidenceError("competitor access gap cannot include comparative adjudication")
        if any(value is not None for value in (
            packet_receipt, packet_receipt_sha256, candidate_output_hashes,
            competitor_output_hashes, candidate_outputs_sha256, competitor_outputs_sha256,
        )):
            raise EvidenceError("competitor access gap cannot include a blind packet receipt")
        if isinstance(access_gap, str) and access_gap.strip():
            return {"complete": False, "comparison_gap": access_gap.strip(),
                    "gap_reason": "competitor_access_unavailable",
                    "wins": None, "ties": None, "losses": None}
        return {"complete": False, "comparison_gap": "competitor access gap not explicitly documented",
                "gap_reason": "unrecorded", "wins": None, "ties": None, "losses": None}
    if competitor is None or rows is None:
        return {"complete": False, "comparison_gap": "competitor metadata or blinded judgments missing",
                "gap_reason": "incomplete_evidence", "wins": None, "ties": None, "losses": None}
    if not isinstance(blinding_key, bytes) or len(blinding_key) != 32:
        raise EvidenceError("independent D-controlled secret mapping required for comparator")
    if not isinstance(manifest_sha256, str) or SHA.fullmatch(manifest_sha256) is None:
        raise EvidenceError("frozen manifest digest required for blinded comparison")
    competitor = validate_competitor_identity(competitor, manifest, manifest_sha256)
    if not isinstance(rows, list) or len(rows) != 160:
        raise EvidenceError("two reviewers and both swapped positions required for 40 tasks")
    if (not isinstance(cases, list) or len(cases) != 40
            or any(not isinstance(case, dict) or not isinstance(case.get("case_id"), str)
                   or not case["case_id"].strip() or case.get("language") not in ("bn", "en")
                   for case in cases)):
        raise EvidenceError("invalid comparison language partition")
    language_by_case = {case["case_id"]: case["language"] for case in cases}
    if len(language_by_case) != 40 or Counter(language_by_case.values()) != {"bn": 20, "en": 20}:
        raise EvidenceError("invalid comparison language partition")
    bindings = _comparison_packet_bindings(
        packet_receipt, cases, manifest, manifest_sha256=manifest_sha256,
        packet_receipt_sha256=packet_receipt_sha256,
        candidate_output_hashes=candidate_output_hashes,
        competitor_output_hashes=competitor_output_hashes,
        candidate_outputs_sha256=candidate_outputs_sha256,
        competitor_outputs_sha256=competitor_outputs_sha256,
        blinding_key=blinding_key, competitor_identity=competitor,
    )
    ids = set(language_by_case)
    judgments = defaultdict(dict)
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("case_id"), str):
            raise EvidenceError("invalid blinded judgment identity")
        cid, reviewer, order = row.get("case_id"), reviewer_identity(row.get("reviewer_id")), row.get("position")
        if cid not in ids or reviewer is None or order not in ("AB", "BA"):
            raise EvidenceError("invalid blinded judgment identity")
        if (row.get("preference") not in ("A", "B", "tie")
                or not isinstance(row.get("evidence_note"), str) or not row["evidence_note"].strip()):
            raise EvidenceError("blinded judgment needs preference and evidence")
        key = (reviewer, order)
        if key in judgments[cid]:
            raise EvidenceError("duplicate blinded judgment")
        judgments[cid][key] = row
    reviewers = {key[0] for values in judgments.values() for key in values}
    if len(reviewers) != 2 or any(
        set(values) != {(reviewer, order) for reviewer in reviewers for order in ("AB", "BA")}
        for values in judgments.values()
    ):
        raise EvidenceError("balanced blind positioning/reviewers incomplete")
    outcomes, receipts, adjudication_receipts = {}, {}, {}
    inconsistent = []
    for cid, values in judgments.items():
        mapping = position_map(cid, manifest["corpus_sha256"], blinding_key=blinding_key)
        receipts[cid] = [
            _comparison_vote_receipt(
                row, "reviewer_id", reviewer, mapping[order],
                packet_receipt["packet_sha256"], bindings[cid]["positions"][order],
                packet_receipt["packet_prepared_at"],
            )
            for (reviewer, order), row in sorted(values.items())
        ]
        choices = [_comparison_receipt_choice(vote, "reviewer_id") for vote in receipts[cid]]
        if len(set(choices)) != 1:
            inconsistent.append(cid)
        else:
            outcomes[cid] = choices[0]
    contested = set(inconsistent)
    adjudications = [] if adjudications is None else adjudications
    if not isinstance(adjudications, list) or any(
        not isinstance(row, dict) or not isinstance(row.get("case_id"), str) for row in adjudications
    ):
        raise EvidenceError("invalid comparative adjudication identity")
    resolutions = _unique_rows(adjudications, "case_id", contested, len(adjudications))
    for cid, row in resolutions.items():
        adjudicator = reviewer_identity(row.get("adjudicator_id"))
        if (adjudicator is None or adjudicator in reviewers
                or row.get("position") not in ("AB", "BA")
                or row.get("preference") not in ("A", "B", "tie")
                or not isinstance(row.get("evidence_note"), str) or not row["evidence_note"].strip()):
            raise EvidenceError("blind comparative adjudication needs an independent third reviewer and source rationale")
        order = row["position"]
        mapped = position_map(cid, manifest["corpus_sha256"], blinding_key=blinding_key)[order]
        receipt = _comparison_vote_receipt(
            row, "adjudicator_id", adjudicator, mapped,
            packet_receipt["packet_sha256"], bindings[cid]["positions"][order],
            packet_receipt["packet_prepared_at"],
        )
        if any(not timestamp_strictly_after(vote["reviewed_at"], receipt["adjudicated_at"])
               for vote in receipts[cid]):
            raise EvidenceError("comparative adjudication timestamp must follow all four original reviewer judgments")
        adjudication_receipts[cid] = receipt
        outcomes[cid] = _comparison_receipt_choice(receipt, "adjudicator_id")
    remaining = sorted(contested - set(resolutions))
    votes = Counter(outcomes.values())
    by_language = {
        lang: {"wins": 0, "ties": 0, "losses": 0, "unresolved": 0}
        for lang in ("bn", "en")
    }
    outcome_field = {"candidate": "wins", "tie": "ties", "competitor": "losses"}
    for cid, lang in language_by_case.items():
        by_language[lang][outcome_field.get(outcomes.get(cid), "unresolved")] += 1
    case_results = []
    for cid, lang in language_by_case.items():
        binding = bindings[cid]
        case_results.append({
            "case_id": cid, "language": lang,
            "candidate_output_sha256": binding["candidate_output_sha256"],
            "competitor_output_sha256": binding["competitor_output_sha256"],
            "competitor_attempt": binding["competitor_attempt"],
            "packet_positions": binding["positions"],
            "judgments": receipts[cid],
            "adjudication": adjudication_receipts.get(cid),
            "outcome": outcomes.get(cid),
        })
    return {
        "complete": len(remaining) == 0,
        "reviewer_count": len(reviewers),
        "position_swap_inconsistent_cases": sorted(inconsistent),
        "disagreements_adjudicated": len(resolutions),
        "remaining_disagreements": remaining,
        "wins": votes["candidate"], "ties": votes["tie"], "losses": votes["competitor"],
        "by_language": by_language,
        "case_results": case_results,
        "uncertainty": None if remaining else _comparison_uncertainty(votes["candidate"], by_language),
        "blinding_key_sha256": hashlib.sha256(blinding_key).hexdigest(),
        "candidate_product_version": manifest["candidate_product_version"],
        "competitor_product_version": competitor["product_version"],
        "competitor_identity": dict(competitor),
        "competitor_identity_sha256": packet_receipt["competitor_identity_sha256"],
        "time_limit_seconds": manifest["time_limit_seconds"],
        "source_set_sha256": manifest["source_set_sha256"],
        "manifest_sha256": manifest_sha256,
        "packet_sha256": packet_receipt["packet_sha256"],
        "packet_prepared_at": packet_receipt["packet_prepared_at"],
        "packet_receipt_sha256": packet_receipt_sha256,
        "candidate_outputs_sha256": candidate_outputs_sha256,
        "competitor_outputs_sha256": competitor_outputs_sha256,
    }


def immutable_write(path: Path, obj: object) -> str:
    """Publish one complete private first-run artifact; reruns need a new path."""
    content = (json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()
    write_private_bytes(path, content)
    return hashlib.sha256(content).hexdigest()


def _exact_checkout_revision(root: Path) -> str:
    """Reject observable checkout drift; independent custody remains required."""
    def git(*args: str) -> str:
        return subprocess.run(
            ["git", "--no-optional-locks", "-c", "core.fsmonitor=false",
             "-c", "core.ignorestat=false", "-c", "core.untrackedCache=false", *args],
            cwd=root, text=True, encoding="utf-8", errors="surrogateescape",
            capture_output=True, timeout=10, check=True,
        ).stdout

    try:
        if Path(git("rev-parse", "--show-toplevel").rstrip("\n")).resolve() != root.resolve():
            raise EvidenceError("qualification requires the exact repository root")
        head = git("rev-parse", "--verify", "HEAD^{commit}").strip()
        status = git("status", "--porcelain=v1", "-z", "--untracked-files=all",
                     "--ignore-submodules=none")
        index_entries = git("ls-files", "-v", "-z").split("\0")
        final_head = git("rev-parse", "--verify", "HEAD^{commit}").strip()
    except (OSError, subprocess.SubprocessError) as exc:
        raise EvidenceError("cannot verify exact checkout identity") from exc
    # A nominally clean status can hide assume-unchanged or skip-worktree files.
    if (not REV.fullmatch(head) or final_head != head or status
            or any(entry and not entry.startswith("H ") for entry in index_entries)):
        raise EvidenceError("qualification requires a clean checkout at one exact revision")
    return head


def preflight() -> dict:
    candidate_revision = _exact_checkout_revision(ROOT)
    commands = [
        [sys.executable, "-m", "scripts.release_contract_check"],
        [sys.executable, "-m", "pytest", "-q", "tests/test_ruke_pilot_eval.py", "tests/test_pilot_workflow_eval.py", "tests/test_release_contract.py"],
    ]
    checks = []
    for command in commands:
        try:
            proc = subprocess.run(command, cwd=ROOT, text=True, capture_output=True, timeout=600, check=False)
        except (OSError, subprocess.SubprocessError) as exc:
            raise EvidenceError("repository preflight command did not complete") from exc
        checks.append({"command": command, "exit_code": proc.returncode, "stdout_tail": proc.stdout[-4000:], "stderr_tail": proc.stderr[-2000:]})
    if _exact_checkout_revision(ROOT) != candidate_revision:
        raise EvidenceError("checkout revision changed during repository preflight")
    return {"candidate_revision": candidate_revision,
            "checks": checks, "passed": all(x["exit_code"] == 0 for x in checks)}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("validate-registry", "preflight", "prepare-blind", "evaluate"))
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--heldout", type=Path)
    parser.add_argument("--candidate", type=Path)
    parser.add_argument("--competitor-outputs", type=Path)
    parser.add_argument("--blind-packet", type=Path, help="Exact original reviewer packet (evaluate only)")
    parser.add_argument("--packet-receipt", type=Path, help="D-only packet receipt: output for prepare-blind, input for evaluate")
    parser.add_argument("--blinding-key", type=Path,
                        help="D-only secret 32-byte file outside checkout; never share with judges")
    parser.add_argument("--evidence", type=Path, help="D custody/readbacks plus, for evaluate, reviews, deterministic, operations and comparison")
    parser.add_argument("--report", type=Path, help="New main output file; overwrite is forbidden")
    parser.add_argument("--recovery-report", type=Path,
                        help="New Day 10 recovery artifact output (evaluate only; overwrite is forbidden)")
    parser.add_argument("--holdout-report", type=Path,
                        help="New Day 10 independent holdout artifact output (evaluate only; overwrite is forbidden)")
    parser.add_argument("--regression-rerun", action="store_true")
    args = parser.parse_args(argv)
    manifest = None
    manifest_digest = None
    try:
        if args.action == "validate-registry":
            obj = {"development_registry": len(registry_cases()), "heldout_executed": False}
        elif args.action == "preflight":
            obj = preflight()
        else:
            if not args.manifest or not args.heldout:
                raise EvidenceError("external frozen manifest and heldout required")
            outside_repo(args.manifest)
            if args.report:
                outside_repo(args.report)
            if args.recovery_report:
                outside_repo(args.recovery_report)
                if args.action != "evaluate":
                    raise EvidenceError("--recovery-report is only valid with evaluate")
            if args.holdout_report:
                outside_repo(args.holdout_report)
                if args.action != "evaluate":
                    raise EvidenceError("--holdout-report is only valid with evaluate")
            output_paths = [path for path in (args.report, args.recovery_report, args.holdout_report) if path]
            if args.action == "prepare-blind" and args.packet_receipt:
                output_paths.append(args.packet_receipt)
            if len(output_paths) != len({path.resolve() for path in output_paths}):
                raise EvidenceError("main, recovery, holdout and packet receipt outputs must be different files")
            # Do not access protected D inputs for a run whose publication
            # plan cannot succeed. Check the entire output set before reading
            # any evidence, retaining the atomic writer as the final fence.
            for destination in output_paths:
                if os.path.lexists(destination):
                    raise EvidenceError("qualification output path already exists; choose a new path")
                if not destination.parent.is_dir():
                    raise EvidenceError("qualification output parent directory must already exist")
            if args.action != "evaluate" and args.blind_packet:
                raise EvidenceError("--blind-packet is only valid with evaluate")
            if args.action not in ("prepare-blind", "evaluate") and args.packet_receipt:
                raise EvidenceError("--packet-receipt is only valid with prepare-blind or evaluate")
            if args.evidence:
                outside_repo(args.evidence)
            if args.candidate:
                outside_repo(args.candidate)
            if args.competitor_outputs:
                outside_repo(args.competitor_outputs)
            if args.blind_packet:
                outside_repo(args.blind_packet)
            if args.packet_receipt:
                outside_repo(args.packet_receipt)
            manifest, manifest_digest = _read_json_and_sha256(args.manifest)
            if not isinstance(manifest, dict):
                raise EvidenceError("frozen candidate manifest must be an object")
            if not args.evidence:
                raise EvidenceError("D custody and candidate readback evidence is required before reading heldout bytes")
            evidence_input, evidence_digest = _read_json_and_sha256(args.evidence)
            evidence = validate_evidence_binding(evidence_input, manifest_digest)
            if not custody_receipt_ok(evidence.get("custody"), manifest):
                raise EvidenceError("independent D custody receipt is incomplete; heldout corpus was not read")
            readback_status = validate_candidate_readbacks(manifest, evidence.get("candidate_readbacks"))
            if not source_checks_ok(evidence, manifest):
                raise EvidenceError("exact-head required CI and canonical release contract must pass before reading heldout bytes")
            head = _exact_checkout_revision(ROOT)
            if manifest.get("candidate_revision") != head:
                raise EvidenceError("manifest revision differs from exact checkout head; heldout corpus was not read")
            if args.action == "evaluate":
                require_review_role_separation(evidence, evidence["custody"])
                if not args.candidate:
                    raise EvidenceError("external independently scored evidence and candidate outputs required")
            elif (not args.candidate or not args.competitor_outputs or not args.blinding_key
                    or not args.report or not args.packet_receipt):
                raise EvidenceError("candidate/competitor outputs, D-only key, packet and private receipt paths required")
            cases = validate_manifest(manifest, args.heldout, custody_verified=True)
            if args.action == "prepare-blind":
                candidate_rows, candidate_digest = _read_jsonl_and_sha256(args.candidate)
                candidate_hashes, candidate_usage = candidate_ledger(
                    cases, candidate_rows, manifest_sha256=manifest_digest, manifest=manifest
                )
                if candidate_usage["failed_case_ids"]:
                    raise EvidenceError("candidate run contains failed cases and cannot be blinded for comparison")
                if not generation_identity_ok(evidence):
                    raise EvidenceError("independent generation-identity receipt required before blind review")
                key = read_blinding_key(args.blinding_key)
                competitor_rows, competitor_digest = _read_jsonl_and_sha256(args.competitor_outputs)
                rows, packet_receipt = prepare_blind(
                    cases, manifest, candidate_rows, competitor_rows, blinding_key=key,
                    manifest_sha256=manifest_digest, competitor_identity=evidence.get("competitor"),
                    candidate_outputs_sha256=candidate_digest,
                    competitor_outputs_sha256=competitor_digest,
                )
                receipt_candidate_hashes = {
                    item["case_id"]: item["candidate_output_sha256"]
                    for item in packet_receipt["case_bindings"]
                }
                if receipt_candidate_hashes != candidate_hashes:
                    raise EvidenceError("blind packet candidate output hashes differ from candidate ledger")
                # The packet remains anonymized; the mapping and source identities stay in D custody.
                obj = rows
            else:
                candidate_rows, candidate_digest = _read_jsonl_and_sha256(args.candidate)
                output_hashes, usage = candidate_ledger(
                    cases, candidate_rows, manifest_sha256=manifest_digest,
                    manifest=manifest,
                )
                generation_verified = generation_identity_ok(evidence)
                scores = score_reviews(cases, evidence["reviews"], evidence.get("adjudications", []),
                                       evidence["deterministic"], output_hashes=output_hashes,
                                       failed_case_ids=set(usage["failed_case_ids"]),
                                       case_run_receipts=usage["case_run_receipts"])
                faults = verify_operations(
                    evidence["operations"], manifest["candidate_revision"],
                    manifest_sha256=manifest_digest, release_id=manifest["release_id"],
                    rollout_manifest_sha256=manifest["rollout_manifest_sha256"],
                    run_started_at=manifest["run_started_at"],
                    candidate_manifest=manifest,
                )
                key = read_blinding_key(args.blinding_key) if args.blinding_key else None
                if evidence.get("competitor") is not None and evidence.get("comparisons") is not None:
                    if not args.competitor_outputs or not args.blind_packet or not args.packet_receipt:
                        raise EvidenceError("comparative evaluation requires the original competitor outputs, blind packet and D-only receipt")
                    competitor_rows, competitor_digest = _read_jsonl_and_sha256(args.competitor_outputs)
                    packet_obj, packet_digest = _read_json_and_sha256(args.blind_packet)
                    packet_receipt, packet_receipt_digest = _read_json_and_sha256(args.packet_receipt)
                    candidate_hashes, competitor_hashes = verify_blind_bundle(
                        packet_obj, packet_digest, packet_receipt, packet_receipt_digest,
                        cases, manifest, candidate_rows, competitor_rows,
                        blinding_key=key, manifest_sha256=manifest_digest,
                        competitor_identity=evidence["competitor"],
                        candidate_outputs_sha256=candidate_digest,
                        competitor_outputs_sha256=competitor_digest,
                    )
                    if candidate_hashes != output_hashes:
                        raise EvidenceError("candidate output hashes differ from the first-run candidate ledger")
                    comparative = compare(
                        cases, manifest, evidence.get("competitor"), evidence.get("comparisons"),
                        evidence.get("comparison_adjudications", []), blinding_key=key,
                        manifest_sha256=manifest_digest, packet_receipt=packet_receipt,
                        packet_receipt_sha256=packet_receipt_digest,
                        candidate_output_hashes=output_hashes,
                        competitor_output_hashes=competitor_hashes,
                        candidate_outputs_sha256=candidate_digest,
                        competitor_outputs_sha256=competitor_digest,
                    )
                else:
                    if args.competitor_outputs or args.blind_packet or args.packet_receipt:
                        raise EvidenceError("blind packet files are only valid for a complete comparator submission")
                    comparative = compare(
                        cases, manifest, evidence.get("competitor"), evidence.get("comparisons"),
                        evidence.get("comparison_adjudications", []), blinding_key=key,
                        manifest_sha256=manifest_digest,
                        access_gap=evidence.get("competitor_access_gap"),
                    )
                custody = evidence.get("custody", {})
                isolated = custody_receipt_ok(custody, manifest)
                source_gate = source_checks_ok(evidence, manifest)
                high_severity = evidence.get("unresolved_high_severity_failures", None)
                if not isinstance(high_severity, list):
                    raise EvidenceError("high-severity findings inventory required")
                eligible = bool(readback_status["consistent"] and generation_verified
                                and scores["outcome_gate_pass"] and faults["fault_gate_pass"]
                                and comparison_evidence_recorded(comparative)
                                and isolated and source_gate and not high_severity)
                first_run_scores = day10_first_run_scores(scores, case_run_receipts=usage["case_run_receipts"])
                holdout_receipt = day10_holdout_receipt(
                    manifest, scores, custody, case_run_receipts=usage["case_run_receipts"],
                    manifest_sha256=manifest_digest,
                    generation_identity_verified=generation_verified,
                    generation_identity_receipt_sha256=evidence.get("generation_identity_receipt_sha256"),
                )
                obj = {
                    "schema_version": 2,
                    "result_kind": "regression_validation" if args.regression_rerun else "operator_submitted_first_run",
                    "run_kind": "regression_rerun" if args.regression_rerun else "first_run",
                    "run_id": manifest["run_id"],
                    "run_started_at": manifest["run_started_at"],
                    "release_id": manifest["release_id"],
                    "source_revision": manifest["candidate_revision"],
                    "candidate_revision": manifest["candidate_revision"],
                    "candidate_product_version": manifest["candidate_product_version"],
                    "candidate_model": manifest["candidate_model"],
                    "prompt_version": manifest["prompt_version"],
                    "tool_version": manifest["tool_version"],
                    "time_limit_seconds": manifest["time_limit_seconds"],
                    "source_set_sha256": manifest["source_set_sha256"],
                    "answer_key_sha256": manifest["answer_key_sha256"],
                    "rubric_sha256": manifest["rubric_sha256"],
                    "rollout_manifest_sha256": manifest["rollout_manifest_sha256"],
                    "candidate_identity": manifest["candidate_identity"],
                    "candidate_readbacks": evidence["candidate_readbacks"],
                    "manifest_sha256": manifest_digest,
                    "corpus_sha256": manifest["corpus_sha256"],
                    "input_evidence_sha256": evidence_digest,
                    "candidate_outputs_sha256": candidate_digest,
                    "case_run_receipts": usage["case_run_receipts"],
                    "generation_identity_verified": generation_verified,
                    "generation_identity_receipt_sha256": evidence.get("generation_identity_receipt_sha256"),
                    "day10_holdout": holdout_receipt,
                    "generated_at": datetime.now(timezone.utc).isoformat(),
                    "scores": first_run_scores,
                    "reviewers": scores["reviewers"],
                    "outcomes": scores,
                    "usage": {**{key: value for key, value in usage.items() if key != "case_run_receipts"},
                              "reported_cost_per_accepted_task_microusd":
                              (usage["reported_cost_microusd"] / scores["accepted"]
                               if usage["reported_cost_microusd"] is not None and scores["accepted"] else None)},
                    "operations": faults,
                    "day10_recovery": faults["day10_recovery"],
                    "comparison": comparative,
                    "custody_claim_submitted": bool(isolated),
                    "custody_receipt_sha256": custody.get("receipt_sha256"),
                    "custody_access_log_sha256": custody.get("access_log_sha256"),
                    "custody_exposure_history_sha256": custody.get("exposure_history_sha256"),
                    "custody_frozen_inputs_sha256": custody.get("frozen_inputs_sha256"),
                    "custody_frozen_answers_sha256": custody.get("frozen_answers_sha256"),
                    "custody_rubric_sha256": custody.get("rubric_sha256"),
                    "custody_independently_verified_by_this_program": False,
                    "candidate_readback_consistency_pass": readback_status["consistent"],
                    "repository_checks_reported_pass": source_gate,
                    "unresolved_high_severity_failures": high_severity,
                    "operator_evidence_gate": eligible,
                    "release_authorization": False,
                    "limitations": [
                        "Readback digests prove internal consistency only; C/D must authenticate the API, worker and schema receipts against source systems.",
                        "External human custody, reviewer independence, source comparability and operated traces are not independently verified by this CLI.",
                        "Canonical cohort_release_gate.py and human release authority are still mandatory.",
                        "This report never authorizes activation.",
                    ],
                }
        if args.action in {"prepare-blind", "evaluate"}:
            if _exact_checkout_revision(ROOT) != head:
                raise EvidenceError("checkout revision changed before evidence publication")
        outputs = {}
        if args.report:
            if args.action == "prepare-blind":
                if args.report.exists() or args.packet_receipt.exists():
                    raise EvidenceError("blind packet and D-only receipt paths must both be new files")
                if immutable_sha256(obj) != packet_receipt["packet_sha256"]:
                    raise EvidenceError("blind packet bytes differ from D-only receipt before write")
            digest = immutable_write(args.report, obj)
            outputs.update({"report": str(args.report), "sha256": digest})
            if args.action == "prepare-blind":
                if digest != packet_receipt["packet_sha256"]:
                    raise EvidenceError("written blind packet digest differs from D-only receipt")
                receipt_digest = immutable_write(args.packet_receipt, packet_receipt)
                outputs.update({
                    "manifest_sha256": manifest_digest, "blind_packet_only": True,
                    "packet_sha256": digest, "packet_receipt": str(args.packet_receipt),
                    "packet_receipt_sha256": receipt_digest,
                })
        if args.recovery_report:
            recovery_digest = immutable_write(args.recovery_report, obj["day10_recovery"])
            outputs.update({"recovery_report": str(args.recovery_report),
                            "recovery_sha256": recovery_digest})
        if args.holdout_report:
            holdout_digest = immutable_write(args.holdout_report, obj["day10_holdout"])
            outputs.update({"holdout_report": str(args.holdout_report),
                            "holdout_sha256": holdout_digest})
        if outputs:
            if isinstance(obj, dict):
                outputs["eligible"] = obj.get("operator_evidence_gate", False)
            print(json.dumps(outputs))
        else:
            print(json.dumps(obj, ensure_ascii=False, sort_keys=True))
        if args.action == "evaluate":
            return 0 if obj["operator_evidence_gate"] else 1
        if args.action == "preflight":
            return 0 if obj["passed"] else 1
        return 0
    except (EvidenceError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        failure = {
            "schema_version": 2 if isinstance(manifest, dict) and manifest.get("schema_version") == 2 else 1,
            "error": str(exc),
            "qualified": False,
            "result_kind": "regression_validation" if args.regression_rerun else "operator_submitted_first_run",
            "run_kind": "regression_rerun" if args.regression_rerun else "first_run",
            "release_authorization": False,
        }
        if isinstance(manifest, dict):
            failure.update({
                "run_id": manifest.get("run_id"),
                "release_id": manifest.get("release_id"),
                "source_revision": manifest.get("candidate_revision"),
                "rollout_manifest_sha256": manifest.get("rollout_manifest_sha256"),
                "manifest_sha256": manifest_digest,
            })
        if args.report:
            try:
                outside_repo(args.report)
                digest = immutable_write(args.report, failure)
                print(json.dumps({"report": str(args.report), "sha256": digest, **failure}))
            except (EvidenceError, OSError, ValueError) as save_exc:
                print(json.dumps({**failure, "report_error": str(save_exc)}))
        else:
            print(json.dumps(failure))
        return 2

if __name__ == "__main__":
    raise SystemExit(main())
