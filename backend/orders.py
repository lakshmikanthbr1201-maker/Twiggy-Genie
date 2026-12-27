"""Preview and explicitly place orders against a locked, authenticated cart."""

from datetime import datetime, timedelta
from uuid import UUID

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from backend.cart import active_cart_query, cart_response, effective_budget, invalidate_cart_confirmations
from backend.delivery import dish_eta_minutes
from backend.models import Cart, CartItem, Dish, Order, OrderConfirmation, OrderItem, OrderStatusHistory, Restaurant, UserProfile
from backend.schemas import (
    Address, CartGuard, OrderApprovalResponse, OrderLineResponse, OrderPlacedResponse, OrderPreviewResponse, OrderSummary,
)
from backend.services import CommerceError


address_validator = TypeAdapter(Address)


def build_order_summary(session: Session, cart: Cart, *, guard: CartGuard | None = None) -> OrderSummary:
    item_count = session.execute(
        select(func.count()).select_from(CartItem).where(CartItem.cart_id == cart.id)
    ).scalar_one()
    if item_count == 0:
        raise CommerceError(409, "cart_empty", "Add at least one dish before previewing an order.")
    if session.scalar(select(Order.id).where(Order.cart_id == cart.id)) is not None:
        raise CommerceError(409, "cart_already_ordered", "This cart is already linked to an order.")

    profile = session.get(UserProfile, cart.user_id, with_for_update={"read": True})
    try:
        address = address_validator.validate_python(profile.delivery_address if profile is not None else None)
    except ValidationError:
        raise CommerceError(409, "delivery_address_required", "Set a valid delivery address in your profile.") from None

    view = cart_response(session, cart, lock_catalog=True, guard=guard)
    if len(view.items) != item_count:
        raise CommerceError(409, "dish_unavailable", "At least one dish in your cart is no longer available.")
    if len(view.restaurants) != 1:
        raise CommerceError(409, "cart_restaurant_conflict", "Your cart must contain dishes from one restaurant.")
    restaurant = view.restaurants[0]
    if not restaurant.is_open:
        raise CommerceError(409, "restaurant_closed", "This restaurant is currently closed.")
    if guard and guard.require_delivery_city_match and profile.city:
        city = profile.city.casefold()
        if city in {"bangalore", "banglore"}:
            city = "bengaluru"
        if city != restaurant.city.casefold():
            raise CommerceError(409, "delivery_city_mismatch", "This restaurant is outside your delivery city.")
    restricted = [item.dish_id for item in view.items if not item.matches_profile]
    if restricted:
        raise CommerceError(
            409, "dish_restricted", "Some dishes in your cart do not meet your dietary or allergen restrictions.",
            details={"dish_ids": restricted},
        )
    cap = effective_budget(profile, guard)
    if cap is not None and view.subtotal > cap:
        raise CommerceError(409, "budget_exceeded", "The cart exceeds your order budget.")
    eta = session.scalar(select(func.max(dish_eta_minutes(profile))).select_from(CartItem)
                         .join(Dish, Dish.id == CartItem.dish_id).join(Restaurant, Restaurant.id == Dish.restaurant_id)
                         .where(CartItem.cart_id == cart.id)) if profile and profile.latitude is not None else None
    return OrderSummary(
        cart_id=cart.id,
        restaurant=restaurant,
        delivery_address=address,
        items=[OrderLineResponse.model_validate(item, from_attributes=True) for item in view.items],
        subtotal=view.subtotal,
        total_payable=view.subtotal,
        delivery_eta_minutes=eta,
    )


def database_time(session: Session) -> datetime:
    # Transaction timestamps can precede time spent waiting for a cart lock.
    return session.execute(select(func.clock_timestamp())).scalar_one()


