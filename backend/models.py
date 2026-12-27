"""Database schema for the catalog and future commerce workflows."""

from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger, CheckConstraint, Computed, DateTime, ForeignKey, ForeignKeyConstraint, Identity, Index,
    MetaData, Numeric, SmallInteger, String, Text, UniqueConstraint, Uuid, func, text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention={
        "ix": "ix_%(table_name)s_%(column_0_name)s",
        "uq": "uq_%(table_name)s_%(column_0_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s",
        "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
        "pk": "pk_%(table_name)s",
    })


class Restaurant(Base):
    __tablename__ = "restaurants"
    __table_args__ = (
        CheckConstraint("id ~ '^R[0-9]{3}$'", name="id_format"),
        CheckConstraint("lat BETWEEN -90 AND 90", name="latitude"),
        CheckConstraint("lng BETWEEN -180 AND 180", name="longitude"),
        CheckConstraint("rating BETWEEN 0 AND 5", name="rating"),
        CheckConstraint("price_band BETWEEN 1 AND 4", name="price_band"),
        CheckConstraint(
            "open_hours ~ '^([01][0-9]|2[0-3]):[0-5][0-9]-([01][0-9]|2[0-3]):[0-5][0-9]$'",
            name="opening_hours_format",
        ),
        Index("ix_restaurants_city_lower", func.lower(text("city"))),
        Index("ix_restaurants_cuisine_lower", func.lower(text("cuisine"))),
    )

    id: Mapped[str] = mapped_column(String(4), primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    city: Mapped[str] = mapped_column(Text)
    cuisine: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text)
    lat: Mapped[Decimal] = mapped_column(Numeric())
    lng: Mapped[Decimal] = mapped_column(Numeric())
    rating: Mapped[Decimal] = mapped_column(Numeric())
    open_hours: Mapped[str] = mapped_column(String(11))
    is_open: Mapped[bool]
    price_band: Mapped[int] = mapped_column(SmallInteger)


class Dish(Base):
    __tablename__ = "dishes"
    __table_args__ = (
        CheckConstraint("id ~ '^D[0-9]{4}$'", name="id_format"),
        CheckConstraint("veg_type IN ('veg', 'egg', 'nonveg')", name="veg_type"),
        CheckConstraint("NOT jain_friendly OR veg_type = 'veg'", name="jain_requires_veg"),
        CheckConstraint("spice_level BETWEEN 0 AND 5", name="spice_level"),
        CheckConstraint("array_position(allergens, NULL) IS NULL", name="no_null_allergens"),
        CheckConstraint("price > 0 AND price < 'Infinity'::numeric", name="price"),
        CheckConstraint("prep_minutes > 0", name="prep_minutes"),
        CheckConstraint("rating BETWEEN 0 AND 5", name="rating"),
        Index("ix_dishes_restaurant_id_id", "restaurant_id", "id"),
    )

    id: Mapped[str] = mapped_column(String(5), primary_key=True)
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id", ondelete="RESTRICT"))
    name: Mapped[str] = mapped_column(Text)
    veg_type: Mapped[str] = mapped_column(String(6))
    jain_friendly: Mapped[bool]
    spice_level: Mapped[int] = mapped_column(SmallInteger)
    allergens: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'::text[]"))
    price: Mapped[Decimal] = mapped_column(Numeric())
    prep_minutes: Mapped[int]
    rating: Mapped[Decimal] = mapped_column(Numeric())


