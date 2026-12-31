from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, parse_qsl, urlencode, urlparse, urlunparse


def _chat_key(name: str) -> str:
    """Reject malformed credentials before reserving a provider slot."""
    key = os.getenv(name, "").strip()
    if len(key) >= 2 and key[0] in {"'", '"'} and key[-1] == key[0]:
        key = key[1:-1].strip()
    if key[:7].lower() == "bearer ":
        key = key[7:].strip()
    if (key.lower() == "bearer" or not key.isascii() or not key.isprintable()
            or any(c.isspace() or c in {"'", '"'} for c in key)):
        return ""
    return key


def _optional_limit(name: str, default: int, *, invalid: int = 0) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return invalid


def enabled() -> bool:
    return os.getenv("SHUDDHO_COWORKER_ENABLED", "false").lower() == "true"


def _normalize_database_url(value: str, environment: str) -> str:
    """Normalize managed PostgreSQL URLs without weakening non-development TLS."""
    raw = value.strip()
    if raw.startswith("postgres://"):
        raw = "postgresql://" + raw[len("postgres://"):]
    if raw.startswith("postgresql://"):
        raw = "postgresql+psycopg://" + raw[len("postgresql://"):]
    if environment != "development" and raw.startswith("postgresql+psycopg://"):
        parsed = urlparse(raw)
        query = parse_qsl(parsed.query, keep_blank_values=True)
        if not any(key == "sslmode" for key, _ in query):
            query.append(("sslmode", "require"))
            raw = urlunparse(parsed._replace(query=urlencode(query)))
    return raw


