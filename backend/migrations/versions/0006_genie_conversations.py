"""Persist owner-scoped Genie conversations and pending approvals."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0006_genie_conversations"
down_revision = "0005_mcp_order_approval"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "genie_conversations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("messages", postgresql.JSONB(), nullable=False),
        sa.Column("state", postgresql.JSONB(), nullable=False),
        sa.Column("lease_id", sa.Uuid()),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_genie_conversations")),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_genie_conversations_user_id_users"), ondelete="CASCADE",
        ),
    )
    op.create_index("ix_genie_conversations_user_updated", "genie_conversations", ["user_id", "updated_at", "id"])


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM genie_conversations) THEN
                RAISE EXCEPTION 'Downgrade would discard Genie conversations.';
            END IF;
        END $$;
    """)
    op.drop_table("genie_conversations")
