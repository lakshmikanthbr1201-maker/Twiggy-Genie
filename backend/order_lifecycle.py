"""Order status transitions and owner-scoped order history."""

from collections import defaultdict
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.models import ADMIN_ORDER_TRANSITIONS, Order, OrderConfirmation, OrderItem, OrderStatusHistory, Restaurant
from backend.orders import database_time
from backend.schemas import (
    CartRestaurantResponse, OrderDetailsResponse, OrderHistoryFilters, OrderLineResponse, OrderStatus,
    OrderStatusEventResponse, OrderTransitionSource,
)
from backend.services import CommerceError


NEXT_STATUS: dict[str, OrderStatus] = {
    "placed": "accepted",
    "accepted": "preparing",
    "preparing": "out_for_delivery",
    "out_for_delivery": "delivered",
}
CANCELLABLE_STATUSES = {"placed", "accepted"}
TERMINAL_STATUSES = {"delivered", "cancelled", "rejected", "delivery_failed"}


def record_transition(
    session: Session, order: Order, new_status: OrderStatus, *,
    source: OrderTransitionSource, changed_at: datetime, reason: str | None = None,
) -> None:
    """Update an order whose row is locked and append its audit event."""
    previous_status = order.status
    if new_status == "cancelled":
        allowed = previous_status in CANCELLABLE_STATUSES and source in {"cancellation", "administrative"}
        reason = reason.strip() if reason is not None else None
        if allowed and not (reason and len(reason) <= 500):
            raise CommerceError(422, "invalid_cancellation_reason", "Provide a cancellation reason of 1–500 characters.")
    else:
        allowed = NEXT_STATUS.get(previous_status) == new_status and source in {"simulator", "administrative"}
        if source == "administrative":
            allowed = allowed or (previous_status, new_status) in ADMIN_ORDER_TRANSITIONS
    if not allowed or (new_status != "cancelled" and reason is not None):
        raise CommerceError(409, "invalid_order_transition", "This order status transition is not allowed.")

    changed_at = max(changed_at, order.status_updated_at)
    if new_status == "reaching_soon" and (order.estimated_arrival_at is None or order.estimated_arrival_at <= changed_at):
        raise CommerceError(422, "arrival_estimate_required", "Record a current arrival estimate before marking reaching soon.")
    order.status = new_status
    order.status_updated_at = changed_at
    session.add(OrderStatusHistory(
        order_id=order.id, previous_status=previous_status, new_status=new_status,
        changed_at=changed_at, source=source, reason=reason,
    ))


def order_records_query(user_id: UUID, *, write: bool = False):
    # Hold the status stable while the item and event collections are loaded.
    return (
        select(Order, Restaurant).outerjoin(Restaurant, Order.restaurant_id == Restaurant.id)
        .where(Order.user_id == user_id)
        .with_for_update(read=not write, of=Order)
    )


def order_details(session: Session, records) -> list[OrderDetailsResponse]:
    if not records:
        return []
    ids = [order.id for order, _ in records]
    items = defaultdict(list)
    legacy_subtotals = {}
    subtotal_query = func.sum(OrderItem.item_total).over(partition_by=OrderItem.order_id)
    lines = select(OrderItem, subtotal_query).where(OrderItem.order_id.in_(ids)).order_by(OrderItem.dish_id)
    for item, subtotal in session.execute(lines):
        items[item.order_id].append(OrderLineResponse(
            dish_id=item.dish_id, name=item.dish_name, quantity=item.quantity,
            unit_price=item.unit_price, item_total=item.item_total,
        ))
        legacy_subtotals[item.order_id] = subtotal

    history = defaultdict(list)
    events = select(OrderStatusHistory).where(OrderStatusHistory.order_id.in_(ids)).order_by(OrderStatusHistory.id)
    for event in session.scalars(events):
        history[event.order_id].append(OrderStatusEventResponse.model_validate(event))

    confirmations = dict(session.execute(select(OrderConfirmation.order_id, func.max(OrderConfirmation.responded_at)).where(
        OrderConfirmation.order_id.in_(ids), OrderConfirmation.status == "confirmed",
    ).group_by(OrderConfirmation.order_id)).all())

    def arrival_estimate(order):
        if order.estimated_arrival_at is not None:
            return order.estimated_arrival_at, "operator_update"
        if order.delivery_eta_minutes is not None and order.delivery_eta_minutes > 0:
            return order.created_at + timedelta(minutes=order.delivery_eta_minutes), "checkout_estimate"
        return None, None

    return [
        OrderDetailsResponse(
            order_id=order.id, cart_id=order.cart_id, status=order.status,
            created_at=order.created_at, status_updated_at=order.status_updated_at,
            restaurant=CartRestaurantResponse.model_validate(restaurant) if restaurant is not None else None,
            delivery_address=order.delivery_address, items=items[order.id],
            subtotal=order.subtotal if order.subtotal is not None else legacy_subtotals.get(order.id),
            total_payable=order.total, status_history=history[order.id], delivery_eta_minutes=order.delivery_eta_minutes,
            confirmed_at=confirmations.get(order.id), estimated_preparation_minutes=order.estimated_preparation_minutes,
            estimated_packing_at=order.estimated_packing_at, estimated_arrival_at=arrival,
            arrival_source=arrival_source,
            delivered_at=next((event.changed_at for event in history[order.id] if event.new_status == "delivered"), None),
            last_updated_at=max(order.status_updated_at, order.estimates_updated_at or order.status_updated_at),
        )
        for order, restaurant in records for arrival, arrival_source in (arrival_estimate(order),)
    ]