@dataclass(frozen=True)
class Settings:
    database_url: str = field(repr=False)
    auth_issuer: str
    auth_audience: str = "authenticated"
    storage_backend: str = "s3"
    storage_bucket: str = ""
    storage_endpoint: str | None = None
    storage_region: str = "us-east-1"
    local_storage_path: Path = Path("data/coworker-files")
    environment: str = "production"
    source_revision: str | None = None
    temporal_address: str = "localhost:7233"
    temporal_namespace: str = "default"
    temporal_api_key: str = field(default="", repr=False)
    temporal_tls: bool = True
    task_queue: str = "shuddho-documents-v1"
    work_services_enabled: bool = False
    artifact_services_enabled: bool = False
    research_services_enabled: bool = False
    document_lifecycle_enabled: bool = False
    # Opt-in reviewed Agent research gate; independent of standalone research.
    agent_reviewed_research_skill_enabled: bool = False
    actions_enabled: bool = False
    connector_trust_boundary_enabled: bool = False
    connector_reads_enabled: bool = False
    browser_enabled: bool = False
    agent_browser_read_enabled: bool = False
    code_execution_enabled: bool = False
    agent_sandbox_tool_enabled: bool = False
    code_proposal_dispatch_enabled: bool = False
    model_code_proposals_enabled: bool = False
    action_attachments_enabled: bool = False
    action_reminders_enabled: bool = False
    action_recipients_enabled: bool = False
    action_document_sharing_enabled: bool = False
    action_email_threading_enabled: bool = False
    action_social_publishing_enabled: bool = False
    restaurant_reservations_enabled: bool = False
    shopping_checkout_enabled: bool = False
    travel_booking_enabled: bool = False
    opentable_environment: str = "sandbox"
    opentable_client_id: str = ""
    opentable_client_secret: str = field(default="", repr=False)
    personal_transactions_enabled: bool = False
    transaction_operations: frozenset[str] = field(default_factory=frozenset)
    agent_runtime_enabled: bool = False
    projects_enabled: bool = False
    conversations_enabled: bool = False
    fly_github_enabled: bool = False
    fly_code_generation_enabled: bool = False
    fly_repository_execution_enabled: bool = False
    fly_automated_repair_enabled: bool = False
    fly_workspace_file_ttl_seconds: int = 2592000
    fly_max_workspace_files: int = 12
    fly_max_workspace_file_bytes: int = 262144
    fly_max_workspace_bytes: int = 524288
    fly_max_model_context_bytes: int = 98304
    fly_max_patch_files: int = 8
    fly_max_patch_bytes: int = 262144
    fly_max_repository_execution_source_bytes: int = 1048576
    fly_model_max_output_tokens: int = 6000
    fly_model_reservation_tokens: int = 8000
    fly_proposal_ttl_seconds: int = 900
    fly_review_ttl_seconds: int = 600
    fly_max_repair_attempts: int = 2
    conversation_replies_enabled: bool = False
    max_conversations: int = 100
    max_conversation_messages: int = 500
    agent_runtime_v3_enabled: bool = False
    personal_goals_enabled: bool = False
    automations_enabled: bool = False
    agent_memory_enabled: bool = False
    context_retrieval_enabled: bool = False
    intelligent_planner_enabled: bool = False
    suggestion_model_relevance_enabled: bool = False
    browser_push_enabled: bool = False
    web_push_vapid_private_key: str = field(default="", repr=False)
    web_push_vapid_subject: str = ""
    web_push_encryption_key: str = field(default="", repr=False)
    max_browser_push_subscriptions: int = 5
    browser_push_max_in_flight: int = 4
    agent_handoffs_enabled: bool = False
    agent_multi_handoffs_enabled: bool = False
    agent_dependency_graph_enabled: bool = False
    agent_parallel_execution_enabled: bool = False
    agent_outcome_replan_enabled: bool = False
    agent_action_selection_enabled: bool = False
    agent_action_proposals_enabled: bool = False
    negotiation_proposal_promotion_enabled: bool = False
    agent_linkedin_proposals_enabled: bool = False
    cohort_enforced: bool = False
    cohort_account_ids: frozenset[str] = field(default_factory=frozenset, repr=False)
    cohort_max_users: int = 25
    google_client_id: str = ""
    google_client_secret: str = field(default="", repr=False)
    google_redirect_uri: str = ""
    connector_webhook_base_url: str = ""
    google_gmail_pubsub_topic: str = ""
    google_gmail_pubsub_subscription: str = ""
    google_gmail_push_audience: str = ""
    google_gmail_push_service_account: str = ""
    microsoft_actions_enabled: bool = False
    microsoft_client_id: str = ""
    microsoft_client_secret: str = field(default="", repr=False)
    microsoft_redirect_uri: str = ""
    microsoft_tenant: str = "organizations"
    linkedin_client_id: str = ""
    linkedin_client_secret: str = field(default="", repr=False)
    linkedin_redirect_uri: str = ""
    linkedin_api_version: str = "202609"
    github_app_id: str = ""
    github_app_slug: str = ""
    github_app_client_id: str = ""
    github_app_client_secret: str = field(default="", repr=False)
    github_app_redirect_uri: str = ""
    github_api_version: str = "2026-03-10"
    github_timeout_seconds: int = 15
    github_max_file_bytes: int = 262144
    github_max_tree_files: int = 500
    connector_encryption_key: str = field(default="", repr=False)
    max_daily_actions: int = 20
    max_action_recipients: int = 100
    max_active_agent_runs: int = 2
    max_active_browser_sessions: int = 2
    browser_session_ttl_seconds: int = 900
    browser_worker_lease_seconds: int = 30
    browser_takeover_affinity_seconds: int = 90
    browser_command_max_attempts: int = 2
    browser_worker_token: str = field(default="", repr=False)
    max_active_sandbox_sessions: int = 2
    sandbox_session_ttl_seconds: int = 900
    sandbox_max_source_bytes: int = 20000
    sandbox_max_executions_per_session: int = 4
    sandbox_wall_seconds: int = 30
    sandbox_cpu_seconds: int = 10
    sandbox_memory_mb: int = 256
    sandbox_disk_mb: int = 64
    sandbox_max_output_bytes: int = 65536
    sandbox_worker_lease_seconds: int = 30
    sandbox_execution_max_attempts: int = 2
    sandbox_worker_token: str = field(default="", repr=False)
    sandbox_artifact_max_bytes: int = 65536
    sandbox_artifact_ttl_seconds: int = 3600
    sandbox_preview_url_ttl_seconds: int = 60
    sandbox_preview_origin: str = ""
    sandbox_preview_secret: str = field(default="", repr=False)
    agent_run_timeout_seconds: int = 1800
    max_personal_goals: int = 100
    max_automations: int = 100
    max_memory_facts: int = 200
    max_memory_context_facts: int = 20
    max_memory_context_bytes: int = 8192
    max_agent_context_items: int = 5
    max_agent_context_item_bytes: int = 4096
    max_agent_context_bytes: int = 12288
    max_memory_context_age_seconds: int = 365 * 24 * 60 * 60
    max_connector_context_age_seconds: int = 7 * 24 * 60 * 60
    max_prior_task_context_age_seconds: int = 30 * 24 * 60 * 60
    max_memory_proposals: int = 20
    max_agent_planner_calls: int = 2
    agent_planner_token_budget: int = 16000
    agent_planner_max_output_tokens: int = 1200
    max_agent_v3_planner_calls: int = 4
    agent_v3_planner_token_budget: int = 24000
    agent_v3_planner_cost_microusd_per_1k_tokens: int = 0
    max_agent_model_calls_per_run: int = 12
    max_agent_tokens_per_run: int = 250000
    max_agent_tool_calls_per_run: int = 8
    max_agent_cost_microusd_per_run: int = 1000000
    max_agent_handoff_bytes: int = 12000
    max_agent_handoff_sources: int = 2
    max_agent_parallel_steps: int = 2
    search_provider: str = "tavily"
    search_api_key: str = field(default="", repr=False)
    search_timeout_seconds: int = 40
    max_upload_bytes: int = 8 * 1024 * 1024
    max_account_bytes: int = 256 * 1024 * 1024
    max_source_chars: int = 20000
    max_daily_tasks: int = 20
    max_active_tasks: int = 2
    daily_token_budget: int = 500000
    task_token_budget: int = 100000
    max_model_attempts: int = 2
    task_timeout_seconds: int = 1200
    chat_provider: str = "deepseek"
    gemma_model: str = "gemma-4-26b-a4b-it"
    gemma_api_key: str = field(default="", repr=False)
    deepseek_model: str = "deepseek-flash"
    deepseek_api_key: str = field(default="", repr=False)
    # These independent controls are default-off. A routing rollback must retain
    # access enforcement once unpaid accounts have been admitted.
    access_policy_enabled: bool = False
    chat_tier_routing_enabled: bool = False
    entitlement_source: str = ""
    entitlement_source_version: str = ""
    entitlement_max_age_seconds: int = 300
    free_chat_admission_enabled: bool = False
    groq_api_key: str = field(default="", repr=False)
    groq_model: str = "openai/gpt-oss-20b"
    groq_free_account_verified: bool = False
    gemini_free_api_key: str = field(default="", repr=False)
    gemini_free_account_verified: bool = False
    openrouter_api_key: str = field(default="", repr=False)
    openrouter_free_account_verified: bool = False
    xai_api_key: str = field(default="", repr=False)
    grok_premium_enabled: bool = False
    premium_chat_primary: str = "deepseek"
    competition_colocated_worker: bool = False
    staging_dedicated_worker: bool = False
    staging_free_account_id: str = field(default="", repr=False)
    staging_paid_account_id: str = field(default="", repr=False)
    staging_plans_expire_at: str = ""
    free_chat_max_input_bytes: int = 4096
    free_chat_max_output_tokens: int = 1024
    free_chat_timeout_seconds: int = 45
    free_chat_max_concurrent_calls: int = 2
    free_chat_max_concurrent_per_account: int = 1
    free_chat_paid_reserved_calls: int = 6
    # Account-specific approved provider limits are required; zero closes admission.
    free_chat_rpm: int = 0
    free_chat_rpd: int = 0
    free_chat_tpm: int = 0
    free_chat_tpd: int = 0
    free_chat_account_rpd: int = 20
    free_chat_cooldown_seconds: int = 30
    model_timeout_seconds: int = 90
    max_output_tokens: int = 4096
    provider_max_concurrent_calls: int = 8
    provider_max_concurrent_per_workspace: int = 2
    provider_max_reserved_tokens: int = 800000
    provider_max_reserved_tokens_per_workspace: int = 200000
    provider_daily_token_budget: int = 5000000
    provider_lease_seconds: int = 120

    @classmethod
    def from_env(cls) -> "Settings":
        from services.api.shuddho_api.llm_provider import deepseek_credential

        value = cls(
            database_url=_normalize_database_url(
                os.getenv("SHUDDHO_COWORKER_DATABASE_URL", ""),
                os.getenv("SHUDDHO_COWORKER_ENV", "production"),
            ),
            auth_issuer=os.getenv("SHUDDHO_AUTH_ISSUER", "").rstrip("/"),
            auth_audience=os.getenv("SHUDDHO_AUTH_AUDIENCE", "authenticated"),
            storage_backend=os.getenv("SHUDDHO_COWORKER_STORAGE", "s3"),
            storage_bucket=os.getenv("SHUDDHO_COWORKER_BUCKET", ""),
            storage_endpoint=os.getenv("SHUDDHO_COWORKER_S3_ENDPOINT") or None,
            storage_region=os.getenv("AWS_DEFAULT_REGION", "us-east-1"),
            local_storage_path=Path(os.getenv("SHUDDHO_COWORKER_LOCAL_STORAGE", "data/coworker-files")),
            environment=os.getenv("SHUDDHO_COWORKER_ENV", "production"),
            source_revision=(
                (
                    os.getenv("SHUDDHO_SOURCE_REVISION")
                    if os.getenv("SHUDDHO_COWORKER_ENV", "production") == "development"
                    else (
                        os.getenv("RENDER_GIT_COMMIT")
                        or os.getenv("GITHUB_SHA")
                        or os.getenv("SHUDDHO_SOURCE_REVISION")
                    )
                )
                or ""
            ).strip().lower() or None,
            temporal_address=os.getenv("SHUDDHO_TEMPORAL_ADDRESS", "localhost:7233"),
            temporal_namespace=os.getenv("SHUDDHO_TEMPORAL_NAMESPACE", "default"),
            temporal_api_key=os.getenv("SHUDDHO_TEMPORAL_API_KEY", ""),
            temporal_tls=os.getenv("SHUDDHO_TEMPORAL_TLS", "true").lower() == "true",
            task_queue=os.getenv("SHUDDHO_TEMPORAL_TASK_QUEUE", "shuddho-documents-v1"),
            work_services_enabled=os.getenv("SHUDDHO_WORK_SERVICES_ENABLED", "false").lower() == "true",
            artifact_services_enabled=os.getenv("SHUDDHO_ARTIFACT_SERVICES_ENABLED", "false").lower() == "true",
            research_services_enabled=os.getenv("SHUDDHO_RESEARCH_SERVICES_ENABLED", "false").lower() == "true",
            document_lifecycle_enabled=os.getenv("SHUDDHO_DOCUMENT_LIFECYCLE_ENABLED", "false").lower() == "true",
            agent_reviewed_research_skill_enabled=os.getenv("SHUDDHO_AGENT_REVIEWED_RESEARCH_SKILL_ENABLED", "false").lower() == "true",
            actions_enabled=os.getenv("SHUDDHO_ACTIONS_ENABLED", "false").lower() == "true",
            connector_trust_boundary_enabled=os.getenv("SHUDDHO_CONNECTOR_TRUST_BOUNDARY_ENABLED", "false").lower() == "true",
            connector_reads_enabled=os.getenv("SHUDDHO_CONNECTOR_READS_ENABLED", "false").lower() == "true",
            browser_enabled=os.getenv("SHUDDHO_BROWSER_ENABLED", "false").lower() == "true",
            agent_browser_read_enabled=os.getenv("SHUDDHO_AGENT_BROWSER_READ_ENABLED", "false").lower() == "true",
            code_execution_enabled=os.getenv("SHUDDHO_CODE_EXECUTION_ENABLED", "false").lower() == "true",
            agent_sandbox_tool_enabled=os.getenv("SHUDDHO_AGENT_SANDBOX_TOOL_ENABLED", "false").lower() == "true",
            code_proposal_dispatch_enabled=os.getenv("SHUDDHO_CODE_PROPOSAL_DISPATCH_ENABLED", "false").lower() == "true",
            model_code_proposals_enabled=os.getenv("SHUDDHO_MODEL_CODE_PROPOSALS_ENABLED", "false").lower() == "true",
            action_attachments_enabled=os.getenv("SHUDDHO_ACTION_ATTACHMENTS_ENABLED", "false").lower() == "true",
            action_reminders_enabled=os.getenv("SHUDDHO_ACTION_REMINDERS_ENABLED", "false").lower() == "true",
            action_recipients_enabled=os.getenv("SHUDDHO_ACTION_RECIPIENTS_ENABLED", "false").lower() == "true",
            action_document_sharing_enabled=os.getenv("SHUDDHO_ACTION_DOCUMENT_SHARING_ENABLED", "false").lower() == "true",
            action_email_threading_enabled=os.getenv("SHUDDHO_ACTION_EMAIL_THREADING_ENABLED", "false").lower() == "true",
            action_social_publishing_enabled=os.getenv("SHUDDHO_ACTION_SOCIAL_PUBLISHING_ENABLED", "false").lower() == "true",
            restaurant_reservations_enabled=os.getenv("SHUDDHO_RESTAURANT_RESERVATIONS_ENABLED", "false").lower() == "true",
            shopping_checkout_enabled=os.getenv("SHUDDHO_SHOPPING_CHECKOUT_ENABLED", "false").lower() == "true",
            travel_booking_enabled=os.getenv("SHUDDHO_TRAVEL_BOOKING_ENABLED", "false").lower() == "true",
            opentable_environment=os.getenv("SHUDDHO_OPENTABLE_ENVIRONMENT", "sandbox").strip().lower(),
            opentable_client_id=os.getenv("SHUDDHO_OPENTABLE_CLIENT_ID", ""),
            opentable_client_secret=os.getenv("SHUDDHO_OPENTABLE_CLIENT_SECRET", ""),
            personal_transactions_enabled=os.getenv("SHUDDHO_PERSONAL_TRANSACTIONS_ENABLED", "false").lower() == "true",
            transaction_operations=frozenset(
                value.strip().lower()
                for value in os.getenv("SHUDDHO_PERSONAL_TRANSACTION_OPERATIONS", "").split(",")
                if value.strip()
            ),
            agent_runtime_enabled=os.getenv("SHUDDHO_AGENT_RUNTIME_ENABLED", "false").lower() == "true",
            conversation_replies_enabled=os.getenv("SHUDDHO_CONVERSATION_REPLIES_ENABLED", "false").lower() == "true",
            projects_enabled=os.getenv("SHUDDHO_PROJECTS_ENABLED", "false").lower() == "true",
            conversations_enabled=os.getenv("SHUDDHO_CONVERSATIONS_ENABLED", "false").lower() == "true",
            fly_github_enabled=os.getenv("SHUDDHO_FLY_GITHUB_ENABLED", "false").lower() == "true",
            fly_code_generation_enabled=os.getenv("SHUDDHO_FLY_CODE_GENERATION_ENABLED", "false").lower() == "true",
            fly_repository_execution_enabled=os.getenv("SHUDDHO_FLY_REPOSITORY_EXECUTION_ENABLED", "false").lower() == "true",
            fly_automated_repair_enabled=os.getenv("SHUDDHO_FLY_AUTOMATED_REPAIR_ENABLED", "false").lower() == "true",
            fly_workspace_file_ttl_seconds=int(os.getenv("SHUDDHO_FLY_WORKSPACE_FILE_TTL_SECONDS", "2592000")),
            fly_max_workspace_files=int(os.getenv("SHUDDHO_FLY_MAX_WORKSPACE_FILES", "12")),
            fly_max_workspace_file_bytes=int(os.getenv("SHUDDHO_FLY_MAX_WORKSPACE_FILE_BYTES", "262144")),
            fly_max_workspace_bytes=int(os.getenv("SHUDDHO_FLY_MAX_WORKSPACE_BYTES", "524288")),
            fly_max_model_context_bytes=int(os.getenv("SHUDDHO_FLY_MAX_MODEL_CONTEXT_BYTES", "98304")),
            fly_max_patch_files=int(os.getenv("SHUDDHO_FLY_MAX_PATCH_FILES", "8")),
            fly_max_patch_bytes=int(os.getenv("SHUDDHO_FLY_MAX_PATCH_BYTES", "262144")),
            fly_max_repository_execution_source_bytes=int(os.getenv("SHUDDHO_FLY_MAX_REPOSITORY_EXECUTION_SOURCE_BYTES", "1048576")),
            fly_model_max_output_tokens=int(os.getenv("SHUDDHO_FLY_MODEL_MAX_OUTPUT_TOKENS", "6000")),
            fly_model_reservation_tokens=int(os.getenv("SHUDDHO_FLY_MODEL_RESERVATION_TOKENS", "8000")),
            fly_proposal_ttl_seconds=int(os.getenv("SHUDDHO_FLY_PROPOSAL_TTL_SECONDS", "900")),
            fly_review_ttl_seconds=int(os.getenv("SHUDDHO_FLY_REVIEW_TTL_SECONDS", "600")),
            fly_max_repair_attempts=int(os.getenv("SHUDDHO_FLY_MAX_REPAIR_ATTEMPTS", "2")),
            agent_runtime_v3_enabled=os.getenv("SHUDDHO_AGENT_RUNTIME_V3_ENABLED", "false").lower() == "true",
            personal_goals_enabled=os.getenv("SHUDDHO_PERSONAL_GOALS_ENABLED", "false").lower() == "true",
            automations_enabled=os.getenv("SHUDDHO_AUTOMATIONS_ENABLED", "false").lower() == "true",
            agent_memory_enabled=os.getenv("SHUDDHO_AGENT_MEMORY_ENABLED", "false").lower() == "true",
            context_retrieval_enabled=os.getenv("SHUDDHO_CONTEXT_RETRIEVAL_ENABLED", "false").lower() == "true",
            intelligent_planner_enabled=os.getenv("SHUDDHO_AGENT_INTELLIGENT_PLANNER_ENABLED", "false").lower() == "true",
            suggestion_model_relevance_enabled=os.getenv("SHUDDHO_SUGGESTION_MODEL_RELEVANCE_ENABLED", "false").lower() == "true",
            browser_push_enabled=os.getenv("SHUDDHO_BROWSER_PUSH_ENABLED", "false").lower() == "true",
            web_push_vapid_private_key=os.getenv("SHUDDHO_WEB_PUSH_VAPID_PRIVATE_KEY", ""),
            web_push_vapid_subject=os.getenv("SHUDDHO_WEB_PUSH_VAPID_SUBJECT", ""),
            web_push_encryption_key=os.getenv("SHUDDHO_WEB_PUSH_ENCRYPTION_KEY", ""),
            max_browser_push_subscriptions=int(os.getenv("SHUDDHO_BROWSER_PUSH_MAX_SUBSCRIPTIONS", "5")),
            browser_push_max_in_flight=int(os.getenv("SHUDDHO_BROWSER_PUSH_MAX_IN_FLIGHT", "4")),
            agent_handoffs_enabled=os.getenv("SHUDDHO_AGENT_HANDOFFS_ENABLED", "false").lower() == "true",
            agent_multi_handoffs_enabled=os.getenv("SHUDDHO_AGENT_MULTI_HANDOFFS_ENABLED", "false").lower() == "true",
            agent_dependency_graph_enabled=os.getenv("SHUDDHO_AGENT_DEPENDENCY_GRAPH_ENABLED", "false").lower() == "true",
            agent_parallel_execution_enabled=os.getenv("SHUDDHO_AGENT_PARALLEL_EXECUTION_ENABLED", "false").lower() == "true",
            agent_outcome_replan_enabled=os.getenv("SHUDDHO_AGENT_OUTCOME_REPLAN_ENABLED", "false").lower() == "true",
            agent_action_selection_enabled=os.getenv("SHUDDHO_AGENT_ACTION_SELECTION_ENABLED", "false").lower() == "true",
            agent_action_proposals_enabled=os.getenv("SHUDDHO_AGENT_ACTION_PROPOSALS_ENABLED", "false").lower() == "true",
            negotiation_proposal_promotion_enabled=os.getenv("SHUDDHO_NEGOTIATION_PROPOSAL_PROMOTION_ENABLED", "false").lower() == "true",
            agent_linkedin_proposals_enabled=os.getenv("SHUDDHO_AGENT_LINKEDIN_PROPOSALS_ENABLED", "false").lower() == "true",
            cohort_enforced=os.getenv("SHUDDHO_COWORKER_COHORT_ENFORCED", "false").lower() == "true",
            cohort_account_ids=frozenset(
                value.strip().lower()
                for value in os.getenv("SHUDDHO_COWORKER_COHORT_ACCOUNT_IDS", "").split(",")
                if value.strip()
            ),
            cohort_max_users=int(os.getenv("SHUDDHO_COWORKER_COHORT_MAX_USERS", "25")),
            google_client_id=os.getenv("SHUDDHO_GOOGLE_CLIENT_ID", ""),
            google_client_secret=os.getenv("SHUDDHO_GOOGLE_CLIENT_SECRET", ""),
            google_redirect_uri=os.getenv("SHUDDHO_GOOGLE_REDIRECT_URI", ""),
            connector_webhook_base_url=os.getenv("SHUDDHO_CONNECTOR_WEBHOOK_BASE_URL", "").rstrip("/"),
            google_gmail_pubsub_topic=os.getenv("SHUDDHO_GOOGLE_GMAIL_PUBSUB_TOPIC", ""),
            google_gmail_pubsub_subscription=os.getenv("SHUDDHO_GOOGLE_GMAIL_PUBSUB_SUBSCRIPTION", ""),
            google_gmail_push_audience=os.getenv("SHUDDHO_GOOGLE_GMAIL_PUSH_AUDIENCE", ""),
            google_gmail_push_service_account=os.getenv("SHUDDHO_GOOGLE_GMAIL_PUSH_SERVICE_ACCOUNT", "").lower(),
            microsoft_actions_enabled=os.getenv("SHUDDHO_MICROSOFT_ACTIONS_ENABLED", "false").lower() == "true",
            microsoft_client_id=os.getenv("SHUDDHO_MICROSOFT_CLIENT_ID", ""),
            microsoft_client_secret=os.getenv("SHUDDHO_MICROSOFT_CLIENT_SECRET", ""),
            microsoft_redirect_uri=os.getenv("SHUDDHO_MICROSOFT_REDIRECT_URI", ""),
            microsoft_tenant=os.getenv("SHUDDHO_MICROSOFT_TENANT", "organizations"),
            linkedin_client_id=os.getenv("SHUDDHO_LINKEDIN_CLIENT_ID", ""),
            linkedin_client_secret=os.getenv("SHUDDHO_LINKEDIN_CLIENT_SECRET", ""),
            linkedin_redirect_uri=os.getenv("SHUDDHO_LINKEDIN_REDIRECT_URI", ""),
            linkedin_api_version=os.getenv("SHUDDHO_LINKEDIN_API_VERSION", "202609"),
            github_app_id=os.getenv("SHUDDHO_GITHUB_APP_ID", ""),
            github_app_slug=os.getenv("SHUDDHO_GITHUB_APP_SLUG", ""),
            github_app_client_id=os.getenv("SHUDDHO_GITHUB_APP_CLIENT_ID", ""),
            github_app_client_secret=os.getenv("SHUDDHO_GITHUB_APP_CLIENT_SECRET", ""),
            github_app_redirect_uri=os.getenv("SHUDDHO_GITHUB_APP_REDIRECT_URI", ""),
            github_api_version=os.getenv("SHUDDHO_GITHUB_API_VERSION", "2026-03-10"),
            github_timeout_seconds=int(os.getenv("SHUDDHO_GITHUB_TIMEOUT_SECONDS", "15")),
            github_max_file_bytes=int(os.getenv("SHUDDHO_GITHUB_MAX_FILE_BYTES", "262144")),
            github_max_tree_files=int(os.getenv("SHUDDHO_GITHUB_MAX_TREE_FILES", "500")),
            connector_encryption_key=os.getenv("SHUDDHO_CONNECTOR_ENCRYPTION_KEY", ""),
            max_daily_actions=int(os.getenv("SHUDDHO_COWORKER_DAILY_ACTIONS", "20")),
            max_action_recipients=int(os.getenv("SHUDDHO_ACTION_RECIPIENTS_MAX", "100")),
            max_active_agent_runs=int(os.getenv("SHUDDHO_COWORKER_ACTIVE_AGENT_RUNS", "2")),
            max_active_browser_sessions=int(os.getenv("SHUDDHO_BROWSER_MAX_ACTIVE_SESSIONS", "2")),
            browser_session_ttl_seconds=int(os.getenv("SHUDDHO_BROWSER_SESSION_TTL_SECONDS", "900")),
            browser_worker_lease_seconds=int(os.getenv("SHUDDHO_BROWSER_WORKER_LEASE_SECONDS", "30")),
            browser_takeover_affinity_seconds=int(os.getenv("SHUDDHO_BROWSER_TAKEOVER_AFFINITY_SECONDS", "90")),
            browser_command_max_attempts=int(os.getenv("SHUDDHO_BROWSER_COMMAND_MAX_ATTEMPTS", "2")),
            browser_worker_token=os.getenv("SHUDDHO_BROWSER_WORKER_TOKEN", ""),
            max_active_sandbox_sessions=int(os.getenv("SHUDDHO_SANDBOX_MAX_ACTIVE_SESSIONS", "2")),
            sandbox_session_ttl_seconds=int(os.getenv("SHUDDHO_SANDBOX_SESSION_TTL_SECONDS", "900")),
            sandbox_max_source_bytes=int(os.getenv("SHUDDHO_SANDBOX_MAX_SOURCE_BYTES", "20000")),
            sandbox_max_executions_per_session=int(os.getenv("SHUDDHO_SANDBOX_MAX_EXECUTIONS", "4")),
            sandbox_wall_seconds=int(os.getenv("SHUDDHO_SANDBOX_WALL_SECONDS", "30")),
            sandbox_cpu_seconds=int(os.getenv("SHUDDHO_SANDBOX_CPU_SECONDS", "10")),
            sandbox_memory_mb=int(os.getenv("SHUDDHO_SANDBOX_MEMORY_MB", "256")),
            sandbox_disk_mb=int(os.getenv("SHUDDHO_SANDBOX_DISK_MB", "64")),
            sandbox_max_output_bytes=int(os.getenv("SHUDDHO_SANDBOX_MAX_OUTPUT_BYTES", "65536")),
            sandbox_worker_lease_seconds=int(os.getenv("SHUDDHO_SANDBOX_WORKER_LEASE_SECONDS", "30")),
            sandbox_execution_max_attempts=int(os.getenv("SHUDDHO_SANDBOX_EXECUTION_MAX_ATTEMPTS", "2")),
            sandbox_worker_token=os.getenv("SHUDDHO_SANDBOX_WORKER_TOKEN", ""),
            sandbox_artifact_max_bytes=int(os.getenv("SHUDDHO_SANDBOX_ARTIFACT_MAX_BYTES", "65536")),
            sandbox_artifact_ttl_seconds=int(os.getenv("SHUDDHO_SANDBOX_ARTIFACT_TTL_SECONDS", "3600")),
            sandbox_preview_url_ttl_seconds=int(os.getenv("SHUDDHO_SANDBOX_PREVIEW_URL_TTL_SECONDS", "60")),
            sandbox_preview_origin=os.getenv("SHUDDHO_SANDBOX_PREVIEW_ORIGIN", "").rstrip("/"),
            sandbox_preview_secret=os.getenv("SHUDDHO_SANDBOX_PREVIEW_SECRET", ""),
            agent_run_timeout_seconds=int(os.getenv("SHUDDHO_AGENT_RUN_TIMEOUT_SECONDS", "1800")),
            max_personal_goals=int(os.getenv("SHUDDHO_PERSONAL_GOALS_MAX", "100")),
            max_automations=int(os.getenv("SHUDDHO_AUTOMATIONS_MAX", "100")),
            max_memory_facts=int(os.getenv("SHUDDHO_AGENT_MEMORY_FACTS", "200")),
            max_memory_context_facts=int(os.getenv("SHUDDHO_AGENT_MEMORY_CONTEXT_FACTS", "20")),
            max_memory_context_bytes=int(os.getenv("SHUDDHO_AGENT_MEMORY_CONTEXT_BYTES", "8192")),
            max_agent_context_items=int(os.getenv("SHUDDHO_AGENT_CONTEXT_ITEMS", "5")),
            max_agent_context_item_bytes=int(os.getenv("SHUDDHO_AGENT_CONTEXT_ITEM_BYTES", "4096")),
            max_agent_context_bytes=int(os.getenv("SHUDDHO_AGENT_CONTEXT_BYTES", "12288")),
            max_memory_context_age_seconds=int(os.getenv("SHUDDHO_AGENT_MEMORY_CONTEXT_MAX_AGE_SECONDS", str(365 * 24 * 60 * 60))),
            max_connector_context_age_seconds=int(os.getenv("SHUDDHO_AGENT_CONNECTOR_CONTEXT_MAX_AGE_SECONDS", str(7 * 24 * 60 * 60))),
            max_prior_task_context_age_seconds=int(os.getenv("SHUDDHO_AGENT_PRIOR_TASK_CONTEXT_MAX_AGE_SECONDS", str(30 * 24 * 60 * 60))),
            max_memory_proposals=int(os.getenv("SHUDDHO_AGENT_MEMORY_PROPOSALS", "20")),
            max_agent_planner_calls=int(os.getenv("SHUDDHO_AGENT_PLANNER_CALLS", "2")),
            agent_planner_token_budget=int(os.getenv("SHUDDHO_AGENT_PLANNER_TOKEN_BUDGET", "16000")),
            agent_planner_max_output_tokens=int(os.getenv("SHUDDHO_AGENT_PLANNER_MAX_OUTPUT_TOKENS", "1200")),
            max_agent_v3_planner_calls=int(os.getenv("SHUDDHO_AGENT_V3_PLANNER_CALLS", "4")),
            agent_v3_planner_token_budget=int(os.getenv("SHUDDHO_AGENT_V3_PLANNER_TOKEN_BUDGET", "24000")),
            agent_v3_planner_cost_microusd_per_1k_tokens=int(os.getenv("SHUDDHO_AGENT_V3_PLANNER_COST_MICROUSD_PER_1K_TOKENS", "0")),
            max_agent_model_calls_per_run=int(os.getenv("SHUDDHO_AGENT_MAX_MODEL_CALLS_PER_RUN", "12")),
            max_agent_tokens_per_run=int(os.getenv("SHUDDHO_AGENT_MAX_TOKENS_PER_RUN", "250000")),
            max_agent_tool_calls_per_run=int(os.getenv("SHUDDHO_AGENT_MAX_TOOL_CALLS_PER_RUN", "8")),
            max_agent_cost_microusd_per_run=int(os.getenv("SHUDDHO_AGENT_MAX_COST_MICROUSD_PER_RUN", "1000000")),
            max_agent_handoff_bytes=int(os.getenv("SHUDDHO_AGENT_HANDOFF_BYTES", "12000")),
            max_agent_handoff_sources=int(os.getenv("SHUDDHO_AGENT_HANDOFF_SOURCES", "2")),
            max_agent_parallel_steps=int(os.getenv("SHUDDHO_AGENT_MAX_PARALLEL_STEPS", "2")),
            search_provider=os.getenv("SHUDDHO_SEARCH_PROVIDER", "tavily"),
            search_api_key=os.getenv("TAVILY_API_KEY", ""),
            chat_provider=os.getenv("SHUDDHO_LLM_PROVIDER", "deepseek").strip().lower(),
            gemma_model=os.getenv("GEMMA_MODEL", "gemma-4-26b-a4b-it"),
            gemma_api_key=os.getenv("GOOGLE_API_KEY", ""),
            deepseek_model=(os.getenv("DEEPSEEK_MODEL") or "deepseek-flash").strip(),
            deepseek_api_key=deepseek_credential(os.getenv("DEEPSEEK_API_KEY")),
            access_policy_enabled=os.getenv("SHUDDHO_ACCESS_POLICY_ENABLED", "false").lower() == "true",
            chat_tier_routing_enabled=os.getenv("SHUDDHO_CHAT_TIER_ROUTING_ENABLED", "false").lower() == "true",
            entitlement_source=os.getenv("SHUDDHO_ENTITLEMENT_SOURCE", "").strip(),
            entitlement_source_version=os.getenv("SHUDDHO_ENTITLEMENT_SOURCE_VERSION", "").strip(),
            entitlement_max_age_seconds=_optional_limit("SHUDDHO_ENTITLEMENT_MAX_AGE_SECONDS", 300),
            free_chat_admission_enabled=os.getenv("SHUDDHO_FREE_CHAT_ADMISSION_ENABLED", "false").lower() == "true",
            groq_api_key=_chat_key("GROQ_API_KEY"),
            groq_model=os.getenv("SHUDDHO_GROQ_MODEL", "openai/gpt-oss-20b"),
            groq_free_account_verified=os.getenv("SHUDDHO_GROQ_FREE_ACCOUNT_VERIFIED", "false").lower() == "true",
            gemini_free_api_key=_chat_key("GEMINI_FREE_API_KEY"),
            gemini_free_account_verified=os.getenv("SHUDDHO_GEMINI_FREE_ACCOUNT_VERIFIED", "false").lower() == "true",
            openrouter_api_key=_chat_key("OPENROUTER_API_KEY"),
            openrouter_free_account_verified=os.getenv("SHUDDHO_OPENROUTER_FREE_ACCOUNT_VERIFIED", "false").lower() == "true",
            xai_api_key=_chat_key("XAI_API_KEY"),
            grok_premium_enabled=os.getenv("SHUDDHO_GROK_PREMIUM_ENABLED", "false").lower() == "true",
            premium_chat_primary=os.getenv("SHUDDHO_PREMIUM_CHAT_PRIMARY", "deepseek").strip().lower(),
            competition_colocated_worker=os.getenv("SHUDDHO_COMPETITION_COLOCATED_WORKER", "false").lower() == "true",
            staging_dedicated_worker=os.getenv("SHUDDHO_STAGING_DEDICATED_WORKER") == "true",
            staging_free_account_id=os.getenv("SHUDDHO_STAGING_FREE_ACCOUNT_ID", "").strip(),
            staging_paid_account_id=os.getenv("SHUDDHO_STAGING_PAID_ACCOUNT_ID", "").strip(),
            staging_plans_expire_at=os.getenv("SHUDDHO_STAGING_PLANS_EXPIRE_AT", "").strip(),
            free_chat_max_input_bytes=_optional_limit("SHUDDHO_FREE_CHAT_MAX_INPUT_BYTES", 4096),
            free_chat_max_output_tokens=_optional_limit("SHUDDHO_FREE_CHAT_MAX_OUTPUT_TOKENS", 1024),
            free_chat_timeout_seconds=_optional_limit("SHUDDHO_FREE_CHAT_TIMEOUT_SECONDS", 45),
            free_chat_max_concurrent_calls=_optional_limit("SHUDDHO_FREE_CHAT_MAX_CONCURRENT_CALLS", 2),
            free_chat_max_concurrent_per_account=_optional_limit("SHUDDHO_FREE_CHAT_MAX_CONCURRENT_PER_ACCOUNT", 1),
            free_chat_paid_reserved_calls=_optional_limit("SHUDDHO_FREE_CHAT_PAID_RESERVED_CALLS", 6, invalid=-1),
            free_chat_rpm=_optional_limit("SHUDDHO_FREE_CHAT_RPM", 0),
            free_chat_rpd=_optional_limit("SHUDDHO_FREE_CHAT_RPD", 0),
            free_chat_tpm=_optional_limit("SHUDDHO_FREE_CHAT_TPM", 0),
            free_chat_tpd=_optional_limit("SHUDDHO_FREE_CHAT_TPD", 0),
            free_chat_account_rpd=_optional_limit("SHUDDHO_FREE_CHAT_ACCOUNT_RPD", 20),
            free_chat_cooldown_seconds=_optional_limit("SHUDDHO_FREE_CHAT_COOLDOWN_SECONDS", 30),
            max_daily_tasks=int(os.getenv("SHUDDHO_COWORKER_DAILY_TASKS", "20")),
            max_active_tasks=int(os.getenv("SHUDDHO_COWORKER_ACTIVE_TASKS", "2")),
            daily_token_budget=int(os.getenv("SHUDDHO_COWORKER_DAILY_TOKENS", "500000")),
            task_token_budget=int(os.getenv("SHUDDHO_COWORKER_TASK_TOKENS", "100000")),
            max_account_bytes=int(os.getenv("SHUDDHO_COWORKER_STORAGE_BYTES", "268435456")),
            provider_max_concurrent_calls=int(os.getenv("SHUDDHO_PROVIDER_MAX_CONCURRENT_CALLS", "8")),
            provider_max_concurrent_per_workspace=int(os.getenv("SHUDDHO_PROVIDER_MAX_CONCURRENT_PER_WORKSPACE", "2")),
            provider_max_reserved_tokens=int(os.getenv("SHUDDHO_PROVIDER_MAX_RESERVED_TOKENS", "800000")),
            provider_max_reserved_tokens_per_workspace=int(os.getenv("SHUDDHO_PROVIDER_MAX_RESERVED_TOKENS_PER_WORKSPACE", "200000")),
            provider_daily_token_budget=int(os.getenv("SHUDDHO_PROVIDER_DAILY_TOKEN_BUDGET", "5000000")),
            provider_lease_seconds=int(os.getenv("SHUDDHO_PROVIDER_LEASE_SECONDS", "120")),
        )
        value.validate()
        return value

    def limited_staging(self) -> bool:
        return bool(
            self.environment == "staging"
            and (self.competition_colocated_worker != self.staging_dedicated_worker)
            and (not self.staging_dedicated_worker or self.entitlement_source in {"staging-free", "staging-cohort"})
            and self.cohort_enforced and 1 <= len(self.cohort_account_ids) <= 2
            and all(re.fullmatch("[a-f0-9]{64}", item) for item in self.cohort_account_ids)
        )

    def staging_plan_deadline(self) -> datetime | None:
        if not (self.limited_staging() and self.entitlement_source == "staging-cohort"
                and self.entitlement_source_version == "v1" and len(self.cohort_account_ids) == 2
                and self.cohort_account_ids == {self.staging_free_account_id, self.staging_paid_account_id}):
            return None
        try:
            value = datetime.fromisoformat(self.staging_plans_expire_at)
            return value.astimezone(timezone.utc) if value.tzinfo else None
        except (ValueError, OverflowError):
            return None

    def shared_staging_slot(self) -> bool:
        # Explicit opt-in. A malformed reserved-calls setting must never opt in.
        return (self.limited_staging() and self.provider_max_concurrent_calls == 1
                and self.provider_max_concurrent_per_workspace == 1
                and self.free_chat_paid_reserved_calls == 0 and self.free_chat_max_concurrent_calls == 1)

    def free_chat_providers(self) -> tuple[str, ...]:
        routes = []
        if (self.groq_free_account_verified and self.groq_api_key.strip()
                and self.groq_model == "openai/gpt-oss-20b"):
            routes.append("groq")
        if self.gemini_free_account_verified and self.gemini_free_api_key.strip():
            routes.append("gemini")
        if self.openrouter_free_account_verified and self.openrouter_api_key.strip():
            routes.append("openrouter")
        return tuple(routes)

    def premium_chat_providers(self) -> tuple[str, ...]:
        if (self.entitlement_source == "staging-free" or self.chat_provider != "deepseek"
                or not (self.access_policy_enabled and self.chat_tier_routing_enabled)):
            return ()
        routes = ["deepseek"] if self.chat_provider_configured else []
        if self.grok_premium_enabled and self.xai_api_key.strip():
            routes.append("grok")
        if self.premium_chat_primary == "grok":
            routes.reverse()
        return tuple(routes)

    def entitlement_configured(self) -> bool:
        if self.entitlement_source == "staging-free":
            return bool(self.limited_staging() and self.auth_issuer
                        and self.access_policy_enabled and self.chat_tier_routing_enabled
                        and self.entitlement_source_version == "v1"
                        and 1 <= self.entitlement_max_age_seconds <= 300)
        return bool(
            (self.entitlement_source != "staging-cohort" or self.staging_plan_deadline() is not None)
            and self.entitlement_source and len(self.entitlement_source) <= 80
            and self.entitlement_source_version and len(self.entitlement_source_version) <= 80
            and 1 <= self.entitlement_max_age_seconds <= 300
        )

    def free_chat_configured(self) -> bool:
        # Invalid optional-route configuration closes only this route. It must
        # never crash the paid API or contact a different tier.
        return bool(
            self.chat_provider != "disabled"
            and self.access_policy_enabled and self.chat_tier_routing_enabled
            and self.entitlement_configured() and self.free_chat_admission_enabled
            and self.free_chat_providers()
            and 1 <= self.free_chat_max_input_bytes <= 4096
            and 1 <= self.free_chat_max_output_tokens <= 1024
            and 1 <= self.free_chat_timeout_seconds <= 60
            and self.free_chat_timeout_seconds < self.provider_lease_seconds
            and 1 <= self.free_chat_max_concurrent_per_account <= self.free_chat_max_concurrent_calls <= 8
            and (self.shared_staging_slot()
                 or 1 <= self.free_chat_paid_reserved_calls < self.provider_max_concurrent_calls)
            and self.free_chat_max_concurrent_calls <= self.provider_max_concurrent_calls - self.free_chat_paid_reserved_calls
            and min(self.free_chat_rpm, self.free_chat_rpd, self.free_chat_tpm,
                    self.free_chat_tpd, self.free_chat_account_rpd) > 0
            and 1 <= self.free_chat_cooldown_seconds <= 300
        )

    @property
    def chat_provider_configured(self) -> bool:
        from services.api.shuddho_api.llm_provider import resolve_llm_config
        if self.chat_provider not in {"deepseek", "gemma"}:
            return False
        model = self.gemma_model if self.chat_provider == "gemma" else self.deepseek_model
        if not model.strip():
            return False
        return resolve_llm_config({
            "SHUDDHO_LLM_PROVIDER": self.chat_provider,
            "GEMMA_MODEL": self.gemma_model,
            "GOOGLE_API_KEY": self.gemma_api_key,
            "DEEPSEEK_MODEL": self.deepseek_model,
            "DEEPSEEK_API_KEY": self.deepseek_api_key,
        }).configured

    def validate(self) -> None:
        if self.staging_dedicated_worker and not (
            self.limited_staging() and self.access_policy_enabled and self.chat_tier_routing_enabled
            and self.entitlement_configured()
        ):
            raise ValueError("Dedicated staging requires a valid isolated staging entitlement configuration")
        if self.chat_tier_routing_enabled and not self.access_policy_enabled:
            raise ValueError("Tiered chat requires the server access policy for both Chat and Work")
        if self.chat_tier_routing_enabled and self.chat_provider not in {"deepseek", "disabled"}:
            raise ValueError("Tiered routing requires DeepSeek for paid Work")
        if self.chat_tier_routing_enabled and self.premium_chat_primary not in {"deepseek", "grok"}:
            raise ValueError("Invalid premium chat provider")
        if not 1 <= self.max_conversations <= 1000 or not 1 <= self.max_conversation_messages <= 2000:
            raise ValueError("Conversation limits are outside supported bounds")
        if self.source_revision is not None:
            if (
                len(self.source_revision) != 40
                or self.source_revision != self.source_revision.lower()
                or any(char not in "0123456789abcdef" for char in self.source_revision)
            ):
                raise ValueError(
                    "SHUDDHO_SOURCE_REVISION/RENDER_GIT_COMMIT must be a full lowercase 40-character Git commit hash"
                )
        if self.agent_reviewed_research_skill_enabled and not (self.agent_runtime_enabled and self.research_services_enabled):
            raise ValueError("Reviewed Agent research requires Agent runtime and research service eligibility")
        if self.connector_trust_boundary_enabled and not self.actions_enabled:
            raise ValueError("Connector trust boundary requires SHUDDHO_ACTIONS_ENABLED=true")
        if self.connector_reads_enabled:
            if not self.actions_enabled or not self.connector_trust_boundary_enabled:
                raise ValueError("Connector reads require SHUDDHO_ACTIONS_ENABLED=true and SHUDDHO_CONNECTOR_TRUST_BOUNDARY_ENABLED=true")
            if not self.context_retrieval_enabled or not self.agent_runtime_v3_enabled:
                raise ValueError("Connector reads require SHUDDHO_CONTEXT_RETRIEVAL_ENABLED=true and SHUDDHO_AGENT_RUNTIME_V3_ENABLED=true")
            if self.connector_webhook_base_url:
                parsed = urlparse(self.connector_webhook_base_url)
                if (
                    parsed.scheme != "https"
                    or not parsed.netloc
                    or parsed.username
                    or parsed.password
                    or parsed.path not in {"", "/"}
                    or parsed.params
                    or parsed.query
                    or parsed.fragment
                ):
                    raise ValueError("SHUDDHO_CONNECTOR_WEBHOOK_BASE_URL must be a clean HTTPS origin")
            gmail_push = any((
                self.google_gmail_pubsub_topic,
                self.google_gmail_pubsub_subscription,
                self.google_gmail_push_audience,
                self.google_gmail_push_service_account,
            ))
            if gmail_push and not all((
                self.connector_webhook_base_url,
                self.google_gmail_pubsub_topic,
                self.google_gmail_pubsub_subscription,
                self.google_gmail_push_audience,
                self.google_gmail_push_service_account,
            )):
                raise ValueError("Gmail push requires webhook base URL, topic, subscription, audience, and service account")
            if self.google_gmail_pubsub_topic and not re.fullmatch(r"projects/[A-Za-z0-9._:-]+/topics/[A-Za-z0-9._~-]+", self.google_gmail_pubsub_topic):
                raise ValueError("SHUDDHO_GOOGLE_GMAIL_PUBSUB_TOPIC is invalid")
            if self.google_gmail_pubsub_subscription and not re.fullmatch(r"projects/[A-Za-z0-9._:-]+/subscriptions/[A-Za-z0-9._~-]+", self.google_gmail_pubsub_subscription):
                raise ValueError("SHUDDHO_GOOGLE_GMAIL_PUBSUB_SUBSCRIPTION is invalid")
            if self.google_gmail_push_service_account and not re.fullmatch(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.gserviceaccount\.com", self.google_gmail_push_service_account):
                raise ValueError("SHUDDHO_GOOGLE_GMAIL_PUSH_SERVICE_ACCOUNT is invalid")
        if self.fly_github_enabled:
            from .action_security import TokenVault
            if not (self.projects_enabled and self.conversations_enabled):
                raise ValueError("Fly GitHub access requires projects and conversations to be enabled")
            if (
                not self.github_app_id.isdigit()
                or int(self.github_app_id) <= 0
                or not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?", self.github_app_slug)
                or not self.github_app_client_id
                or not self.github_app_client_secret
            ):
                raise ValueError("Fly GitHub access requires a valid GitHub App ID, slug, client ID and client secret")
            callback = urlparse(self.github_app_redirect_uri)
            local = self.environment == "development" and callback.hostname in {"localhost", "127.0.0.1"}
            if (
                not callback.netloc
                or callback.scheme != "https" and not (local and callback.scheme == "http")
                or callback.username
                or callback.password
                or callback.query
                or callback.fragment
                or callback.path != "/fly"
            ):
                raise ValueError("SHUDDHO_GITHUB_APP_REDIRECT_URI must be the clean HTTPS frontend /fly callback")
            if not 3 <= self.github_timeout_seconds <= 30:
                raise ValueError("SHUDDHO_GITHUB_TIMEOUT_SECONDS must be between 3 and 30")
            if not 1024 <= self.github_max_file_bytes <= 524288:
                raise ValueError("SHUDDHO_GITHUB_MAX_FILE_BYTES must be between 1 KB and 512 KB")
            if not 1 <= self.github_max_tree_files <= 1000:
                raise ValueError("SHUDDHO_GITHUB_MAX_TREE_FILES must be between 1 and 1000")
            TokenVault(self.connector_encryption_key)
        if self.actions_enabled:
            from .action_security import TokenVault
            TokenVault(self.connector_encryption_key)
            callback = urlparse(self.google_redirect_uri)
            local = self.environment == "development" and callback.hostname in {"localhost", "127.0.0.1"}
            if (not self.google_client_id or not self.google_client_secret or not callback.netloc or
                    callback.scheme != "https" and not (local and callback.scheme == "http") or
                    callback.username or callback.password or callback.query or callback.fragment or
                    callback.path != "/oauth/google/callback"):
                raise ValueError("Actions require Google OAuth credentials and an HTTPS frontend /oauth/google/callback redirect URI")
        if self.agent_browser_read_enabled and (
            not self.browser_enabled
            or not self.agent_runtime_v3_enabled
            or not self.intelligent_planner_enabled
        ):
            raise ValueError(
                "Agent browser read requires the supervised browser, Agent Runtime v3, and the intelligent planner"
            )
        if self.browser_enabled:
            if not self.agent_runtime_v3_enabled:
                raise ValueError("Browser broker requires Agent Runtime v3 (SHUDDHO_AGENT_RUNTIME_V3_ENABLED=true)")
            if not self.connector_trust_boundary_enabled:
                raise ValueError("Browser broker requires SHUDDHO_CONNECTOR_TRUST_BOUNDARY_ENABLED=true")
            if not 1 <= self.max_active_browser_sessions <= 4:
                raise ValueError("SHUDDHO_BROWSER_MAX_ACTIVE_SESSIONS must be between 1 and 4")
            if not 60 <= self.browser_session_ttl_seconds <= 1800:
                raise ValueError("SHUDDHO_BROWSER_SESSION_TTL_SECONDS must be between 60 and 1800")
            if not 10 <= self.browser_worker_lease_seconds <= 120:
                raise ValueError("SHUDDHO_BROWSER_WORKER_LEASE_SECONDS must be between 10 and 120")
            if not 30 <= self.browser_takeover_affinity_seconds <= 300:
                raise ValueError("SHUDDHO_BROWSER_TAKEOVER_AFFINITY_SECONDS must be between 30 and 300")
            if self.browser_takeover_affinity_seconds < self.browser_worker_lease_seconds:
                raise ValueError("SHUDDHO_BROWSER_TAKEOVER_AFFINITY_SECONDS cannot be shorter than the browser worker lease")
            if not 1 <= self.browser_command_max_attempts <= 3:
                raise ValueError("SHUDDHO_BROWSER_COMMAND_MAX_ATTEMPTS must be between 1 and 3")
            if len(self.browser_worker_token) < 32:
                raise ValueError("SHUDDHO_BROWSER_WORKER_TOKEN must contain at least 32 characters when browser execution is enabled")
        if self.code_execution_enabled:
            if not self.agent_runtime_v3_enabled:
                raise ValueError("Sandboxed computation requires Agent Runtime v3 (SHUDDHO_AGENT_RUNTIME_V3_ENABLED=true)")
            if not self.artifact_services_enabled:
                raise ValueError("Sandboxed computation requires SHUDDHO_ARTIFACT_SERVICES_ENABLED=true")
            if not 1 <= self.max_active_sandbox_sessions <= 4:
                raise ValueError("SHUDDHO_SANDBOX_MAX_ACTIVE_SESSIONS must be between 1 and 4")
            if not 60 <= self.sandbox_session_ttl_seconds <= 1800:
                raise ValueError("SHUDDHO_SANDBOX_SESSION_TTL_SECONDS must be between 60 and 1800")
            if not 1024 <= self.sandbox_max_source_bytes <= 100000:
                raise ValueError("SHUDDHO_SANDBOX_MAX_SOURCE_BYTES must be between 1024 and 100000")
            if not 1 <= self.sandbox_max_executions_per_session <= 20:
                raise ValueError("SHUDDHO_SANDBOX_MAX_EXECUTIONS must be between 1 and 20")
            if not 1 <= self.sandbox_cpu_seconds <= self.sandbox_wall_seconds <= 120:
                raise ValueError("Sandbox CPU/wall limits are invalid")
            if not 64 <= self.sandbox_memory_mb <= 1024:
                raise ValueError("SHUDDHO_SANDBOX_MEMORY_MB must be between 64 and 1024")
            if not 16 <= self.sandbox_disk_mb <= 512:
                raise ValueError("SHUDDHO_SANDBOX_DISK_MB must be between 16 and 512")
            if not 1024 <= self.sandbox_max_output_bytes <= 65536:
                raise ValueError("SHUDDHO_SANDBOX_MAX_OUTPUT_BYTES must be between 1024 and 65536")
            if not 10 <= self.sandbox_worker_lease_seconds <= 120:
                raise ValueError("SHUDDHO_SANDBOX_WORKER_LEASE_SECONDS must be between 10 and 120")
            if not 1 <= self.sandbox_execution_max_attempts <= 3:
                raise ValueError("SHUDDHO_SANDBOX_EXECUTION_MAX_ATTEMPTS must be between 1 and 3")
            if len(self.sandbox_worker_token) < 32:
                raise ValueError("SHUDDHO_SANDBOX_WORKER_TOKEN must contain at least 32 characters when sandbox execution is enabled")
            if not 4096 <= self.sandbox_artifact_max_bytes <= 65536:
                raise ValueError("SHUDDHO_SANDBOX_ARTIFACT_MAX_BYTES must be between 4096 and 65536")
            if self.sandbox_artifact_max_bytes > self.sandbox_max_output_bytes:
                raise ValueError("SHUDDHO_SANDBOX_ARTIFACT_MAX_BYTES cannot exceed SHUDDHO_SANDBOX_MAX_OUTPUT_BYTES")
            if not 300 <= self.sandbox_artifact_ttl_seconds <= 86400:
                raise ValueError("SHUDDHO_SANDBOX_ARTIFACT_TTL_SECONDS must be between 300 and 86400")
            if not 30 <= self.sandbox_preview_url_ttl_seconds <= 300:
                raise ValueError("SHUDDHO_SANDBOX_PREVIEW_URL_TTL_SECONDS must be between 30 and 300")
            preview = urlparse(self.sandbox_preview_origin)
            preview_local = (
                self.environment == "development"
                and preview.hostname in {"localhost", "127.0.0.1", "::1"}
            )
            if (
                not preview.netloc
                or preview.scheme != "https" and not (preview_local and preview.scheme == "http")
                or preview.username
                or preview.password
                or preview.path not in {"", "/"}
                or preview.params
                or preview.query
                or preview.fragment
            ):
                raise ValueError("SHUDDHO_SANDBOX_PREVIEW_ORIGIN must be a clean isolated HTTPS origin")
            if len(self.sandbox_preview_secret) < 32:
                raise ValueError("SHUDDHO_SANDBOX_PREVIEW_SECRET must contain at least 32 characters when sandbox execution is enabled")
        if self.agent_sandbox_tool_enabled:
            if not self.code_execution_enabled:
                raise ValueError("Agent sandbox planner tool requires SHUDDHO_CODE_EXECUTION_ENABLED=true")
            if not self.agent_runtime_v3_enabled or not self.intelligent_planner_enabled:
                raise ValueError("Agent sandbox planner tool requires Agent Runtime v3 and the intelligent planner")
        if self.model_code_proposals_enabled and not (
            self.code_execution_enabled and self.agent_sandbox_tool_enabled
            and self.agent_runtime_v3_enabled and self.intelligent_planner_enabled
        ):
            raise ValueError("Model code proposal generation requires Agent Runtime v3, the planner and sandbox eligibility")
        if self.code_proposal_dispatch_enabled and not (
            self.code_execution_enabled and self.agent_sandbox_tool_enabled
            and self.agent_runtime_v3_enabled
        ):
            raise ValueError("Reviewed code dispatch requires the sandbox and runtime-v3 feature gates")
        if not 3600 <= self.fly_workspace_file_ttl_seconds <= 31536000:
            raise ValueError("SHUDDHO_FLY_WORKSPACE_FILE_TTL_SECONDS must be between one hour and one year")
        if not 1 <= self.fly_max_workspace_files <= 12:
            raise ValueError("SHUDDHO_FLY_MAX_WORKSPACE_FILES must be between 1 and 12")
        if not 4096 <= self.fly_max_workspace_file_bytes <= 262144:
            raise ValueError("SHUDDHO_FLY_MAX_WORKSPACE_FILE_BYTES must be between 4096 and 262144")
        if not 16384 <= self.fly_max_workspace_bytes <= 1048576:
            raise ValueError("SHUDDHO_FLY_MAX_WORKSPACE_BYTES must be between 16384 and 1048576")
        if not 4096 <= self.fly_max_model_context_bytes <= 131072:
            raise ValueError("SHUDDHO_FLY_MAX_MODEL_CONTEXT_BYTES must be between 4096 and 131072")
        if not 1 <= self.fly_max_patch_files <= 8:
            raise ValueError("SHUDDHO_FLY_MAX_PATCH_FILES must be between 1 and 8")
        if not 4096 <= self.fly_max_patch_bytes <= 524288:
            raise ValueError("SHUDDHO_FLY_MAX_PATCH_BYTES must be between 4096 and 524288")
        if not 65536 <= self.fly_max_repository_execution_source_bytes <= 2097152:
            raise ValueError("SHUDDHO_FLY_MAX_REPOSITORY_EXECUTION_SOURCE_BYTES must be between 65536 and 2097152")
        if not 1024 <= self.fly_model_max_output_tokens <= 8192:
            raise ValueError("SHUDDHO_FLY_MODEL_MAX_OUTPUT_TOKENS must be between 1024 and 8192")
        if not 2048 <= self.fly_model_reservation_tokens <= 16000:
            raise ValueError("SHUDDHO_FLY_MODEL_RESERVATION_TOKENS must be between 2048 and 16000")
        if self.fly_model_reservation_tokens > self.provider_max_reserved_tokens_per_workspace:
            raise ValueError("Fly model reservation cannot exceed the provider workspace reservation limit")
        if not 300 <= self.fly_proposal_ttl_seconds <= 3600:
            raise ValueError("SHUDDHO_FLY_PROPOSAL_TTL_SECONDS must be between 300 and 3600")
        if not 60 <= self.fly_review_ttl_seconds <= 1800:
            raise ValueError("SHUDDHO_FLY_REVIEW_TTL_SECONDS must be between 60 and 1800")
        if not 1 <= self.fly_max_repair_attempts <= 2:
            raise ValueError("SHUDDHO_FLY_MAX_REPAIR_ATTEMPTS must be between 1 and 2")
        if self.fly_code_generation_enabled and not (
            self.fly_github_enabled and self.projects_enabled
            and self.intelligent_planner_enabled and bool(self.deepseek_api_key)
        ):
            raise ValueError("Fly code generation requires Fly GitHub, projects, the intelligent planner and a DeepSeek key")
        if self.fly_repository_execution_enabled and not (
            self.fly_code_generation_enabled and self.code_execution_enabled
        ):
            raise ValueError("Fly repository execution requires Fly code generation and the isolated sandbox")
        if self.fly_automated_repair_enabled and not (
            self.fly_code_generation_enabled and self.fly_repository_execution_enabled
        ):
            raise ValueError("Fly automated repair requires generation and repository execution")
        if self.agent_runtime_v3_enabled:
            if not self.agent_runtime_enabled or not self.intelligent_planner_enabled:
                raise ValueError("Agent Runtime v3 requires SHUDDHO_AGENT_RUNTIME_ENABLED=true and SHUDDHO_AGENT_INTELLIGENT_PLANNER_ENABLED=true")
            if not 1 <= self.max_agent_v3_planner_calls <= 4:
                raise ValueError("SHUDDHO_AGENT_V3_PLANNER_CALLS must be between 1 and 4")
            if self.agent_v3_planner_token_budget < self.max_agent_v3_planner_calls:
                raise ValueError("SHUDDHO_AGENT_V3_PLANNER_TOKEN_BUDGET is too small for the planner-call limit")
        if self.context_retrieval_enabled and not self.agent_runtime_v3_enabled:
            raise ValueError("Context retrieval requires SHUDDHO_AGENT_RUNTIME_V3_ENABLED=true")
        if self.automations_enabled:
            if not self.personal_goals_enabled or not self.agent_runtime_enabled:
                raise ValueError("Automations require SHUDDHO_PERSONAL_GOALS_ENABLED=true and SHUDDHO_AGENT_RUNTIME_ENABLED=true")
            if self.max_automations < 1 or self.max_automations > 1000:
                raise ValueError("SHUDDHO_AUTOMATIONS_MAX must be between 1 and 1000")
        if self.browser_push_enabled:
            if not self.automations_enabled:
                raise ValueError("Browser Push requires SHUDDHO_AUTOMATIONS_ENABLED=true")
            from .web_push import validate_web_push_configuration
            validate_web_push_configuration(
                self.web_push_vapid_private_key,
                self.web_push_encryption_key,
                self.web_push_vapid_subject,
            )
            if not 1 <= self.max_browser_push_subscriptions <= 10:
                raise ValueError("SHUDDHO_BROWSER_PUSH_MAX_SUBSCRIPTIONS must be between 1 and 10")
            if not 1 <= self.browser_push_max_in_flight <= 8:
                raise ValueError("SHUDDHO_BROWSER_PUSH_MAX_IN_FLIGHT must be between 1 and 8")
        if self.action_attachments_enabled and not self.actions_enabled:
            raise ValueError("Action attachments require SHUDDHO_ACTIONS_ENABLED=true")
        if self.action_reminders_enabled and not self.actions_enabled:
            raise ValueError("Action reminders require SHUDDHO_ACTIONS_ENABLED=true")
        if self.action_recipients_enabled and not self.actions_enabled:
            raise ValueError("Action recipients require SHUDDHO_ACTIONS_ENABLED=true")
        if self.action_document_sharing_enabled:
            if not self.actions_enabled:
                raise ValueError("Action document sharing requires SHUDDHO_ACTIONS_ENABLED=true")
            if not self.artifact_services_enabled:
                raise ValueError("Action document sharing requires SHUDDHO_ARTIFACT_SERVICES_ENABLED=true")
        if self.action_email_threading_enabled and not self.actions_enabled:
            raise ValueError("Action email threading requires SHUDDHO_ACTIONS_ENABLED=true")
        if self.transaction_operations:
            from .action_registry import registered_transaction_operations
            unknown = sorted(self.transaction_operations - registered_transaction_operations())
            if unknown:
                raise ValueError(
                    "SHUDDHO_PERSONAL_TRANSACTION_OPERATIONS contains unregistered operations: "
                    + ", ".join(unknown)
                )
        if self.personal_transactions_enabled:
            if not self.actions_enabled:
                raise ValueError("Personal transactions require SHUDDHO_ACTIONS_ENABLED=true")
            if not self.connector_trust_boundary_enabled:
                raise ValueError("Personal transactions require SHUDDHO_CONNECTOR_TRUST_BOUNDARY_ENABLED=true")
            if not self.transaction_operations:
                raise ValueError(
                    "Personal transactions require at least one explicitly qualified SHUDDHO_PERSONAL_TRANSACTION_OPERATIONS entry"
                )
            if any(
                item.startswith("microsoft:")
                for item in self.transaction_operations
            ) and not self.microsoft_actions_enabled:
                raise ValueError(
                    "Microsoft transaction operations require SHUDDHO_MICROSOFT_ACTIONS_ENABLED=true"
                )
        if self.restaurant_reservations_enabled:
            if not self.actions_enabled:
                raise ValueError("Restaurant reservations require SHUDDHO_ACTIONS_ENABLED=true")
            if not self.personal_transactions_enabled:
                raise ValueError("Restaurant reservations require SHUDDHO_PERSONAL_TRANSACTIONS_ENABLED=true")
            if not self.connector_trust_boundary_enabled:
                raise ValueError("Restaurant reservations require SHUDDHO_CONNECTOR_TRUST_BOUNDARY_ENABLED=true")
            if self.opentable_environment not in {"sandbox", "production"}:
                raise ValueError("SHUDDHO_OPENTABLE_ENVIRONMENT must be sandbox or production")
            if not self.opentable_client_id or not self.opentable_client_secret:
                raise ValueError("Restaurant reservations require OpenTable client credentials")
            if "opentable:restaurant_reservation_create" not in self.transaction_operations:
                raise ValueError(
                    "Restaurant reservations require opentable:restaurant_reservation_create in SHUDDHO_PERSONAL_TRANSACTION_OPERATIONS"
                )
        if self.shopping_checkout_enabled:
            if not self.actions_enabled:
                raise ValueError("Shopping checkout requires SHUDDHO_ACTIONS_ENABLED=true")
            if not self.personal_transactions_enabled:
                raise ValueError("Shopping checkout requires SHUDDHO_PERSONAL_TRANSACTIONS_ENABLED=true")
            if not self.connector_trust_boundary_enabled:
                raise ValueError("Shopping checkout requires SHUDDHO_CONNECTOR_TRUST_BOUNDARY_ENABLED=true")
            if not any(
                item.endswith(":shopping_checkout_create")
                for item in self.transaction_operations
            ):
                raise ValueError(
                    "Shopping checkout requires a separately registered and qualified provider:shopping_checkout_create operation"
                )
        if self.travel_booking_enabled:
            if not self.actions_enabled:
                raise ValueError("Travel booking requires SHUDDHO_ACTIONS_ENABLED=true")
            if not self.personal_transactions_enabled:
                raise ValueError("Travel booking requires SHUDDHO_PERSONAL_TRANSACTIONS_ENABLED=true")
            if not self.connector_trust_boundary_enabled:
                raise ValueError("Travel booking requires SHUDDHO_CONNECTOR_TRUST_BOUNDARY_ENABLED=true")
            if not any(
                item.endswith(":travel_booking_create")
                for item in self.transaction_operations
            ):
                raise ValueError(
                    "Travel booking requires a separately registered and qualified provider:travel_booking_create operation"
                )
        if self.action_social_publishing_enabled:
            if not self.actions_enabled:
                raise ValueError("Action social publishing requires SHUDDHO_ACTIONS_ENABLED=true")
            callback = urlparse(self.linkedin_redirect_uri)
            local = self.environment == "development" and callback.hostname in {"localhost", "127.0.0.1"}
            if (
                not self.linkedin_client_id
                or not self.linkedin_client_secret
                or not callback.netloc
                or callback.scheme != "https" and not (local and callback.scheme == "http")
                or callback.username
                or callback.password
                or callback.query
                or callback.fragment
                or callback.path != "/oauth/linkedin/callback"
                or not re.fullmatch(r"20\d{4}", self.linkedin_api_version)
            ):
                raise ValueError(
                    "LinkedIn social publishing requires OAuth credentials, a YYYYMM API version, and an HTTPS frontend /oauth/linkedin/callback redirect URI"
                )
        if self.microsoft_actions_enabled:
            if not self.actions_enabled:
                raise ValueError("Microsoft actions require SHUDDHO_ACTIONS_ENABLED=true")
            callback = urlparse(self.microsoft_redirect_uri)
            local = self.environment == "development" and callback.hostname in {"localhost", "127.0.0.1"}
            if (
                not self.microsoft_client_id
                or not self.microsoft_client_secret
                or not callback.netloc
                or callback.scheme != "https" and not (local and callback.scheme == "http")
                or callback.username
                or callback.password
                or callback.query
                or callback.fragment
                or callback.path != "/oauth/microsoft/callback"
                or not self.microsoft_tenant
                or len(self.microsoft_tenant) > 200
                or any(char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-" for char in self.microsoft_tenant)
            ):
                raise ValueError(
                    "Microsoft actions require OAuth credentials, a safe tenant, and an HTTPS frontend /oauth/microsoft/callback redirect URI"
                )
        if self.suggestion_model_relevance_enabled:
            if not self.personal_goals_enabled:
                raise ValueError("Model-assisted suggestion relevance requires SHUDDHO_PERSONAL_GOALS_ENABLED=true")
            if not self.intelligent_planner_enabled:
                raise ValueError("Model-assisted suggestion relevance requires SHUDDHO_AGENT_INTELLIGENT_PLANNER_ENABLED=true")
        if self.agent_action_selection_enabled:
            if not self.agent_runtime_enabled:
                raise ValueError("Agent action selection requires SHUDDHO_AGENT_RUNTIME_ENABLED=true")
            if not self.intelligent_planner_enabled:
                raise ValueError("Agent action selection requires SHUDDHO_AGENT_INTELLIGENT_PLANNER_ENABLED=true")
            if not self.actions_enabled:
                raise ValueError("Agent action selection requires SHUDDHO_ACTIONS_ENABLED=true")
        if self.agent_action_proposals_enabled:
            if not self.agent_runtime_enabled:
                raise ValueError("Agent action proposals require SHUDDHO_AGENT_RUNTIME_ENABLED=true")
            if not self.intelligent_planner_enabled:
                raise ValueError("Agent action proposals require SHUDDHO_AGENT_INTELLIGENT_PLANNER_ENABLED=true")
            if not self.actions_enabled:
                raise ValueError("Agent action proposals require SHUDDHO_ACTIONS_ENABLED=true")
        if self.negotiation_proposal_promotion_enabled:
            if not self.agent_action_proposals_enabled:
                raise ValueError("Negotiation proposal promotion requires SHUDDHO_AGENT_ACTION_PROPOSALS_ENABLED=true")
            if not self.personal_transactions_enabled:
                raise ValueError("Negotiation proposal promotion requires SHUDDHO_PERSONAL_TRANSACTIONS_ENABLED=true")
            required_operations = {
                item
                for item in self.transaction_operations
                if item.endswith(":negotiation_commitment_email")
            }
            if not required_operations:
                raise ValueError(
                    "Negotiation proposal promotion requires a qualified negotiation_commitment_email transaction operation"
                )
        if self.agent_linkedin_proposals_enabled:
            if not self.agent_action_proposals_enabled:
                raise ValueError("LinkedIn Agent proposals require SHUDDHO_AGENT_ACTION_PROPOSALS_ENABLED=true")
            if not self.action_social_publishing_enabled:
                raise ValueError("LinkedIn Agent proposals require SHUDDHO_ACTION_SOCIAL_PUBLISHING_ENABLED=true")
        if self.research_services_enabled and (self.search_provider != "tavily" or not self.search_api_key):
            raise ValueError("Research requires SHUDDHO_SEARCH_PROVIDER=tavily and backend-only TAVILY_API_KEY")
        if not self.database_url:
            raise ValueError("SHUDDHO_COWORKER_DATABASE_URL is required")
        issuer = urlparse(self.auth_issuer)
        if issuer.scheme != "https" or not issuer.netloc or issuer.username or issuer.password or issuer.query or issuer.fragment:
            raise ValueError("SHUDDHO_AUTH_ISSUER must be the HTTPS issuer of the managed identity provider")
        if min(self.max_daily_tasks, self.max_active_tasks, self.daily_token_budget,
               self.task_token_budget, self.max_account_bytes, self.max_daily_actions, self.max_action_recipients,
               self.max_active_agent_runs, self.agent_run_timeout_seconds, self.max_active_browser_sessions, self.browser_session_ttl_seconds, self.max_personal_goals, self.max_automations, self.max_memory_facts,
               self.max_memory_context_facts, self.max_memory_context_bytes, self.max_agent_context_items, self.max_agent_context_item_bytes,
               self.max_agent_context_bytes, self.max_memory_context_age_seconds, self.max_connector_context_age_seconds,
               self.max_prior_task_context_age_seconds, self.max_memory_proposals, self.max_agent_planner_calls, self.max_agent_v3_planner_calls,
               self.agent_planner_token_budget, self.agent_planner_max_output_tokens, self.agent_v3_planner_token_budget,
               self.max_agent_model_calls_per_run, self.max_agent_tokens_per_run,
               self.max_agent_tool_calls_per_run, self.max_agent_cost_microusd_per_run,
               self.max_agent_handoff_bytes, self.max_agent_handoff_sources,
               self.max_agent_parallel_steps, self.cohort_max_users,
               self.provider_max_concurrent_calls, self.provider_max_concurrent_per_workspace,
               self.provider_max_reserved_tokens, self.provider_max_reserved_tokens_per_workspace,
               self.provider_daily_token_budget, self.provider_lease_seconds) < 1:
            raise ValueError("Coworker limits must be positive")
        if self.provider_max_concurrent_per_workspace > self.provider_max_concurrent_calls:
            raise ValueError("Per-workspace provider concurrency cannot exceed global concurrency")
        if self.provider_max_reserved_tokens_per_workspace > self.provider_max_reserved_tokens:
            raise ValueError("Per-workspace provider token reserve cannot exceed the global reserve")
        if self.daily_token_budget > self.provider_daily_token_budget:
            raise ValueError("Per-workspace daily token budget cannot exceed the global provider daily budget")
        if self.provider_lease_seconds <= self.model_timeout_seconds:
            raise ValueError("SHUDDHO_PROVIDER_LEASE_SECONDS must exceed the model timeout")
        if self.max_agent_parallel_steps > 4:
            raise ValueError("SHUDDHO_AGENT_MAX_PARALLEL_STEPS must be between 1 and 4")
        if self.max_agent_tool_calls_per_run > 8:
            raise ValueError("SHUDDHO_AGENT_MAX_TOOL_CALLS_PER_RUN cannot exceed the hard Core Agent ceiling of 8")
        if self.max_agent_v3_planner_calls > self.max_agent_model_calls_per_run:
            raise ValueError("Planner calls per run cannot exceed SHUDDHO_AGENT_MAX_MODEL_CALLS_PER_RUN")
        if self.agent_v3_planner_token_budget > self.max_agent_tokens_per_run:
            raise ValueError("Planner token budget cannot exceed SHUDDHO_AGENT_MAX_TOKENS_PER_RUN")
        if self.max_action_recipients > 500:
            raise ValueError("SHUDDHO_ACTION_RECIPIENTS_MAX must be between 1 and 500")
        if self.cohort_enforced:
            if not self.cohort_account_ids:
                raise ValueError("Cohort enforcement requires SHUDDHO_COWORKER_COHORT_ACCOUNT_IDS")
            if len(self.cohort_account_ids) > self.cohort_max_users:
                raise ValueError("Configured Coworker cohort exceeds SHUDDHO_COWORKER_COHORT_MAX_USERS")
            if any(len(value) != 64 or any(char not in "0123456789abcdef" for char in value)
                   for value in self.cohort_account_ids):
                raise ValueError("Coworker cohort account IDs must be 64-character lowercase SHA-256 hex values")
        if self.storage_backend not in {"s3", "local"}:
            raise ValueError("Unsupported coworker storage backend")
        if self.environment != "development":
            if not self.database_url.startswith("postgresql+psycopg://"):
                raise ValueError("Production coworker requires PostgreSQL with psycopg")
            if parse_qs(urlparse(self.database_url).query).get("sslmode", [""])[0] not in {"require", "verify-ca", "verify-full"}:
                raise ValueError("Production PostgreSQL requires sslmode=require, verify-ca, or verify-full")
            if self.storage_backend != "s3" or not self.storage_bucket:
                raise ValueError("Production coworker requires a private S3-compatible bucket")
            if self.storage_endpoint and urlparse(self.storage_endpoint).scheme != "https":
                raise ValueError("Production object storage requires HTTPS")
            if not self.temporal_tls:
                raise ValueError("Production Temporal connections require TLS")
