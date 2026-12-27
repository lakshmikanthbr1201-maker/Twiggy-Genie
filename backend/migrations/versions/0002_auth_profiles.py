"""Add password credentials and delivery preferences to existing accounts."""

from alembic import op
import sqlalchemy as sa


revision = "0002_auth_profiles"
down_revision = "0001_commerce_foundation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("password_hash", sa.Text(), nullable=True))
    op.add_column("users", sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False))
    op.add_column("user_profiles", sa.Column("delivery_address", sa.Text(), nullable=True))
    for name in ("default_budget", "latitude", "longitude"):
        op.add_column("user_profiles", sa.Column(name, sa.Numeric(), nullable=True))
    op.create_check_constraint(
        op.f("ck_user_profiles_default_budget"), "user_profiles",
        "default_budget > 0 AND default_budget <= 9999999999.99 AND default_budget = round(default_budget, 2)",
    )
    op.create_check_constraint(op.f("ck_user_profiles_latitude"), "user_profiles", "latitude BETWEEN -90 AND 90")
    op.create_check_constraint(op.f("ck_user_profiles_longitude"), "user_profiles", "longitude BETWEEN -180 AND 180")
    op.create_check_constraint(
        op.f("ck_user_profiles_coordinate_pair"), "user_profiles",
        "(latitude IS NULL) = (longitude IS NULL)",
    )


def downgrade() -> None:
    for name in ("coordinate_pair", "longitude", "latitude", "default_budget"):
        op.drop_constraint(op.f(f"ck_user_profiles_{name}"), "user_profiles", type_="check")
    for name in ("longitude", "latitude", "default_budget", "delivery_address"):
        op.drop_column("user_profiles", name)
    op.drop_column("users", "is_active")
    op.drop_column("users", "password_hash")