def preview_order(
    session: Session, user_id: UUID, ttl_seconds: int, *, guard: CartGuard | None = None,
) -> OrderPreviewResponse:
    cart = session.scalar(active_cart_query(user_id))
    if cart is None:
        raise CommerceError(409, "cart_empty", "Add at least one dish before previewing an order.")
    summary = build_order_summary(session, cart, guard=guard)
    invalidate_cart_confirmations(session, cart.id)
    now = database_time(session)
    snapshot = summary.model_dump(mode="json")
    if guard:
        snapshot["cart_guard"] = guard.model_dump(mode="json")
    confirmation = OrderConfirmation(
        user_id=user_id, cart_id=cart.id, status="pending", snapshot=snapshot,
        created_at=now, expires_at=now + timedelta(seconds=ttl_seconds),
    )
    session.add(confirmation)
    session.flush()
    response = OrderPreviewResponse(
        **summary.model_dump(), confirmation_id=confirmation.id, expires_at=confirmation.expires_at,
    )
    session.commit()
    return response


def lock_confirmation(session: Session, user_id: UUID, confirmation_id: UUID) -> tuple[Cart, OrderConfirmation]:
    lookup = select(OrderConfirmation).where(
        OrderConfirmation.id == confirmation_id, OrderConfirmation.user_id == user_id,
    )
    cart_id = session.scalar(lookup.with_only_columns(OrderConfirmation.cart_id))
    if cart_id is None:
        raise CommerceError(404, "confirmation_not_found", "Order confirmation not found.")
    # Use the same lock order as cart mutations, even when the cart was converted.
    cart = session.scalar(select(Cart).where(Cart.id == cart_id, Cart.user_id == user_id).with_for_update())
    confirmation = session.scalar(lookup.with_for_update())
    if cart is None or confirmation is None:
        raise CommerceError(404, "confirmation_not_found", "Order confirmation not found.")
    return cart, confirmation


def require_pending_confirmation(session: Session, confirmation: OrderConfirmation, now: datetime) -> None:
    status = confirmation.status
    if status == "confirmed":
        raise CommerceError(409, "confirmation_used", "This confirmation has already been used.")
    if status == "pending" and confirmation.expires_at <= now:
        status = "expired"
        confirmation.status = "expired"
        session.commit()
    if status == "expired":
        raise CommerceError(409, "confirmation_expired", "This confirmation expired. Request a new preview.")
    if status != "pending":
        raise CommerceError(409, "confirmation_invalidated", "This confirmation is no longer valid. Request a new preview.")


def validate_preview(confirmation: OrderConfirmation, current: OrderSummary) -> OrderSummary:
    try:
        stored = OrderSummary.model_validate(confirmation.snapshot)
    except ValidationError:
        raise CommerceError(409, "confirmation_invalidated", "Request a new preview for this cart.") from None
    old_contents = [(item.dish_id, item.quantity) for item in stored.items]
    new_contents = [(item.dish_id, item.quantity) for item in current.items]
    if old_contents != new_contents or stored.cart_id != current.cart_id or stored.restaurant.id != current.restaurant.id:
        raise CommerceError(409, "cart_changed", "The cart changed after preview. Request a new preview.")
    if [item.unit_price for item in stored.items] != [item.unit_price for item in current.items]:
        raise CommerceError(409, "price_changed", "At least one dish price changed. Request a new preview.")
    if stored.delivery_address != current.delivery_address:
        raise CommerceError(409, "delivery_address_changed", "Your delivery address changed. Request a new preview.")
    if stored.model_copy(update={"delivery_eta_minutes": current.delivery_eta_minutes}) != current:
        raise CommerceError(409, "preview_changed", "The order summary changed. Request a new preview.")
    return stored.model_copy(update={"delivery_eta_minutes": current.delivery_eta_minutes})


