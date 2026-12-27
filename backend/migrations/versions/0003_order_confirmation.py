"""Persist cart-bound confirmation snapshots and historical order totals."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "0003_order_confirmation"
down_revision = "0002_auth_profiles"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("orders", sa.Column("restaurant_id", sa.String(4), nullable=True))
    op.add_column("orders", sa.Column("subtotal", sa.Numeric(), nullable=True))
    op.create_foreign_key(
        op.f("fk_orders_restaurant_id_restaurants"), "orders", "restaurants",
        ["restaurant_id"], ["id"], ondelete="RESTRICT",
    )
    op.create_check_constraint(
        op.f("ck_orders_subtotal"), "orders", "subtotal >= 0 AND subtotal < 'Infinity'::numeric",
    )
    op.add_column("order_items", sa.Column(
        "item_total", sa.Numeric(), sa.Computed("quantity * unit_price", persisted=True), nullable=False,
    ))

    table = "order_confirmations"
    op.alter_column(table, "order_id", existing_type=sa.Uuid(), nullable=True)
    op.add_column(table, sa.Column("cart_id", sa.Uuid(), nullable=True))
    op.add_column(table, sa.Column("snapshot", postgresql.JSONB(none_as_null=True), nullable=True))
    op.create_foreign_key(
        op.f("fk_order_confirmations_cart_id_carts"), table, "carts",
        ["cart_id", "user_id"], ["id", "user_id"], ondelete="RESTRICT",
    )
    op.drop_constraint(op.f("ck_order_confirmations_status"), table, type_="check")
    op.create_check_constraint(
        op.f("ck_order_confirmations_status"), table,
        "status IN ('pending', 'confirmed', 'declined', 'expired', 'invalidated')",
    )
    op.create_check_constraint(
        op.f("ck_order_confirmations_origin"), table, "cart_id IS NOT NULL OR order_id IS NOT NULL",
    )
    op.create_check_constraint(
        op.f("ck_order_confirmations_cart_snapshot"), table, "(cart_id IS NULL) = (snapshot IS NULL)",
    )
    op.create_check_constraint(
        op.f("ck_order_confirmations_confirmed_order"), table, "status <> 'confirmed' OR order_id IS NOT NULL",
    )
    op.create_index(
        "uq_confirmations_pending_cart", table, ["cart_id"], unique=True,
        postgresql_where=sa.text("status = 'pending' AND cart_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM order_confirmations WHERE cart_id IS NOT NULL OR status = 'invalidated')
                OR EXISTS (SELECT 1 FROM orders WHERE restaurant_id IS NOT NULL OR subtotal IS NOT NULL) THEN
                RAISE EXCEPTION 'Downgrade would discard stored checkout data.';
            END IF;
        END $$;
    """)
    table = "order_confirmations"
    op.drop_index("uq_confirmations_pending_cart", table_name=table)
    for name in ("confirmed_order", "cart_snapshot", "origin", "status"):
        op.drop_constraint(op.f(f"ck_order_confirmations_{name}"), table, type_="check")
    op.create_check_constraint(
        op.f("ck_order_confirmations_status"), table, "status IN ('pending', 'confirmed', 'declined', 'expired')",
    )
    op.drop_constraint(op.f("fk_order_confirmations_cart_id_carts"), table, type_="foreignkey")
    op.drop_column(table, "snapshot")
    op.drop_column(table, "cart_id")
    op.alter_column(table, "order_id", existing_type=sa.Uuid(), nullable=False)
    op.drop_column("order_items", "item_total")
    op.drop_constraint(op.f("ck_orders_subtotal"), "orders", type_="check")
    op.drop_constraint(op.f("fk_orders_restaurant_id_restaurants"), "orders", type_="foreignkey")
    op.drop_column("orders", "subtotal")
    op.drop_column("orders", "restaurant_id")
