"""Validate one reviewed Chat/access qualification bundle; never enable flags.

Input is captured authenticated runtime evidence plus independently approved
artifact digests. This validator checks binding/completeness, not whether a
human-approved artifact truthfully establishes billing, quality or performance.
"""
from __future__ import annotations
import argparse
import json
import re
from pathlib import Path

from services.coworker.access_qualification import ACCESS_SCHEMA_REVISION
from services.coworker.access_policy import ACCESS_POLICY_VERSION
from services.coworker.conversation_reply_contract import FREE_CONTEXT_POLICY
from services.coworker.conversation_providers import GeminiFreeChat, OpenRouterFreeChat, GrokPremiumChat
from services.coworker.runtime_identity import canonical_sha256

EVIDENCE = {"entitlement_mapping", "provider_billing", "data_handling", "language_quality",
            "mixed_load_isolation", "rollback_drill"}


def _reviewed_routes(runtime: dict) -> bool:
    # Temporary test access and single-slot capacity are never launch evidence.
    if runtime.get("temporary_staging_plans") or runtime.get("single_slot_staging"):
        return False
    if "free_routes" not in runtime and "premium_routes" not in runtime:
        return runtime.get("free_model") == "openai/gpt-oss-20b"
    allowed = {"groq": "openai/gpt-oss-20b", "gemini": GeminiFreeChat.model_id,
               "openrouter": OpenRouterFreeChat.model_id}
    free, paid = runtime.get("free_routes"), runtime.get("premium_routes")
    return bool(
        isinstance(free, dict) and free and all(k in allowed and allowed[k] == v for k, v in free.items())
        and runtime.get("free_model") == free.get("groq")
        and isinstance(paid, dict) and set(paid) <= {"deepseek", "grok"}
        and isinstance(paid.get("deepseek"), str) and paid["deepseek"].strip()
        and ("grok" not in paid or paid["grok"] == GrokPremiumChat.model_id)
        and isinstance(runtime.get("premium_primary"), str) and runtime["premium_primary"] in paid
    )


def qualify(bundle: dict) -> dict:
    if not isinstance(bundle, dict) or set(bundle) != {"schema_version", "runtime", "approvals"} or bundle["schema_version"] != 1:
        raise ValueError("Unknown Chat access qualification contract.")
    runtime, approvals = bundle["runtime"], bundle["approvals"]
    if not isinstance(runtime, dict) or not isinstance(approvals, dict) or set(approvals) != EVIDENCE:
        raise ValueError("Required activation evidence is incomplete.")
    for field, length in (("source_revision", 40), ("build_digest", 64), ("runtime_identity_sha256", 64),
                          ("work_access_sha256", 64), ("worker_inventory_sha256", 64), ("worker_access_inventory_sha256", 64)):
        if not isinstance(runtime.get(field), str) or not re.fullmatch(r"[0-9a-f]{" + str(length) + r"}", runtime[field]):
            raise ValueError("Runtime evidence lacks an exact identity.")
    if (runtime.get("schema_version") != 1 or runtime.get("schema_revision") != ACCESS_SCHEMA_REVISION
        or runtime.get("free_context_policy") != FREE_CONTEXT_POLICY or not _reviewed_routes(runtime)
        or any(runtime.get(key) is not True for key in ("worker_fleet_ready", "worker_access_ready",
               "entitlement_source_configured", "chat_tier_routing_enabled", "free_route_configured"))
        or runtime.get("blocked_access_workers") != 0):
        raise ValueError("Runtime and worker access policy are not ready.")
    policy = runtime.get("work_access", {})
    if (set(policy) != {"schema_version", "policy_version", "enabled", "resolver", "source_binding_sha256", "max_age_seconds"}
        or policy.get("schema_version") != 1 or policy.get("policy_version") != ACCESS_POLICY_VERSION
        or policy.get("enabled") is not True or policy.get("resolver") != "local-authoritative-projection-v1"
        or type(policy.get("max_age_seconds")) is not int or not 1 <= policy["max_age_seconds"] <= 300
        or canonical_sha256(policy) != runtime["work_access_sha256"]):
        raise ValueError("Work access evidence is incompatible.")
    binding = canonical_sha256(runtime)
    for name, approval in approvals.items():
        if (not isinstance(approval, dict) or set(approval) != {"runtime_sha256", "artifact_sha256", "review_reference"}
            or approval["runtime_sha256"] != binding
            or not isinstance(approval["artifact_sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", approval["artifact_sha256"])
            or not isinstance(approval["review_reference"], str) or not 1 <= len(approval["review_reference"].strip()) <= 500):
            raise ValueError(f"{name} approval is missing or bound to different runtime evidence.")
    return {"schema_version": 1, "status": "evidence_bound", "source_revision": runtime["source_revision"],
            "schema_revision": ACCESS_SCHEMA_REVISION, "runtime_sha256": binding,
            "bundle_sha256": canonical_sha256(bundle), "activated": False}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    args = parser.parse_args()
    try:
        if args.bundle.is_symlink() or args.bundle.stat().st_size > 262144:
            raise ValueError("Qualification bundle must be a bounded regular file.")
        print(json.dumps(qualify(json.loads(args.bundle.read_text())), sort_keys=True))
    except (ValueError, OSError, TypeError) as error:
        parser.exit(1, str(error) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