class User(Base):
    __tablename__ = "users"
    __table_args__ = (Index("uq_users_email_lower", func.lower(text("email")), unique=True),)

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    email: Mapped[str] = mapped_column(String(254))
    password_hash: Mapped[str | None] = mapped_column(Text, deferred=True)
    is_active: Mapped[bool] = mapped_column(server_default=text("true"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class UserProfile(Base):
    __tablename__ = "user_profiles"
    __table_args__ = (
        CheckConstraint("diet IN ('veg', 'egg', 'nonveg', 'jain', 'vegan')", name="diet"),
        CheckConstraint("gender IN ('male', 'female', 'non_binary', 'prefer_not_to_say', 'other')", name="gender"),
        CheckConstraint("spice_preference IN ('mild', 'spicy')", name="spice_preference"),
        CheckConstraint("allergy_information_status IN ('not_provided', 'no_known', 'reported') AND "
                        "(allergy_information_status = 'reported') = (cardinality(allergens) + cardinality(other_allergies) > 0)",
                        name="allergy_information_status"),
        CheckConstraint("array_position(allergens, NULL) IS NULL", name="no_null_allergens"),
        CheckConstraint(
            "default_budget > 0 AND default_budget <= 9999999999.99 "
            "AND default_budget = round(default_budget, 2)", name="default_budget",
        ),
        CheckConstraint("latitude BETWEEN -90 AND 90", name="latitude"),
        CheckConstraint("longitude BETWEEN -180 AND 180", name="longitude"),
        CheckConstraint("(latitude IS NULL) = (longitude IS NULL)", name="coordinate_pair"),
    )

    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    display_name: Mapped[str | None] = mapped_column(Text)
    first_name: Mapped[str | None] = mapped_column(String(49))
    last_name: Mapped[str | None] = mapped_column(String(49))
    gender: Mapped[str | None] = mapped_column(String(17))
    allergy_information_status: Mapped[str] = mapped_column(String(12), server_default="not_provided")
    other_allergies: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'::text[]"))
    preferred_cuisines: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'::text[]"))
    preferred_food_categories: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'::text[]"))
    spice_preference: Mapped[str | None] = mapped_column(String(5))
    use_order_history: Mapped[bool] = mapped_column(server_default=text("true"))
    order_memory_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    city: Mapped[str | None] = mapped_column(Text)
    diet: Mapped[str | None] = mapped_column(String(6))
    allergens: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'::text[]"))
    delivery_address: Mapped[str | None] = mapped_column(Text)
    default_budget: Mapped[Decimal | None] = mapped_column(Numeric())
    latitude: Mapped[Decimal | None] = mapped_column(Numeric())
    longitude: Mapped[Decimal | None] = mapped_column(Numeric())


class Cart(Base):
    __tablename__ = "carts"
    __table_args__ = (
        UniqueConstraint("id", "user_id", name="uq_carts_id_user_id"),
        CheckConstraint("status IN ('active', 'converted', 'abandoned')", name="status"),
        Index("uq_carts_active_user", "user_id", unique=True, postgresql_where=text("status = 'active'")),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), index=True)
    status: Mapped[str] = mapped_column(String(12), server_default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CartItem(Base):
    __tablename__ = "cart_items"
    __table_args__ = (CheckConstraint("quantity > 0", name="quantity"),)

    cart_id: Mapped[UUID] = mapped_column(ForeignKey("carts.id", ondelete="CASCADE"), primary_key=True)
    dish_id: Mapped[str] = mapped_column(ForeignKey("dishes.id", ondelete="RESTRICT"), primary_key=True)
    quantity: Mapped[int]


ORDER_STATES = "('pending', 'placed', 'accepted', 'preparing', 'packing', 'ready_for_pickup', 'picked_up', 'out_for_delivery', 'nearing_destination', 'reaching_soon', 'delivered', 'rejected', 'cancelled', 'delivery_failed')"
ADMIN_ORDER_TRANSITIONS = (
    ('placed', 'rejected'), ('accepted', 'rejected'), ('preparing', 'packing'),
    ('preparing', 'ready_for_pickup'), ('preparing', 'picked_up'), ('packing', 'ready_for_pickup'),
    ('packing', 'picked_up'), ('packing', 'out_for_delivery'), ('ready_for_pickup', 'picked_up'),
    ('ready_for_pickup', 'out_for_delivery'), ('picked_up', 'out_for_delivery'), ('picked_up', 'nearing_destination'),
    ('picked_up', 'reaching_soon'), ('picked_up', 'delivered'), ('out_for_delivery', 'nearing_destination'),
    ('out_for_delivery', 'reaching_soon'), ('nearing_destination', 'reaching_soon'), ('nearing_destination', 'delivered'),
    ('reaching_soon', 'delivered'), ('picked_up', 'delivery_failed'), ('out_for_delivery', 'delivery_failed'),
    ('nearing_destination', 'delivery_failed'), ('reaching_soon', 'delivery_failed'),
)


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (
        UniqueConstraint("id", "user_id", name="uq_orders_id_user_id"),
        ForeignKeyConstraint(["cart_id", "user_id"], ["carts.id", "carts.user_id"], ondelete="RESTRICT"),
        CheckConstraint(f"status IN {ORDER_STATES}", name="status"),
        CheckConstraint("total >= 0 AND total < 'Infinity'::numeric", name="total"),
        CheckConstraint("subtotal >= 0 AND subtotal < 'Infinity'::numeric", name="subtotal"),
        Index("ix_orders_user_created_id", "user_id", "created_at", "id"),
        Index("ix_orders_status_updated", "status", "status_updated_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), index=True)
    cart_id: Mapped[UUID] = mapped_column(Uuid, unique=True)
    restaurant_id: Mapped[str | None] = mapped_column(ForeignKey("restaurants.id", ondelete="RESTRICT"))
    status: Mapped[str] = mapped_column(String(20), server_default="pending")
    total: Mapped[Decimal] = mapped_column(Numeric())
    subtotal: Mapped[Decimal | None] = mapped_column(Numeric())
    delivery_address: Mapped[str] = mapped_column(Text)
    delivery_eta_minutes: Mapped[int | None]
    estimated_preparation_minutes: Mapped[int | None]
    estimated_packing_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    estimated_arrival_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    estimates_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    status_updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OrderStatusHistory(Base):
    __tablename__ = "order_status_history"
    __table_args__ = (
        UniqueConstraint("order_id", "new_status", name="uq_order_status_history_order_status"),
        CheckConstraint(f"new_status IN {ORDER_STATES}", name="new_status"),
        CheckConstraint(
            "(previous_status IS NULL AND (source = 'migration' OR (source = 'placement' AND new_status = 'placed'))) "
            "OR (previous_status IS NOT NULL AND ("
            "  (source IN ('simulator', 'administrative') AND (previous_status, new_status) IN ("
            "    ('placed', 'accepted'), ('accepted', 'preparing'), ('preparing', 'out_for_delivery'), "
            "    ('out_for_delivery', 'delivered'))) "
            f"  OR (source = 'administrative' AND (previous_status, new_status) IN {ADMIN_ORDER_TRANSITIONS!r}) "
            "  OR (source IN ('cancellation', 'administrative') AND previous_status IN ('placed', 'accepted') "
            "      AND new_status = 'cancelled'))) ",
            name="transition",
        ),
        CheckConstraint(
            "CASE WHEN previous_status IS NOT NULL AND new_status = 'cancelled' "
            "THEN reason IS NOT NULL AND char_length(btrim(reason)) BETWEEN 1 AND 500 ELSE reason IS NULL END",
            name="reason",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    order_id: Mapped[UUID] = mapped_column(ForeignKey("orders.id", ondelete="RESTRICT"))
    previous_status: Mapped[str | None] = mapped_column(String(20))
    new_status: Mapped[str] = mapped_column(String(20))
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str | None] = mapped_column(Text)


class OrderItem(Base):
    __tablename__ = "order_items"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="quantity"),
        CheckConstraint("unit_price > 0 AND unit_price < 'Infinity'::numeric", name="unit_price"),
    )

    order_id: Mapped[UUID] = mapped_column(ForeignKey("orders.id", ondelete="RESTRICT"), primary_key=True)
    dish_id: Mapped[str] = mapped_column(ForeignKey("dishes.id", ondelete="RESTRICT"), primary_key=True)
    dish_name: Mapped[str] = mapped_column(Text)
    quantity: Mapped[int]
    unit_price: Mapped[Decimal] = mapped_column(Numeric())
    item_total: Mapped[Decimal] = mapped_column(Numeric(), Computed("quantity * unit_price", persisted=True))


class OrderConfirmation(Base):
    __tablename__ = "order_confirmations"
    __table_args__ = (
        ForeignKeyConstraint(["order_id", "user_id"], ["orders.id", "orders.user_id"], ondelete="RESTRICT"),
        ForeignKeyConstraint(["cart_id", "user_id"], ["carts.id", "carts.user_id"], ondelete="RESTRICT"),
        CheckConstraint("status IN ('pending', 'confirmed', 'declined', 'expired', 'invalidated')", name="status"),
        CheckConstraint("cart_id IS NOT NULL OR order_id IS NOT NULL", name="origin"),
        CheckConstraint("(cart_id IS NULL) = (snapshot IS NULL)", name="cart_snapshot"),
        CheckConstraint("status <> 'confirmed' OR order_id IS NOT NULL", name="confirmed_order"),
        CheckConstraint(
            "mcp_approved_at IS NULL OR "
            "(cart_id IS NOT NULL AND mcp_approved_at >= created_at AND mcp_approved_at < expires_at)",
            name="mcp_approval_time",
        ),
        CheckConstraint("expires_at > created_at", name="expiry"),
        CheckConstraint(
            "(status IN ('confirmed', 'declined')) = (responded_at IS NOT NULL)", name="response_timestamp",
        ),
        Index("uq_confirmations_pending_order", "order_id", unique=True, postgresql_where=text("status = 'pending'")),
        Index(
            "uq_confirmations_pending_cart", "cart_id", unique=True,
            postgresql_where=text("status = 'pending' AND cart_id IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    order_id: Mapped[UUID | None] = mapped_column(Uuid, index=True)
    user_id: Mapped[UUID] = mapped_column(Uuid)
    cart_id: Mapped[UUID | None] = mapped_column(Uuid)
    snapshot: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    status: Mapped[str] = mapped_column(String(12), server_default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    mcp_approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class GenieConversation(Base):
    __tablename__ = "genie_conversations"
    __table_args__ = (Index("ix_genie_conversations_user_updated", "user_id", "updated_at", "id"),)

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    messages: Mapped[list] = mapped_column(JSONB, default=list)
    state: Mapped[dict] = mapped_column(JSONB, default=dict)
    lease_id: Mapped[UUID | None] = mapped_column(Uuid)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
