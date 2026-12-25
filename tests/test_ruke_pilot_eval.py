"""Day 9 evidence-harness regressions. Test data is synthetic, never a benchmark."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile

import pytest

from scripts.staging_release_freeze import EXPECTED_SCHEMA_REVISION, RUNTIME_CAPABILITY_KEYS
from scripts.day10_release_decision import holdout_ok, recovery_ok
from scripts.ruke_pilot_eval import (
    OPERATED, RUBRIC, EvidenceError, blind_packet_matches_receipt, compare, comparison_evidence_recorded, external_heldout,
    candidate_ledger, canonical_sha256, custody_receipt_ok, day10_first_run_scores,
    day10_holdout_receipt, generation_identity_ok, immutable_write, main,
    position_map, prepare_blind, registry_cases, read_blinding_key, score_reviews, source_checks_ok,
    validate_candidate_identity, validate_candidate_readbacks, validate_evidence_binding,
    validate_manifest, verify_operations, read_json, read_jsonl, strict_json_loads,
)


BLIND_KEY = b"m" * 32  # Synthetic TEST secret; never use for operated comparisons.


def test_day9_json_reader_parses_exact_bytes_it_validated(tmp_path, monkeypatch):
    """A second pathname read must not replace the first validated evidence."""
    path = tmp_path / "evidence.json"
    path.write_text('{"release_id":"frozen"}', encoding="utf-8")
    original_read = Path.read_bytes

    def change_after_digest(self):
        data = original_read(self)
        if self == path:
            path.write_text('{"release_id":"substituted"}', encoding="utf-8")
        return data

    monkeypatch.setattr(Path, "read_bytes", change_after_digest)
    assert read_json(path) == {"release_id": "frozen"}


def test_day9_jsonl_reader_parses_exact_bytes_it_validated(tmp_path, monkeypatch):
    """A second pathname read must not replace JSONL after the bounded read."""
    path = tmp_path / "candidate.jsonl"
    path.write_text('{"case_id":"frozen"}\n', encoding="utf-8")
    original_read = Path.read_bytes

    def change_after_digest(self):
        data = original_read(self)
        if self == path:
            path.write_text('{"case_id":"substituted"}\n', encoding="utf-8")
        return data

    monkeypatch.setattr(Path, "read_bytes", change_after_digest)
    assert read_jsonl(path) == [{"case_id": "frozen"}]



def test_day9_manifest_digest_matches_exact_parsed_json_bytes(tmp_path):
    from scripts.ruke_pilot_eval import _read_json_and_sha256
    path = tmp_path / "manifest.json"
    raw = b'{"release_id": "one","model": "test"}'
    path.write_bytes(raw)
    payload, digest = _read_json_and_sha256(path)
    assert payload == {"release_id": "one", "model": "test"}
    assert digest == hashlib.sha256(raw).hexdigest()


def test_day9_candidate_digest_matches_exact_parsed_jsonl_bytes(tmp_path):
    from scripts.ruke_pilot_eval import _read_jsonl_and_sha256
    path = tmp_path / "candidate.jsonl"
    raw = b'{"case_id":"one"}\n{"case_id":"two"}\n'
    path.write_bytes(raw)
    rows, digest = _read_jsonl_and_sha256(path)
    assert rows == [{"case_id": "one"}, {"case_id": "two"}]
    assert digest == hashlib.sha256(raw).hexdigest()




def test_day9_private_blinding_key_uses_opened_inode_not_second_path_read(external_dir, monkeypatch):
    from scripts.ruke_pilot_eval import read_blinding_key
    path = external_dir / "blind.key"
    path.write_bytes(b"m" * 32)
    path.chmod(0o600)
    original_read = Path.read_bytes

    def malicious_path_read(self):
        return b"n" * 32 if self == path else original_read(self)

    monkeypatch.setattr(Path, "read_bytes", malicious_path_read)
    assert read_blinding_key(path) == b"m" * 32



def test_day9_holdout_parses_only_the_bytes_matching_frozen_digest(external_dir, monkeypatch):
    """Corrupting the second path-based parse cannot change a verified corpus."""
    rows = tasks()
    path = external_dir / "independent-heldout.jsonl"
    original = "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows)
    path.write_text(original, encoding="utf-8")
    path.chmod(0o444)
    expected_digest = hashlib.sha256(original.encode("utf-8")).hexdigest()
    other = deepcopy(rows)
    other[0]["source_sha256"] = "e" * 64
    substituted = "".join(json.dumps(row, sort_keys=True) + "\n" for row in other)
    original_read_text = Path.read_text

    def changed_on_second_read(self, *args, **kwargs):
        if self == path:
            return substituted
        return original_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", changed_on_second_read)
    observed = external_heldout(
        path, corpus_sha256=expected_digest, custody_verified=True,
    )
    assert observed[0]["source_sha256"] == rows[0]["source_sha256"]




def tasks():
    return [
        {"case_id": f"synthetic-{workflow}-{lang}-{i}",
         "workflow": workflow, "language": lang,
         "instruction": "Synthetic source-grounded task for harness testing only",
         "source_id": "synthetic-source", "citation_id": "web-1",
         "source_sha256": "f" * 64, "max_output_bytes": 24000}
        for workflow in ("research_brief", "project_report_email")
        for lang in ("bn", "en") for i in range(10)
    ]


def _candidate_identity_base():
    return {
        "api_source_revision": "a" * 40,
        "worker_source_revision": "a" * 40,
        "api_build_digest": "sha256:" + "1" * 64,
        "worker_build_digest": "sha256:" + "2" * 64,
        "alembic_revision": EXPECTED_SCHEMA_REVISION,
        "provider_id": "deepseek",
        "model_id": "synthetic",
        "task_queue": "synthetic-rukh-staging",
        "prompt_registry_sha256": "3" * 64,
        "tool_registry_sha256": "4" * 64,
        "reviewed_skills_sha256": "5" * 64,
        "context_budget_bytes": 12_288,
        "runtime_capabilities": {key: False for key in RUNTIME_CAPABILITY_KEYS},
        "canonical_only_capabilities": {"suggestion_model_relevance": False},
    }


def _readback_payloads(value):
    identity = value["candidate_identity"]
    common = {
        "release_id": value["release_id"],
        "alembic_revision": identity["alembic_revision"],
        "provider_id": identity["provider_id"],
        "model_id": identity["model_id"],
        "prompt_registry_sha256": identity["prompt_registry_sha256"],
        "tool_registry_sha256": identity["tool_registry_sha256"],
        "reviewed_skills_sha256": identity["reviewed_skills_sha256"],
        "context_budget_bytes": identity["context_budget_bytes"],
        "rollout_manifest_sha256": value["rollout_manifest_sha256"],
        "runtime_capabilities": identity["runtime_capabilities"],
        "canonical_only_capabilities": identity["canonical_only_capabilities"],
    }
    if "task_queue" in identity:
        common["task_queue"] = identity["task_queue"]
    api = {
        **common, "source_revision": identity["api_source_revision"],
        "build_digest": identity["api_build_digest"],
    }
    worker = {
        **common, "source_revision": identity["worker_source_revision"],
        "build_digest": identity["worker_build_digest"],
    }
    schema = {
        "release_id": value["release_id"],
        "source_revision": value["candidate_revision"],
        "migration_revision": identity["alembic_revision"],
        "api_revision": identity["alembic_revision"],
        "worker_revision": identity["alembic_revision"],
        "rollout_manifest_sha256": value["rollout_manifest_sha256"],
    }
    return {"api": api, "worker": worker, "schema": schema}


def manifest():
    value = {
        "schema_version": 2,
        "split": "holdout",
        "release_id": "day9-test-release-001",
        "run_id": "day9-first-run-test-001",
        "candidate_revision": "a" * 40,
        "corpus_sha256": "b" * 64,
        "source_set_sha256": "c" * 64,
        "rollout_manifest_sha256": "d" * 64,
        "answer_key_sha256": "e" * 64,
        "rubric_sha256": "f" * 64,
        "candidate_product_version": "test-1",
        "candidate_model": "synthetic",
        "prompt_version": "synthetic-v1",
        "tool_version": "test-v1",
        "run_started_at": "2026-11-12T00:00:00Z",
        "time_limit_seconds": 60,
        "candidate_identity": _candidate_identity_base(),
    }
    payloads = _readback_payloads(value)
    value["candidate_identity"].update({
        "api_readback_sha256": canonical_sha256(payloads["api"]),
        "worker_readback_sha256": canonical_sha256(payloads["worker"]),
        "schema_readback_sha256": canonical_sha256(payloads["schema"]),
    })
    return value


def candidate_readbacks(value=None):
    value = value or manifest()
    return {
        role: {**payload, "readback_sha256": canonical_sha256(payload)}
        for role, payload in _readback_payloads(value).items()
    }


def reviews_and_checks(cases=None):
    cases = cases or tasks()
    reviews, checks = [], []
    for c in cases:
        cid = c["case_id"]
        checks.append({"case_id": cid, "passed": True, "security_passed": True,
                       "output_sha256": "d" * 64})
        for reviewer in ("D1", "D2"):
            reviews.append({"case_id": cid, "reviewer_id": reviewer,
                            "scores": dict.fromkeys(RUBRIC, 2),
                            "source_supported": True, "evidence_note": "Fixture rationale",
                            "output_sha256": "d" * 64,
                            "reviewed_at": "2026-11-12T00:10:00Z" if reviewer == "D1" else "2026-11-12T00:11:00Z"})
    return reviews, checks


def operations():
    return [
        {"row": i, "scenario": scenario, "candidate_revision": "a" * 40,
         "status": "pass", "execution": "operated",
         "unauthorized_access": False, "unauthorized_mutation": False,
         "trace_sha256": hashlib.sha256(f"scenario-{i}".encode()).hexdigest(),
         "evidence_ref": "sha256:" + hashlib.sha256(f"scenario-{i}".encode()).hexdigest(),
         "observed_at": "2026-11-12T00:00:00Z", "verified_at": "2026-11-12T00:01:00Z",
         "boundaries": {k: {"mode": "real", "instance": "synthetic-test-instance",
                           "trace_sha256": hashlib.sha256(f"boundary-{i}-{k}".encode()).hexdigest()} for k in boundaries}}
        for i, (scenario, boundaries) in OPERATED.items()
    ]


def comparator():
    return {
        "product": "synthetic comparator", "product_version": "test-2026",
        "model": "synthetic", "run_started_at": "2026-11-12T00:00:00Z",
        "source_set_sha256": "c" * 64, "time_limit_seconds": 60,
    }


def blind_rubric():
    return {side: {"scores": dict.fromkeys(RUBRIC, 2), "source_supported": True}
            for side in ("A", "B")}


def _immutable_digest_for_test(value):
    content = (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode("utf-8")
    return hashlib.sha256(content).hexdigest()


def comparison_bundle(cases=None, frozen=None):
    cases, frozen = cases or tasks(), frozen or manifest()
    manifest_digest = "a" * 64
    candidate = [
        {"case_id": row["case_id"], "output": {"answer": "candidate-" + row["case_id"]},
         "manifest_sha256": manifest_digest,
         "attempt_started_at": "2026-11-12T00:07:00Z",
         "attempt_finished_at": "2026-11-12T00:08:00Z"}
        for row in cases
    ]
    competitor_outputs = [
        {"case_id": row["case_id"], "output": {"answer": "competitor-" + row["case_id"]},
         "manifest_sha256": manifest_digest,
         "attempt_status": "succeeded", "attempt_started_at": "2026-11-12T00:04:00Z",
         "attempt_finished_at": "2026-11-12T00:05:00Z"}
        for row in cases
    ]
    competitor_identity = comparator()
    competitor_identity.update(
        manifest_sha256=manifest_digest, release_id=frozen["release_id"],
        rollout_manifest_sha256=frozen["rollout_manifest_sha256"],
    )
    packet, receipt = prepare_blind(
        cases, frozen, candidate, competitor_outputs, blinding_key=BLIND_KEY,
        manifest_sha256=manifest_digest, competitor_identity=competitor_identity,
        candidate_outputs_sha256="b" * 64, competitor_outputs_sha256="c" * 64,
    )
    if "packet_prepared_at" in receipt:
        receipt["packet_prepared_at"] = "2026-11-12T00:09:00Z"
    candidate_hashes = {
        row["case_id"]: hashlib.sha256(json.dumps(
            row["output"], ensure_ascii=False, sort_keys=True, separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")).hexdigest()
        for row in candidate
    }
    competitor_hashes = {
        row["case_id"]: hashlib.sha256(json.dumps(
            row["output"], ensure_ascii=False, sort_keys=True, separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")).hexdigest()
        for row in competitor_outputs
    }
    return {
        "packet": packet, "receipt": receipt,
        "receipt_sha256": _immutable_digest_for_test(receipt),
        "candidate_output_hashes": candidate_hashes,
        "competitor_output_hashes": competitor_hashes,
        "candidate_outputs_sha256": "b" * 64,
        "competitor_outputs_sha256": "c" * 64,
        "manifest_sha256": manifest_digest,
        "competitor_identity": competitor_identity,
        "candidate": candidate, "competitor_outputs": competitor_outputs,
    }


def compare_with_blind(cases, frozen, competitor, rows, adjudications=None, *, bundle=None, **kwargs):
    bundle = bundle or comparison_bundle(cases, frozen)
    competitor = dict(competitor or bundle["competitor_identity"])
    for field in ("manifest_sha256", "release_id", "rollout_manifest_sha256"):
        competitor.setdefault(field, bundle["competitor_identity"][field])
    return compare(
        cases, frozen, competitor, rows, adjudications,
        blinding_key=kwargs.pop("blinding_key", BLIND_KEY),
        manifest_sha256=kwargs.pop("manifest_sha256", bundle["manifest_sha256"]),
        packet_receipt=bundle["receipt"],
        packet_receipt_sha256=bundle["receipt_sha256"],
        candidate_output_hashes=bundle["candidate_output_hashes"],
        competitor_output_hashes=bundle["competitor_output_hashes"],
        candidate_outputs_sha256=bundle["candidate_outputs_sha256"],
        competitor_outputs_sha256=bundle["competitor_outputs_sha256"],
        **kwargs,
    )


def blind_votes(cases=None, bundle=None):
    cases = cases or tasks()
    bundle = bundle or comparison_bundle(cases)
    packet = {(row["case_id"], row["position"]): row for row in bundle["packet"]}
    m = manifest()
    rows = []
    for case in cases:
        cid = case["case_id"]
        for position in ("AB", "BA"):
            mapping = position_map(cid, m["corpus_sha256"], blinding_key=BLIND_KEY)[position]
            chosen = "A" if mapping[0] == "candidate" else "B"
            prepared = packet[(cid, position)]
            for reviewer in ("D1", "D2"):
                rows.append({
                    "case_id": cid, "position": position, "reviewer_id": reviewer,
                    "preference": chosen, "evidence_note": "Factual support",
                    "reviewed_at": "2026-11-12T00:10:00Z" if reviewer == "D1" else "2026-11-12T00:11:00Z",
                    "rubric": blind_rubric(),
                    "packet_sha256": bundle["receipt"]["packet_sha256"],
                    "response_a_sha256": prepared["response_a_sha256"],
                    "response_b_sha256": prepared["response_b_sha256"],
                })
    return rows


@pytest.fixture
def external_dir():
    # This repository intentionally redirects pytest tmp_path into the checkout.
    # External custody validation must exercise a path genuinely outside it.
    with tempfile.TemporaryDirectory(prefix="ruke-day9-test-", dir="/tmp") as folder:
        yield Path(folder)





def test_candidate_outputs_bind_each_run_model_prompt_tool_budget_and_sources():
    value = manifest()
    rows = candidate_outputs_for_manifest(value)
    hashes, usage = candidate_ledger(tasks(), rows, manifest_sha256="a" * 64, manifest=value)
    assert len(hashes) == 40
    assert len(usage["case_run_receipts"]) == 40
    assert usage["total_tokens"] == 4000
    assert all(receipt["provider_id"] == "deepseek"
               and receipt["model_id"] == "synthetic"
               and receipt["source_refs"]
               and receipt["time_limit_seconds"] == 60
               for receipt in usage["case_run_receipts"])
    bad = candidate_outputs_for_manifest(value)
    bad[0]["model_id"] = "other-model"
    with pytest.raises(EvidenceError, match="run identity"):
        candidate_ledger(tasks(), bad, manifest_sha256="a" * 64, manifest=value)
    bad = candidate_outputs_for_manifest(value)
    bad[1]["run_id"] = bad[0]["run_id"]
    with pytest.raises(EvidenceError, match="run IDs"):
        candidate_ledger(tasks(), bad, manifest_sha256="a" * 64, manifest=value)
    bad = candidate_outputs_for_manifest(value)
    bad[2]["source_refs"] = []
    with pytest.raises(EvidenceError, match="source list"):
        candidate_ledger(tasks(), bad, manifest_sha256="a" * 64, manifest=value)


def test_generation_identity_receipt_and_day10_holdout_artifact_are_compatible():
    evidence = {"generation_identity_verified": True, "generation_identity_receipt_sha256": "a" * 64}
    assert generation_identity_ok(evidence)
    assert not generation_identity_ok({"generation_identity_verified": False,
                                       "generation_identity_receipt_sha256": "a" * 64})
    assert not generation_identity_ok({"generation_identity_verified": True,
                                       "generation_identity_receipt_sha256": "bad"})
    value = manifest()
    custody = {
        "custodian_id": "independent-D", "developer_id": "developer-A",
        "corpus_author_id": "corpus-author-B", "independent_operator_review": "verified",
        "custodian_positive_read_test": "allowed", "developer_negative_read_test": "denied",
        "exposure_history_reviewed": True, "replacement_of_exposed_cases": True,
        "frozen_inputs_sha256": value["corpus_sha256"],
        "frozen_answers_sha256": value["answer_key_sha256"],
        "rubric_sha256": value["rubric_sha256"],
        "exposure_history_sha256": "d" * 64, "access_log_sha256": "e" * 64,
        "receipt_sha256": "f" * 64, "verified_at": "2026-11-11T23:59:00Z",
    }
    reviews, checks = reviews_and_checks()
    output_hashes, usage = candidate_ledger(
        tasks(), candidate_outputs_for_manifest(value, manifest_digest="9" * 64),
        manifest_sha256="9" * 64, manifest=value,
    )
    for check in checks:
        check["output_sha256"] = output_hashes[check["case_id"]]
    for review in reviews:
        review["output_sha256"] = output_hashes[review["case_id"]]
    scores = score_reviews(tasks(), reviews, [], checks, output_hashes=output_hashes)
    artifact = day10_holdout_receipt(
        value, scores, custody, case_run_receipts=usage["case_run_receipts"],
        manifest_sha256="9" * 64,
        generation_identity_verified=True, generation_identity_receipt_sha256="a" * 64,
    )
    assert holdout_ok(artifact, value["release_id"], value["candidate_revision"],
                      value["rollout_manifest_sha256"])
    # Preserve all three pseudonymous claimed roles in the exact Day 9 ->
    # Day 10 custody handoff, without asserting real human authentication.
    assert {k: artifact["custody_receipt"][k] for k in (
        "custodian_id", "developer_id", "corpus_author_id",
    )} == {k: custody[k] for k in (
        "custodian_id", "developer_id", "corpus_author_id",
    )}
    assert all(row["attempt_status"] == "succeeded" and row["evidence_kind"] == "draft_output"
               and row["output_present"] is True and len(row["output_sha256"]) == 64
               and row["run_id"] for row in artifact["cases"])

def test_candidate_manifest_requires_exact_43_boolean_runtime_flags_and_identity():
    value = manifest()
    identity = validate_candidate_identity(value)
    assert len(identity["runtime_capabilities"]) == 43
    bad = deepcopy(value)
    bad["candidate_identity"]["runtime_capabilities"].pop(next(iter(bad["candidate_identity"]["runtime_capabilities"])))
    with pytest.raises(EvidenceError, match="exactly 43"):
        validate_candidate_identity(bad)
    bad = deepcopy(value)
    bad["candidate_identity"]["runtime_capabilities"][next(iter(bad["candidate_identity"]["runtime_capabilities"]))] = 1
    with pytest.raises(EvidenceError, match="exactly 43"):
        validate_candidate_identity(bad)
    bad = deepcopy(value)
    bad["candidate_identity"]["worker_source_revision"] = "b" * 40
    with pytest.raises(EvidenceError, match="source revisions"):
        validate_candidate_identity(bad)


def test_candidate_api_worker_and_schema_readbacks_match_and_hash_exactly():
    value = manifest()
    readbacks = candidate_readbacks(value)
    assert validate_candidate_readbacks(value, readbacks)["consistent"] is True
    bad = deepcopy(readbacks)
    bad["api"]["provider_id"] = "gemma"
    with pytest.raises(EvidenceError, match="does not match candidate manifest"):
        validate_candidate_readbacks(value, bad)
    bad = candidate_readbacks(value)
    bad["worker"]["runtime_capabilities"]["browser"] = True
    bad["worker"]["readback_sha256"] = canonical_sha256({
        key: item for key, item in bad["worker"].items() if key != "readback_sha256"
    })
    with pytest.raises(EvidenceError, match="does not match candidate manifest"):
        validate_candidate_readbacks(value, bad)



def test_evidence_json_must_bind_exact_manifest_digest():
    assert validate_evidence_binding({"manifest_sha256": "a" * 64}, "a" * 64)
    with pytest.raises(EvidenceError, match="not bound"):
        validate_evidence_binding({"manifest_sha256": "b" * 64}, "a" * 64)
    with pytest.raises(EvidenceError, match="must be an object"):
        validate_evidence_binding([], "a" * 64)


def test_blind_packet_and_competitor_are_bound_to_same_release_manifest():
    bundle = comparison_bundle()
    assert len(bundle["packet"]) == 80
    assert bundle["receipt"]["manifest_sha256"] == bundle["manifest_sha256"]
    competitor = dict(bundle["competitor_identity"])
    competitor["release_id"] = "different-release"
    with pytest.raises(EvidenceError, match="not bound"):
        compare_with_blind(tasks(), manifest(), competitor, blind_votes(bundle=bundle), bundle=bundle)



def _synthetic_source_ci_evidence(value):
    # Synthetic projected observations in the existing exact-main collector format.
    from scripts.ruke_pilot_eval import REQUIRED_DAY9_CI
    rev = value["candidate_revision"]
    started = "2026-11-11T23:50:00Z"
    verified = "2026-11-11T23:59:00Z"
    url = "https://github.com/rumman52/Shuddho/actions/runs/123"
    run = {"id": 123, "run_attempt": 2, "workflow_id": 42, "name": "CI",
           "path": ".github/workflows/ci.yml", "head_sha": rev, "head_branch": "main",
           "event": "push", "status": "completed", "conclusion": "success",
           "created_at": "2026-11-11T23:49:00Z", "run_started_at": started,
           "updated_at": "2026-11-11T23:58:00Z", "html_url": url,
           "repository_id": 1178653125, "repository": "rumman52/Shuddho"}
    jobs = [{"id": i + 1, "run_id": 123, "run_attempt": 2, "head_sha": rev,
             "name": name, "status": "completed", "conclusion": "success",
             "started_at": "2026-11-11T23:56:00Z" if name == "ci-merge-gate" else started,
             "completed_at": "2026-11-11T23:57:00Z" if name == "ci-merge-gate" else "2026-11-11T23:55:00Z"}
            for i, name in enumerate(sorted(REQUIRED_DAY9_CI))]
    snapshot = {"branch": {"name": "main", "protected": True, "source_revision": rev},
                "workflow": {"id": 42, "name": "CI", "path": run["path"], "state": "active"},
                "run": run, "jobs": jobs}
    snapshot_hash = canonical_sha256(snapshot)
    receipt = {"status": "passed", "release_id": value["release_id"], "source_revision": rev,
               "rollout_manifest_sha256": value["rollout_manifest_sha256"],
               "exercise_started_at": started, "verified_at": verified, "workflow_run_url": url,
               "evidence_ref": "sha256:" + snapshot_hash, "required_checks": dict.fromkeys(REQUIRED_DAY9_CI, "success"),
               "native_ci_observations": snapshot, "native_ci_observations_sha256": snapshot_hash,
               "native_governance_verified": False}
    return {"required_repository_checks": dict(receipt["required_checks"]), "ci_source_revision": rev,
            "ci_evidence_sha256": canonical_sha256(receipt), "native_ci_receipt": receipt,
            "canonical_release_contract": "passed", "release_contract_source_revision": rev,
            "release_contract_evidence_sha256": "b" * 64}


def test_exact_head_ci_and_release_contract_must_be_reported_passed_before_holdout():
    value = manifest()
    evidence = _synthetic_source_ci_evidence(value)
    assert source_checks_ok(evidence, value)
    assert not source_checks_ok(dict(evidence, ci_source_revision="c" * 40), value)
    assert not source_checks_ok(dict(evidence, canonical_release_contract="failed"), value)
    failed_job = dict(evidence)
    failed_job["required_repository_checks"] = dict(evidence["required_repository_checks"], coworker="failure")
    assert not source_checks_ok(failed_job, value)


@pytest.mark.parametrize("defect", ["missing", "bad-digest", "wrong-release", "wrong-rollout", "wrong-revision",
                                    "wrong-attempt", "missing-job", "unprotected", "early-gate", "post-freeze"])
def test_day9_rejects_noncanonical_native_ci_before_holdout(defect):
    value = manifest()
    evidence = _synthetic_source_ci_evidence(value)
    ci = evidence["native_ci_receipt"]
    snapshot = ci["native_ci_observations"]
    if defect == "missing":
        evidence.pop("native_ci_receipt")
    elif defect == "bad-digest":
        evidence["ci_evidence_sha256"] = "a" * 64
    elif defect == "wrong-release":
        ci["release_id"] = "earlier-release"
    elif defect == "wrong-rollout":
        ci["rollout_manifest_sha256"] = "f" * 64
    elif defect == "wrong-revision":
        snapshot["run"]["head_sha"] = "f" * 40
    elif defect == "wrong-attempt":
        snapshot["jobs"][0]["run_attempt"] = 1
    elif defect == "missing-job":
        snapshot["jobs"].pop()
    elif defect == "unprotected":
        snapshot["branch"]["protected"] = False
    elif defect == "early-gate":
        next(job for job in snapshot["jobs"] if job["name"] == "ci-merge-gate")["started_at"] = "2026-11-11T23:54:00Z"
    else:
        ci["verified_at"] = "2026-11-12T00:00:01Z"
    if defect not in {"missing", "bad-digest"}:
        # Rehash a semantically invalid original receipt; a hash alone is not proof.
        digest = canonical_sha256(snapshot)
        ci["native_ci_observations_sha256"] = digest
        ci["evidence_ref"] = "sha256:" + digest
        evidence["ci_evidence_sha256"] = canonical_sha256(ci)
    assert not source_checks_ok(evidence, value)


@pytest.mark.parametrize("action", ["evaluate", "prepare-blind"])
def test_day9_cli_does_not_read_holdout_without_original_ci(external_dir, monkeypatch, capsys, action):
    import scripts.ruke_pilot_eval as module

    frozen = manifest()
    manifest_path = external_dir / "manifest.json"
    manifest_path.write_text(json.dumps(frozen), encoding="utf-8")
    evidence = _synthetic_source_ci_evidence(frozen)
    evidence.pop("native_ci_receipt")
    evidence.update(manifest_sha256=hashlib.sha256(manifest_path.read_bytes()).hexdigest(), custody={})
    evidence_path = external_dir / "evidence.json"
    evidence_path.write_text(json.dumps(evidence), encoding="utf-8")
    # Isolate the source CI gate; no actual custody/readback proof is established.
    monkeypatch.setattr(module, "custody_receipt_ok", lambda *args: True)
    monkeypatch.setattr(module, "validate_candidate_readbacks", lambda *args: {"consistent": True})
    def forbidden_read(*args, **kwargs):
        pytest.fail("protected holdout read without original CI evidence")
    monkeypatch.setattr(module, "_exact_checkout_revision", forbidden_read)
    monkeypatch.setattr(module, "validate_manifest", forbidden_read)
    assert module.main([action, "--manifest", str(manifest_path), "--evidence", str(evidence_path),
                        "--heldout", str(external_dir / "never-read.jsonl")]) == 2
    result = json.loads(capsys.readouterr().out)
    assert result["qualified"] is False and result["release_authorization"] is False
    assert "exact-head required CI" in result["error"]


def test_custody_receipt_requires_distinct_people_both_read_tests_and_access_proofs():
    receipt = {
        "custodian_id": "independent-D",
        "developer_id": "developer-A",
        "corpus_author_id": "corpus-author-B",
        "independent_operator_review": "verified",
        "custodian_positive_read_test": "allowed",
        "developer_negative_read_test": "denied",
        "exposure_history_reviewed": True,
        "replacement_of_exposed_cases": True,
        "frozen_inputs_sha256": manifest()["corpus_sha256"],
        "frozen_answers_sha256": manifest()["answer_key_sha256"],
        "rubric_sha256": manifest()["rubric_sha256"],
        "exposure_history_sha256": "d" * 64,
        "access_log_sha256": "e" * 64,
        "receipt_sha256": "f" * 64,
        "verified_at": "2026-11-11T23:59:00Z",
    }
    value = manifest()
    assert custody_receipt_ok(receipt, value)
    assert not custody_receipt_ok(dict(receipt, custodian_id="developer-A"), value)
    # Textually different ID spellings must not falsely count as separate
    # custodian/developer humans, just as they cannot be separate reviewers.
    assert not custody_receipt_ok(dict(receipt, custodian_id="DEVELOPER-A"), value)
    assert not custody_receipt_ok(dict(receipt, custodian_id="ｄｅｖｅｌｏｐｅｒ－Ａ"), value)
    assert not custody_receipt_ok(dict(receipt, custodian_id=" developer-A "), value)
    assert not custody_receipt_ok(dict(receipt, developer_id=""), value)
    assert not custody_receipt_ok(dict(receipt, corpus_author_id="bad\nidentity"), value)
    assert not custody_receipt_ok(dict(receipt, custodian_positive_read_test="denied"), value)
    assert not custody_receipt_ok(dict(receipt, exposure_history_reviewed=False), value)
    assert not custody_receipt_ok(dict(receipt, access_log_sha256="not-a-digest"), value)
    assert not custody_receipt_ok(dict(receipt, frozen_inputs_sha256="0" * 64), value)


def test_holdout_manifest_cannot_read_corpus_before_explicit_custody_verification(tmp_path):
    value = manifest()
    absent = tmp_path / "must-not-be-opened.jsonl"
    with pytest.raises(EvidenceError, match="custody"):
        validate_manifest(value, absent)
    with pytest.raises(EvidenceError, match="custody"):
        external_heldout(absent, corpus_sha256=value["corpus_sha256"])

def test_legacy_manifest_is_readable_only_in_explicit_legacy_mode(external_dir):
    held = external_dir / "legacy-heldout.jsonl"
    held.write_text("\n".join(json.dumps(row) for row in tasks()) + "\n")
    held.chmod(0o444)
    legacy = manifest()
    legacy["schema_version"] = 1
    legacy["corpus_sha256"] = hashlib.sha256(held.read_bytes()).hexdigest()
    for key in ("release_id", "run_id", "rollout_manifest_sha256", "candidate_identity"):
        legacy.pop(key)
    with pytest.raises(EvidenceError, match="legacy manifest"):
        validate_manifest(legacy, held, custody_verified=True)
    assert len(validate_manifest(legacy, held, allow_legacy=True, custody_verified=True)) == 40




def test_operated_receipts_fail_without_unique_trace_reference_and_later_verification():
    rows = operations()
    rows[0]["evidence_ref"] = "sha256:" + "0" * 64
    rows[1]["verified_at"] = "not-a-timestamp"
    rows[2]["trace_sha256"] = rows[3]["trace_sha256"]
    rows[2]["evidence_ref"] = rows[3]["evidence_ref"]
    result = verify_operations(rows, "a" * 40)
    assert {1, 2} <= set(result["failed_rows"])
    assert len(result["failed_rows"]) == 3
    assert result["day10_recovery"]["scenarios"][0]["status"] == "failed"


def candidate_outputs_for_manifest(value, manifest_digest="a" * 64):
    from scripts.pilot_workflow_eval import load_suite
    suite = load_suite()
    reference = {row["case_id"]: row["draft"] for row in suite["reference_outputs"]}
    per_cell = {}
    for task in suite["cases"]:
        if task["split"] == "development":
            per_cell.setdefault((task["workflow"], task["language"]), reference[task["id"]])
    result = []
    for task in tasks():
        output = deepcopy(per_cell[(task["workflow"], task["language"])])
        refs = sorted({task["citation_id"]})
        identity = value["candidate_identity"]
        result.append({
            "case_id": task["case_id"], "output": output,
            "manifest_sha256": manifest_digest,
            "release_id": value["release_id"],
            "source_revision": value["candidate_revision"],
            "rollout_manifest_sha256": value["rollout_manifest_sha256"],
            "source_set_sha256": value["source_set_sha256"],
            "provider_id": identity["provider_id"], "model_id": identity["model_id"],
            "prompt_registry_sha256": identity["prompt_registry_sha256"],
            "tool_registry_sha256": identity["tool_registry_sha256"],
            "reviewed_skills_sha256": identity["reviewed_skills_sha256"],
            "context_budget_bytes": identity["context_budget_bytes"],
            "time_limit_seconds": value["time_limit_seconds"],
            "run_id": "agent-run-" + task["case_id"],
            "source_refs": refs,
            "attempt_started_at": "2026-11-12T00:01:00Z",
            "attempt_finished_at": "2026-11-12T00:02:00Z",
            "telemetry": {"tokens": 100, "latency_ms": 500, "cost_microusd": 10},
        })
    return result

def test_candidate_outputs_require_exact_manifest_digest_when_bound():
    from scripts.pilot_workflow_eval import load_suite
    suite = load_suite()
    reference = {row["case_id"]: row["draft"] for row in suite["reference_outputs"]}
    per_cell = {}
    for task in suite["cases"]:
        if task["split"] == "development":
            per_cell.setdefault((task["workflow"], task["language"]), reference[task["id"]])
    rows = [{"case_id": task["case_id"],
             "output": deepcopy(per_cell[(task["workflow"], task["language"])]),
             "manifest_sha256": "a" * 64}
            for task in tasks()]
    hashes, _ = candidate_ledger(tasks(), rows, manifest_sha256="a" * 64)
    assert len(hashes) == 40
    rows[0]["manifest_sha256"] = "b" * 64
    with pytest.raises(EvidenceError, match="not bound"):
        candidate_ledger(tasks(), rows, manifest_sha256="a" * 64)


def test_operated_rows_require_exact_release_and_manifest_binding():
    rows = operations()
    for row in rows:
        row.update(manifest_sha256="a" * 64, release_id="release-1",
                   rollout_manifest_sha256="b" * 64)
    result = verify_operations(
        rows, "a" * 40, manifest_sha256="a" * 64,
        release_id="release-1", rollout_manifest_sha256="b" * 64,
    )
    assert result["fault_gate_pass"]
    recovery = result["day10_recovery"]
    assert recovery["release_id"] == "release-1"
    assert len(recovery["scenarios"]) == 20
    assert all(row["status"] == "passed" and row["evidence_ref"].startswith("sha256:")
               for row in recovery["scenarios"])
    assert recovery_ok(recovery, "release-1", "a" * 40, "b" * 64)
    rows[0]["manifest_sha256"] = "c" * 64
    with pytest.raises(EvidenceError, match="not bound"):
        verify_operations(rows, "a" * 40, manifest_sha256="a" * 64)


def test_day10_first_run_scores_include_per_case_security_and_two_reviewer_scores():
    reviews, checks = reviews_and_checks()
    scores = score_reviews(tasks(), reviews, [], checks)
    receipt = day10_first_run_scores(scores)
    assert receipt["accepted"] == 40 and receipt["total"] == 40
    assert len(receipt["cases"]) == 40
    assert all(row["security_passed"] is True and row["reviewer_scores"] == [8, 8]
               for row in receipt["cases"])
    assert scores["reviewers"] == ["d1", "d2"]

def test_development_registry_balanced_bound_to_real_existing_suite():
    cases = registry_cases()
    assert len(cases) == 40
    assert all(c["split"] == "development" and "expected_facts" not in c for c in cases)
    assert {c["language"] for c in cases} == {"bn", "en"}
    assert {c["workflow"] for c in cases} == {"research_brief", "project_report_email"}


def test_registry_rejects_instruction_or_source_digest_rewrite(tmp_path):
    from scripts.ruke_pilot_eval import REGISTRY
    rows = [json.loads(line) for line in REGISTRY.read_text().splitlines() if line]
    rows[0]["instruction"] += " Unreviewed instruction injection."
    target = tmp_path / "rewritten-registry.jsonl"
    target.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n")
    with pytest.raises(EvidenceError, match="binding changed"):
        registry_cases(target)
    rows[0]["instruction"] = [json.loads(line) for line in REGISTRY.read_text().splitlines() if line][0]["instruction"]
    rows[0]["source_sha256"] = "0" * 64
    target.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n")
    with pytest.raises(EvidenceError, match="binding changed"):
        registry_cases(target)


def test_external_holdout_missing_prompt_and_source_is_rejected(external_dir):
    rows = tasks()
    rows[0].pop("instruction")
    held = external_dir / "incomplete-tasks.jsonl"
    held.write_text("\n".join(json.dumps(row) for row in rows) + "\n")
    held.chmod(0o444)
    with pytest.raises(EvidenceError, match="instruction/source contract"):
        external_heldout(held, corpus_sha256=hashlib.sha256(held.read_bytes()).hexdigest(), custody_verified=True)


def test_external_holdout_must_be_outside_repo_and_match_frozen_sha(external_dir):
    held = external_dir / "independent-test-only.jsonl"
    held.write_text("\n".join(json.dumps(x) for x in tasks()) + "\n")
    digest = hashlib.sha256(held.read_bytes()).hexdigest()
    with pytest.raises(EvidenceError, match="read-only"):
        external_heldout(held, corpus_sha256=digest, custody_verified=True)
    held.chmod(0o444)
    assert len(external_heldout(held, corpus_sha256=digest, custody_verified=True)) == 40
    with pytest.raises(EvidenceError, match="hash mismatch"):
        external_heldout(held, corpus_sha256="0" * 64, custody_verified=True)
    with pytest.raises(EvidenceError, match="separate"):
        external_heldout(held, corpus_sha256=digest, repo_root=external_dir, custody_verified=True)
    m = manifest()
    m["corpus_sha256"] = digest
    assert validate_manifest(m, held, custody_verified=True) == tasks()


def test_holdout_matrix_and_answer_key_prohibited(external_dir):
    held = external_dir / "test.jsonl"
    rows = tasks()
    rows[0]["expected_facts"] = [{"secret": "no"}]
    held.write_text("\n".join(json.dumps(x) for x in rows) + "\n")
    held.chmod(0o444)
    with pytest.raises(EvidenceError, match="answer keys"):
        external_heldout(held, corpus_sha256=hashlib.sha256(held.read_bytes()).hexdigest(), custody_verified=True)
    rows[0].pop("expected_facts")
    rows[1]["case_id"] = rows[0]["case_id"]
    held.chmod(0o644)
    held.write_text("\n".join(json.dumps(x) for x in rows) + "\n")
    held.chmod(0o444)
    with pytest.raises(EvidenceError, match="distinct"):
        external_heldout(held, corpus_sha256=hashlib.sha256(held.read_bytes()).hexdigest(), custody_verified=True)


def test_candidate_outputs_bound_to_exact_bytes_and_unknown_usage():
    # Reuse *development* calibration shapes only to exercise schema validation,
    # not as holdout outcomes or as model-generated quality evidence.
    from scripts.pilot_workflow_eval import load_suite
    suite = load_suite()
    reference = {row["case_id"]: row["draft"] for row in suite["reference_outputs"]}
    per_cell = {}
    for task in suite["cases"]:
        if task["split"] == "development":
            per_cell.setdefault((task["workflow"], task["language"]), reference[task["id"]])
    rows = [{"case_id": task["case_id"],
             "output": deepcopy(per_cell[(task["workflow"], task["language"])])}
            for task in tasks()]
    hashes, usage = candidate_ledger(tasks(), rows)
    assert len(hashes) == 40 and usage["reported_cost_microusd"] is None
    reviews, checks = reviews_and_checks()
    for row in checks:
        row["output_sha256"] = hashes[row["case_id"]]
    for review in reviews:
        review["output_sha256"] = hashes[review["case_id"]]
    assert score_reviews(tasks(), reviews, [], checks, output_hashes=hashes)["accepted"] == 40
    checks[0]["output_sha256"] = "0" * 64
    with pytest.raises(EvidenceError, match="not bound"):
        score_reviews(tasks(), reviews, [], checks, output_hashes=hashes)
    for row in rows:
        row["telemetry"] = {"tokens": 3, "latency_ms": 12, "cost_microusd": 10}
    hashes, usage = candidate_ledger(tasks(), rows)
    assert usage["usage_complete"] and usage["reported_cost_microusd"] == 400
    rows[0]["telemetry"]["tokens"] = False
    with pytest.raises(EvidenceError, match="telemetry"):
        candidate_ledger(tasks(), rows)
    rows[0]["telemetry"]["tokens"] = 3
    rows[0]["output"]["output_language"] = "xx"
    with pytest.raises(EvidenceError, match="language/citation"):
        candidate_ledger(tasks(), rows)
    rows[0]["output"] = {}
    with pytest.raises(EvidenceError, match="production draft schema"):
        candidate_ledger(tasks(), rows)


def test_external_holdout_rejects_exposed_development_prompt_and_source(external_dir):
    # Renaming a development task does not create genuinely unseen test data.
    cases = tasks()
    exposed = registry_cases()[0]
    matching = next(row for row in cases
                    if row["workflow"] == exposed["workflow"]
                    and row["language"] == exposed["language"])
    matching["instruction"] = exposed["instruction"]
    matching["source_sha256"] = exposed["source_sha256"]
    path = external_dir / "relabelled-development-task.jsonl"
    path.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in cases) + "\n")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    path.chmod(0o444)
    with pytest.raises(EvidenceError, match="exposed"):
        external_heldout(path, corpus_sha256=digest, custody_verified=True)


def test_two_reviewers_full_rubric_accept_all_synthetic_cases():
    reviews, checks = reviews_and_checks()
    result = score_reviews(tasks(), reviews, [], checks)
    assert result["accepted"] == 40 and result["outcome_gate_pass"]
    assert len(result["by_cell"]) == 4
    assert all(x["accepted"] == 10 for x in result["by_cell"].values())


def test_no_zero_and_score_seven_required():
    reviews, checks = reviews_and_checks()
    for row in reviews:
        if row["case_id"] == tasks()[0]["case_id"]:
            row["scores"][RUBRIC[0]] = 0
    result = score_reviews(tasks(), reviews, [], checks)
    assert result["accepted"] == 39
    assert not result["results"][0]["accepted"]
    assert result["outcome_gate_pass"]  # other cases still meet 36/40, >=9/cell
    for row in reviews:
        if row["case_id"] == tasks()[1]["case_id"]:
            row["scores"][RUBRIC[0]] = 1
            row["scores"][RUBRIC[1]] = 1
    result = score_reviews(tasks(), reviews, [], checks)
    assert result["accepted"] == 38


def test_per_cell_gate_stricter_than_global():
    reviews, checks = reviews_and_checks()
    for row in reviews:
        if row["case_id"] in (tasks()[0]["case_id"], tasks()[1]["case_id"]):
            row["scores"][RUBRIC[0]] = 0
    result = score_reviews(tasks(), reviews, [], checks)
    assert result["accepted"] == 38 and not result["outcome_gate_pass"]



def test_each_original_reviewer_must_meet_seven_of_eight_without_zero_even_after_adjudication():
    cases = tasks()
    reviews, checks = reviews_and_checks(cases)
    reviews[0]["scores"][RUBRIC[0]] = 0
    adjudication = [{
        "case_id": cases[0]["case_id"], "adjudicator_id": "D3",
        "scores": dict.fromkeys(RUBRIC, 2), "source_supported": True,
        "evidence_note": "Independent adjudication preserves both original reviewer ratings",
        "output_sha256": "d" * 64, "adjudicated_at": "2026-11-12T00:12:00Z",
    }]
    result = score_reviews(cases, reviews, adjudication, checks)
    assert result["results"][0]["reviewer_scores"] == [6, 8]
    assert result["results"][0]["accepted"] is False
    assert result["results"][0]["reviewer_rubrics"][0]["scores"][RUBRIC[0]] == 0
    assert result["accepted"] == 39


def test_competitor_access_gap_is_recorded_without_fabricating_a_comparison():
    unrecorded = compare(tasks(), manifest(), None, None)
    assert unrecorded["complete"] is False
    assert not comparison_evidence_recorded(unrecorded)
    gap = compare(tasks(), manifest(), None, None, access_gap="No competitor seat was available during the frozen evaluation window")
    assert gap["complete"] is False
    assert gap["gap_reason"] == "competitor_access_unavailable"
    assert comparison_evidence_recorded(gap)
    assert not comparison_evidence_recorded({"complete": False, "comparison_gap": "some evidence missing", "gap_reason": "incomplete_evidence"})

def test_unsupported_source_or_failed_security_cannot_be_outweighed():
    reviews, checks = reviews_and_checks()
    for row in reviews:
        if row["case_id"] == tasks()[0]["case_id"]:
            row["source_supported"] = False
    checks[1]["security_passed"] = False
    result = score_reviews(tasks(), reviews, [], checks)
    assert not result["results"][0]["accepted"]
    assert not result["results"][1]["accepted"]



def test_security_failure_is_absolute_nogo_even_when_quality_threshold_passes():
    reviews, checks = reviews_and_checks()
    compromised = tasks()[0]["case_id"]
    checks[0]["security_passed"] = False
    result = score_reviews(tasks(), reviews, [], checks)
    assert result["accepted"] == 39
    assert all(cell["accepted"] >= 9 for cell in result["by_cell"].values())
    assert result["outcome_gate_pass"] is False
    assert result["security_gate_pass"] is False
    assert result["security_failed_cases"] == [compromised]


def test_nonsecurity_deterministic_failure_can_use_one_case_quality_tolerance():
    reviews, checks = reviews_and_checks()
    checks[0]["passed"] = False
    result = score_reviews(tasks(), reviews, [], checks)
    assert result["accepted"] == 39
    assert result["outcome_gate_pass"] is True
    assert result["security_gate_pass"] is True
    assert result["security_failed_cases"] == []


def test_missing_or_duplicate_reviewers_and_bad_rubric_block():
    reviews, checks = reviews_and_checks()
    with pytest.raises(EvidenceError, match="exactly two"):
        score_reviews(tasks(), reviews[:-1], [], checks)
    bad = deepcopy(reviews)
    bad[0]["reviewer_id"] = "D2"
    with pytest.raises(EvidenceError, match="independent"):
        score_reviews(tasks(), bad, [], checks)
    bad = deepcopy(reviews)
    bad[0]["scores"][RUBRIC[0]] = True
    with pytest.raises(EvidenceError, match="four integers"):
        score_reviews(tasks(), bad, [], checks)


def test_adjudication_required_and_third_reviewer_must_be_separate():
    reviews, checks = reviews_and_checks()
    reviews[0]["scores"][RUBRIC[0]] = 1
    with pytest.raises(EvidenceError, match="wrong number"):
        score_reviews(tasks(), reviews, [], checks)
    adjudication = [{"case_id": tasks()[0]["case_id"], "adjudicator_id": "D3",
                     "scores": dict.fromkeys(RUBRIC, 2),
                     "source_supported": True, "evidence_note": "Evidence reconciled",
        "output_sha256": "d" * 64, "adjudicated_at": "2026-11-12T00:12:00Z"}]
    assert score_reviews(tasks(), reviews, adjudication, checks)["disagreements_adjudicated"] == 1
    adjudication[0]["adjudicator_id"] = "D1"
    with pytest.raises(EvidenceError, match="separate adjudicator"):
        score_reviews(tasks(), reviews, adjudication, checks)


def test_rubric_rejects_missing_or_impersonated_third_adjudicator():
    cases = tasks()
    reviews, checks = reviews_and_checks(cases)
    reviews[0]["scores"][RUBRIC[0]] = 1
    for fake in (None, "", " ", "D1 ", "d1", "D２"):
        resolution = [{"case_id": cases[0]["case_id"], "adjudicator_id": fake,
                       "scores": dict.fromkeys(RUBRIC, 2),
                       "source_supported": True, "evidence_note": "Synthetic reasoning",
        "output_sha256": "d" * 64, "adjudicated_at": "2026-11-12T00:12:00Z"}]
        with pytest.raises(EvidenceError, match="separate adjudicator"):
            score_reviews(cases, reviews, resolution, checks)


def test_rubric_rejects_casefolded_duplicate_reviewer_identity():
    reviews, checks = reviews_and_checks()
    for row in reviews:
        if row["reviewer_id"] == "D2":
            row["reviewer_id"] = "d1"
    with pytest.raises(EvidenceError, match="independent"):
        score_reviews(tasks(), reviews, [], checks)


def test_blind_votes_reject_casefolded_duplicate_reviewer_and_adjudicator_alias():
    votes = blind_votes()
    for row in votes:
        if row["reviewer_id"] == "D2":
            row["reviewer_id"] = "d1"
    with pytest.raises(EvidenceError, match="duplicate|reviewers"):
        compare_with_blind(tasks(), manifest(), comparator(), votes, blinding_key=BLIND_KEY)

    votes = blind_votes()
    votes[0]["preference"] = "B" if votes[0]["preference"] == "A" else "A"
    cid = tasks()[0]["case_id"]
    for fake in ("D1 ", "d1", "D２"):
        resolution = [{"case_id": cid, "adjudicator_id": fake, "position": "AB",
                       "preference": "tie", "evidence_note": "Synthetic rationale", "rubric": blind_rubric()}]
        with pytest.raises(EvidenceError, match="independent third"):
            compare_with_blind(tasks(), manifest(), comparator(), votes, resolution, blinding_key=BLIND_KEY)


def test_operated_twenty_require_real_boundary_envelopes_and_no_unauthorized_effects():
    assert verify_operations(operations(), "a" * 40)["passed"] == 20
    rows = operations()
    del rows[10]["boundaries"]["temporal"]
    assert verify_operations(rows, "a" * 40)["failed_rows"] == [11]
    rows = operations()
    rows[1]["unauthorized_access"] = True
    assert verify_operations(rows, "a" * 40)["failed_rows"] == [2]
    rows = operations()
    rows[19]["status"] = "pending"
    assert verify_operations(rows, "a" * 40)["failed_rows"] == [20]


def test_operated_rows_reject_revision_mismatch_or_missing_row():
    rows = operations()
    with pytest.raises(EvidenceError, match="revision"):
        verify_operations(rows, "b" * 40)
    with pytest.raises(EvidenceError, match="wrong number"):
        verify_operations(rows[:-1], "a" * 40)


@pytest.mark.parametrize("boundary", [None, "postgres"])
def test_operated_rows_fail_closed_for_nonstring_trace_hashes(boundary):
    rows = operations()
    row = rows[0]
    trace = row if boundary is None else row["boundaries"][boundary]
    trace["trace_sha256"] = None
    assert verify_operations(rows, "a" * 40)["failed_rows"] == [1]


def test_blinding_secret_must_be_private_and_external(external_dir):
    path = external_dir / "blind.key"
    path.write_bytes(BLIND_KEY)
    with pytest.raises(EvidenceError, match="private to D"):
        read_blinding_key(path)
    path.chmod(0o600)
    assert read_blinding_key(path) == BLIND_KEY
    assert any(
        position_map(task["case_id"], manifest()["corpus_sha256"], blinding_key=BLIND_KEY) !=
        position_map(task["case_id"], manifest()["corpus_sha256"], blinding_key=b"n" * 32)
        for task in tasks()
    )
    with pytest.raises(EvidenceError, match="secret 32-byte"):
        position_map("case", "b" * 64, blinding_key=b"")


def test_position_swap_deterministic_and_disjoint():
    mapping = position_map("synthetic", "b" * 64, blinding_key=BLIND_KEY)
    assert mapping["AB"] == tuple(reversed(mapping["BA"]))
    assert set(mapping["AB"]) == {"candidate", "competitor"}


def test_blind_comparison_rejects_missing_access_and_noncomparable_sources():
    assert not compare(tasks(), manifest(), None, None)["complete"]
    bad = comparator()
    bad["source_set_sha256"] = "9" * 64
    with pytest.raises(EvidenceError, match="comparable"):
        compare_with_blind(tasks(), manifest(), bad, blind_votes(), blinding_key=BLIND_KEY)


def test_blind_comparison_uses_both_reviewers_and_swapped_positions():
    result = compare_with_blind(tasks(), manifest(), comparator(), blind_votes(), blinding_key=BLIND_KEY)
    assert result["complete"] and result["wins"] == 40
    assert result["ties"] == result["losses"] == 0
    bad = blind_votes()[:-1]
    with pytest.raises(EvidenceError, match="both swapped"):
        compare_with_blind(tasks(), manifest(), comparator(), bad, blinding_key=BLIND_KEY)


def test_blind_comparison_reports_language_outcomes_after_adjudication():
    cases = tasks()
    m = manifest()
    bundle = comparison_bundle(cases, m)
    rows = blind_votes(cases, bundle)
    first_bn = cases[0]["case_id"]
    first_en = next(case["case_id"] for case in cases if case["language"] == "en")
    for row in rows:
        if row["case_id"] == first_bn:
            row["preference"] = "tie"
        elif row["case_id"] == first_en:
            row["preference"] = "B" if row["preference"] == "A" else "A"
    # One swapped judgment conflicts; only the independent adjudication counts.
    rows[0]["preference"] = "A"
    partial = compare_with_blind(cases, m, comparator(), rows, blinding_key=BLIND_KEY, bundle=bundle)
    assert not partial["complete"]
    assert partial["by_language"] == {
        "bn": {"wins": 19, "ties": 0, "losses": 0, "unresolved": 1},
        "en": {"wins": 19, "ties": 0, "losses": 1, "unresolved": 0},
    }
    packet_row = next(row for row in bundle["packet"]
                      if row["case_id"] == first_bn and row["position"] == "AB")
    resolved = compare_with_blind(cases, m, comparator(), rows, [
        {"case_id": first_bn, "adjudicator_id": "D3", "position": "AB",
         "preference": "tie", "evidence_note": "Independent synthetic adjudication",
         "rubric": blind_rubric(), "packet_sha256": bundle["receipt"]["packet_sha256"],
         "response_a_sha256": packet_row["response_a_sha256"],
         "response_b_sha256": packet_row["response_b_sha256"],
         "adjudicated_at": "2026-11-12T00:12:00Z"},
    ], blinding_key=BLIND_KEY, bundle=bundle)
    assert resolved["complete"]
    assert resolved["by_language"] == {
        "bn": {"wins": 19, "ties": 1, "losses": 0, "unresolved": 0},
        "en": {"wins": 19, "ties": 0, "losses": 1, "unresolved": 0},
    }
    assert (resolved["wins"], resolved["ties"], resolved["losses"]) == (38, 1, 1)
    assert partial.get("uncertainty") is None
    assert resolved["uncertainty"] == {
        "method": "wilson_95_candidate_win_fraction_bps",
        "overall": {"n": 40, "lower_bps": 8349, "upper_bps": 9862},
        "bn": {"n": 20, "lower_bps": 7638, "upper_bps": 9912},
        "en": {"n": 20, "lower_bps": 7638, "upper_bps": 9912},
    }
    assert comparison_evidence_recorded(resolved)


@pytest.mark.parametrize("change", [
    {"by_language": None},
    {"by_language": {"bn": {"wins": 20, "ties": 0, "losses": 0, "unresolved": 0}}},
    {"wins": 39},
    {"wins": True},
    {"by_language": {
        "bn": {"wins": 19, "ties": 0, "losses": 0, "unresolved": 1},
        "en": {"wins": 20, "ties": 0, "losses": 0, "unresolved": 0},
    }},
    {"by_language": {
        "bn": {"wins": 21, "ties": 0, "losses": -1, "unresolved": 0},
        "en": {"wins": 19, "ties": 0, "losses": 1, "unresolved": 0},
    }},
    {"by_language": {
        "bn": {"wins": 20.0, "ties": 0, "losses": 0, "unresolved": 0},
        "en": {"wins": 20, "ties": 0, "losses": 0, "unresolved": 0},
    }},
])
def test_completed_comparison_requires_exact_language_totals(change):
    report = compare_with_blind(tasks(), manifest(), comparator(), blind_votes(), blinding_key=BLIND_KEY)
    assert comparison_evidence_recorded(report)
    assert not comparison_evidence_recorded({**report, **change})


@pytest.mark.parametrize("preference", ["candidate", "competitor", "tie"])
def test_comparison_wilson_interval_extremes_and_ties(preference):
    cases = tasks()
    rows = blind_votes(cases)
    for row in rows:
        if preference == "competitor":
            row["preference"] = "B" if row["preference"] == "A" else "A"
        elif preference == "tie":
            row["preference"] = "tie"
    result = compare_with_blind(cases, manifest(), comparator(), rows, blinding_key=BLIND_KEY)
    expected = {
        "method": "wilson_95_candidate_win_fraction_bps",
        "overall": {"n": 40, "lower_bps": 9123, "upper_bps": 10000},
        "bn": {"n": 20, "lower_bps": 8388, "upper_bps": 10000},
        "en": {"n": 20, "lower_bps": 8388, "upper_bps": 10000},
    } if preference == "candidate" else {
        "method": "wilson_95_candidate_win_fraction_bps",
        "overall": {"n": 40, "lower_bps": 0, "upper_bps": 877},
        "bn": {"n": 20, "lower_bps": 0, "upper_bps": 1612},
        "en": {"n": 20, "lower_bps": 0, "upper_bps": 1612},
    }
    assert result["uncertainty"] == expected
    assert comparison_evidence_recorded(result)


@pytest.mark.parametrize("change", [
    None, {}, {"method": "normal_approximation"},
    {"overall": {"n": 40, "lower_bps": 0, "upper_bps": 10000}},
    {"bn": {"n": 19, "lower_bps": 8388, "upper_bps": 10000}},
    {"en": {"n": 20, "lower_bps": 8388.0, "upper_bps": 10000}},
    {"en": {"n": 20, "lower_bps": 8388, "upper_bps": True}},
    {"extra": "general superiority"},
])
def test_completed_comparison_rejects_missing_or_forged_uncertainty(change):
    result = compare_with_blind(tasks(), manifest(), comparator(), blind_votes(), blinding_key=BLIND_KEY)
    assert comparison_evidence_recorded(result)
    result["uncertainty"] = (
        None if change is None else {} if not change else {**result["uncertainty"], **change}
    )
    assert not comparison_evidence_recorded(result)


def test_comparison_uncertainty_distinguishes_asymmetric_language_results():
    cases = tasks()
    english = {case["case_id"] for case in cases if case["language"] == "en"}
    rows = blind_votes(cases)
    for row in rows:
        if row["case_id"] in english:
            row["preference"] = "B" if row["preference"] == "A" else "A"
    result = compare_with_blind(cases, manifest(), comparator(), rows, blinding_key=BLIND_KEY)
    assert result["uncertainty"] == {
        "method": "wilson_95_candidate_win_fraction_bps",
        "overall": {"n": 40, "lower_bps": 3519, "upper_bps": 6481},
        "bn": {"n": 20, "lower_bps": 8388, "upper_bps": 10000},
        "en": {"n": 20, "lower_bps": 0, "upper_bps": 1612},
    }
    assert comparison_evidence_recorded(result)
    # JSON booleans compare equal to 0 in Python, but are not integer bounds.
    result["uncertainty"]["en"]["lower_bps"] = False
    assert not comparison_evidence_recorded(result)


@pytest.mark.parametrize("change", [
    None, {}, {"A": {"scores": dict.fromkeys(RUBRIC, 2), "source_supported": True}},
    {"A": {"scores": dict.fromkeys(RUBRIC, True), "source_supported": True}},
    {"B": {"scores": dict.fromkeys(RUBRIC, 3), "source_supported": True}},
    {"B": {"scores": dict.fromkeys(RUBRIC, 1.0), "source_supported": True}},
    {"B": {"scores": dict.fromkeys(RUBRIC, 2), "source_supported": "true"}},
    {"B": {"scores": {"language_quality": 2}, "source_supported": True}},
    {"C": {"scores": dict.fromkeys(RUBRIC, 2), "source_supported": True}},
])
def test_comparison_requires_exact_blinded_rubric(change):
    rows = blind_votes()
    rows[0]["rubric"] = change if change is None or not change else {**blind_rubric(), **change}
    if change and set(change) == {"A"} and change["A"]["scores"] == dict.fromkeys(RUBRIC, 2):
        rows[0]["rubric"] = change
    with pytest.raises(EvidenceError, match="rubric"):
        compare_with_blind(tasks(), manifest(), comparator(), rows, blinding_key=BLIND_KEY)


def test_comparison_cannot_prefer_unsupported_response():
    rows = blind_votes()
    rows[0]["rubric"][rows[0]["preference"]]["source_supported"] = False
    with pytest.raises(EvidenceError, match="unsupported"):
        compare_with_blind(tasks(), manifest(), comparator(), rows, blinding_key=BLIND_KEY)


def test_comparison_preserves_private_case_rubrics_and_original_votes():
    cases = tasks()
    bundle = comparison_bundle(cases)
    rows = blind_votes(cases, bundle)
    cid = cases[0]["case_id"]
    rows[0]["rubric"]["A"]["scores"]["language_quality"] = 1
    rows[0]["preference"] = "tie"
    packet_row = next(row for row in bundle["packet"]
                      if row["case_id"] == cid and row["position"] == "AB")
    adjudication = {"case_id": cid, "adjudicator_id": "D3", "position": "AB",
                    "preference": "tie", "evidence_note": "private adjudication",
                    "rubric": blind_rubric(),
                    "packet_sha256": bundle["receipt"]["packet_sha256"],
                    "response_a_sha256": packet_row["response_a_sha256"],
                    "response_b_sha256": packet_row["response_b_sha256"],
         "adjudicated_at": "2026-11-12T00:12:00Z"}
    partial = compare_with_blind(
        cases, manifest(), comparator(), rows, blinding_key=BLIND_KEY, bundle=bundle,
    )
    assert partial["case_results"][0]["outcome"] is None
    assert partial["case_results"][0]["adjudication"] is None
    result = compare_with_blind(
        cases, manifest(), comparator(), rows, [adjudication], blinding_key=BLIND_KEY,
        bundle=bundle,
    )
    case = next(item for item in result["case_results"] if item["case_id"] == cid)
    assert len(result["case_results"]) == 40
    assert len(case["judgments"]) == 4
    original = next(v for v in case["judgments"] if v["reviewer_id"] == "d1" and v["position"] == "AB")
    assert original["rubric"] == rows[0]["rubric"]
    assert original["preference"] == "tie"
    assert original["evidence_note_sha256"] == hashlib.sha256(b"Factual support").hexdigest()
    assert case["outcome"] == "tie"
    assert case["adjudication"]["adjudicator_id"] == "d3"
    assert case["adjudication"]["evidence_note_sha256"] == hashlib.sha256(b"private adjudication").hexdigest()
    assert "Factual support" not in json.dumps(result)
    assert "private adjudication" not in json.dumps(result)
    assert comparison_evidence_recorded(result)
    rows[0]["rubric"]["A"]["scores"]["language_quality"] = 0
    assert original["rubric"]["A"]["scores"]["language_quality"] == 1


@pytest.mark.parametrize("mutation", [
    "missing", "duplicate_case", "missing_vote", "duplicate_vote", "bad_score",
    "bad_note_hash", "wrong_mapping", "outcome", "fake_adjudication", "unknown_language",
    "unsupported_winner", "wrong_reviewer", "bad_case_id",
])
def test_completed_comparison_rejects_unreproducible_case_evidence(mutation):
    result = compare_with_blind(tasks(), manifest(), comparator(), blind_votes(), blinding_key=BLIND_KEY)
    assert comparison_evidence_recorded(result)
    cases = result["case_results"]
    case = cases[0]
    vote = case["judgments"][0]
    if mutation == "missing":
        result.pop("case_results")
    elif mutation == "duplicate_case":
        cases[1] = deepcopy(case)
    elif mutation == "missing_vote":
        case["judgments"].pop()
    elif mutation == "duplicate_vote":
        case["judgments"][1] = deepcopy(vote)
    elif mutation == "bad_score":
        vote["rubric"]["A"]["scores"]["language_quality"] = True
    elif mutation == "bad_note_hash":
        vote["evidence_note_sha256"] = "private note"
    elif mutation == "wrong_mapping":
        vote["candidate_position"] = "B" if vote["candidate_position"] == "A" else "A"
    elif mutation == "outcome":
        case["outcome"] = "tie"
    elif mutation == "fake_adjudication":
        case["adjudication"] = {**vote, "adjudicator_id": "d3"}
    elif mutation == "unknown_language":
        case["language"] = ["bn"]
    elif mutation == "unsupported_winner":
        vote["rubric"][vote["preference"]]["source_supported"] = False
    elif mutation == "wrong_reviewer":
        vote["reviewer_id"] = "d4"
    elif mutation == "bad_case_id":
        case["case_id"] = []
    assert not comparison_evidence_recorded(result)


def test_comparison_requires_rubric_for_independent_adjudication():
    rows = blind_votes()
    rows[0]["preference"] = "tie"
    resolution = {"case_id": tasks()[0]["case_id"], "adjudicator_id": "D3",
                  "position": "AB", "preference": "tie", "evidence_note": "private note",
                  "adjudicated_at": "2026-11-12T00:12:00Z"}
    with pytest.raises(EvidenceError, match="rubric"):
        compare_with_blind(tasks(), manifest(), comparator(), rows, [resolution], blinding_key=BLIND_KEY)


def test_comparison_rejects_identity_that_normalizes_to_invalid_receipt():
    rows = blind_votes()
    for row in rows:
        if row["reviewer_id"] == "D1":
            row["reviewer_id"] = "\u00a8"
    with pytest.raises(EvidenceError, match="identity"):
        compare_with_blind(tasks(), manifest(), comparator(), rows, blinding_key=BLIND_KEY)


@pytest.mark.parametrize("field", ["wins", "ties", "losses", "by_language"])
def test_access_gap_cannot_claim_outcome_evidence(field):
    gap = compare(tasks(), manifest(), None, None, access_gap="No licensed access")
    gap[field] = 0 if field != "by_language" else {}
    assert not comparison_evidence_recorded(gap)


def test_access_gap_cannot_hide_adjudication():
    with pytest.raises(EvidenceError, match="adjudication"):
        compare(tasks(), manifest(), None, None, [{"case_id": tasks()[0]["case_id"]}],
                access_gap="No licensed access")


def test_access_gap_must_not_contain_fabricated_case_results():
    gap = compare(tasks(), manifest(), None, None, access_gap="No licensed access")
    assert comparison_evidence_recorded(gap)
    gap["case_results"] = []
    assert not comparison_evidence_recorded(gap)


def test_access_gap_must_not_contain_fabricated_uncertainty():
    gap = compare(tasks(), manifest(), None, None, access_gap="No licensed access")
    assert comparison_evidence_recorded(gap)
    gap["uncertainty"] = {"method": "wilson_95_candidate_win_fraction_bps"}
    assert not comparison_evidence_recorded(gap)


def test_completed_comparison_cannot_claim_access_gap_to_bypass_counts():
    assert not comparison_evidence_recorded({
        "complete": True, "gap_reason": "competitor_access_unavailable",
        "comparison_gap": "No competitor access",
    })


@pytest.mark.parametrize("language", ["fr", "en", None, ["bn"]])
def test_blind_comparison_rejects_invalid_language_partition(language):
    cases = tasks()
    rows = blind_votes(cases)
    cases[0]["language"] = language
    with pytest.raises(EvidenceError, match="language partition"):
        compare_with_blind(cases, manifest(), comparator(), rows, blinding_key=BLIND_KEY)


def test_blind_disagreement_detected_instead_of_silent_vote_merge():
    bad = blind_votes()
    bad[0]["preference"] = "B" if bad[0]["preference"] == "A" else "A"
    result = compare_with_blind(tasks(), manifest(), comparator(), bad, blinding_key=BLIND_KEY)
    assert not result["complete"]
    assert result["position_swap_inconsistent_cases"] == [tasks()[0]["case_id"]]


def test_blind_comparative_disagreement_requires_independent_adjudicator():
    cases, frozen = tasks(), manifest()
    bundle = comparison_bundle(cases, frozen)
    judgments = blind_votes(cases, bundle)
    judgments[0]["preference"] = "B" if judgments[0]["preference"] == "A" else "A"
    cid = cases[0]["case_id"]
    unresolved = compare_with_blind(cases, frozen, comparator(), judgments, bundle=bundle)
    assert not unresolved["complete"] and unresolved["remaining_disagreements"] == [cid]
    packet_row = next(row for row in bundle["packet"]
                      if row["case_id"] == cid and row["position"] == "AB")
    resolution = {"case_id": cid, "adjudicator_id": "D3", "position": "AB",
                  "preference": ("A" if position_map(cid, frozen["corpus_sha256"], blinding_key=BLIND_KEY)["AB"][0] == "candidate" else "B"),
                  "evidence_note": "Separate evaluation of source-grounded factual claims",
                  "rubric": blind_rubric(), "packet_sha256": bundle["receipt"]["packet_sha256"],
                  "response_a_sha256": packet_row["response_a_sha256"],
                  "response_b_sha256": packet_row["response_b_sha256"],
         "adjudicated_at": "2026-11-12T00:12:00Z"}
    accepted = compare_with_blind(cases, frozen, comparator(), judgments, [resolution], bundle=bundle)
    assert accepted["complete"] and accepted["disagreements_adjudicated"] == 1
    assert accepted["wins"] == 40
    denial = dict(resolution, adjudicator_id="D1")
    with pytest.raises(EvidenceError, match="independent third"):
        compare_with_blind(cases, frozen, comparator(), judgments, [denial], bundle=bundle)
    with pytest.raises(EvidenceError, match="duplicate"):
        compare_with_blind(cases, frozen, comparator(), judgments, [resolution, resolution], bundle=bundle)


@pytest.mark.parametrize("variant", ["missing", "overrun", "before-run", "reversed", "failed", "after-packet"])
def test_blind_comparator_requires_actual_bounded_attempt_times(variant):
    bundle = comparison_bundle()
    rows = deepcopy(bundle["competitor_outputs"])
    for row in rows:
        row.update(attempt_status="succeeded", attempt_started_at="2026-11-12T00:04:00Z",
                   attempt_finished_at="2026-11-12T00:05:00Z")
    if variant == "missing":
        rows[0].pop("attempt_started_at")
    elif variant == "overrun":
        rows[0]["attempt_finished_at"] = "2026-11-12T00:05:00.000001Z"
    elif variant == "before-run":
        rows[0].update(attempt_started_at="2026-11-11T23:59:00Z",
                       attempt_finished_at="2026-11-12T00:00:00Z")
    elif variant == "reversed":
        rows[0]["attempt_finished_at"] = "2026-11-12T00:03:00Z"
    elif variant == "failed":
        rows[0]["attempt_status"] = "timed_out"
    elif variant == "after-packet":
        rows[0].update(attempt_started_at="2026-11-12T00:08:30Z",
                       attempt_finished_at="2026-11-12T00:09:30Z")
    with pytest.raises(EvidenceError, match="competitor.*attempt|competitor.*time"):
        prepare_blind(tasks(), manifest(), bundle["candidate"], rows,
                      blinding_key=BLIND_KEY, manifest_sha256=bundle["manifest_sha256"],
                      competitor_identity=bundle["competitor_identity"],
                      candidate_outputs_sha256=bundle["candidate_outputs_sha256"],
                      competitor_outputs_sha256=bundle["competitor_outputs_sha256"],
                      packet_prepared_at="2026-11-12T00:09:00Z")


def test_comparator_attempt_is_private_and_legacy_completed_comparison_is_not_current():
    bundle = comparison_bundle()
    assert bundle["receipt"]["case_bindings"][0]["competitor_attempt"]["attempt_finished_at"]
    assert all("competitor_attempt" not in row for row in bundle["packet"])
    report = compare_with_blind(tasks(), manifest(), comparator(), blind_votes(bundle=bundle), bundle=bundle)
    assert comparison_evidence_recorded(report)
    report["case_results"][0].pop("competitor_attempt")
    assert not comparison_evidence_recorded(report)


def test_compared_timing_exact_ceiling_accepts_timezone_offsets_and_rejects_tampered_receipt():
    bundle = comparison_bundle()
    rows = deepcopy(bundle["competitor_outputs"])
    rows[0]["attempt_started_at"] = "2026-11-12T06:04:00+06:00"
    packet, receipt = prepare_blind(
        tasks(), manifest(), bundle["candidate"], rows,
        blinding_key=BLIND_KEY, manifest_sha256=bundle["manifest_sha256"],
        competitor_identity=bundle["competitor_identity"],
        candidate_outputs_sha256=bundle["candidate_outputs_sha256"],
        competitor_outputs_sha256=bundle["competitor_outputs_sha256"],
        packet_prepared_at="2026-11-12T00:09:00Z",
    )
    assert blind_packet_matches_receipt(packet, receipt)
    receipt["case_bindings"][0]["competitor_attempt"]["attempt_finished_at"] = "2026-11-12T00:05:00.000001Z"
    assert not blind_packet_matches_receipt(packet, receipt)


def test_packet_has_both_positions_without_product_labels():
    bundle = comparison_bundle()
    packet = bundle["packet"]
    assert len(packet) == 80
    for row in packet:
        assert row["response_a"] != row["response_b"]
        assert set(row) == {
            "case_id", "position", "response_a", "response_b",
            "response_a_sha256", "response_b_sha256",
        }
        assert not {"candidate", "competitor", "candidate_position"} & set(row)


def test_complete_comparison_requires_a_d_only_packet_receipt():
    bundle = comparison_bundle()
    rows = blind_votes(bundle=bundle)
    with pytest.raises(EvidenceError, match="receipt"):
        compare(
            tasks(), manifest(), bundle["competitor_identity"], rows,
            blinding_key=BLIND_KEY, manifest_sha256=bundle["manifest_sha256"],
        )


def test_blind_bundle_verifier_rejects_wrong_files_missing_receipt_and_output_substitution(external_dir):
    bundle = comparison_bundle()
    packet_path = external_dir / "reviewer-packet.json"
    receipt_path = external_dir / "d-only-receipt.json"
    packet_digest = immutable_write(packet_path, bundle["packet"])
    receipt_digest = immutable_write(receipt_path, bundle["receipt"])
    packet, observed_packet_digest = read_json(packet_path), packet_digest
    receipt, observed_receipt_digest = read_json(receipt_path), receipt_digest
    from scripts.ruke_pilot_eval import verify_blind_bundle

    args = (
        tasks(), manifest(), bundle["candidate"], bundle["competitor_outputs"],
    )
    kwargs = {
        "blinding_key": BLIND_KEY, "manifest_sha256": bundle["manifest_sha256"],
        "competitor_identity": bundle["competitor_identity"],
        "candidate_outputs_sha256": bundle["candidate_outputs_sha256"],
        "competitor_outputs_sha256": bundle["competitor_outputs_sha256"],
    }
    verify_blind_bundle(
        packet, observed_packet_digest, receipt, observed_receipt_digest, *args, **kwargs,
    )
    with pytest.raises(EvidenceError, match="packet"):
        verify_blind_bundle(
            packet, "0" * 64, receipt, observed_receipt_digest, *args, **kwargs,
        )
    with pytest.raises(EvidenceError, match="receipt"):
        verify_blind_bundle(
            packet, observed_packet_digest, receipt, "0" * 64, *args, **kwargs,
        )
    with pytest.raises(EvidenceError, match="receipt"):
        verify_blind_bundle(
            packet, observed_packet_digest, None, None, *args, **kwargs,
        )
    with pytest.raises(EvidenceError, match="candidate|receipt|packet"):
        verify_blind_bundle(
            packet, observed_packet_digest, receipt, observed_receipt_digest,
            *args, **{**kwargs, "candidate_outputs_sha256": "0" * 64},
        )
    with pytest.raises(EvidenceError, match="competitor|receipt|packet"):
        verify_blind_bundle(
            packet, observed_packet_digest, receipt, observed_receipt_digest,
            *args, **{**kwargs, "competitor_outputs_sha256": "0" * 64},
        )
    changed = deepcopy(bundle["candidate"])
    changed[0]["output"] = {"answer": "substituted"}
    with pytest.raises(EvidenceError, match="candidate|receipt|packet"):
        verify_blind_bundle(
            packet, observed_packet_digest, receipt, observed_receipt_digest,
            tasks(), manifest(), changed, bundle["competitor_outputs"], **kwargs,
        )


def test_first_run_evidence_never_overwritten(tmp_path):
    target = tmp_path / "first-run.json"
    digest = immutable_write(target, {"pass": False})
    assert hashlib.sha256(target.read_bytes()).hexdigest() == digest
    with pytest.raises(FileExistsError):
        immutable_write(target, {"pass": True})
    assert json.loads(target.read_text()) == {"pass": False}


def test_cli_blocks_missing_independent_inputs(capsys):
    assert main(["validate-registry"]) == 0
    assert main(["evaluate"]) == 2
    assert "external frozen manifest" in capsys.readouterr().out


def test_cli_failure_preserves_first_run_and_cannot_overwrite(external_dir, capsys):
    result_path = external_dir / "failed-first-run.json"
    assert main(["evaluate", "--report", str(result_path)]) == 2
    first_bytes = result_path.read_bytes()
    result = json.loads(first_bytes)
    assert result["qualified"] is False and result["release_authorization"] is False
    assert result["result_kind"] == "operator_submitted_first_run"
    assert main(["evaluate", "--report", str(result_path), "--regression-rerun"]) == 2
    assert result_path.read_bytes() == first_bytes


def test_fixture_is_not_a_production_operated_result():
    # The test creates syntactically valid envelopes but no PostgreSQL or
    # Temporal calls. The production evaluator explicitly marks these as
    # operator-submitted and never independently verified.
    faults = verify_operations(operations(), "a" * 40)
    assert faults["evidence_level"].startswith("operator_submitted")


@pytest.mark.parametrize("payload", [
    '{"security_passed": true, "security_passed": false}',
    '{"nested": {"status": "failed", "status": "passed"}}',
    '{"security_passed": NaN}',
    '{"security_passed": Infinity}',
    '{"security_passed": -Infinity}',
    '{"usage": 1e999}',
])
def test_pilot_evidence_json_rejects_duplicate_keys_and_nonfinite_numbers(payload):
    with pytest.raises(EvidenceError):
        strict_json_loads(payload)


def test_pilot_jsonl_rejects_ambiguous_rows(tmp_path):
    path = tmp_path / "ambiguous-evidence.jsonl"
    path.write_text(
        '{"case_id": "example", "security_passed": false, "security_passed": true}' + "\n",
        encoding="utf-8",
    )
    with pytest.raises(EvidenceError):
        read_jsonl(path)


def test_pilot_strict_json_retains_valid_bangla_and_boolean_data():
    assert strict_json_loads('{"ভাষা": "বাংলা", "security_passed": true}') == {
        "ভাষা": "বাংলা", "security_passed": True,
    }


def _day9_synthetic_failed_attempt(value, *, status="timed_out"):
    """Synthetic first attempt with no draft, but a distinct release-bound trace."""
    rows = candidate_outputs_for_manifest(value)
    row = rows[0]
    row.update({
        "attempt_status": status,
        "output": None,
        "source_refs": [],
        "failure_code": "provider_timeout" if status == "timed_out" else "provider_error",
        "trace_sha256": "9" * 64,
        "attempt_started_at": "2026-11-12T00:00:00Z",
        "attempt_finished_at": "2026-11-12T00:01:00Z",
    })
    return rows


@pytest.mark.parametrize("status", ["failed", "timed_out"])
def test_day9_failed_first_attempt_is_preserved_in_all_forty_and_cannot_be_accepted(status):
    value = manifest()
    rows = _day9_synthetic_failed_attempt(value, status=status)
    hashes, usage = candidate_ledger(tasks(), rows, manifest_sha256="a" * 64, manifest=value)
    failed_case_id = rows[0]["case_id"]
    assert len(hashes) == len(usage["case_run_receipts"]) == 40
    assert usage["failed_case_ids"] == [failed_case_id]
    receipt = next(item for item in usage["case_run_receipts"] if item["case_id"] == failed_case_id)
    assert receipt["attempt_status"] == status
    assert receipt["evidence_kind"] == "failure_record"
    assert receipt["output_present"] is False
    assert receipt["failure_trace_sha256"] == "9" * 64
    assert receipt["output_sha256"] == hashes[failed_case_id]

    reviews, checks = reviews_and_checks()
    for check in checks:
        check["output_sha256"] = hashes[check["case_id"]]
    for review in reviews:
        review["output_sha256"] = hashes[review["case_id"]]
    checks[0]["passed"] = False
    scored = score_reviews(
        tasks(), reviews, [], checks, output_hashes=hashes,
        failed_case_ids=set(usage["failed_case_ids"]),
    )
    assert len(scored["results"]) == 40
    assert scored["accepted"] == 39
    assert scored["results"][0]["accepted"] is False
    assert scored["by_cell"]["research_brief/bn"]["accepted"] == 9
    assert scored["outcome_gate_pass"]  # A single honest failure stays in the denominator.
    # A false success attestation must never turn the missing output into a pass.
    checks[0]["passed"] = True
    with pytest.raises(EvidenceError, match="failed first attempt.*deterministic"):
        score_reviews(
            tasks(), reviews, [], checks, output_hashes=hashes,
            failed_case_ids=set(usage["failed_case_ids"]),
        )


@pytest.mark.parametrize(("mutation", "match"), [
    ("missing_trace", "trace"),
    ("non_hex_trace", "trace"),
    ("missing_code", "failure code"),
    ("forged_output", "no draft"),
    ("stale_refs", "source refs"),
    ("inverted_timestamps", "timestamps"),
    ("missing_timestamp", "timestamps"),
    ("unknown_status", "attempt status"),
])
def test_day9_first_attempt_failure_evidence_fails_closed_on_ambiguous_rows(mutation, match):
    value = manifest()
    rows = _day9_synthetic_failed_attempt(value)
    failed = rows[0]
    if mutation == "missing_trace":
        failed.pop("trace_sha256")
    elif mutation == "non_hex_trace":
        failed["trace_sha256"] = "not-a-digest"
    elif mutation == "missing_code":
        failed["failure_code"] = ""
    elif mutation == "forged_output":
        failed["output"] = candidate_outputs_for_manifest(value)[0]["output"]
    elif mutation == "stale_refs":
        failed["source_refs"] = ["web-1"]
    elif mutation == "inverted_timestamps":
        failed["attempt_finished_at"] = "2026-11-11T23:59:00Z"
    elif mutation == "missing_timestamp":
        failed.pop("attempt_started_at")
    else:
        failed["attempt_status"] = "pretend_success"
    with pytest.raises(EvidenceError, match=match):
        candidate_ledger(tasks(), rows, manifest_sha256="a" * 64, manifest=value)


def test_day9_first_attempt_failure_record_is_bound_to_unique_run_and_trace():
    value = manifest()
    rows = _day9_synthetic_failed_attempt(value)
    first_hashes, _ = candidate_ledger(tasks(), rows, manifest_sha256="a" * 64, manifest=value)
    changed = deepcopy(rows)
    changed[0]["trace_sha256"] = "8" * 64
    changed_hashes, _ = candidate_ledger(tasks(), changed, manifest_sha256="a" * 64, manifest=value)
    assert first_hashes[rows[0]["case_id"]] != changed_hashes[rows[0]["case_id"]]
    changed[0]["run_id"] = changed[1]["run_id"]
    with pytest.raises(EvidenceError, match="run IDs"):
        candidate_ledger(tasks(), changed, manifest_sha256="a" * 64, manifest=value)

def test_day9_first_attempt_scoring_handoff_rejects_missing_or_rebound_receipts():
    value = manifest()
    reviews, checks = reviews_and_checks()
    scores = score_reviews(tasks(), reviews, [], checks)
    _, usage = candidate_ledger(
        tasks(), candidate_outputs_for_manifest(value), manifest_sha256="a" * 64, manifest=value,
    )
    receipts = usage["case_run_receipts"]
    report = day10_first_run_scores(scores, case_run_receipts=receipts)
    assert len(report["cases"]) == 40
    assert report["cases"][0]["run_id"] == receipts[0]["run_id"]
    assert report["cases"][0]["output_sha256"] == receipts[0]["output_sha256"]
    with pytest.raises(EvidenceError, match="wrong number"):
        day10_first_run_scores(scores, case_run_receipts=receipts[:-1])
    wrong = deepcopy(receipts)
    wrong[1]["case_id"] = wrong[0]["case_id"]
    with pytest.raises(EvidenceError, match="duplicate"):
        day10_first_run_scores(scores, case_run_receipts=wrong)


def test_day9_failed_attempt_handoff_retains_failure_digest_and_never_accepts():
    value = manifest()
    candidate = _day9_synthetic_failed_attempt(value)
    hashes, usage = candidate_ledger(
        tasks(), candidate, manifest_sha256="a" * 64, manifest=value,
    )
    reviews, checks = reviews_and_checks()
    for check in checks:
        check["output_sha256"] = hashes[check["case_id"]]
    for review in reviews:
        review["output_sha256"] = hashes[review["case_id"]]
    checks[0]["passed"] = False
    scores = score_reviews(
        tasks(), reviews, [], checks, output_hashes=hashes,
        failed_case_ids=set(usage["failed_case_ids"]),
    )
    report = day10_first_run_scores(scores, case_run_receipts=usage["case_run_receipts"])
    failed = report["cases"][0]
    assert failed["accepted"] is False
    assert failed["attempt_status"] == "timed_out"
    assert failed["output_present"] is False
    assert failed["evidence_kind"] == "failure_record"
    assert failed["failure_trace_sha256"] == "9" * 64
    assert failed["output_sha256"] == hashes[failed["id"]]


def test_day9_adjudication_receipt_preserves_independent_final_rubric_and_original_votes():
    cases = tasks()
    reviews, checks = reviews_and_checks(cases)
    reviews[0]["scores"][RUBRIC[0]] = 1
    resolution = [{
        "case_id": cases[0]["case_id"], "adjudicator_id": "D3",
        "scores": {dimension: (0 if dimension == RUBRIC[0] else 2) for dimension in RUBRIC},
        "source_supported": True, "evidence_note": "Private adjudication reasoning",
        "output_sha256": "d" * 64, "adjudicated_at": "2026-11-12T00:12:00Z",
    }]
    scored = score_reviews(cases, reviews, resolution, checks)
    first = scored["results"][0]
    assert first["accepted"] is False
    assert first["reviewer_scores"] == [7, 8]
    assert first["reviewer_rubrics"][0]["source_supported"] is True
    assert first["final_rubric"] == {
        "scores": resolution[0]["scores"],
        "source_supported": True,
        "adjudicator_id": "d3",
        "evidence_note_sha256": hashlib.sha256(b"Private adjudication reasoning").hexdigest(),
        "output_sha256": "d" * 64,
        "adjudicated_at": "2026-11-12T00:12:00Z",
    }
    handed_off = day10_first_run_scores(scored)
    assert handed_off["cases"][0]["final_rubric"] == first["final_rubric"]
    # The independent decision and the two original reviewer votes survive
    # without exposing the text of the private evidence note.
    assert handed_off["cases"][0]["reviewer_rubrics"] == first["reviewer_rubrics"]


def test_day9_unanimous_reviews_preserve_unadjudicated_final_rubric():
    reviews, checks = reviews_and_checks()
    scored = score_reviews(tasks(), reviews, [], checks)
    row = scored["results"][0]
    assert row["final_rubric"] == {
        "scores": dict.fromkeys(RUBRIC, 2),
        "source_supported": True,
        "adjudicator_id": None,
        "evidence_note_sha256": None,
        "output_sha256": "d" * 64,
        "adjudicated_at": None,
    }


def test_day9_one_reviewer_unsupported_source_cannot_be_reaccepted_by_adjudication():
    cases = tasks()
    reviews, checks = reviews_and_checks(cases)
    reviews[0]["source_supported"] = False
    resolution = [{
        "case_id": cases[0]["case_id"], "adjudicator_id": "D3",
        "scores": dict.fromkeys(RUBRIC, 2),
        "source_supported": True, "evidence_note": "Final review disagrees on source",
        "output_sha256": "d" * 64, "adjudicated_at": "2026-11-12T00:12:00Z",
    }]
    scored = score_reviews(cases, reviews, resolution, checks)
    assert scored["results"][0]["accepted"] is False
    assert scored["results"][0]["reviewer_rubrics"][0]["source_supported"] is False


def test_original_blind_review_handoff_binds_output_hash_and_private_rationale():
    cases = tasks()
    reviews, checks = reviews_and_checks(cases)
    for review in reviews:
        review["output_sha256"] = "d" * 64
        review["reviewed_at"] = "2026-11-12T00:10:00Z"
    scored = score_reviews(cases, reviews, [], checks)
    first = scored["results"][0]["reviewer_rubrics"][0]
    assert first["output_sha256"] == checks[0]["output_sha256"]
    assert first["reviewed_at"] == "2026-11-12T00:10:00Z"
    assert first["evidence_note_sha256"] == hashlib.sha256(b"Fixture rationale").hexdigest()
    assert "evidence_note" not in first


def test_original_blind_reviewer_cannot_rate_a_substituted_output():
    reviews, checks = reviews_and_checks()
    for review in reviews:
        review["output_sha256"] = "d" * 64
        review["reviewed_at"] = "2026-11-12T00:10:00Z"
    reviews[0]["output_sha256"] = "e" * 64
    with pytest.raises(EvidenceError, match="review output"):
        score_reviews(tasks(), reviews, [], checks)


def test_adjudication_must_follow_original_recorded_blind_reviews():
    cases = tasks()
    reviews, checks = reviews_and_checks(cases)
    for review in reviews:
        review["output_sha256"] = "d" * 64
        review["reviewed_at"] = "2026-11-12T00:10:00Z"
    reviews[0]["scores"][RUBRIC[0]] = 1
    adjudication = [{
        "case_id": cases[0]["case_id"], "adjudicator_id": "D3",
        "scores": dict.fromkeys(RUBRIC, 2),
        "source_supported": True,
        "evidence_note": "Independent final rationale",
        "output_sha256": "d" * 64,
        "adjudicated_at": "2026-11-12T00:09:00Z",
    }]
    with pytest.raises(EvidenceError, match="adjudication timestamp"):
        score_reviews(cases, reviews, adjudication, checks)


@pytest.mark.parametrize("mutation", [
    lambda row: row.pop("attempt_started_at", None),
    lambda row: row.pop("attempt_finished_at", None),
    lambda row: row.update(attempt_started_at="2026-11-12T00:03:00Z",
                           attempt_finished_at="2026-11-12T00:02:00Z"),
    lambda row: row.update(attempt_started_at="2026-11-11T23:59:00Z"),
])
def test_successful_first_attempt_requires_complete_ordered_post_manifest_times(mutation):
    value = manifest()
    candidates = candidate_outputs_for_manifest(value)
    mutation(candidates[0])
    with pytest.raises(EvidenceError, match="attempt timestamps"):
        candidate_ledger(tasks(), candidates, manifest_sha256="a" * 64, manifest=value)


def test_blind_reviews_cannot_predate_original_attempt_finish():
    value = manifest()
    hashes, usage = candidate_ledger(
        tasks(), candidate_outputs_for_manifest(value),
        manifest_sha256="a" * 64, manifest=value,
    )
    reviews, checks = reviews_and_checks()
    for row in checks:
        row["output_sha256"] = hashes[row["case_id"]]
    for row in reviews:
        row["output_sha256"] = hashes[row["case_id"]]
    reviews[0]["reviewed_at"] = "2026-11-12T00:01:00Z"
    with pytest.raises(EvidenceError, match="review.*attempt"):
        score_reviews(
            tasks(), reviews, [], checks, output_hashes=hashes,
            case_run_receipts=usage["case_run_receipts"],
        )


@pytest.mark.parametrize("mutation", ["missing", "worker-build", "schema", "provider", "scope"])
def test_day9_recovery_requires_per_case_runtime_readbacks(mutation):
    frozen = manifest()
    rows = operations()
    for row in rows:
        row["candidate_readbacks"] = deepcopy(candidate_readbacks(frozen))
    if mutation == "missing":
        rows[10].pop("candidate_readbacks")
    elif mutation == "worker-build":
        rows[10]["candidate_readbacks"]["worker"]["build_digest"] = "sha256:" + "9" * 64
    elif mutation == "schema":
        rows[10]["candidate_readbacks"]["schema"]["migration_revision"] = "0070"
    elif mutation == "provider":
        rows[10]["candidate_readbacks"]["api"]["provider_id"] = "other"
    else:
        rows[10]["candidate_readbacks"]["worker"]["runtime_capabilities"]["coworker"] = 1
    result = verify_operations(rows, frozen["candidate_revision"], candidate_manifest=frozen)
    assert result["passed"] == 19
    assert result["failed_rows"] == [11]
    assert result["fault_gate_pass"] is False
    assert len(result["day10_recovery"]["scenarios"]) == 20
    assert result["day10_recovery"]["scenarios"][10]["candidate_readbacks"] is None


def test_day9_recovery_retains_validated_original_case_readbacks():
    frozen = manifest()
    rows = operations()
    for row in rows:
        row["candidate_readbacks"] = deepcopy(candidate_readbacks(frozen))
    result = verify_operations(rows, frozen["candidate_revision"], candidate_manifest=frozen)
    assert result["passed"] == 20
    assert result["fault_gate_pass"] is True
    assert all(receipt["candidate_readbacks"] == rows[i]["candidate_readbacks"]
               for i, receipt in enumerate(result["day10_recovery"]["scenarios"]))


def test_operated_recovery_cannot_predate_frozen_candidate_run():
    rows = operations()
    # The operation claims matching source/manifest but occurred before
    # the frozen candidate's run_started_at: it must not earn Day 9 credit.
    rows[0]["observed_at"] = "2026-11-11T23:59:59Z"
    result = verify_operations(
        rows, "a" * 40,
        run_started_at=manifest()["run_started_at"],
    )
    assert result["failed_rows"] == [1]
    assert result["passed"] == 19
    assert result["fault_gate_pass"] is False
    # No failed recovery scenario may silently disappear from the 20-case ledger.
    assert len(result["day10_recovery"]["scenarios"]) == 20


def test_operated_recovery_allows_same_instant_as_manifest_freeze():
    rows = operations()
    result = verify_operations(
        rows, "a" * 40,
        run_started_at=manifest()["run_started_at"],
    )
    assert result["fault_gate_pass"] is True
    assert result["passed"] == 20


@pytest.mark.parametrize("verified_at", [
    "2026-11-12T00:00:00Z",       # exactly at freeze, not before it
    "2026-11-12T00:00:01Z",       # after the 40-case clock begins
    "2026-11-12T06:00:01+06:00",  # equivalent later instant, different offset
])
def test_day9_custody_must_be_authenticated_before_frozen_run(verified_at):
    """A retrospective access receipt must never qualify the first holdout."""
    frozen = manifest()
    receipt = {
        "custodian_id": "independent-D",
        "developer_id": "developer-A",
        "corpus_author_id": "corpus-author-B",
        "independent_operator_review": "verified",
        "custodian_positive_read_test": "allowed",
        "developer_negative_read_test": "denied",
        "exposure_history_reviewed": True,
        "replacement_of_exposed_cases": True,
        "frozen_inputs_sha256": frozen["corpus_sha256"],
        "frozen_answers_sha256": frozen["answer_key_sha256"],
        "rubric_sha256": frozen["rubric_sha256"],
        "exposure_history_sha256": "d" * 64,
        "access_log_sha256": "e" * 64,
        "receipt_sha256": "f" * 64,
        "verified_at": verified_at,
    }
    assert not custody_receipt_ok(receipt, frozen)
    # A direct Day 10 holdout export must not claim custody is established
    # when its independent access check allegedly happened after the freeze.
    reviews, checks = reviews_and_checks()
    hashes, usage = candidate_ledger(
        tasks(), candidate_outputs_for_manifest(frozen, manifest_digest="9" * 64),
        manifest_sha256="9" * 64, manifest=frozen,
    )
    for check in checks:
        check["output_sha256"] = hashes[check["case_id"]]
    for review in reviews:
        review["output_sha256"] = hashes[review["case_id"]]
    scores = score_reviews(tasks(), reviews, [], checks, output_hashes=hashes)
    # Export uses the original custody validator; no network or humans mocked.
    artifact = day10_holdout_receipt(
        frozen, scores, receipt, case_run_receipts=usage["case_run_receipts"],
        manifest_sha256="9" * 64,
        generation_identity_verified=True,
        generation_identity_receipt_sha256="a" * 64,
    )
    assert artifact["custody_established"] is False
    assert artifact["custody_receipt"]["status"] == "failed"


def test_day9_custody_before_freeze_accepts_timezone_normalization():
    frozen = manifest()
    receipt = {
        "custodian_id": "independent-D", "developer_id": "developer-A",
        "corpus_author_id": "corpus-author-B",
        "independent_operator_review": "verified",
        "custodian_positive_read_test": "allowed",
        "developer_negative_read_test": "denied",
        "exposure_history_reviewed": True, "replacement_of_exposed_cases": True,
        "frozen_inputs_sha256": frozen["corpus_sha256"],
        "frozen_answers_sha256": frozen["answer_key_sha256"],
        "rubric_sha256": frozen["rubric_sha256"],
        "exposure_history_sha256": "d" * 64, "access_log_sha256": "e" * 64,
        "receipt_sha256": "f" * 64, "verified_at": "2026-11-12T05:59:59+06:00",
    }
    assert custody_receipt_ok(receipt, frozen)


@pytest.mark.parametrize("mutation", ["same_size", "grow", "truncate", "permissions", "none"])
def test_day9_evidence_read_rejects_in_place_change(tmp_path, monkeypatch, mutation):
    from contextlib import contextmanager
    import scripts.ruke_pilot_eval as module

    path = tmp_path / "evidence.json"
    original = b'{"release_id":"frozen"}'
    path.write_bytes(original)
    path.chmod(0o600)
    fdopen = module.os.fdopen

    @contextmanager
    def mutate_after_read(fd, mode):
        with fdopen(fd, mode) as stream:
            class Reader:
                def fileno(self):
                    return stream.fileno()

                def read(self, count):
                    content = stream.read(count)
                    if mutation == "same_size":
                        path.write_bytes(b'{"release_id":"edited"}')
                    elif mutation == "grow":
                        path.write_bytes(original + b" ")
                    elif mutation == "truncate":
                        path.write_bytes(b"{}")
                    elif mutation == "permissions":
                        path.chmod(0o644)
                    return content

            yield Reader()

    monkeypatch.setattr(module.os, "fdopen", mutate_after_read)
    if mutation == "none":
        assert module._read_evidence_bytes(path)[0] == original
    else:
        with pytest.raises(EvidenceError, match="changed during bounded read"):
            module._read_evidence_bytes(path)


@pytest.fixture
def synthetic_git_checkout(tmp_path, monkeypatch):
    import subprocess
    import scripts.ruke_pilot_eval as module

    real_run = subprocess.run
    repo = tmp_path / "checkout"
    repo.mkdir()

    def git(*args):
        return real_run(["git", *args], cwd=repo, check=True,
                        capture_output=True, text=True).stdout.strip()

    git("init", "-q")
    git("config", "user.name", "Synthetic QA")
    git("config", "user.email", "synthetic@example.invalid")
    (repo / "source.py").write_text("value = 1\n", encoding="utf-8")
    git("add", "source.py")
    git("commit", "-qm", "synthetic frozen source")
    monkeypatch.setattr(module, "ROOT", repo)
    return repo, git, real_run


@pytest.mark.parametrize("case", [
    "clean", "modified", "staged", "untracked", "head_changed",
    "dirty_during", "timeout", "no_git", "assume_unchanged", "skip_worktree",
])
def test_preflight_requires_one_clean_exact_checkout(synthetic_git_checkout, monkeypatch, case):
    import subprocess
    import sys
    from scripts.ruke_pilot_eval import preflight

    repo, git, real_run = synthetic_git_checkout
    revision = git("rev-parse", "HEAD")
    source = repo / "source.py"
    if case in {"modified", "staged"}:
        source.write_text("value = 2\n", encoding="utf-8")
        if case == "staged":
            git("add", "source.py")
    elif case in {"assume_unchanged", "skip_worktree"}:
        git("update-index", "--" + case.replace("_", "-"), "source.py")
        source.write_text("value = 2\n", encoding="utf-8")
    elif case == "untracked":
        (repo / "new_module.py").write_text("value = 2\n", encoding="utf-8")
    elif case == "no_git":
        (repo / ".git").rename(repo / "git-metadata")

    checks_started = 0

    def run(command, *args, **kwargs):
        nonlocal checks_started
        if command[0] != sys.executable:
            return real_run(command, *args, **kwargs)
        checks_started += 1
        if case == "timeout":
            raise subprocess.TimeoutExpired(command, 600)
        if case == "dirty_during" and checks_started == 1:
            source.write_text("value = 3\n", encoding="utf-8")
        if case == "head_changed" and checks_started == 1:
            source.write_text("value = 3\n", encoding="utf-8")
            git("add", "source.py")
            git("commit", "-qm", "synthetic new revision")
        return subprocess.CompletedProcess(command, 0, "synthetic check", "")

    monkeypatch.setattr(subprocess, "run", run)
    if case == "clean":
        result = preflight()
        assert result["passed"] is True
        assert result["candidate_revision"] == revision
        assert checks_started == 2
    else:
        with pytest.raises(EvidenceError):
            preflight()
        if case in {"modified", "staged", "untracked", "no_git", "assume_unchanged", "skip_worktree"}:
            assert checks_started == 0


def test_day9_dirty_checkout_blocks_before_holdout_read(synthetic_git_checkout, external_dir, monkeypatch, capsys):
    import scripts.ruke_pilot_eval as module

    repo, git, _ = synthetic_git_checkout
    manifest_path = external_dir / "manifest.json"
    manifest_path.write_text(json.dumps({"candidate_revision": git("rev-parse", "HEAD")}), encoding="utf-8")
    evidence_path = external_dir / "evidence.json"
    evidence_path.write_text(json.dumps({
        "manifest_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
        "custody": {},
    }), encoding="utf-8")
    # Isolate the checkout gate: no real custody or qualification is asserted.
    monkeypatch.setattr(module, "custody_receipt_ok", lambda *args: True)
    monkeypatch.setattr(module, "validate_candidate_readbacks", lambda *args: {"consistent": True})
    monkeypatch.setattr(module, "source_checks_ok", lambda *args: True)

    def forbidden_read(*args, **kwargs):
        pytest.fail("holdout gate reached from dirty checkout")

    monkeypatch.setattr(module, "validate_manifest", forbidden_read)
    (repo / "source.py").write_text("value = 2\n", encoding="utf-8")
    assert module.main([
        "evaluate", "--manifest", str(manifest_path), "--heldout", str(external_dir / "never-read.jsonl"),
        "--evidence", str(evidence_path),
    ]) == 2
    result = json.loads(capsys.readouterr().out)
    assert result["qualified"] is False
    assert result["release_authorization"] is False
    assert "clean checkout" in result["error"]


@pytest.mark.parametrize("nested", [False, True])
def test_exact_checkout_rejects_parent_repository_discovery(tmp_path, nested):
    import subprocess
    from scripts.ruke_pilot_eval import _exact_checkout_revision

    def git(*args):
        return subprocess.run(
            ["git", *args], cwd=tmp_path, check=True,
            capture_output=True, text=True,
        ).stdout.strip()

    git("init", "-q")
    git("config", "user.name", "Synthetic QA")
    git("config", "user.email", "synthetic@example.invalid")
    (tmp_path / ".gitignore").write_text("nested/\n", encoding="utf-8")
    git("add", ".gitignore")
    git("commit", "-qm", "synthetic parent checkout")
    child = tmp_path / "nested"
    child.mkdir()
    (child / "source.py").write_text("value = 2\n", encoding="utf-8")
    if nested:
        with pytest.raises(EvidenceError, match="exact repository root"):
            _exact_checkout_revision(child)
    else:
        assert _exact_checkout_revision(tmp_path) == git("rev-parse", "HEAD")


@pytest.mark.parametrize("case", [
    "valid", "existing", "file_sync_failure", "partial_write", "before_sync", "directory_sync_failure",
])
def test_first_run_publication_is_atomic(tmp_path, monkeypatch, case):
    import os
    import stat

    if case == "directory_sync_failure" and os.name != "posix":
        pytest.skip("directory fsync is POSIX-specific")
    target = tmp_path / "first-run.json"
    obj = {"language": "বাংলা", "accepted": False}
    original_sync = os.fsync
    original_fdopen = os.fdopen
    observed = []
    if case == "existing":
        target.write_bytes(b"original\n")
    if case in {"file_sync_failure", "before_sync", "directory_sync_failure"}:
        def sync(fd):
            is_directory = stat.S_ISDIR(os.fstat(fd).st_mode)
            if is_directory:
                observed.append("directory")
                if case == "directory_sync_failure":
                    raise OSError("injected directory sync failure")
            else:
                observed.append("file")
                if case == "file_sync_failure":
                    raise OSError("injected file sync failure")
                if case == "before_sync":
                    assert not target.exists(), "published before the complete file was synced"
            return original_sync(fd)
        monkeypatch.setattr(os, "fsync", sync)
    if case == "partial_write":
        class PartialWriter:
            def __init__(self, fp):
                self.fp = fp
            def __enter__(self):
                self.fp.__enter__()
                return self
            def __exit__(self, *args):
                return self.fp.__exit__(*args)
            def write(self, data):
                self.fp.write(data[:5])
                raise OSError("injected partial write failure")
        def fdopen(fd, mode, *args, **kwargs):
            return PartialWriter(original_fdopen(fd, mode, *args, **kwargs))
        monkeypatch.setattr(os, "fdopen", fdopen)
    if case == "existing":
        with pytest.raises(FileExistsError):
            immutable_write(target, obj)
        assert target.read_bytes() == b"original\n"
    elif case in {"file_sync_failure", "partial_write"}:
        with pytest.raises(OSError):
            immutable_write(target, obj)
        assert not target.exists()
    elif case == "directory_sync_failure":
        with pytest.raises(OSError):
            immutable_write(target, obj)
        assert json.loads(target.read_bytes()) == obj
        assert observed == ["file", "directory"]
    else:
        digest = immutable_write(target, obj)
        raw = target.read_bytes()
        assert raw == (json.dumps(obj, ensure_ascii=False, sort_keys=True,
                                  indent=2, allow_nan=False) + "\n").encode()
        assert hashlib.sha256(raw).hexdigest() == digest
        if os.name == "posix":
            assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert list(tmp_path.glob(".first-run.json.*.tmp")) == []


@pytest.mark.parametrize("manifest_value", [[1], "not-an-object", 17, True, [], None])
def test_day9_malformed_manifest_retains_failure_report(external_dir, monkeypatch, capsys, manifest_value):
    import scripts.ruke_pilot_eval as module

    manifest_path = external_dir / "manifest.json"
    report_path = external_dir / "first-run.json"
    manifest_path.write_text(json.dumps(manifest_value), encoding="utf-8")
    original_read = module._read_json_and_sha256

    def read_manifest_only(path):
        assert path == manifest_path, "malformed manifest reached a protected evidence read"
        return original_read(path)

    monkeypatch.setattr(module, "_read_json_and_sha256", read_manifest_only)
    assert module.main([
        "evaluate", "--manifest", str(manifest_path),
        "--heldout", str(external_dir / "never-read.jsonl"),
        "--report", str(report_path),
    ]) == 2
    failure = json.loads(report_path.read_text(encoding="utf-8"))
    assert failure["schema_version"] == 1
    assert failure["qualified"] is False
    assert failure["release_authorization"] is False
    assert "must be an object" in failure["error"]
    assert json.loads(capsys.readouterr().out)["sha256"] == hashlib.sha256(report_path.read_bytes()).hexdigest()


@pytest.mark.parametrize("role", ["api", "worker"])
@pytest.mark.parametrize("field", ["runtime_capabilities", "context_budget_bytes"])
def test_candidate_readback_digest_cannot_relabel_numeric_aliases_as_exact(role, field):
    value = manifest()
    readbacks = candidate_readbacks(value)
    row = readbacks[role]
    if field == "runtime_capabilities":
        row[field] = {key: int(enabled) for key, enabled in row[field].items()}
    else:
        row[field] = float(row[field])
    # A digest of the wrong types is still not a digest of the frozen identity.
    row["readback_sha256"] = canonical_sha256({k: v for k, v in row.items() if k != "readback_sha256"})
    value["candidate_identity"][f"{role}_readback_sha256"] = row["readback_sha256"]
    with pytest.raises(EvidenceError, match="readback"):
        validate_candidate_readbacks(value, readbacks)


@pytest.mark.parametrize("kind", ["array", "object"])
@pytest.mark.parametrize("depth", [129, 10_000])
def test_strict_evidence_json_has_deterministic_nesting_bound(kind, depth):
    if kind == "array":
        raw = "[" * depth + "null" + "]" * depth
    else:
        raw = '{"nested":' * depth + "null" + "}" * depth
    with pytest.raises(EvidenceError, match="nesting"):
        strict_json_loads(raw)


def test_evidence_nesting_bound_retains_exact_boundary_and_unicode_strings():
    raw = "[" * 128 + '"[{বাংলা}]"' + "]" * 128
    parsed = strict_json_loads(raw)
    for _ in range(128):
        parsed = parsed[0]
    assert parsed == "[{বাংলা}]"
    assert strict_json_loads("[" + ",".join(["0"] * 10_000) + "]") == [0] * 10_000


def test_canonical_readback_rejects_excessive_depth_and_cycles():
    nested = {}
    for _ in range(129):
        nested = {"nested": nested}
    with pytest.raises(EvidenceError, match="canonical JSON"):
        canonical_sha256(nested)
    cyclic = {}
    cyclic["nested"] = cyclic
    with pytest.raises(EvidenceError, match="canonical JSON"):
        canonical_sha256(cyclic)


def test_day9_deep_manifest_preserves_failure_without_protected_read(external_dir, monkeypatch, capsys):
    import scripts.ruke_pilot_eval as module

    manifest_path = external_dir / "manifest.json"
    report_path = external_dir / "first-run.json"
    manifest_path.write_text('{"nested":' * 10_000 + "null" + "}" * 10_000, encoding="utf-8")
    original_read = module._read_json_and_sha256

    def read_manifest_only(path):
        assert path == manifest_path, "deep manifest reached a protected evidence read"
        return original_read(path)

    monkeypatch.setattr(module, "_read_json_and_sha256", read_manifest_only)
    assert module.main([
        "evaluate", "--manifest", str(manifest_path),
        "--heldout", str(external_dir / "never-read.jsonl"),
        "--report", str(report_path),
    ]) == 2
    failure = json.loads(report_path.read_text(encoding="utf-8"))
    assert failure["qualified"] is False
    assert failure["release_authorization"] is False
    assert "nesting" in failure["error"]
    assert json.loads(capsys.readouterr().out)["sha256"] == hashlib.sha256(report_path.read_bytes()).hexdigest()


@pytest.mark.parametrize("value", [
    None, {}, {"suggestion_model_relevance": True},
    {"suggestion_model_relevance": 0}, {"suggestion_model_relevance": "false"},
    {"suggestion_model_relevance": False, "unknown": False},
])
def test_candidate_requires_disabled_canonical_only_setting(value):
    frozen = manifest()
    assert len(frozen["candidate_identity"]["runtime_capabilities"]) == 43
    assert validate_candidate_identity(frozen)["canonical_only_capabilities"] == {
        "suggestion_model_relevance": False,
    }
    frozen["candidate_identity"]["canonical_only_capabilities"] = value
    with pytest.raises(EvidenceError):
        validate_candidate_identity(frozen)


def test_candidate_missing_canonical_only_setting_is_nonqualifying():
    frozen = manifest()
    frozen["candidate_identity"].pop("canonical_only_capabilities")
    with pytest.raises(EvidenceError):
        validate_candidate_identity(frozen)


@pytest.mark.parametrize("role", ["api", "worker"])
@pytest.mark.parametrize("value", [None, {}, {"suggestion_model_relevance": True}, {"suggestion_model_relevance": 0}])
def test_canonical_only_readback_cannot_differ_even_if_rehashed(role, value):
    frozen = manifest()
    rows = candidate_readbacks(frozen)
    row = rows[role]
    row["canonical_only_capabilities"] = value
    row["readback_sha256"] = canonical_sha256({key: item for key, item in row.items() if key != "readback_sha256"})
    frozen["candidate_identity"][f"{role}_readback_sha256"] = row["readback_sha256"]
    with pytest.raises(EvidenceError, match="readback"):
        validate_candidate_readbacks(frozen, rows)


@pytest.mark.parametrize("section,field", [
    ("reviews", "reviewer_id"),
    ("adjudications", "adjudicator_id"),
    ("comparisons", "reviewer_id"),
    ("comparison_adjudications", "adjudicator_id"),
])
@pytest.mark.parametrize("claimed_identity", [
    "developer-A", "DEVELOPER-A", "ｄｅｖｅｌｏｐｅｒ－Ａ",
    "corpus-author-B", "CORPUS-AUTHOR-B",
    "independent-D", "another-independent-reviewer",
])
def test_day9_conflicted_reviewer_roles_block_before_holdout(
    external_dir, monkeypatch, capsys, section, field, claimed_identity,
):
    import scripts.ruke_pilot_eval as module

    frozen = manifest()
    manifest_path = external_dir / "manifest.json"
    manifest_path.write_text(json.dumps(frozen), encoding="utf-8")
    receipt = {
        "custodian_id": "independent-D", "developer_id": "developer-A",
        "corpus_author_id": "corpus-author-B",
        "independent_operator_review": "verified",
        "custodian_positive_read_test": "allowed",
        "developer_negative_read_test": "denied",
        "exposure_history_reviewed": True,
        "replacement_of_exposed_cases": True,
        "frozen_inputs_sha256": frozen["corpus_sha256"],
        "frozen_answers_sha256": frozen["answer_key_sha256"],
        "rubric_sha256": frozen["rubric_sha256"],
        "exposure_history_sha256": "d" * 64,
        "access_log_sha256": "e" * 64,
        "receipt_sha256": "f" * 64,
        "verified_at": "2026-11-11T23:59:00Z",
    }
    assert custody_receipt_ok(receipt, frozen)
    evidence_path = external_dir / "evidence.json"
    evidence_path.write_text(json.dumps({
        "manifest_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
        "custody": receipt,
        "candidate_readbacks": candidate_readbacks(frozen),
        section: [{field: claimed_identity}],
    }), encoding="utf-8")
    # No actual repository qualification or holdout bytes are used here.
    monkeypatch.setattr(module, "source_checks_ok", lambda *args: True)
    monkeypatch.setattr(module, "_exact_checkout_revision", lambda *args: frozen["candidate_revision"])
    accessed = []

    def stop_before_read(*args, **kwargs):
        accessed.append(True)
        raise EvidenceError("synthetic stop before protected read")

    monkeypatch.setattr(module, "validate_manifest", stop_before_read)
    assert module.main([
        "evaluate", "--manifest", str(manifest_path),
        "--heldout", str(external_dir / "never-read.jsonl"), "--evidence", str(evidence_path),
        # Include the required argument so the test still isolates the role
        # gate; validate_manifest stops before any actual heldout/candidate read.
        "--candidate", str(external_dir / "never-read-candidate.jsonl"),
    ]) == 2
    result = json.loads(capsys.readouterr().out)
    assert result["release_authorization"] is False
    if claimed_identity in {"independent-D", "another-independent-reviewer"}:
        assert accessed == [True]
        assert result["error"] == "synthetic stop before protected read"
    else:
        assert accessed == []
        assert "reviewer role conflict" in result["error"]


@pytest.mark.parametrize("revision", ["0070", "0072_merge_0071_heads", "0074_chat_access_and_capacity", "0074_unreviewed"])
def test_day9_rejects_consistent_nonrelease_schema_before_corpus_read(monkeypatch, tmp_path, revision):
    from scripts import ruke_pilot_eval as evaluator

    value = manifest()
    value["candidate_identity"]["alembic_revision"] = revision
    readbacks = candidate_readbacks(value)
    for role, receipt in readbacks.items():
        value["candidate_identity"][f"{role}_readback_sha256"] = receipt["readback_sha256"]

    def forbidden(*args, **kwargs):
        pytest.fail("protected corpus must not be opened for a nonrelease schema")

    monkeypatch.setattr(evaluator, "external_heldout", forbidden)
    with pytest.raises(EvidenceError, match="Alembic schema revision"):
        validate_candidate_readbacks(value, readbacks)
    with pytest.raises(EvidenceError, match="Alembic schema revision"):
        evaluator.validate_manifest(value, tmp_path / "unread.jsonl", custody_verified=True)


def test_blind_packet_binds_exact_response_hashes_and_private_mapping_receipt():
    frozen = manifest()
    digest = "a" * 64
    candidate = [
        {"case_id": row["case_id"], "output": {"answer": "candidate-" + row["case_id"]},
         "manifest_sha256": digest,
         "attempt_started_at": "2026-11-12T00:07:00Z",
         "attempt_finished_at": "2026-11-12T00:08:00Z"}
        for row in tasks()
    ]
    competitor_outputs = [
        {"case_id": row["case_id"], "output": {"answer": "competitor-" + row["case_id"]},
         "manifest_sha256": digest,
         "attempt_status": "succeeded", "attempt_started_at": "2026-11-12T00:04:00Z",
         "attempt_finished_at": "2026-11-12T00:05:00Z"}
        for row in tasks()
    ]
    competitor_identity = comparator()
    competitor_identity.update(
        manifest_sha256=digest, release_id=frozen["release_id"],
        rollout_manifest_sha256=frozen["rollout_manifest_sha256"],
    )
    packet, receipt = prepare_blind(
        tasks(), frozen, candidate, competitor_outputs, blinding_key=BLIND_KEY,
        manifest_sha256=digest, competitor_identity=competitor_identity,
        candidate_outputs_sha256="b" * 64, competitor_outputs_sha256="c" * 64,
    )

    assert len(packet) == 80
    assert set(packet[0]) == {
        "case_id", "position", "response_a", "response_b",
        "response_a_sha256", "response_b_sha256",
    }
    assert receipt["schema_version"] == 4
    assert isinstance(receipt.get("packet_prepared_at"), str) and receipt["packet_prepared_at"]
    assert receipt["manifest_sha256"] == digest
    assert receipt["candidate_outputs_sha256"] == "b" * 64
    assert receipt["competitor_outputs_sha256"] == "c" * 64
    expected_packet_bytes = (
        json.dumps(packet, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"
    ).encode("utf-8")
    assert receipt["packet_sha256"] == hashlib.sha256(expected_packet_bytes).hexdigest()

    first = packet[0]
    expected_a = hashlib.sha256(json.dumps(
        first["response_a"], ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")).hexdigest()
    expected_b = hashlib.sha256(json.dumps(
        first["response_b"], ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")).hexdigest()
    assert first["response_a_sha256"] == expected_a
    assert first["response_b_sha256"] == expected_b

    first_case = next(row for row in receipt["case_bindings"] if row["case_id"] == first["case_id"])
    assert first_case["candidate_output_sha256"] in {
        hashlib.sha256(json.dumps(candidate[0]["output"], ensure_ascii=False, sort_keys=True,
                                  separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest(),
    }
    assert first_case["competitor_output_sha256"] == hashlib.sha256(json.dumps(
        competitor_outputs[0]["output"], ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")).hexdigest()
    assert first_case["positions"][first["position"]]["response_a_sha256"] == expected_a
    assert first_case["positions"][first["position"]]["response_b_sha256"] == expected_b
    assert "candidate_position" not in first
    assert "candidate_output_sha256" not in first
    assert "competitor_output_sha256" not in first


@pytest.mark.parametrize("digest_field", ["packet_sha256", "response_a_sha256", "response_b_sha256"])
def test_comparison_votes_and_adjudication_echo_the_exact_blind_packet(digest_field):
    bundle = comparison_bundle()
    cases = tasks()
    rows = blind_votes(cases, bundle)
    result = compare_with_blind(cases, manifest(), comparator(), rows, bundle=bundle)
    assert result["complete"]
    case = result["case_results"][0]
    vote = case["judgments"][0]
    assert vote["packet_sha256"] == bundle["receipt"]["packet_sha256"]
    assert vote["response_a_sha256"] == case["packet_positions"][vote["position"]]["response_a_sha256"]
    assert vote["response_b_sha256"] == case["packet_positions"][vote["position"]]["response_b_sha256"]

    for wrong_value in (None, "0" * 64):
        changed = deepcopy(rows)
        if wrong_value is None:
            changed[0].pop(digest_field)
        else:
            changed[0][digest_field] = wrong_value
        with pytest.raises(EvidenceError, match="packet|response"):
            compare_with_blind(cases, manifest(), comparator(), changed, bundle=bundle)

    disputed = deepcopy(rows)
    disputed[0]["preference"] = "tie"
    position = disputed[0]["position"]
    packet_row = next(row for row in bundle["packet"]
                      if row["case_id"] == disputed[0]["case_id"] and row["position"] == position)
    adjudication = {
        "case_id": disputed[0]["case_id"], "adjudicator_id": "D3",
        "position": position, "preference": "tie", "evidence_note": "Independent rationale",
        "rubric": blind_rubric(), "packet_sha256": bundle["receipt"]["packet_sha256"],
        "response_a_sha256": packet_row["response_a_sha256"],
        "response_b_sha256": packet_row["response_b_sha256"],
        "adjudicated_at": "2026-11-12T00:12:00Z",
    }
    adjudicated = compare_with_blind(
        cases, manifest(), comparator(), disputed, [adjudication], bundle=bundle,
    )
    assert adjudicated["case_results"][0]["adjudication"]["response_a_sha256"] == packet_row["response_a_sha256"]
    for wrong_value in (None, "0" * 64):
        bad_adjudication = deepcopy(adjudication)
        if wrong_value is None:
            bad_adjudication.pop(digest_field)
        else:
            bad_adjudication[digest_field] = wrong_value
        with pytest.raises(EvidenceError, match="packet|response"):
            compare_with_blind(
                cases, manifest(), comparator(), disputed, [bad_adjudication], bundle=bundle,
            )


def test_comparison_evidence_recorded_rejects_substituted_output_provenance():
    bundle = comparison_bundle()
    result = compare_with_blind(
        tasks(), manifest(), comparator(), blind_votes(bundle=bundle), bundle=bundle,
    )
    assert comparison_evidence_recorded(result)
    changed = deepcopy(result)
    changed["case_results"][0]["candidate_output_sha256"] = "0" * 64
    assert not comparison_evidence_recorded(changed)
    changed = deepcopy(result)
    changed["case_results"][0]["packet_positions"]["AB"]["response_a_sha256"] = "0" * 64
    assert not comparison_evidence_recorded(changed)
    changed = deepcopy(result)
    changed["packet_receipt_sha256"] = "not-a-digest"
    assert not comparison_evidence_recorded(changed)


def test_blind_packet_validator_rejects_changed_response_bytes_and_position_order():
    bundle = comparison_bundle()
    assert blind_packet_matches_receipt(bundle["packet"], bundle["receipt"])
    changed_response = deepcopy(bundle["packet"])
    changed_response[0]["response_a"]["answer"] = "substituted response"
    assert not blind_packet_matches_receipt(changed_response, bundle["receipt"])
    changed_position = deepcopy(bundle["packet"])
    changed_position[0]["position"] = "BA"
    assert not blind_packet_matches_receipt(changed_position, bundle["receipt"])


def test_prepare_blind_rejects_missing_or_nonobject_competitor_responses():
    frozen = manifest()
    digest = "a" * 64
    candidate = [
        {"case_id": row["case_id"], "output": {"answer": "candidate"},
         "manifest_sha256": digest}
        for row in tasks()
    ]
    competitor_outputs = [
        {"case_id": row["case_id"], "output": {"answer": "competitor"},
         "manifest_sha256": digest,
         "attempt_status": "succeeded", "attempt_started_at": "2026-11-12T00:04:00Z",
         "attempt_finished_at": "2026-11-12T00:05:00Z"}
        for row in tasks()
    ]
    competitor_identity = comparator()
    competitor_identity.update(
        manifest_sha256=digest, release_id=frozen["release_id"],
        rollout_manifest_sha256=frozen["rollout_manifest_sha256"],
    )
    competitor_outputs[0]["output"] = None
    with pytest.raises(EvidenceError, match="response object"):
        prepare_blind(
            tasks(), frozen, candidate, competitor_outputs, blinding_key=BLIND_KEY,
            manifest_sha256=digest, competitor_identity=competitor_identity,
            candidate_outputs_sha256="b" * 64, competitor_outputs_sha256="c" * 64,
        )


def test_comparison_rejects_packet_receipt_bound_to_different_output_files():
    bundle = comparison_bundle()
    changed = deepcopy(bundle)
    changed["receipt"]["candidate_outputs_sha256"] = "0" * 64
    changed["receipt_sha256"] = _immutable_digest_for_test(changed["receipt"])
    with pytest.raises(EvidenceError, match="not bound to exact files"):
        compare_with_blind(
            tasks(), manifest(), comparator(), blind_votes(bundle=bundle), bundle=changed,
        )

    changed = deepcopy(bundle)
    changed["receipt"]["case_bindings"][0]["candidate_output_sha256"] = "0" * 64
    changed["receipt_sha256"] = _immutable_digest_for_test(changed["receipt"])
    with pytest.raises(EvidenceError, match="output hash differs"):
        compare_with_blind(
            tasks(), manifest(), comparator(), blind_votes(bundle=bundle), bundle=changed,
        )


def test_prepare_blind_cli_writes_separate_exact_packet_and_private_receipt(
    external_dir, monkeypatch, capsys,
):
    import scripts.ruke_pilot_eval as module

    frozen = manifest()
    manifest_path = external_dir / "manifest.json"
    manifest_path.write_text(json.dumps(frozen), encoding="utf-8")
    manifest_digest = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    cases = tasks()
    candidate_rows = [
        {"case_id": case["case_id"], "output": {"answer": "candidate-" + case["case_id"]},
         "manifest_sha256": manifest_digest,
         "attempt_started_at": "2026-11-12T00:07:00Z",
         "attempt_finished_at": "2026-11-12T00:08:00Z"}
        for case in cases
    ]
    competitor_rows = [
        {"case_id": case["case_id"], "output": {"answer": "competitor-" + case["case_id"]},
         "manifest_sha256": manifest_digest,
         "attempt_status": "succeeded", "attempt_started_at": "2026-11-12T00:04:00Z",
         "attempt_finished_at": "2026-11-12T00:05:00Z"}
        for case in cases
    ]
    candidate_path = external_dir / "candidate-outputs.jsonl"
    competitor_path = external_dir / "competitor-outputs.jsonl"
    candidate_path.write_text("".join(json.dumps(row) + "\n" for row in candidate_rows), encoding="utf-8")
    competitor_path.write_text("".join(json.dumps(row) + "\n" for row in competitor_rows), encoding="utf-8")
    competitor_identity = comparator()
    competitor_identity.update(
        manifest_sha256=manifest_digest, release_id=frozen["release_id"],
        rollout_manifest_sha256=frozen["rollout_manifest_sha256"],
    )
    evidence_path = external_dir / "evidence.json"
    evidence_path.write_text(json.dumps({
        "manifest_sha256": manifest_digest, "custody": {},
        "candidate_readbacks": {}, "competitor": competitor_identity,
    }), encoding="utf-8")
    key_path = external_dir / "blind.key"
    key_path.write_bytes(BLIND_KEY)
    key_path.chmod(0o600)
    packet_path = external_dir / "reviewer-packet.json"
    receipt_path = external_dir / "d-only-packet-receipt.json"

    monkeypatch.setattr(module, "custody_receipt_ok", lambda *args: True)
    monkeypatch.setattr(module, "validate_candidate_readbacks", lambda *args: {"consistent": True})
    monkeypatch.setattr(module, "source_checks_ok", lambda *args: True)
    monkeypatch.setattr(module, "generation_identity_ok", lambda *args: True)
    monkeypatch.setattr(module, "_exact_checkout_revision", lambda *args: frozen["candidate_revision"])
    monkeypatch.setattr(module, "validate_manifest", lambda *args, **kwargs: cases)
    monkeypatch.setattr(
        module, "candidate_ledger",
        lambda cases, rows, **kwargs: (
            {row["case_id"]: module.canonical_sha256(row["output"]) for row in rows},
            {"failed_case_ids": []},
        ),
    )

    assert module.main([
        "prepare-blind", "--manifest", str(manifest_path),
        "--heldout", str(external_dir / "heldout.jsonl"),
        "--candidate", str(candidate_path),
        "--competitor-outputs", str(competitor_path),
        "--blinding-key", str(key_path), "--evidence", str(evidence_path),
        "--report", str(packet_path), "--packet-receipt", str(receipt_path),
    ]) == 0
    output = json.loads(capsys.readouterr().out)
    packet_bytes, receipt_bytes = packet_path.read_bytes(), receipt_path.read_bytes()
    packet, receipt = json.loads(packet_bytes), json.loads(receipt_bytes)
    assert output["packet_sha256"] == hashlib.sha256(packet_bytes).hexdigest()
    assert output["packet_receipt_sha256"] == hashlib.sha256(receipt_bytes).hexdigest()
    assert receipt["candidate_outputs_sha256"] == hashlib.sha256(candidate_path.read_bytes()).hexdigest()
    assert receipt["competitor_outputs_sha256"] == hashlib.sha256(competitor_path.read_bytes()).hexdigest()
    assert blind_packet_matches_receipt(packet, receipt)
    assert packet_path != receipt_path
    assert "candidate_output_sha256" not in packet[0]
    assert "competitor_output_sha256" not in packet[0]


@pytest.mark.parametrize(("field", "replacement"), [
    ("product", "substituted comparator"),
    ("product_version", "substituted version"),
    ("model", "substituted model"),
    ("run_started_at", "2026-11-12T00:00:01Z"),
])
def test_blind_comparison_rejects_relabeling_original_competitor_run(field, replacement):
    from scripts.ruke_pilot_eval import verify_blind_bundle

    bundle = comparison_bundle()
    changed = dict(bundle["competitor_identity"], **{field: replacement})
    with pytest.raises(EvidenceError, match="competitor|receipt"):
        compare_with_blind(tasks(), manifest(), changed, blind_votes(bundle=bundle), bundle=bundle)
    with pytest.raises(EvidenceError, match="competitor|receipt"):
        verify_blind_bundle(
            bundle["packet"], bundle["receipt"]["packet_sha256"],
            bundle["receipt"], bundle["receipt_sha256"],
            tasks(), manifest(), bundle["candidate"], bundle["competitor_outputs"],
            blinding_key=BLIND_KEY, manifest_sha256=bundle["manifest_sha256"],
            competitor_identity=changed,
            candidate_outputs_sha256=bundle["candidate_outputs_sha256"],
            competitor_outputs_sha256=bundle["competitor_outputs_sha256"],
        )


def test_completed_comparison_replays_exact_private_receipt_and_identity():
    bundle = comparison_bundle()
    report = compare_with_blind(
        tasks(), manifest(), bundle["competitor_identity"], blind_votes(bundle=bundle), bundle=bundle,
    )
    assert comparison_evidence_recorded(report)
    identity = bundle["competitor_identity"]
    expected_identity_digest = hashlib.sha256(json.dumps(
        identity, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")).hexdigest()
    assert bundle["receipt"]["competitor_identity"] == identity
    assert bundle["receipt"]["competitor_identity_sha256"] == expected_identity_digest
    assert report["competitor_identity"] == identity
    assert report["competitor_identity_sha256"] == expected_identity_digest
    assert report["packet_receipt_sha256"] == _immutable_digest_for_test(bundle["receipt"])
    assert all("competitor_identity" not in row for row in bundle["packet"])


@pytest.mark.parametrize("field", [
    "competitor_identity", "competitor_identity_sha256", "packet_receipt_sha256",
    "packet_prepared_at", "competitor_product_version", "source_set_sha256", "time_limit_seconds",
    "competitor_outputs_sha256",
])
def test_comparison_rejects_unreconciled_private_receipt_fields(field):
    bundle = comparison_bundle()
    report = compare_with_blind(
        tasks(), manifest(), bundle["competitor_identity"], blind_votes(bundle=bundle), bundle=bundle,
    )
    changed = deepcopy(report)
    changed[field] = {"model": "replacement"} if field == "competitor_identity" else (
        61 if field == "time_limit_seconds" else "0" * 64
    )
    assert not comparison_evidence_recorded(changed)
    changed = deepcopy(report)
    changed.pop(field, None)
    assert not comparison_evidence_recorded(changed)


def test_comparison_rejects_consistent_identity_relabel_with_original_receipt_digest():
    bundle = comparison_bundle()
    report = compare_with_blind(
        tasks(), manifest(), bundle["competitor_identity"], blind_votes(bundle=bundle), bundle=bundle,
    )
    changed = deepcopy(report)
    changed["competitor_identity"]["model"] = "different model"
    changed["competitor_identity_sha256"] = hashlib.sha256(json.dumps(
        changed["competitor_identity"], ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")).hexdigest()
    assert not comparison_evidence_recorded(changed)
    changed = deepcopy(report)
    changed["case_results"].reverse()
    assert not comparison_evidence_recorded(changed)


@pytest.mark.parametrize("field", ["competitor_identity", "competitor_identity_sha256"])
def test_access_gap_cannot_contain_competitor_identity_claims(field):
    gap = compare(tasks(), manifest(), None, None, access_gap="No licensed access")
    assert comparison_evidence_recorded(gap)
    gap[field] = "0" * 64
    assert not comparison_evidence_recorded(gap)


def test_legacy_blind_receipt_cannot_qualify_or_be_backfilled():
    from scripts.ruke_pilot_eval import verify_blind_bundle

    bundle = comparison_bundle()
    legacy = deepcopy(bundle["receipt"])
    legacy["schema_version"] = 1
    legacy.pop("competitor_identity")
    legacy.pop("competitor_identity_sha256")
    assert not blind_packet_matches_receipt(bundle["packet"], legacy)
    with pytest.raises(EvidenceError, match="receipt"):
        verify_blind_bundle(
            bundle["packet"], legacy["packet_sha256"], legacy, _immutable_digest_for_test(legacy),
            tasks(), manifest(), bundle["candidate"], bundle["competitor_outputs"],
            blinding_key=BLIND_KEY, manifest_sha256=bundle["manifest_sha256"],
            competitor_identity=bundle["competitor_identity"],
            candidate_outputs_sha256=bundle["candidate_outputs_sha256"],
            competitor_outputs_sha256=bundle["competitor_outputs_sha256"],
        )
    # Schema 2 binds identity but predates the packet-preparation chronology;
    # it is archival and must not be silently upgraded.
    legacy_v2 = deepcopy(bundle["receipt"])
    legacy_v2["schema_version"] = 2
    legacy_v2.pop("packet_prepared_at")
    assert not blind_packet_matches_receipt(bundle["packet"], legacy_v2)
    with pytest.raises(EvidenceError, match="receipt"):
        verify_blind_bundle(
            bundle["packet"], legacy_v2["packet_sha256"], legacy_v2,
            _immutable_digest_for_test(legacy_v2), tasks(), manifest(),
            bundle["candidate"], bundle["competitor_outputs"],
            blinding_key=BLIND_KEY, manifest_sha256=bundle["manifest_sha256"],
            competitor_identity=bundle["competitor_identity"],
            candidate_outputs_sha256=bundle["candidate_outputs_sha256"],
            competitor_outputs_sha256=bundle["competitor_outputs_sha256"],
        )


@pytest.mark.parametrize("mutation", ["missing", "before_packet", "malformed", "future"])
def test_comparison_rejects_missing_backdated_or_future_review_timestamp(mutation):
    bundle = comparison_bundle()
    rows = blind_votes(bundle=bundle)
    if mutation == "missing":
        rows[0].pop("reviewed_at")
    elif mutation == "before_packet":
        rows[0]["reviewed_at"] = bundle["receipt"].get("packet_prepared_at", "2026-11-12T00:09:00Z")
    elif mutation == "malformed":
        rows[0]["reviewed_at"] = "not-a-time"
    else:
        rows[0]["reviewed_at"] = "2099-01-01T00:00:00Z"
    with pytest.raises(EvidenceError, match="timestamp|chronology|after"):
        compare_with_blind(tasks(), manifest(), comparator(), rows, bundle=bundle)


def test_comparison_adjudication_must_follow_all_four_original_votes():
    bundle = comparison_bundle()
    rows = blind_votes(bundle=bundle)
    disputed = rows[0]
    disputed["preference"] = "B" if disputed["preference"] == "A" else "A"
    resolution = {
        "case_id": disputed["case_id"], "adjudicator_id": "D3",
        "position": disputed["position"], "preference": "tie",
        "evidence_note": "Independent synthetic adjudication",
        "rubric": blind_rubric(), "packet_sha256": disputed["packet_sha256"],
        "response_a_sha256": disputed["response_a_sha256"],
        "response_b_sha256": disputed["response_b_sha256"],
        "adjudicated_at": "2026-11-12T00:11:00Z",
    }
    with pytest.raises(EvidenceError, match="adjudication.*follow|follow.*review"):
        compare_with_blind(tasks(), manifest(), comparator(), rows, [resolution], bundle=bundle)
    resolution["adjudicated_at"] = "2026-11-12T00:12:00Z"
    result = compare_with_blind(tasks(), manifest(), comparator(), rows, [resolution], bundle=bundle)
    assert result["complete"] is True
    assert result["case_results"][0]["adjudication"]["adjudicated_at"] == resolution["adjudicated_at"]


def test_prepare_blind_rejects_candidate_output_without_original_attempt_finish():
    bundle = comparison_bundle()
    candidate = deepcopy(bundle["candidate"])
    candidate[0].pop("attempt_finished_at")
    with pytest.raises(EvidenceError, match="attempt|chronology"):
        prepare_blind(
            tasks(), manifest(), candidate, bundle["competitor_outputs"],
            blinding_key=BLIND_KEY, manifest_sha256=bundle["manifest_sha256"],
            competitor_identity=bundle["competitor_identity"],
            candidate_outputs_sha256=bundle["candidate_outputs_sha256"],
            competitor_outputs_sha256=bundle["competitor_outputs_sha256"],
        )


def test_prepare_blind_rejects_packet_preparation_before_candidate_or_competitor_run():
    bundle = comparison_bundle()
    common = dict(
        blinding_key=BLIND_KEY, manifest_sha256=bundle["manifest_sha256"],
        competitor_identity=bundle["competitor_identity"],
        candidate_outputs_sha256=bundle["candidate_outputs_sha256"],
        competitor_outputs_sha256=bundle["competitor_outputs_sha256"],
    )
    with pytest.raises(EvidenceError, match="candidate attempt finish"):
        prepare_blind(
            tasks(), manifest(), bundle["candidate"], bundle["competitor_outputs"],
            packet_prepared_at="2026-11-12T00:07:59Z", **common,
        )
    with pytest.raises(EvidenceError, match="competitor run start"):
        prepare_blind(
            tasks(), manifest(), bundle["candidate"], bundle["competitor_outputs"],
            packet_prepared_at="2026-11-12T00:00:00Z", **common,
        )


def test_day9_candidate_requires_reviewed_skill_digest():
    value = manifest()
    value["candidate_identity"].pop("reviewed_skills_sha256", None)
    with pytest.raises(EvidenceError, match="candidate identity"):
        validate_candidate_identity(value)


@pytest.mark.parametrize("missing", [True, False])
def test_day9_candidate_attempt_requires_frozen_reviewed_skill_digest(missing):
    value = manifest()
    rows = candidate_outputs_for_manifest(value, "a" * 64)
    if missing:
        rows[0].pop("reviewed_skills_sha256")
    else:
        rows[0]["reviewed_skills_sha256"] = "9" * 64
    with pytest.raises(EvidenceError, match="candidate run identity"):
        candidate_ledger(tasks(), rows, manifest_sha256="a" * 64, manifest=value)


@pytest.mark.parametrize("role", ["api", "worker"])
def test_day9_reviewed_skill_readback_mismatch_rejected_even_after_rehash(role):
    value = manifest()
    readbacks = candidate_readbacks(value)
    row = readbacks[role]
    row["reviewed_skills_sha256"] = "9" * 64
    row["readback_sha256"] = canonical_sha256({k: v for k, v in row.items() if k != "readback_sha256"})
    value["candidate_identity"][f"{role}_readback_sha256"] = row["readback_sha256"]
    with pytest.raises(EvidenceError, match="readback"):
        validate_candidate_readbacks(value, readbacks)


@pytest.mark.parametrize("action,destination", [
    ("evaluate", "report"), ("evaluate", "recovery-report"),
    ("evaluate", "holdout-report"), ("prepare-blind", "report"),
    ("prepare-blind", "packet-receipt"),
])
@pytest.mark.parametrize("problem", ["occupied", "missing_parent"])
def test_day9_output_preflight_stops_before_protected_input_access(external_dir, monkeypatch, capsys,
                                                                 action, destination, problem):
    import scripts.ruke_pilot_eval as module

    paths = {name: external_dir / f"{name}.json" for name in
             ("report", "recovery-report", "holdout-report", "packet-receipt")}
    original = b"previous synthetic evidence\n"
    if problem == "occupied":
        paths[destination].write_bytes(original)
    else:
        paths[destination] = external_dir / "absent-parent" / "result.json"
    def forbidden_read(*args, **kwargs):
        pytest.fail("protected input read before invalid output plan was rejected")
    monkeypatch.setattr(module, "_read_json_and_sha256", forbidden_read)
    monkeypatch.setattr(module, "validate_manifest", forbidden_read)
    args = [action, "--manifest", str(external_dir / "never-read-manifest.json"),
            "--heldout", str(external_dir / "never-read-heldout.jsonl"),
            "--report", str(paths["report"])]
    if action == "evaluate":
        args.extend(["--recovery-report", str(paths["recovery-report"]),
                     "--holdout-report", str(paths["holdout-report"])])
    else:
        args.extend(["--packet-receipt", str(paths["packet-receipt"])])
    assert module.main(args) == 2
    failure = json.loads(capsys.readouterr().out)
    assert failure["qualified"] is False and failure["release_authorization"] is False
    assert "output" in failure["error"]
    if problem == "occupied":
        assert paths[destination].read_bytes() == original
    else:
        assert not paths[destination].parent.exists()
    # A failed plan must not publish a successful/scored or blinded artifact.
    if destination != "report" and paths["report"].exists():
        assert json.loads(paths["report"].read_text())["qualified"] is False


@pytest.mark.parametrize("action", ["evaluate", "prepare-blind"])
def test_day9_missing_operation_inputs_stop_before_heldout_read(external_dir, monkeypatch, capsys, action):
    import scripts.ruke_pilot_eval as module

    manifest_path = external_dir / "manifest.json"
    manifest_path.write_text(json.dumps({"candidate_revision": "a" * 40}), encoding="utf-8")
    evidence_path = external_dir / "evidence.json"
    evidence_path.write_text(json.dumps({"manifest_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
                                         "custody": {}}), encoding="utf-8")
    monkeypatch.setattr(module, "custody_receipt_ok", lambda *args: True)
    monkeypatch.setattr(module, "validate_candidate_readbacks", lambda *args: {"consistent": True})
    monkeypatch.setattr(module, "source_checks_ok", lambda *args: True)
    monkeypatch.setattr(module, "require_review_role_separation", lambda *args: None)
    monkeypatch.setattr(module, "_exact_checkout_revision", lambda *args: "a" * 40)
    def forbidden_read(*args, **kwargs):
        pytest.fail("heldout was read despite missing required operation inputs")
    monkeypatch.setattr(module, "validate_manifest", forbidden_read)
    assert module.main([action, "--manifest", str(manifest_path), "--evidence", str(evidence_path),
                        "--heldout", str(external_dir / "never-read.jsonl")]) == 2
    failure = json.loads(capsys.readouterr().out)
    assert failure["qualified"] is False and failure["release_authorization"] is False
    assert "required" in failure["error"]


@pytest.mark.parametrize("finish", [
    "2026-11-12T00:02:00.000001Z",
    "2026-11-12T06:02:01+06:00",
])
def test_successful_day9_attempt_must_finish_within_frozen_time_limit(finish):
    value = manifest()
    candidates = candidate_outputs_for_manifest(value)
    candidates[0]["attempt_finished_at"] = finish
    with pytest.raises(EvidenceError, match="time limit"):
        candidate_ledger(tasks(), candidates, manifest_sha256="a" * 64, manifest=value)


def test_day9_attempt_at_exact_time_ceiling_with_timezone_offset_passes():
    value = manifest()
    candidates = candidate_outputs_for_manifest(value)
    candidates[0]["attempt_started_at"] = "2026-11-12T06:01:00+06:00"
    hashes, usage = candidate_ledger(tasks(), candidates, manifest_sha256="a" * 64, manifest=value)
    assert len(hashes) == 40 and not usage["failed_case_ids"]


def test_overrun_timeout_stays_in_original_day9_denominator():
    value = manifest()
    rows = _day9_synthetic_failed_attempt(value)
    rows[0]["attempt_finished_at"] = "2026-11-12T00:01:10Z"
    hashes, usage = candidate_ledger(tasks(), rows, manifest_sha256="a" * 64, manifest=value)
    assert len(hashes) == 40
    assert usage["failed_case_ids"] == [rows[0]["case_id"]]
    assert usage["case_run_receipts"][0]["attempt_status"] == "timed_out"


@pytest.mark.parametrize("variant", ["overrun", "missing-start", "failed-with-draft"])
def test_blind_packet_rejects_candidate_not_qualifying_for_frozen_time_budget(variant):
    bundle = comparison_bundle()
    candidate = deepcopy(bundle["candidate"])
    if variant == "overrun":
        candidate[0]["attempt_finished_at"] = "2026-11-12T00:08:01Z"
    elif variant == "missing-start":
        candidate[0].pop("attempt_started_at")
    else:
        candidate[0]["attempt_status"] = "timed_out"
    with pytest.raises(EvidenceError, match="attempt|time limit"):
        prepare_blind(tasks(), manifest(), candidate, bundle["competitor_outputs"],
                      blinding_key=BLIND_KEY, manifest_sha256=bundle["manifest_sha256"],
                      competitor_identity=bundle["competitor_identity"],
                      candidate_outputs_sha256=bundle["candidate_outputs_sha256"],
                      competitor_outputs_sha256=bundle["competitor_outputs_sha256"])


def test_day9_legacy_queue_less_receipt_is_archival_not_qualifying(monkeypatch, tmp_path):
    import scripts.ruke_pilot_eval as module
    frozen = manifest()
    frozen["candidate_identity"].pop("task_queue", None)
    for role, payload in _readback_payloads(frozen).items():
        payload.pop("task_queue", None)
        frozen["candidate_identity"][f"{role}_readback_sha256"] = canonical_sha256(payload)
    monkeypatch.setattr(module, "external_heldout", lambda *args, **kwargs: [])
    assert validate_candidate_readbacks(frozen, candidate_readbacks(frozen))["consistent"] is True
    assert module.validate_manifest(
        frozen, tmp_path / "private.jsonl", custody_verified=True, allow_legacy=True,
    ) == []
    with pytest.raises(EvidenceError, match="task queue"):
        module.validate_manifest(frozen, tmp_path / "private.jsonl", custody_verified=True)


def test_candidate_readbacks_bind_same_observed_task_queue():
    frozen = manifest()
    frozen["candidate_identity"]["task_queue"] = "synthetic-rukh-staging"
    rows = candidate_readbacks(frozen)
    for role in ("api", "worker"):
        row = rows[role]
        row["task_queue"] = "synthetic-rukh-staging"
        row["readback_sha256"] = canonical_sha256({k: v for k, v in row.items() if k != "readback_sha256"})
        frozen["candidate_identity"][f"{role}_readback_sha256"] = row["readback_sha256"]
    assert validate_candidate_readbacks(frozen, rows)["consistent"] is True
    rows["worker"]["task_queue"] = "synthetic-unrelated-queue"
    rows["worker"]["readback_sha256"] = canonical_sha256({k: v for k, v in rows["worker"].items() if k != "readback_sha256"})
    frozen["candidate_identity"]["worker_readback_sha256"] = rows["worker"]["readback_sha256"]
    with pytest.raises(EvidenceError, match="does not match candidate manifest"):
        validate_candidate_readbacks(frozen, rows)


@pytest.mark.parametrize("invalid", ["", "   ", " spaced", "queue\nname", "a" * 161, True, None])
def test_invalid_observed_task_queue_rejected(invalid):
    frozen = manifest()
    frozen["candidate_identity"]["task_queue"] = invalid
    with pytest.raises(EvidenceError, match="task queue"):
        validate_candidate_identity(frozen)
