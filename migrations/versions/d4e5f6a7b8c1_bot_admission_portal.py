"""admission bot: the admission portal (email-verified applications, documents, processing-fee payments, campus visits,
live chat, campaigns)

Production impact:
  * New, empty tables: admission_bot_documents, admission_bot_payments, admission_bot_visits.
  * New columns, every one with a constant default, so PostgreSQL 11+ adds them instantly (no table rewrite, no long lock):
      admission_bot_settings.admission JSON '{}'                  (the portal is OFF until an administrator turns it on)
      admission_bot_applications.email, email_verified, cnic, source, fee_due, payment_status ('NONE'), merit JSON '{}'
      admission_bot_conversations.source, live, live_at
      admission_bot_messages.staff_id
  * Three small indexes on the new columns (on tables that are still small: one quick pass each).
  * Existing applications keep everything; their payment status is "NONE" (no fee was asked for).
Downgrade drops the three tables (uploaded files stay on disk) and the new columns.

Revision ID: d4e5f6a7b8c1
Revises: c3d4e5f6a7b0
Create Date: 2026-12-16 08:00:00

"""
import sqlalchemy as sa
from alembic import op

revision = "d4e5f6a7b8c1"
down_revision = "c3d4e5f6a7b0"
branch_labels = None
depends_on = None


def _stamps() -> list:
    return [sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False)]


def upgrade() -> None:
    op.add_column("admission_bot_settings", sa.Column("admission", sa.JSON(), nullable=False, server_default=sa.text("'{}'")))

    for col in (sa.Column("email", sa.String(254), nullable=False, server_default=""),
                sa.Column("email_verified", sa.Boolean(), nullable=False, server_default=sa.false()),
                sa.Column("cnic", sa.String(20), nullable=False, server_default=""),
                sa.Column("source", sa.String(40), nullable=False, server_default=""),
                sa.Column("fee_due", sa.Integer(), nullable=False, server_default="0"),
                sa.Column("payment_status", sa.String(12), nullable=False, server_default="NONE"),
                sa.Column("merit", sa.JSON(), nullable=False, server_default=sa.text("'{}'"))):
        op.add_column("admission_bot_applications", col)
    op.create_index("ix_admission_bot_applications_source", "admission_bot_applications", ["source"])
    op.create_index("ix_admission_bot_applications_payment_status", "admission_bot_applications", ["payment_status"])

    op.add_column("admission_bot_conversations", sa.Column("source", sa.String(40), nullable=False, server_default=""))
    op.add_column("admission_bot_conversations", sa.Column("live", sa.String(10), nullable=False, server_default=""))
    op.add_column("admission_bot_conversations", sa.Column("live_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_admission_bot_conversations_source", "admission_bot_conversations", ["source"])
    op.create_index("ix_admission_bot_conversations_live", "admission_bot_conversations", ["live"])

    op.add_column("admission_bot_messages", sa.Column("staff_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True))

    op.create_table(
        "admission_bot_documents",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("application_id", sa.Uuid(), sa.ForeignKey("admission_bot_applications.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("label", sa.String(80), nullable=False),
        sa.Column("storage_key", sa.String(300), nullable=False),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("content_type", sa.String(60), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(12), nullable=False, server_default="PENDING"),
        sa.Column("note", sa.String(500), nullable=False, server_default=""),
        sa.Column("decided_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        *_stamps(),
    )
    op.create_table(
        "admission_bot_payments",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("application_id", sa.Uuid(), sa.ForeignKey("admission_bot_applications.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("amount", sa.Integer(), nullable=False),
        sa.Column("method", sa.String(20), nullable=False),
        sa.Column("txn_id", sa.String(60), nullable=False),
        sa.Column("screenshot_key", sa.String(300), nullable=False, server_default=""),
        sa.Column("screenshot_name", sa.String(255), nullable=False, server_default=""),
        sa.Column("screenshot_type", sa.String(60), nullable=False, server_default=""),
        sa.Column("status", sa.String(12), nullable=False, server_default="SUBMITTED", index=True),
        sa.Column("note", sa.String(500), nullable=False, server_default=""),
        sa.Column("decided_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        *_stamps(),
    )
    op.create_table(
        "admission_bot_visits",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(150), nullable=False),
        sa.Column("phone", sa.String(30), nullable=False),
        sa.Column("email", sa.String(254), nullable=False),
        sa.Column("program", sa.String(200), nullable=False),
        sa.Column("day", sa.Date(), nullable=False, index=True),
        sa.Column("time", sa.String(5), nullable=False),
        sa.Column("status", sa.String(12), nullable=False, server_default="BOOKED"),
        sa.Column("source", sa.String(40), nullable=False, server_default=""),
        sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        sa.Column("conversation_id", sa.Uuid(), sa.ForeignKey("admission_bot_conversations.id", ondelete="SET NULL"), nullable=True),
        sa.Column("updated_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        *_stamps(),
    )


def downgrade() -> None:
    op.drop_table("admission_bot_visits")
    op.drop_table("admission_bot_payments")
    op.drop_table("admission_bot_documents")
    op.drop_column("admission_bot_messages", "staff_id")
    op.drop_index("ix_admission_bot_conversations_live", table_name="admission_bot_conversations")
    op.drop_index("ix_admission_bot_conversations_source", table_name="admission_bot_conversations")
    for c in ("live_at", "live", "source"):
        op.drop_column("admission_bot_conversations", c)
    op.drop_index("ix_admission_bot_applications_payment_status", table_name="admission_bot_applications")
    op.drop_index("ix_admission_bot_applications_source", table_name="admission_bot_applications")
    for c in ("merit", "payment_status", "fee_due", "source", "cnic", "email_verified", "email"):
        op.drop_column("admission_bot_applications", c)
    op.drop_column("admission_bot_settings", "admission")
