"""Record explicit approval before MCP can place a previewed order."""

from alembic import op
import sqlalchemy as sa


revision = "0005_mcp_order_approval"
down_revision = "0004_order_lifecycle"
branch_labels = None
depends_on = None


def upgrade() -> None:
    table = "order_confirmations"
    op.add_column(table, sa.Column("mcp_approved_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        op.f("ck_order_confirmations_mcp_approval_time"), table,
        "mcp_approved_at IS NULL OR "
        "(cart_id IS NOT NULL AND mcp_approved_at >= created_at AND mcp_approved_at < expires_at)",
    )


def downgrade() -> None:
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM order_confirmations WHERE mcp_approved_at IS NOT NULL) THEN
                RAISE EXCEPTION 'Downgrade would discard MCP approval history.';
            END IF;
        END $$;
    """)
    op.drop_constraint(op.f("ck_order_confirmations_mcp_approval_time"), "order_confirmations", type_="check")
    op.drop_column("order_confirmations", "mcp_approved_at")
