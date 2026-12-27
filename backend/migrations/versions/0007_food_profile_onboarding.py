"""Extend the existing owner-scoped profile for account onboarding."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0007_food_profile_onboarding"
down_revision = "0006_genie_conversations"
branch_labels = None
depends_on = None

TABLE = "user_profiles"
ARRAY_FIELDS = ("other_allergies", "preferred_cuisines", "preferred_food_categories")
CONSTRAINTS = {
    "gender": "gender IN ('male', 'female', 'non_binary', 'prefer_not_to_say', 'other')",
    "spice_preference": "spice_preference IN ('mild', 'spicy')",
    "allergy_information_status": "allergy_information_status IN ('not_provided', 'no_known', 'reported') AND "
    "(allergy_information_status = 'reported') = (cardinality(allergens) + cardinality(other_allergies) > 0)",
}


def upgrade() -> None:
    for name, length in (("first_name", 49), ("last_name", 49), ("gender", 17), ("spice_preference", 5)):
        op.add_column(TABLE, sa.Column(name, sa.String(length)))
    for name in ARRAY_FIELDS:
        op.add_column(TABLE, sa.Column(name, postgresql.ARRAY(sa.Text()), nullable=False, server_default=sa.text("'{}'::text[]")))
    op.add_column(TABLE, sa.Column("allergy_information_status", sa.String(12), nullable=False, server_default="not_provided"))
    op.execute("UPDATE user_profiles SET allergy_information_status = 'reported' WHERE cardinality(allergens) > 0")
    op.drop_constraint(op.f("ck_user_profiles_diet"), TABLE, type_="check")
    op.create_check_constraint(op.f("ck_user_profiles_diet"), TABLE, "diet IN ('veg', 'egg', 'nonveg', 'jain', 'vegan')")
    for name, condition in CONSTRAINTS.items():
        op.create_check_constraint(op.f(f"ck_user_profiles_{name}"), TABLE, condition)


def downgrade() -> None:
    op.drop_constraint(op.f("ck_user_profiles_diet"), TABLE, type_="check")
    op.create_check_constraint(op.f("ck_user_profiles_diet"), TABLE, "diet IN ('veg', 'egg', 'nonveg', 'jain')")
    for name in CONSTRAINTS:
        op.drop_constraint(op.f(f"ck_user_profiles_{name}"), TABLE, type_="check")
    for name in (*ARRAY_FIELDS, "first_name", "last_name", "gender", "spice_preference", "allergy_information_status"):
        op.drop_column(TABLE, name)
