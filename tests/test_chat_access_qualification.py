from copy import deepcopy
from dataclasses import replace

import pytest
pytest.importorskip("sqlalchemy")
from services.coworker.access_qualification import ACCESS_SCHEMA_REVISION, qualify_access_workers, work_access_identity, work_access_sha256
from services.coworker.config import Settings
from services.coworker.conversation_reply_contract import FREE_CONTEXT_POLICY
from services.coworker.runtime_identity import canonical_sha256
from scripts.chat_access_qualification import EVIDENCE, qualify
from scripts.staging_migration_alignment import migration_graph


def settings():
    return Settings(database_url="sqlite://", auth_issuer="fixture", source_revision="a"*40,
        access_policy_enabled=True, entitlement_source="reviewed", entitlement_source_version="v1")


def worker(config):
    return {"id": "worker", "state": "running", "heartbeat_fresh": True,
        "access_policy_sha256": work_access_sha256(config), "drained_at": None,
        "source_revision": config.source_revision, "schema_revision": ACCESS_SCHEMA_REVISION,
        "runtime_identity_sha256": "d"*64, "active_claim_count": 0}


def test_access_qualification_requires_the_current_single_schema_head():
    assert ACCESS_SCHEMA_REVISION == migration_graph()[1] == "0075_document_lifecycle"


def test_access_fleet_rejects_missing_stale_or_mixed_policy():
    config = settings()
    good = worker(config)
    assert qualify_access_workers(config, [good])["worker_access_ready"]
    assert not qualify_access_workers(config, [])["worker_access_ready"]
    for change in ({"access_policy_sha256": None}, {"heartbeat_fresh": False}, {"state": "starting"},
                   {"schema_revision": "0073_worker_runtime_identity"},
                   {"schema_revision": "0074_chat_access_and_capacity"}, {"source_revision": "b"*40}):
        assert not qualify_access_workers(config, [good, {**good, **change}])["worker_access_ready"]


def test_access_hash_changes_only_for_work_authority_configuration():
    config = settings()
    base = work_access_sha256(config)
    assert work_access_sha256(replace(config, groq_api_key="private", free_chat_rpm=10)) == base
    for change in ({"access_policy_enabled": False}, {"entitlement_source_version": "v2"}, {"entitlement_max_age_seconds": 60}):
        assert work_access_sha256(replace(config, **change)) != base


def bundle():
    config = settings()
    runtime = {"schema_version": 1, "source_revision": "a"*40, "schema_revision": ACCESS_SCHEMA_REVISION,
        "build_digest": "b"*64, "runtime_identity_sha256": "c"*64,
        "work_access": work_access_identity(config), "work_access_sha256": work_access_sha256(config),
        "worker_inventory_sha256": "d"*64, "worker_access_inventory_sha256": "e"*64,
        "worker_fleet_ready": True, "worker_access_ready": True, "blocked_access_workers": 0,
        "entitlement_source_configured": True, "chat_tier_routing_enabled": True,
        "free_route_configured": True, "free_model": "openai/gpt-oss-20b", "free_context_policy": FREE_CONTEXT_POLICY}
    return {"schema_version": 1, "runtime": runtime, "approvals": {
        name: {"runtime_sha256": canonical_sha256(runtime), "artifact_sha256": "f"*64, "review_reference": "fixture-reviewed-evidence"}
        for name in EVIDENCE}}


def test_qualified_bundle_is_bound_but_never_activates():
    value = qualify(bundle())
    assert value["status"] == "evidence_bound" and value["activated"] is False


@pytest.mark.parametrize("change", [{"schema_revision": "0073_worker_runtime_identity"},
    {"schema_revision": "0074_chat_access_and_capacity"},
    {"worker_fleet_ready": False}, {"worker_access_ready": False}, {"blocked_access_workers": 1},
    {"entitlement_source_configured": False}, {"free_route_configured": False}, {"source_revision": "short"}])
def test_unqualified_runtime_is_rejected(change):
    value = bundle()
    value["runtime"].update(change)
    with pytest.raises(ValueError):
        qualify(value)


def test_unbound_or_incomplete_external_approvals_cannot_qualify():
    original = bundle()
    for name in EVIDENCE:
        value = deepcopy(original)
        value["approvals"].pop(name)
        with pytest.raises(ValueError):
            qualify(value)
        value = deepcopy(original)
        value["approvals"][name]["runtime_sha256"] = "0"*64
        with pytest.raises(ValueError):
            qualify(value)


def test_new_route_manifest_binds_model_approvals_and_excludes_staging_exceptions():
    data = bundle()
    data["runtime"].update(free_model=None, free_routes={"gemini": "gemini-3.1-flash-lite"},
                           premium_routes={"deepseek": "deepseek-flash", "grok": "grok-4.7"},
                           premium_primary="deepseek")

    def bind(value):
        for entry in value["approvals"].values():
            entry["runtime_sha256"] = canonical_sha256(value["runtime"])
        return value

    assert qualify(bind(data))["activated"] is False
    for change in ({"single_slot_staging": True}, {"temporary_staging_plans": True},
                   {"free_routes": {"openrouter": "openrouter/auto"}},
                   {"premium_routes": {"gemini": "gemini-3.1-flash-lite"}}, {"premium_primary": "groq"}):
        test = deepcopy(data)
        test["runtime"].update(change)
        with pytest.raises(ValueError):
            qualify(bind(test))
