"""Transactional operations for an authenticated account's active cart."""

from decimal import Decimal, localcontext
from typing import NoReturn
from uuid import UUID

from sqlalchemy import and_, delete, select, text, true, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from backend.models import Cart, CartItem, Dish, OrderConfirmation, Restaurant, UserProfile
from backend.schemas import MAX_CART_ITEM_QUANTITY, CartGuard, CartItemResponse, CartResponse, CartRestaurantResponse
from backend.services import ALLERGEN_ALIASES, CATALOG_ALLERGENS, CommerceError, dish_safety_conditions, profile_allergens


def active_cart_query(user_id: UUID):
    # Every modifying operation locks the same row before reading its items.
    return select(Cart).where(Cart.user_id == user_id, Cart.status == "active").with_for_update()


def get_or_create_cart(session: Session, user_id: UUID) -> Cart:
    query = active_cart_query(user_id)
    cart = session.scalar(query)
    if cart is not None:
        return cart
    session.execute(
        insert(Cart).values(user_id=user_id, status="active").on_conflict_do_nothing(
            index_elements=[Cart.user_id], index_where=text("status = 'active'"),
        )
    )
    return session.scalars(query).one()


def item_not_found() -> NoReturn:
    raise CommerceError(404, "cart_item_not_found", "Item not found in your active cart.")


def get_cart_item(session: Session, user_id: UUID, item_id: str) -> tuple[Cart, CartItem]:
    cart_id, dish_id = item_id.split(":", 1)
    cart = session.scalar(active_cart_query(user_id).where(Cart.id == UUID(cart_id)))
    if cart is None:
        item_not_found()
    item = session.get(CartItem, (cart.id, dish_id))
    if item is None:
        item_not_found()
    return cart, item


def profile_match(profile: UserProfile | None, guard: CartGuard | None = None):
    safety = dict(
        diet=guard.diet, excluded_allergens=tuple(guard.excluded_allergens),
    ) if guard else {}
    safety["require_allergen_data"] = True
    return and_(true(), *dish_safety_conditions(profile, **safety)).label("matches_profile")


def require_addable_dish(
    session: Session, cart: Cart, dish_id: str, *, restaurant_id: str | None = None,
    guard: CartGuard | None = None,
) -> None:
    profile = session.get(UserProfile, cart.user_id, with_for_update={"read": True})
    diet_match = and_(true(), *dish_safety_conditions(profile, diet=guard.diet if guard else None,
                                                     check_allergens=False)).label("diet_match")
    query = (
        select(Dish.restaurant_id, Restaurant.is_open, Dish.allergens, diet_match)
        .join(Restaurant, Dish.restaurant_id == Restaurant.id)
        .where(Dish.id == dish_id)
        .with_for_update(read=True, of=(Dish, Restaurant))
    )
    result = session.execute(query).one_or_none()
    if result is None:
        raise CommerceError(404, "dish_not_found", "Dish not found.")
    if restaurant_id is not None and result.restaurant_id != restaurant_id:
        raise CommerceError(409, "dish_restaurant_mismatch", "This dish does not belong to the requested restaurant.")
    if not result.is_open:
        raise CommerceError(409, "restaurant_closed", "This restaurant is currently closed.")
    exclusions = profile_allergens(profile) | set(guard.excluded_allergens if guard else [])
    canonical = {ALLERGEN_ALIASES.get(label, label) for label in exclusions}
    recorded = {ALLERGEN_ALIASES.get(label, label) for label in result.allergens}
    if conflict := canonical & recorded:
        raise CommerceError(409, "dish_restricted", "This dish lists an allergen you exclude.",
                            details={"allergens": sorted(conflict)})
    if not result.diet_match:
        raise CommerceError(409, "dish_restricted", "This dish does not meet your dietary restrictions.")
    if exclusions and (not recorded or canonical - CATALOG_ALLERGENS):
        raise CommerceError(409, "allergen_unverified", "The catalog cannot verify your allergen exclusions for this dish. It was not added.")

    current = set(session.scalars(
        select(Dish.restaurant_id).join(CartItem, CartItem.dish_id == Dish.id)
        .where(CartItem.cart_id == cart.id).distinct()
    ))
    if current - {result.restaurant_id}:
        raise CommerceError(
            409, "cart_restaurant_conflict", "Your cart already contains items from another restaurant.",
            details={"current_restaurant_ids": sorted(current), "requested_restaurant_id": result.restaurant_id},
        )


