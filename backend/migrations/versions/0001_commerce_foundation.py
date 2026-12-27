"""Create the PostgreSQL catalog and commerce tables."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0001_commerce_foundation"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'restaurants',
        sa.Column('id', sa.String(length=4), nullable=False),
        sa.Column('name', sa.Text(), nullable=False),
        sa.Column('city', sa.Text(), nullable=False),
        sa.Column('cuisine', sa.Text(), nullable=False),
        sa.Column('description', sa.Text(), nullable=False),
        sa.Column('lat', sa.Numeric(), nullable=False),
        sa.Column('lng', sa.Numeric(), nullable=False),
        sa.Column('rating', sa.Numeric(), nullable=False),
        sa.Column('open_hours', sa.String(length=11), nullable=False),
        sa.Column('is_open', sa.Boolean(), nullable=False),
        sa.Column('price_band', sa.SmallInteger(), nullable=False),
        sa.CheckConstraint("id ~ '^R[0-9]{3}$'", name=op.f('ck_restaurants_id_format')),
        sa.CheckConstraint("open_hours ~ '^([01][0-9]|2[0-3]):[0-5][0-9]-([01][0-9]|2[0-3]):[0-5][0-9]$'", name=op.f('ck_restaurants_opening_hours_format')),
        sa.CheckConstraint('lat BETWEEN -90 AND 90', name=op.f('ck_restaurants_latitude')),
        sa.CheckConstraint('lng BETWEEN -180 AND 180', name=op.f('ck_restaurants_longitude')),
        sa.CheckConstraint('price_band BETWEEN 1 AND 4', name=op.f('ck_restaurants_price_band')),
        sa.CheckConstraint('rating BETWEEN 0 AND 5', name=op.f('ck_restaurants_rating')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_restaurants')),
    )
    op.create_index('ix_restaurants_city_lower', 'restaurants', [sa.literal_column('lower(city)')], unique=False)
    op.create_index('ix_restaurants_cuisine_lower', 'restaurants', [sa.literal_column('lower(cuisine)')], unique=False)
    op.create_table(
        'users',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('email', sa.String(length=254), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_users')),
    )
    op.create_index('uq_users_email_lower', 'users', [sa.literal_column('lower(email)')], unique=True)
    op.create_table(
        'carts',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('user_id', sa.Uuid(), nullable=False),
        sa.Column('status', sa.String(length=12), server_default='active', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("status IN ('active', 'converted', 'abandoned')", name=op.f('ck_carts_status')),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_carts_user_id_users'), ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_carts')),
        sa.UniqueConstraint('id', 'user_id', name='uq_carts_id_user_id'),
    )
    op.create_index(op.f('ix_carts_user_id'), 'carts', ['user_id'], unique=False)
    op.create_index('uq_carts_active_user', 'carts', ['user_id'], unique=True, postgresql_where=sa.text("status = 'active'"))
    op.create_table(
        'dishes',
        sa.Column('id', sa.String(length=5), nullable=False),
        sa.Column('restaurant_id', sa.String(length=4), nullable=False),
        sa.Column('name', sa.Text(), nullable=False),
        sa.Column('veg_type', sa.String(length=6), nullable=False),
        sa.Column('jain_friendly', sa.Boolean(), nullable=False),
        sa.Column('spice_level', sa.SmallInteger(), nullable=False),
        sa.Column('allergens', postgresql.ARRAY(sa.Text()), server_default=sa.text("'{}'::text[]"), nullable=False),
        sa.Column('price', sa.Numeric(), nullable=False),
        sa.Column('prep_minutes', sa.Integer(), nullable=False),
        sa.Column('rating', sa.Numeric(), nullable=False),
        sa.CheckConstraint("NOT jain_friendly OR veg_type = 'veg'", name=op.f('ck_dishes_jain_requires_veg')),
        sa.CheckConstraint("id ~ '^D[0-9]{4}$'", name=op.f('ck_dishes_id_format')),
        sa.CheckConstraint("price > 0 AND price < 'Infinity'::numeric", name=op.f('ck_dishes_price')),
        sa.CheckConstraint("veg_type IN ('veg', 'egg', 'nonveg')", name=op.f('ck_dishes_veg_type')),
        sa.CheckConstraint('array_position(allergens, NULL) IS NULL', name=op.f('ck_dishes_no_null_allergens')),
        sa.CheckConstraint('prep_minutes > 0', name=op.f('ck_dishes_prep_minutes')),
        sa.CheckConstraint('rating BETWEEN 0 AND 5', name=op.f('ck_dishes_rating')),
        sa.CheckConstraint('spice_level BETWEEN 0 AND 5', name=op.f('ck_dishes_spice_level')),
        sa.ForeignKeyConstraint(['restaurant_id'], ['restaurants.id'], name=op.f('fk_dishes_restaurant_id_restaurants'), ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_dishes')),
    )
    op.create_index('ix_dishes_restaurant_id_id', 'dishes', ['restaurant_id', 'id'], unique=False)
    op.create_table(
        'user_profiles',
        sa.Column('user_id', sa.Uuid(), nullable=False),
        sa.Column('display_name', sa.Text(), nullable=True),
        sa.Column('city', sa.Text(), nullable=True),
        sa.Column('diet', sa.String(length=6), nullable=True),
        sa.Column('allergens', postgresql.ARRAY(sa.Text()), server_default=sa.text("'{}'::text[]"), nullable=False),
        sa.CheckConstraint("diet IN ('veg', 'egg', 'nonveg', 'jain')", name=op.f('ck_user_profiles_diet')),
        sa.CheckConstraint('array_position(allergens, NULL) IS NULL', name=op.f('ck_user_profiles_no_null_allergens')),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_user_profiles_user_id_users'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('user_id', name=op.f('pk_user_profiles')),
    )
    op.create_table(
        'cart_items',
        sa.Column('cart_id', sa.Uuid(), nullable=False),
        sa.Column('dish_id', sa.String(length=5), nullable=False),
        sa.Column('quantity', sa.Integer(), nullable=False),
        sa.CheckConstraint('quantity > 0', name=op.f('ck_cart_items_quantity')),
        sa.ForeignKeyConstraint(['cart_id'], ['carts.id'], name=op.f('fk_cart_items_cart_id_carts'), ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['dish_id'], ['dishes.id'], name=op.f('fk_cart_items_dish_id_dishes'), ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('cart_id', 'dish_id', name=op.f('pk_cart_items')),
    )
    op.create_table(
        'orders',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('user_id', sa.Uuid(), nullable=False),
        sa.Column('cart_id', sa.Uuid(), nullable=False),
        sa.Column('status', sa.String(length=12), server_default='pending', nullable=False),
        sa.Column('total', sa.Numeric(), nullable=False),
        sa.Column('delivery_address', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("status IN ('pending', 'placed', 'cancelled', 'fulfilled')", name=op.f('ck_orders_status')),
        sa.CheckConstraint("total >= 0 AND total < 'Infinity'::numeric", name=op.f('ck_orders_total')),
        sa.ForeignKeyConstraint(['cart_id', 'user_id'], ['carts.id', 'carts.user_id'], name=op.f('fk_orders_cart_id_carts'), ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_orders_user_id_users'), ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_orders')),
        sa.UniqueConstraint('cart_id', name=op.f('uq_orders_cart_id')),
        sa.UniqueConstraint('id', 'user_id', name='uq_orders_id_user_id'),
    )
    op.create_index(op.f('ix_orders_user_id'), 'orders', ['user_id'], unique=False)
    op.create_table(
        'order_confirmations',
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('order_id', sa.Uuid(), nullable=False),
        sa.Column('user_id', sa.Uuid(), nullable=False),
        sa.Column('status', sa.String(length=12), server_default='pending', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('responded_at', sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("(status IN ('confirmed', 'declined')) = (responded_at IS NOT NULL)", name=op.f('ck_order_confirmations_response_timestamp')),
        sa.CheckConstraint("status IN ('pending', 'confirmed', 'declined', 'expired')", name=op.f('ck_order_confirmations_status')),
        sa.CheckConstraint('expires_at > created_at', name=op.f('ck_order_confirmations_expiry')),
        sa.ForeignKeyConstraint(['order_id', 'user_id'], ['orders.id', 'orders.user_id'], name=op.f('fk_order_confirmations_order_id_orders'), ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_order_confirmations')),
    )
    op.create_index(op.f('ix_order_confirmations_order_id'), 'order_confirmations', ['order_id'], unique=False)
    op.create_index('uq_confirmations_pending_order', 'order_confirmations', ['order_id'], unique=True, postgresql_where=sa.text("status = 'pending'"))
    op.create_table(
        'order_items',
        sa.Column('order_id', sa.Uuid(), nullable=False),
        sa.Column('dish_id', sa.String(length=5), nullable=False),
        sa.Column('dish_name', sa.Text(), nullable=False),
        sa.Column('quantity', sa.Integer(), nullable=False),
        sa.Column('unit_price', sa.Numeric(), nullable=False),
        sa.CheckConstraint("unit_price > 0 AND unit_price < 'Infinity'::numeric", name=op.f('ck_order_items_unit_price')),
        sa.CheckConstraint('quantity > 0', name=op.f('ck_order_items_quantity')),
        sa.ForeignKeyConstraint(['dish_id'], ['dishes.id'], name=op.f('fk_order_items_dish_id_dishes'), ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['order_id'], ['orders.id'], name=op.f('fk_order_items_order_id_orders'), ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('order_id', 'dish_id', name=op.f('pk_order_items')),
    )


def downgrade() -> None:
    op.drop_table('order_items')
    op.drop_index('uq_confirmations_pending_order', table_name='order_confirmations', postgresql_where=sa.text("status = 'pending'"))
    op.drop_index(op.f('ix_order_confirmations_order_id'), table_name='order_confirmations')
    op.drop_table('order_confirmations')
    op.drop_index(op.f('ix_orders_user_id'), table_name='orders')
    op.drop_table('orders')
    op.drop_table('cart_items')
    op.drop_table('user_profiles')
    op.drop_index('ix_dishes_restaurant_id_id', table_name='dishes')
    op.drop_table('dishes')
    op.drop_index('uq_carts_active_user', table_name='carts', postgresql_where=sa.text("status = 'active'"))
    op.drop_index(op.f('ix_carts_user_id'), table_name='carts')
    op.drop_table('carts')
    op.drop_index('uq_users_email_lower', table_name='users')
    op.drop_table('users')
    op.drop_index('ix_restaurants_cuisine_lower', table_name='restaurants')
    op.drop_index('ix_restaurants_city_lower', table_name='restaurants')
    op.drop_table('restaurants')
