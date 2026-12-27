"""Add optional fulfilment stages and operator-supplied estimates."""

from alembic import op
import sqlalchemy as sa

revision = "0009_order_journey"
down_revision = "0008_order_tracking_memory"
branch_labels = None
depends_on = None

OLD = ('pending', 'placed', 'accepted', 'preparing', 'ready_for_pickup', 'out_for_delivery', 'delivered', 'rejected', 'cancelled')
NEW = OLD + ('packing', 'picked_up', 'nearing_destination', 'reaching_soon', 'delivery_failed')
BASE = (('placed', 'accepted'), ('accepted', 'preparing'), ('preparing', 'out_for_delivery'), ('out_for_delivery', 'delivered'))
PREVIOUS_ADMIN = (('placed', 'rejected'), ('accepted', 'rejected'), ('preparing', 'ready_for_pickup'), ('ready_for_pickup', 'out_for_delivery'))
ADDITIONAL_ADMIN = (
    ('preparing', 'packing'), ('preparing', 'picked_up'), ('packing', 'ready_for_pickup'), ('packing', 'picked_up'),
    ('packing', 'out_for_delivery'), ('ready_for_pickup', 'picked_up'), ('picked_up', 'out_for_delivery'),
    ('picked_up', 'nearing_destination'), ('picked_up', 'reaching_soon'), ('picked_up', 'delivered'),
    ('out_for_delivery', 'nearing_destination'), ('out_for_delivery', 'reaching_soon'),
    ('nearing_destination', 'reaching_soon'), ('nearing_destination', 'delivered'), ('reaching_soon', 'delivered'),
    ('picked_up', 'delivery_failed'), ('out_for_delivery', 'delivery_failed'),
    ('nearing_destination', 'delivery_failed'), ('reaching_soon', 'delivery_failed'),
)
TIMES = ("estimated_packing_at", "estimated_arrival_at", "estimates_updated_at")


def replace_checks(statuses, admin):
    transition = (
        "(previous_status IS NULL AND (source = 'migration' OR (source = 'placement' AND new_status = 'placed'))) "
        "OR (previous_status IS NOT NULL AND ("
        f"(source IN ('simulator', 'administrative') AND (previous_status, new_status) IN {BASE!r}) "
        f"OR (source = 'administrative' AND (previous_status, new_status) IN {admin!r}) "
        "OR (source IN ('cancellation', 'administrative') AND previous_status IN ('placed', 'accepted') AND new_status = 'cancelled')))"
    )
    for table, name, condition in (
        ("orders", "status", f"status IN {statuses!r}"),
        ("order_status_history", "new_status", f"new_status IN {statuses!r}"),
        ("order_status_history", "transition", transition),
    ):
        name = op.f(f"ck_{table}_{name}")
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, condition)


def upgrade():
    op.add_column("orders", sa.Column("estimated_preparation_minutes", sa.Integer()))
    for field in TIMES:
        op.add_column("orders", sa.Column(field, sa.DateTime(timezone=True)))
    replace_checks(NEW, PREVIOUS_ADMIN + ADDITIONAL_ADMIN)


def downgrade():
    replace_checks(OLD, PREVIOUS_ADMIN)
    for field in (*TIMES, "estimated_preparation_minutes"):
        op.drop_column("orders", field)