def approve_mcp_order(session: Session, user_id: UUID, confirmation_id: UUID) -> OrderApprovalResponse:
    cart, confirmation = lock_confirmation(session, user_id, confirmation_id)
    now = database_time(session)
    require_pending_confirmation(session, confirmation, now)
    if cart.status != "active":
        raise CommerceError(409, "cart_changed", "The cart is no longer active. Request a new preview.")
    validate_preview(confirmation, build_order_summary(session, cart, guard=confirmation_guard(confirmation)))
    if confirmation.mcp_approved_at is None:
        confirmation.mcp_approved_at = now
    response = OrderApprovalResponse(
        confirmation_id=confirmation.id, approved_at=confirmation.mcp_approved_at, expires_at=confirmation.expires_at,
    )
    session.commit()
    return response


def confirmation_guard(confirmation: OrderConfirmation) -> CartGuard | None:
    try:
        guard_data = (confirmation.snapshot or {}).get("cart_guard")
        return CartGuard.model_validate(guard_data) if guard_data is not None else None
    except ValidationError:
        raise CommerceError(409, "confirmation_invalidated", "Request a new preview for this cart.") from None


def committed_receipt(session: Session, user_id: UUID, confirmation_id: UUID) -> OrderPlacedResponse:
    record = session.execute(select(OrderConfirmation, Order).join(
        Order, (Order.id == OrderConfirmation.order_id) & (Order.user_id == OrderConfirmation.user_id),
    ).where(OrderConfirmation.id == confirmation_id, OrderConfirmation.user_id == user_id,
            OrderConfirmation.status == "confirmed")).one_or_none()
    if record is None:
        raise CommerceError(404, "receipt_not_found", "No completed order exists for that confirmation.")
    confirmation, order = record
    summary = OrderSummary.model_validate(confirmation.snapshot).model_copy(update={"delivery_eta_minutes": order.delivery_eta_minutes})
    return OrderPlacedResponse(order_id=order.id, summary=summary,
                               created_at=order.created_at)


def place_order(
    session: Session, user_id: UUID, confirmation_id: UUID, *, require_mcp_approval: bool = False,
) -> OrderPlacedResponse:
    cart, confirmation = lock_confirmation(session, user_id, confirmation_id)
    require_pending_confirmation(session, confirmation, database_time(session))
    if require_mcp_approval and confirmation.mcp_approved_at is None:
        raise CommerceError(409, "order_approval_required", "The account owner must approve this quote before MCP placement.")
    try:
        if cart.status != "active":
            raise CommerceError(409, "cart_changed", "The cart is no longer active. Request a new preview.")
        guard = confirmation_guard(confirmation)
        summary = validate_preview(confirmation, build_order_summary(session, cart, guard=guard))
    except CommerceError:
        # Retire a rejected quote before any order writes. A later reversal of
        # the catalog or profile change must not make the old quote usable.
        confirmation.status = "invalidated"
        session.commit()
        raise

    now = database_time(session)
    require_pending_confirmation(session, confirmation, now)
    prep_minutes = session.scalar(select(func.max(Dish.prep_minutes)).where(Dish.id.in_([item.dish_id for item in summary.items])))
    order = Order(
        user_id=user_id, cart_id=cart.id, restaurant_id=summary.restaurant.id, status="placed",
        subtotal=summary.subtotal, total=summary.total_payable, delivery_address=summary.delivery_address,
        created_at=now, status_updated_at=now, delivery_eta_minutes=summary.delivery_eta_minutes,
        estimated_preparation_minutes=prep_minutes,
    )
    session.add(order)
    session.flush()
    session.add_all([
        OrderItem(
            order_id=order.id, dish_id=item.dish_id, dish_name=item.name,
            quantity=item.quantity, unit_price=item.unit_price,
        )
        for item in summary.items
    ])
    session.add(OrderStatusHistory(order_id=order.id, new_status="placed", changed_at=now, source="placement"))
    session.flush()
    confirmation.order_id = order.id
    confirmation.status = "confirmed"
    confirmation.responded_at = now
    cart.status = "converted"
    session.execute(delete(CartItem).where(CartItem.cart_id == cart.id))
    response = OrderPlacedResponse(order_id=order.id, summary=summary, created_at=now)
    session.commit()
    return response
