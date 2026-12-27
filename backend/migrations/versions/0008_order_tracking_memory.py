"""Persist quoted ETA and user-controlled history preferences."""

from alembic import op
import sqlalchemy as sa

revision = "0008_order_tracking_memory"
down_revision = "0007_food_profile_onboarding"
branch_labels = None
depends_on = None

OLD_STATES = "('pending', 'placed', 'accepted', 'preparing', 'out_for_delivery', 'delivered', 'cancelled')"
NEW_STATES = OLD_STATES[:-1] + ", 'ready_for_pickup', 'rejected')"
TRANSITION_START = (
    "(previous_status IS NULL AND (source = 'migration' OR (source = 'placement' AND new_status = 'placed'))) "
    "OR (previous_status IS NOT NULL AND ("
    "(source IN ('simulator', 'administrative') AND (previous_status, new_status) IN ("
    "('placed', 'accepted'), ('accepted', 'preparing'), ('preparing', 'out_for_delivery'), ('out_for_delivery', 'delivered'))) "
)
EXTRA_TRANSITIONS = (
    "OR (source = 'administrative' AND ((previous_status, new_status) IN "
    "(('preparing', 'ready_for_pickup'), ('ready_for_pickup', 'out_for_delivery')) "
    "OR (previous_status IN ('placed', 'accepted') AND new_status = 'rejected'))) "
)
TRANSITION_END = (
    "OR (source IN ('cancellation', 'administrative') AND previous_status IN ('placed', 'accepted') AND new_status = 'cancelled')))"
)


def replace_checks(states, extra):
    for table, name, condition in (
        ("orders", "status", f"status IN {states}"),
        ("order_status_history", "new_status", f"new_status IN {states}"),
        ("order_status_history", "transition", TRANSITION_START + extra + TRANSITION_END),
    ):
        constraint = op.f(f"ck_{table}_{name}")
        op.drop_constraint(constraint, table, type_="check")
        op.create_check_constraint(constraint, table, condition)


def upgrade():
    op.add_column("orders", sa.Column("delivery_eta_minutes", sa.Integer()))
    op.execute("UPDATE orders SET delivery_eta_minutes = (c.snapshot->>'delivery_eta_minutes')::integer "
               "FROM order_confirmations AS c WHERE c.order_id = orders.id AND c.status = 'confirmed' "
               "AND c.snapshot->>'delivery_eta_minutes' ~ '^[0-9]{1,9}$'")
    op.add_column("user_profiles", sa.Column("use_order_history", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.add_column("user_profiles", sa.Column("order_memory_since", sa.DateTime(timezone=True)))
    replace_checks(NEW_STATES, EXTRA_TRANSITIONS)


def downgrade():
    replace_checks(OLD_STATES, "")
    op.drop_column("user_profiles", "order_memory_since")
    op.drop_column("user_profiles", "use_order_history")
    op.drop_column("orders", "delivery_eta_minutes")
