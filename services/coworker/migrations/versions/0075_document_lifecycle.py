"""Add owner-scoped document history bindings and recoverable trash.

Existing deletion tombstones remain permanent. Nullable version metadata keeps
older writers compatible; existing version identities and expiry are unchanged.
"""
from alembic import op
import sqlalchemy as sa

revision = "0075_document_lifecycle"
down_revision = "0074_chat_access_and_capacity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("cw_documents", sa.Column("trashed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("cw_documents", sa.Column("lifecycle_revision", sa.Integer(), nullable=False, server_default="1"))
    op.add_column("cw_document_versions", sa.Column("created_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("cw_document_versions", sa.Column("base_version_id", sa.String(36), nullable=True))
    op.add_column("cw_document_versions", sa.Column("restored_from_version_id", sa.String(36), nullable=True))
    op.add_column("cw_document_versions", sa.Column("operation_fingerprint", sa.String(64), nullable=True))
    op.add_column("cw_document_versions", sa.Column("published_at", sa.DateTime(timezone=True), nullable=True))
    op.execute(sa.text("""
        UPDATE cw_document_versions SET created_at = (
            SELECT created_at FROM cw_documents
            WHERE cw_documents.id = cw_document_versions.document_id
        )
    """))
    op.execute(sa.text("UPDATE cw_document_versions SET published_at = created_at WHERE state IN ('uploaded', 'revoked')"))
    op.create_table(
        "cw_document_lifecycle_receipts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("document_id", sa.String(36), sa.ForeignKey("cw_documents.id"), nullable=False),
        sa.Column("owner_id", sa.String(64), sa.ForeignKey("cw_accounts.id"), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("operation", sa.String(20), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_cw_document_lifecycle_receipts_document_id", "cw_document_lifecycle_receipts", ["document_id"])
    op.create_index("ix_cw_document_lifecycle_receipts_owner_id", "cw_document_lifecycle_receipts", ["owner_id"])


def downgrade() -> None:
    raise RuntimeError("Retain document history and deletion receipts; disable document lifecycle admission to roll back.")