def update_order_tracking(session: Session, order_id: UUID, *, status: OrderStatus | None = None,
                          estimated_preparation_minutes: int | None = None,
                          estimated_packing_at: datetime | None = None,
                          estimated_arrival_at: datetime | None = None, reason: str | None = None) -> OrderDetailsResponse:
    """Record operator-supplied data in the caller's transaction. No customer route calls this."""
    order = session.get(Order, order_id, with_for_update=True)
    if order is None:
        raise CommerceError(404, "order_not_found", "Order not found.")
    if order.status in TERMINAL_STATUSES:
        raise CommerceError(409, "order_finished", "A finished order cannot be updated.")
    now = database_time(session)
    updates = {key: value for key, value in {
        "estimated_preparation_minutes": estimated_preparation_minutes,
        "estimated_packing_at": estimated_packing_at, "estimated_arrival_at": estimated_arrival_at,
    }.items() if value is not None}
    if (not updates and status is None) or (reason is not None and status != "cancelled"):
        raise CommerceError(422, "invalid_tracking_update", "Provide a status or a current estimate. Reasons are used for cancellations.")
    if updates and status in TERMINAL_STATUSES:
        raise CommerceError(422, "invalid_estimate", "A finished order does not take a new estimate.")
    if estimated_preparation_minutes is not None and (type(estimated_preparation_minutes) is not int or not 1 <= estimated_preparation_minutes <= 1440):
        raise CommerceError(422, "invalid_estimate", "Preparation estimate must be between 1 and 1440 minutes.")
    for estimate in (estimated_packing_at, estimated_arrival_at):
        if estimate is not None and (estimate.utcoffset() is None or not now < estimate <= now + timedelta(days=7)):
            raise CommerceError(422, "invalid_estimate", "Supply an estimate with a timezone, within the next seven days.")
    packing = estimated_packing_at or order.estimated_packing_at
    arrival = estimated_arrival_at or order.estimated_arrival_at
    if updates and packing is not None and arrival is not None and packing > now and arrival > now and packing > arrival:
        raise CommerceError(422, "invalid_estimate", "Estimated packing must finish before estimated arrival.")
    for key, value in updates.items():
        setattr(order, key, value)
    if updates:
        order.estimates_updated_at = now
    if status is not None:
        record_transition(session, order, status, source="administrative", changed_at=now, reason=reason)
    session.flush()
    return get_order_details(session, order.user_id, order_id)


def list_orders(session: Session, user_id: UUID, filters: OrderHistoryFilters) -> list[OrderDetailsResponse]:
    query = order_records_query(user_id)
    if filters.status is not None:
        query = query.where(Order.status == filters.status)
    sorting = (Order.created_at.asc(), Order.id.asc()) if filters.sort == "asc" else (
        Order.created_at.desc(), Order.id.desc(),
    )
    records = session.execute(query.order_by(*sorting).offset(filters.offset).limit(filters.limit)).all()
    return order_details(session, records)


def owned_order(session: Session, user_id: UUID, order_id: UUID, *, write: bool = False):
    query = order_records_query(user_id, write=write).where(Order.id == order_id)
    record = session.execute(query).one_or_none()
    if record is None:
        raise CommerceError(404, "order_not_found", "Order not found.")
    return record


def get_order_details(session: Session, user_id: UUID, order_id: UUID) -> OrderDetailsResponse:
    return order_details(session, [owned_order(session, user_id, order_id)])[0]


def cancel_order(session: Session, user_id: UUID, order_id: UUID, reason: str) -> OrderDetailsResponse:
    record = owned_order(session, user_id, order_id, write=True)
    order, _ = record
    if order.status == "cancelled":
        raise CommerceError(409, "order_already_cancelled", "This order has already been cancelled.")
    if order.status not in CANCELLABLE_STATUSES:
        raise CommerceError(409, "order_not_cancellable", "Cancellation is allowed only before preparation begins.")
    record_transition(session, order, "cancelled", source="cancellation", changed_at=database_time(session), reason=reason)
    session.flush()
    response = order_details(session, [record])[0]
    session.commit()
    return response
