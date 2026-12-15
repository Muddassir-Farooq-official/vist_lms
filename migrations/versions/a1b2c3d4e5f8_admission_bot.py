"""admission bot: settings, menu, application form, applications, call-backs, unanswered questions, chats

Production impact:
  * eight new, empty tables (admission_bot_*). No existing table or row changes.
  * Nothing is switched on: the bot stays off until the owner console allows it for an institute, and the starter menu
    and form are only created the first time the bot is used.
Downgrade drops the eight tables (and anything the bot has collected).

Revision ID: a1b2c3d4e5f8
Revises: f8b0d2e4a6c7
Create Date: 2026-12-15 14:00:00

"""
import sqlalchemy as sa
from alembic import op

revision = "a1b2c3d4e5f8"
down_revision = "f8b0d2e4a6c7"
branch_labels = None
depends_on = None


def _stamps():
    return [sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False)]


def upgrade() -> None:
    op.create_table(
        "admission_bot_settings",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("owner_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("show_on_signin", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("public_link", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("ai_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("bot_name", sa.String(60), nullable=False),
        sa.Column("greeting", sa.String(600), nullable=False),
        sa.Column("theme", sa.String(20), nullable=False, server_default="classic"),
        sa.Column("look", sa.JSON(), nullable=False),
        sa.Column("office_phone", sa.String(40), nullable=False, server_default=""),
        sa.Column("after_submit", sa.String(600), nullable=False, server_default=""),
        sa.Column("public_program_ids", sa.JSON(), nullable=False),
        sa.Column("public_fee_structure_ids", sa.JSON(), nullable=False),
        sa.Column("updated_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        *_stamps(),
    )
    op.create_table(
        "admission_bot_menu_items",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("answer", sa.Text(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("extra", sa.JSON(), nullable=False),
        *_stamps(),
    )
    op.create_table(
        "admission_bot_form_fields",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("key", sa.String(40), nullable=False, unique=True),
        sa.Column("label", sa.String(80), nullable=False),
        sa.Column("prompt", sa.String(300), nullable=False),
        sa.Column("type", sa.String(20), nullable=False),
        sa.Column("rule", sa.String(10), nullable=False),
        sa.Column("choices", sa.JSON(), nullable=False),
        *_stamps(),
    )
    op.create_table(
        "admission_bot_conversations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("token", sa.String(80), nullable=False, unique=True),
        sa.Column("channel", sa.String(20), nullable=False),
        sa.Column("state", sa.JSON(), nullable=False),
        sa.Column("last_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("turns", sa.Integer(), nullable=False),
        *_stamps(),
    )
    op.create_index("ix_admission_bot_conversations_last_at", "admission_bot_conversations", ["last_at"])
    op.create_table(
        "admission_bot_applications",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("ref", sa.String(30), nullable=False, unique=True),
        sa.Column("name", sa.String(150), nullable=False),
        sa.Column("phone", sa.String(30), nullable=False),
        sa.Column("program", sa.String(200), nullable=False),
        sa.Column("answers", sa.JSON(), nullable=False),
        sa.Column("channel", sa.String(20), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="NEW"),
        sa.Column("notes", sa.Text(), nullable=False, server_default=""),
        sa.Column("conversation_id", sa.Uuid(), sa.ForeignKey("admission_bot_conversations.id", ondelete="SET NULL"), nullable=True),
        sa.Column("updated_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        *_stamps(),
    )
    op.create_index("ix_admission_bot_applications_status", "admission_bot_applications", ["status"])
    op.create_table(
        "admission_bot_callbacks",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(150), nullable=False),
        sa.Column("phone", sa.String(30), nullable=False),
        sa.Column("program", sa.String(200), nullable=False),
        sa.Column("channel", sa.String(20), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="NEW"),
        sa.Column("conversation_id", sa.Uuid(), sa.ForeignKey("admission_bot_conversations.id", ondelete="SET NULL"), nullable=True),
        sa.Column("updated_by", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        *_stamps(),
    )
    op.create_index("ix_admission_bot_callbacks_status", "admission_bot_callbacks", ["status"])
    op.create_table(
        "admission_bot_unanswered",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("question", sa.String(500), nullable=False),
        sa.Column("normalised", sa.String(500), nullable=False, unique=True),
        sa.Column("times", sa.Integer(), nullable=False),
        sa.Column("channel", sa.String(20), nullable=False),
        sa.Column("resolved", sa.Boolean(), nullable=False, server_default=sa.false()),
        *_stamps(),
    )
    op.create_table(
        "admission_bot_messages",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("conversation_id", sa.Uuid(), sa.ForeignKey("admission_bot_conversations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("from_bot", sa.Boolean(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_admission_bot_messages_conversation_id", "admission_bot_messages", ["conversation_id"])


def downgrade() -> None:
    for t in ("admission_bot_messages", "admission_bot_unanswered", "admission_bot_callbacks", "admission_bot_applications",
              "admission_bot_conversations", "admission_bot_form_fields", "admission_bot_menu_items", "admission_bot_settings"):
        op.drop_table(t)
