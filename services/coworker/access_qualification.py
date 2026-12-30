"""Versioned access-policy evidence, separate from strict runtime v3 identity."""
from __future__ import annotations

from .access_policy import ACCESS_POLICY_VERSION
from .conversation_providers import FREE_ADAPTERS, GrokPremiumChat
from .conversation_reply_contract import FREE_CONTEXT_POLICY
from .runtime_identity import build_runtime_identity, canonical_sha256, qualify_worker_inventory

ACCESS_SCHEMA_REVISION = "0075_document_lifecycle"


def work_access_identity(settings) -> dict:
    binding = [settings.entitlement_source, settings.entitlement_source_version]
    if settings.entitlement_source == "staging-free":
        binding.extend([settings.auth_issuer, sorted(settings.cohort_account_ids),
                        settings.entitlement_configured()])
    if settings.entitlement_source == "staging-cohort":
        binding.extend([settings.staging_free_account_id, settings.staging_paid_account_id,
                        settings.staging_plans_expire_at, bool(settings.staging_plan_deadline())])
    return {
        "schema_version": 1,
        "policy_version": ACCESS_POLICY_VERSION,
        "enabled": settings.access_policy_enabled,
        "resolver": "local-authoritative-projection-v1",
        "source_binding_sha256": canonical_sha256(binding),
        "max_age_seconds": settings.entitlement_max_age_seconds,
    }


def work_access_sha256(settings) -> str:
    return canonical_sha256(work_access_identity(settings))


def qualify_access_workers(settings, workers: list[dict]) -> dict:
    expected = work_access_sha256(settings)
    observed = []
    blocked = 0
    for row in workers:
        if row.get("state") == "drained" and row.get("drained_at") and type(row.get("active_claim_count")) is int and row["active_claim_count"] == 0:
            continue
        if (row.get("state") != "running" or row.get("heartbeat_fresh") is not True
            or row.get("access_policy_sha256") != expected or row.get("drained_at") is not None
            or row.get("source_revision") != settings.source_revision
            or row.get("schema_revision") != ACCESS_SCHEMA_REVISION):
            blocked += 1
        else:
            observed.append({"id": row["id"], "access_policy_sha256": expected,
                             "runtime_identity_sha256": row.get("runtime_identity_sha256")})
    observed.sort(key=lambda row: row["id"])
    return {"worker_access_ready": bool(observed) and blocked == 0,
            "blocked_access_workers": blocked, "worker_access_inventory_sha256": canonical_sha256(observed)}


def chat_access_manifest(settings, repository) -> dict:
    """Authenticated diagnostic evidence, never a subscription or rollout grant."""
    workers = repository.worker_inventory(task_queue=settings.task_queue)
    policy = work_access_identity(settings)
    free = settings.free_chat_providers()
    premium = settings.premium_chat_providers()
    runtime = build_runtime_identity(settings, repository)
    fleet = qualify_worker_inventory(runtime, workers)
    return {
        "schema_version": 1,
        "source_revision": settings.source_revision,
        "schema_revision": runtime["schema_revision"],
        "build_digest": runtime["build_digest"],
        "runtime_identity_sha256": runtime["runtime_identity_sha256"],
        "worker_fleet_ready": fleet["worker_fleet_ready"],
        "worker_inventory_sha256": fleet["worker_inventory_sha256"],
        "work_access": policy,
        "work_access_sha256": canonical_sha256(policy),
        "chat_tier_routing_enabled": settings.chat_tier_routing_enabled,
        "free_chat_admission_enabled": settings.free_chat_admission_enabled,
        "free_route_configured": settings.free_chat_configured(),
        "entitlement_source_configured": settings.entitlement_configured(),
        "free_model": settings.groq_model if "groq" in free else None,
        "free_routes": {name: settings.groq_model if name == "groq" else FREE_ADAPTERS[name].model_id
                        for name in free},
        "premium_routes": {name: settings.deepseek_model if name == "deepseek" else GrokPremiumChat.model_id
                           for name in premium},
        "premium_primary": premium[0] if premium else None,
        "single_slot_staging": settings.shared_staging_slot(),
        "temporary_staging_plans": settings.entitlement_source in {"staging-cohort", "staging-free"},
        "free_context_policy": FREE_CONTEXT_POLICY,
        "free_limits": {name: getattr(settings, "free_chat_" + name) for name in (
            "rpm", "rpd", "tpm", "tpd", "account_rpd", "max_input_bytes", "max_output_tokens",
            "timeout_seconds", "max_concurrent_calls", "max_concurrent_per_account", "paid_reserved_calls")},
        **qualify_access_workers(settings, workers),
        "activation_evidence_required": ["entitlement_mapping", "provider_billing", "data_handling",
                                         "language_quality", "mixed_load_isolation", "rollback_drill"],
    }