def cart_response(
    session: Session, cart: Cart, *, lock_catalog: bool = False, guard: CartGuard | None = None,
) -> CartResponse:
    profile = session.get(UserProfile, cart.user_id)
    query = (
        select(CartItem, Dish, Restaurant, profile_match(profile, guard))
        .join(Dish, CartItem.dish_id == Dish.id)
        .join(Restaurant, Dish.restaurant_id == Restaurant.id)
        .where(CartItem.cart_id == cart.id)
        .order_by(CartItem.dish_id)
    )
    if lock_catalog:
        query = query.with_for_update(read=True, of=(Dish, Restaurant))
    rows = session.execute(query).all()
    quantity = sum(item.quantity for item, _, _, _ in rows)
    integer_digits = max((dish.price.adjusted() + 1 for _, dish, _, _ in rows), default=1)
    fractional_digits = max((-dish.price.as_tuple().exponent for _, dish, _, _ in rows), default=0)
    restaurants = {}
    items = []
    with localcontext() as context:
        # Allow enough precision to sum mixed-scale database NUMERIC values exactly.
        context.prec = max(context.prec, max(1, integer_digits) + max(0, fractional_digits) + len(str(quantity)))
        for item, dish, restaurant, matches_profile in rows:
            restaurants[restaurant.id] = CartRestaurantResponse.model_validate(restaurant)
            items.append(CartItemResponse(
                item_id=f"{cart.id}:{dish.id}", dish_id=dish.id, restaurant_id=restaurant.id, name=dish.name,
                quantity=item.quantity, unit_price=dish.price, item_total=dish.price * item.quantity,
                is_available=restaurant.is_open, matches_profile=matches_profile, allergen_data_available=bool(dish.allergens),
            ))
        subtotal = sum((item.item_total for item in items), Decimal(0))
    return CartResponse(
        cart_id=cart.id, restaurants=[restaurants[key] for key in sorted(restaurants)], items=items,
        item_count=quantity, subtotal=subtotal, estimated_total=subtotal,
    )


def invalidate_cart_confirmations(session: Session, cart_id: UUID) -> None:
    session.execute(
        update(OrderConfirmation)
        .where(OrderConfirmation.cart_id == cart_id, OrderConfirmation.status == "pending")
        .values(status="invalidated")
    )


def effective_budget(profile: UserProfile | None, guard: CartGuard | None) -> Decimal | None:
    return min((value for value in (profile.default_budget if profile else None, guard.max_subtotal if guard else None)
                if value is not None), default=None)


def finish_cart(
    session: Session, cart: Cart, *, changed: bool = False, guard: CartGuard | None = None, enforce_budget: bool = False,
) -> CartResponse:
    # Authentication has already started the session transaction. A domain error
    # leaves it uncommitted, and closing the request session rolls it back.
    session.flush()
    if changed:
        invalidate_cart_confirmations(session, cart.id)
    profile = session.get(UserProfile, cart.user_id, with_for_update={"read": True}) if enforce_budget else None
    cap = effective_budget(profile, guard)
    response = cart_response(session, cart, lock_catalog=cap is not None, guard=guard)
    if cap is not None and response.subtotal > cap:
        raise CommerceError(409, "budget_exceeded", "This change would exceed your cart budget.")
    session.commit()
    return response


def view_cart(session: Session, user_id: UUID) -> CartResponse:
    return finish_cart(session, get_or_create_cart(session, user_id))


def add_cart_item(
    session: Session, user_id: UUID, dish_id: str, quantity: int, *, restaurant_id: str | None = None,
    guard: CartGuard | None = None, replace_dish_id: str | None = None, require_existing: bool = False,
) -> CartResponse:
    cart = get_or_create_cart(session, user_id)
    if replace_dish_id is not None:
        replaced = session.get(CartItem, (cart.id, replace_dish_id))
        if replaced is None:
            item_not_found()
        session.delete(replaced)
        session.flush()
    require_addable_dish(session, cart, dish_id, restaurant_id=restaurant_id, guard=guard)
    item = session.get(CartItem, (cart.id, dish_id))
    if item is None:
        if require_existing:
            item_not_found()
        session.add(CartItem(cart_id=cart.id, dish_id=dish_id, quantity=quantity))
    else:
        total = item.quantity + quantity
        if total > MAX_CART_ITEM_QUANTITY:
            raise CommerceError(422, "cart_quantity_limit", "The combined item quantity exceeds the allowed maximum.")
        item.quantity = total
    return finish_cart(session, cart, changed=True, guard=guard, enforce_budget=True)


def update_cart_item(
    session: Session, user_id: UUID, item_id: str, quantity: int, *,
    guard: CartGuard | None = None, restaurant_id: str | None = None,
) -> CartResponse:
    cart, item = get_cart_item(session, user_id, item_id)
    changed = quantity != item.quantity
    increasing = quantity > item.quantity
    if increasing:
        require_addable_dish(session, cart, item.dish_id, restaurant_id=restaurant_id, guard=guard)
    item.quantity = quantity
    return finish_cart(session, cart, changed=changed, guard=guard if increasing else None, enforce_budget=increasing)


def remove_cart_item(session: Session, user_id: UUID, item_id: str) -> CartResponse:
    cart, item = get_cart_item(session, user_id, item_id)
    session.delete(item)
    return finish_cart(session, cart, changed=True)


def clear_cart(session: Session, user_id: UUID) -> CartResponse:
    cart = get_or_create_cart(session, user_id)
    result = session.execute(delete(CartItem).where(CartItem.cart_id == cart.id))
    return finish_cart(session, cart, changed=result.rowcount > 0)
