"""Add the order lifecycle and durable status history."""

from alembic import op
import sqlalchemy as sa


revision = "0004_order_lifecycle"
down_revision = "0003_order_confirmation"
branch_labels = None
depends_on = None

STATES = "('pending', 'placed', 'accepted', 'preparing', 'out_for_delivery', 'delivered', 'cancelled')"


def upgrade() -> None:
    op.drop_constraint(op.f("ck_orders_status"), "orders", type_="check")
    op.alter_column("orders", "status", existing_type=sa.String(12), type_=sa.String(20))
    op.add_column("orders", sa.Column(
        "status_updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False,
    ))
    op.execute("""
        UPDATE orders
        SET status_updated_at = CASE
            WHEN status IN ('placed', 'pending') THEN created_at
            ELSE GREATEST(created_at, statement_timestamp())
        END,
        status = CASE WHEN status = 'fulfilled' THEN 'delivered' ELSE status END
    """)
    op.create_check_constraint(op.f("ck_orders_status"), "orders", f"status IN {STATES}")
    op.create_index("ix_orders_user_created_id", "orders", ["user_id", "created_at", "id"])
    op.create_index("ix_orders_status_updated", "orders", ["status", "status_updated_at"])

    op.create_table(
        "order_status_history",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("previous_status", sa.String(20), nullable=True),
        sa.Column("new_status", sa.String(20), nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_order_status_history")),
        sa.ForeignKeyConstraint(
            ["order_id"], ["orders.id"], name=op.f("fk_order_status_history_order_id_orders"), ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("order_id", "new_status", name="uq_order_status_history_order_status"),
        sa.CheckConstraint(f"new_status IN {STATES}", name=op.f("ck_order_status_history_new_status")),
        sa.CheckConstraint(
            "(previous_status IS NULL AND (source = 'migration' OR (source = 'placement' AND new_status = 'placed'))) "
            "OR (previous_status IS NOT NULL AND ("
            "  (source IN ('simulator', 'administrative') AND (previous_status, new_status) IN ("
            "    ('placed', 'accepted'), ('accepted', 'preparing'), ('preparing', 'out_for_delivery'), "
            "    ('out_for_delivery', 'delivered'))) "
            "  OR (source IN ('cancellation', 'administrative') AND previous_status IN ('placed', 'accepted') "
            "      AND new_status = 'cancelled'))) ",
            name=op.f("ck_order_status_history_transition"),
        ),
        sa.CheckConstraint(
            "CASE WHEN previous_status IS NOT NULL AND new_status = 'cancelled' "
            "THEN reason IS NOT NULL AND char_length(btrim(reason)) BETWEEN 1 AND 500 ELSE reason IS NULL END",
            name=op.f("ck_order_status_history_reason"),
        ),
    )
    op.execute("""
        INSERT INTO order_status_history (order_id, new_status, changed_at, source)
        SELECT id, status, status_updated_at, 'migration' FROM orders
    """)


def downgrade() -> None:
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM order_status_history WHERE source <> 'migration')
                OR EXISTS (SELECT 1 FROM orders WHERE status IN ('accepted', 'preparing', 'out_for_delivery')) THEN
                RAISE EXCEPTION 'Downgrade would discard order lifecycle history.';
            END IF;
        END $$;
    """)
    op.drop_table("order_status_history")
    op.drop_index("ix_orders_user_created_id", table_name="orders")
    op.drop_index("ix_orders_status_updated", table_name="orders")
    op.drop_constraint(op.f("ck_orders_status"), "orders", type_="check")
    op.execute("UPDATE orders SET status = 'fulfilled' WHERE status = 'delivered'")
    op.alter_column("orders", "status", existing_type=sa.String(20), type_=sa.String(12))
    op.create_check_constraint(
        op.f("ck_orders_status"), "orders", "status IN ('pending', 'placed', 'cancelled', 'fulfilled')",
    )
    op.drop_column("orders", "status_updated_at")
