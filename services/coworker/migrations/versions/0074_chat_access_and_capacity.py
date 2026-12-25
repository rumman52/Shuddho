"""Add entitlement projections and isolated free Chat admission.

Existing rows remain legacy, with no inferred historical eligibility or plan.
"""
from alembic import op
import sqlalchemy as sa

revision = "0074_chat_access_and_capacity"
down_revision = "0073_worker_runtime_identity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("cw_worker_instances", sa.Column("access_policy_sha256", sa.String(64), nullable=True))
    op.create_table(
        "cw_account_entitlements",
        sa.Column("owner_id", sa.String(64), sa.ForeignKey("cw_accounts.id"), primary_key=True),
        sa.Column("tier", sa.String(8), nullable=False),
        sa.Column("source", sa.String(80), nullable=False),
        sa.Column("source_version", sa.String(80), nullable=False),
        sa.Column("revision", sa.String(128), nullable=False),
        sa.Column("sequence", sa.BigInteger(), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("tier IN ('FREE', 'PAID', 'UNKNOWN')", name="ck_cw_entitlement_tier"),
    )
    op.add_column("cw_conversation_messages", sa.Column("reply_mode_intent", sa.String(8), nullable=True))
    op.add_column("cw_conversation_messages", sa.Column("entitlement_revision", sa.String(128), nullable=True))
    op.add_column("cw_conversation_messages", sa.Column("plain_chat_eligible", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("cw_provider_leases", sa.Column("route_lane", sa.String(24), nullable=False, server_default="legacy_paid"))
    op.add_column("cw_provider_leases", sa.Column("quota_windows", sa.JSON(), nullable=False, server_default="[]"))
    op.create_index("ix_cw_provider_leases_route_lane", "cw_provider_leases", ["route_lane"])
    op.create_table(
        "cw_provider_quota_windows",
        sa.Column("route_lane", sa.String(24), primary_key=True),
        sa.Column("scope", sa.String(80), primary_key=True),
        sa.Column("window_seconds", sa.Integer(), primary_key=True),
        sa.Column("window_start", sa.DateTime(timezone=True), primary_key=True),
        sa.Column("requests", sa.Integer(), nullable=False),
        sa.Column("allocated_tokens", sa.BigInteger(), nullable=False),
    )
    op.create_table(
        "cw_provider_route_health",
        sa.Column("route_lane", sa.String(24), primary_key=True),
        sa.Column("cooldown_until", sa.DateTime(timezone=True), nullable=False),
    )

    if op.get_bind().dialect.name == "postgresql":
        op.execute("""
            CREATE FUNCTION cw_enforce_worker_access_policy()
            RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $$
            BEGIN
                IF TG_OP = 'UPDATE' AND OLD.access_policy_sha256 IS DISTINCT FROM NEW.access_policy_sha256 THEN
                    RAISE EXCEPTION 'worker access policy is immutable' USING ERRCODE = '23514';
                END IF;
                IF TG_OP = 'INSERT' AND NEW.access_policy_sha256 IS NOT NULL AND
                   (NEW.access_policy_sha256 !~ '^[0-9a-f]{64}$' OR
                    NEW.access_policy_sha256 IS DISTINCT FROM current_setting('shuddho.worker_access_policy_sha256', true)) THEN
                    RAISE EXCEPTION 'worker access policy requires deployment attestation' USING ERRCODE = '23514';
                END IF;
                RETURN NEW;
            END; $$;
            CREATE TRIGGER cw_worker_access_policy_guard BEFORE INSERT OR UPDATE ON cw_worker_instances
                FOR EACH ROW EXECUTE FUNCTION cw_enforce_worker_access_policy();
        """)


def downgrade() -> None:
    # Rollback is operational (close admission/drain), never destructive schema
    # rollback: receipts are required for safe replay, accounting and audit.
    raise RuntimeError("Retain Chat access receipts; use the documented admission rollback.")
