"""Order history, cancellation and deterministic simulation on PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import sys
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.config import OrderSimulatorSettings
from backend.models import Cart, Dish, Order, OrderStatusHistory, User
from backend.order_lifecycle import record_transition, update_order_tracking
from backend.order_simulator import advance_due_orders, main as run_simulator
from backend.services import CommerceError


ADDRESS = "24 Market Road, Bengaluru"
INTERVALS = OrderSimulatorSettings(
    order_simulator_accept_seconds=2, order_simulator_prepare_seconds=3,
    order_simulator_dispatch_seconds=5, order_simulator_deliver_seconds=7,
)
PROGRESSION = [(2, "accepted"), (5, "preparing"), (10, "out_for_delivery"), (17, "delivered")]


def session_headers(client):
    credentials = {"email": f"{uuid4().hex}@example.com", "password": "purple orchard tamarind station"}
    assert client.post("/api/auth/register", json={"name": "Tracking Tester", **credentials}).status_code == 201
    logged_in = client.post("/api/auth/login", json=credentials)
    assert logged_in.status_code == 200
    headers = {"Authorization": f"Bearer {logged_in.json()['access_token']}"}
    assert client.put("/api/profile", headers=headers, json={"delivery_address": ADDRESS}).status_code == 200
    return headers


def place_order(client, headers):
    assert client.post("/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 2}).status_code == 200
    preview = client.post("/api/orders/preview", headers=headers)
    assert preview.status_code == 200
    response = client.post("/api/orders/place", headers=headers, json={"confirmation_id": preview.json()["confirmation_id"]})
    assert response.status_code == 201
    return response.json()


@pytest.fixture
def placed(auth_client, seeded):
    headers = session_headers(auth_client)
    return headers, place_order(auth_client, headers)


def tick(engine, as_of):
    with Session(engine) as session, session.begin():
        return advance_due_orders(session, INTERVALS, as_of=as_of, batch_size=200)


def reach(engine, order, target):
    at = datetime.fromisoformat(order["created_at"])
    for seconds, status in PROGRESSION:
        tick(engine, at + timedelta(seconds=seconds))
        if status == target:
            return at + timedelta(seconds=seconds)
    raise AssertionError(f"Unknown test target status {target}")


def track(client, headers, order):
    response = client.get(f"/api/orders/{order['order_id']}/track", headers=headers)
    assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
    return response.json()


def cancel(client, headers, order, reason="Plans changed"):
    return client.post(f"/api/orders/{order['order_id']}/cancel", headers=headers, json={"reason": reason})


def test_initial_placed_order_has_history_and_tracking_details(auth_client, placed, engine):
    headers, order = placed
    tracked = track(auth_client, headers, order)
    assert tracked["status"] == order["status"] == "placed"
    assert tracked["restaurant"]["id"] == "R001" and tracked["restaurant"]["name"] == "Chaat Hub 1"
    assert tracked["items"] == order["summary"]["items"]
    assert tracked["delivery_address"] == ADDRESS and tracked["subtotal"] == "686"
    assert tracked["created_at"] == tracked["status_updated_at"] == order["created_at"]
    assert tracked["confirmed_at"] == order["created_at"]
    assert tracked["estimated_preparation_minutes"] > 0
    assert tracked["estimated_arrival_at"] is None
    assert tracked["status_history"] == [{
        "previous_status": None, "new_status": "placed", "changed_at": order["created_at"],
        "source": "placement", "reason": None,
    }]
    detail = auth_client.get(f"/api/orders/{order['order_id']}", headers=headers)
    assert detail.json() == tracked
    with engine.connect() as connection:
        event = connection.execute(select(OrderStatusHistory.__table__).where(
            OrderStatusHistory.order_id == UUID(order["order_id"]),
        )).one()
    assert event.source == "placement" and event.changed_at == datetime.fromisoformat(order["created_at"])


def test_operator_status_and_eta_are_stored_in_postgresql(auth_client, placed, engine):
    headers, order = placed
    order_id = UUID(order["order_id"])
    start = datetime.fromisoformat(order["created_at"])
    arrival = start + timedelta(minutes=45)

    def change(**fields):
        with Session(engine) as session, session.begin():
            return update_order_tracking(session, order_id, **fields)

    for fields in ({"status": "delivered"}, {"estimated_arrival_at": start},
                   {"estimated_arrival_at": arrival.replace(tzinfo=None)},
                   {"estimated_arrival_at": arrival, "estimated_packing_at": arrival + timedelta(minutes=1)}):
        with pytest.raises(CommerceError):
            change(**fields)
    for status in ("accepted", "preparing", "packing", "picked_up", "nearing_destination"):
        change(status=status)
    with pytest.raises(CommerceError, match="arrival estimate"):
        change(status="reaching_soon")
    before = track(auth_client, headers, order)
    change(estimated_arrival_at=arrival)
    after = track(auth_client, headers, order)
    assert after["status_history"] == before["status_history"]
    assert after["last_updated_at"] > before["last_updated_at"]
    assert datetime.fromisoformat(after["estimated_arrival_at"]) == arrival
    assert after["arrival_source"] == "operator_update"
    change(status="reaching_soon")
    change(status="delivered")
    after = track(auth_client, headers, order)
    assert after["delivered_at"] == after["status_history"][-1]["changed_at"]
    assert "ready_for_pickup" not in {event["new_status"] for event in after["status_history"]}
    with pytest.raises(CommerceError, match="finished order"):
        change(estimated_arrival_at=arrival)


@pytest.mark.parametrize("states", [
    ["rejected"], ["accepted", "preparing", "out_for_delivery", "delivery_failed"],
])
def test_operator_exceptions_are_persisted(auth_client, placed, engine, states):
    headers, order = placed
    with Session(engine) as session, session.begin():
        for state in states:
            update_order_tracking(session, UUID(order["order_id"]), status=state)
    detail = track(auth_client, headers, order)
    assert detail["status"] == states[-1]
    assert detail["status_history"][-1]["source"] == "administrative"
    assert detail["delivered_at"] is None


def test_simulator_follows_every_stage_at_its_configured_interval(auth_client, placed, engine):
    headers, order = placed
    start = datetime.fromisoformat(order["created_at"])
    previous = "placed"
    for seconds, status in PROGRESSION:
        due = start + timedelta(seconds=seconds)
        tick(engine, due - timedelta(microseconds=1))
        assert track(auth_client, headers, order)["status"] == previous
        tick(engine, due)
        updated = track(auth_client, headers, order)
        assert updated["status"] == status
        event = updated["status_history"][-1]
        assert event["previous_status"] == previous and event["new_status"] == status
        assert event["source"] == "simulator" and datetime.fromisoformat(event["changed_at"]) == due
        assert updated["status_updated_at"] == event["changed_at"]
        previous = status
    assert [event["new_status"] for event in updated["status_history"]] == [
        "placed", "accepted", "preparing", "out_for_delivery", "delivered",
    ]


def test_simulator_advances_at_most_one_stage_per_tick(auth_client, placed, engine):
    headers, order = placed
    due_long_ago = datetime.fromisoformat(order["created_at"]) + timedelta(hours=1)
    tick(engine, due_long_ago)
    assert track(auth_client, headers, order)["status"] == "accepted"
    tick(engine, due_long_ago)
    assert track(auth_client, headers, order)["status"] == "accepted"


@pytest.mark.parametrize(("previous", "attempt"), [("placed", "delivered"), ("cancelled", "preparing")])
def test_service_rejects_invalid_transition(auth_client, placed, engine, previous, attempt):
    headers, order = placed
    if previous == "cancelled":
        assert cancel(auth_client, headers, order).status_code == 200
    before = track(auth_client, headers, order)
    with pytest.raises(CommerceError) as rejection, Session(engine) as session, session.begin():
        stored = session.scalar(select(Order).where(Order.id == UUID(order["order_id"])).with_for_update())
        record_transition(session, stored, attempt, source="administrative", changed_at=datetime.now(timezone.utc))
    assert rejection.value.code == "invalid_order_transition"
    assert track(auth_client, headers, order) == before


def test_database_rejects_invalid_and_duplicate_events(placed, engine):
    _, order = placed
    for source, previous, status, sqlstate in [
        ("administrative", "placed", "delivered", "23514"),
        ("placement", None, "placed", "23505"),
    ]:
        with pytest.raises(IntegrityError) as violation, Session(engine) as session, session.begin():
            session.add(OrderStatusHistory(
                order_id=UUID(order["order_id"]), previous_status=previous, new_status=status,
                source=source, changed_at=datetime.now(timezone.utc),
            ))
            session.flush()
        assert violation.value.orig.sqlstate == sqlstate


@pytest.mark.parametrize("starting_status", ["placed", "accepted"])
def test_cancellation_from_early_stages_is_recorded(auth_client, placed, engine, starting_status):
    headers, order = placed
    if starting_status == "accepted":
        reach(engine, order, starting_status)
    cancelled = cancel(auth_client, headers, order, reason="  Plans changed  ")
    assert cancelled.status_code == 200
    body = cancelled.json()
    assert body["status"] == "cancelled"
    event = body["status_history"][-1]
    assert event == {
        "previous_status": starting_status, "new_status": "cancelled",
        "changed_at": body["status_updated_at"], "source": "cancellation", "reason": "Plans changed",
    }
    assert track(auth_client, headers, order) == body
    with engine.connect() as connection:
        stored = connection.execute(select(OrderStatusHistory.__table__).where(
            OrderStatusHistory.order_id == UUID(order["order_id"]), OrderStatusHistory.new_status == "cancelled",
        )).one()
    assert stored.reason == "Plans changed" and stored.changed_at == datetime.fromisoformat(event["changed_at"])


@pytest.mark.parametrize("status", ["preparing", "out_for_delivery", "delivered"])
def test_cancellation_rejected_once_preparation_starts(auth_client, placed, engine, status):
    headers, order = placed
    reach(engine, order, status)
    before = track(auth_client, headers, order)
    assert before["status"] == status
    rejected = cancel(auth_client, headers, order)
    assert rejected.status_code == 409 and rejected.json()["error"]["code"] == "order_not_cancellable"
    assert track(auth_client, headers, order) == before


def test_repeated_cancel_cannot_overwrite_reason_or_add_event(auth_client, placed):
    headers, order = placed
    first = cancel(auth_client, headers, order, reason="First reason")
    assert first.status_code == 200
    repeated = cancel(auth_client, headers, order, reason="Another reason")
    assert repeated.status_code == 409 and repeated.json()["error"]["code"] == "order_already_cancelled"
    assert track(auth_client, headers, order) == first.json()


@pytest.mark.parametrize("status", ["cancelled", "delivered"])
def test_simulator_ignores_terminal_orders(auth_client, placed, engine, status):
    headers, order = placed
    if status == "cancelled":
        assert cancel(auth_client, headers, order).status_code == 200
    else:
        reach(engine, order, "delivered")
    before = track(auth_client, headers, order)
    tick(engine, datetime.fromisoformat(before["status_updated_at"]) + timedelta(days=1))
    assert before["status"] == status and track(auth_client, headers, order) == before


def test_order_list_paginates_filters_and_sorts_by_creation(auth_client, seeded):
    headers = session_headers(auth_client)
    assert auth_client.get("/api/orders", headers=headers).json() == []
    orders = [place_order(auth_client, headers) for _ in range(3)]
    assert cancel(auth_client, headers, orders[1]).status_code == 200
    ids = [order["order_id"] for order in orders]
    descending = auth_client.get("/api/orders", headers=headers).json()
    ascending = auth_client.get("/api/orders?sort=asc", headers=headers).json()
    assert [row["order_id"] for row in descending] == ids[::-1]
    assert [row["order_id"] for row in ascending] == ids
    assert auth_client.get("/api/orders?limit=1&offset=1", headers=headers).json() == [descending[1]]
    assert auth_client.get("/api/orders?status=CANCELLED", headers=headers).json() == [descending[1]]
    assert descending[1]["status_history"][-1]["source"] == "cancellation"


@pytest.mark.parametrize("query", [
    "status=shipped", "sort=latest", "limit=101", "offset=-1", "user_id=foreign",
])
def test_history_query_validation(auth_client, seeded, query):
    headers = session_headers(auth_client)
    assert auth_client.get(f"/api/orders?{query}", headers=headers).status_code == 422


def test_tracking_and_cancellation_cannot_access_another_users_order(auth_client, placed):
    owner, order = placed
    outsider = session_headers(auth_client)
    own_order = place_order(auth_client, outsider)
    assert [row["order_id"] for row in auth_client.get("/api/orders", headers=outsider).json()] == [own_order["order_id"]]
    path = f"/api/orders/{order['order_id']}"
    for suffix in ("", "/track"):
        foreign = auth_client.get(path + suffix, headers=outsider)
        unknown = auth_client.get(f"/api/orders/{uuid4()}{suffix}", headers=outsider)
        assert foreign.status_code == unknown.status_code == 404 and foreign.json() == unknown.json()
    assert cancel(auth_client, outsider, order).status_code == 404
    assert track(auth_client, owner, order)["status"] == "placed"


@pytest.mark.parametrize(("method", "suffix"), [
    ("GET", ""), ("GET", "/{id}"), ("GET", "/{id}/track"), ("POST", "/{id}/cancel"),
])
def test_tracking_and_cancellation_require_authentication(auth_client, method, suffix):
    body = {"reason": "Not signed in"} if method == "POST" else None
    response = auth_client.request(method, "/api/orders" + suffix.format(id=uuid4()), json=body)
    assert response.status_code == 401


def test_cancel_requires_reason_and_order_paths_require_uuid(auth_client, placed):
    headers, order = placed
    assert cancel(auth_client, headers, order, "   ").status_code == 422
    assert auth_client.get("/api/orders/not-a-uuid/track", headers=headers).status_code == 422
    assert track(auth_client, headers, order)["status"] == "placed"


def test_concurrent_simulator_ticks_record_only_one_transition(auth_client, placed, engine):
    headers, order = placed
    due = datetime.fromisoformat(order["created_at"]) + timedelta(seconds=2)
    start = Barrier(2)

    def concurrent_tick():
        start.wait(timeout=10)
        tick(engine, due)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.submit(concurrent_tick), pool.submit(concurrent_tick)
        first.result(timeout=20)
        second.result(timeout=20)
    tracked = track(auth_client, headers, order)
    assert tracked["status"] == "accepted"
    assert [event["new_status"] for event in tracked["status_history"]] == ["placed", "accepted"]


def test_concurrent_cancel_and_simulator_keep_order_cancelled(auth_client, placed, engine):
    headers, order = placed
    due = datetime.fromisoformat(order["created_at"]) + timedelta(seconds=2)
    start = Barrier(2)

    def simulate():
        start.wait(timeout=10)
        tick(engine, due)

    def request_cancel():
        start.wait(timeout=10)
        return cancel(auth_client, headers, order)

    with ThreadPoolExecutor(max_workers=2) as pool:
        simulation, cancellation = pool.submit(simulate), pool.submit(request_cancel)
        assert cancellation.result(timeout=20).status_code == 200
        simulation.result(timeout=20)
    tracked = track(auth_client, headers, order)
    assert tracked["status"] == "cancelled"
    assert [event["new_status"] for event in tracked["status_history"]] in (
        ["placed", "cancelled"], ["placed", "accepted", "cancelled"],
    )


def test_lifecycle_never_changes_ordered_prices_or_items(auth_client, placed, engine):
    headers, order = placed
    before = track(auth_client, headers, order)
    with engine.begin() as connection:
        original = connection.scalar(select(Dish.price).where(Dish.id == "D0001"))
        connection.execute(update(Dish).where(Dish.id == "D0001").values(price=Decimal("999.99")))
    try:
        reach(engine, order, "delivered")
        after = track(auth_client, headers, order)
        assert after["status"] == "delivered"
        assert after["subtotal"] == before["subtotal"] == "686"
        assert after["items"] == before["items"] == order["summary"]["items"]
    finally:
        with engine.begin() as connection:
            connection.execute(update(Dish).where(Dish.id == "D0001").values(price=original))


def test_migration_baselines_legacy_orders_without_inventing_transitions(legacy_engine):
    engine, upgrade = legacy_engine
    user_id = uuid4()
    fulfilled_id, pending_id, placed_id = uuid4(), uuid4(), uuid4()
    created = datetime(2025, 1, 1, tzinfo=timezone.utc)
    with engine.begin() as connection:
        connection.execute(User.__table__.insert().values(id=user_id, email="legacy-tracker@example.com"))
        for order_id, status in [(fulfilled_id, "fulfilled"), (pending_id, "pending"), (placed_id, "placed")]:
            cart_id = uuid4()
            connection.execute(Cart.__table__.insert().values(id=cart_id, user_id=user_id, status="converted"))
            connection.execute(Order.__table__.insert().values(
                id=order_id, user_id=user_id, cart_id=cart_id, status=status,
                total=Decimal("25.50"), delivery_address=ADDRESS, created_at=created,
            ))
    upgrade()
    with engine.connect() as connection:
        history = connection.execute(select(OrderStatusHistory.__table__)).all()
        assert len(history) == 3 and all(row.previous_status is None and row.source == "migration" for row in history)
        by_id = {row.order_id: row for row in history}
        assert by_id[fulfilled_id].new_status == "delivered" and by_id[fulfilled_id].changed_at > created
        assert by_id[pending_id].new_status == "pending"
        assert by_id[placed_id].new_status == "placed" and by_id[placed_id].changed_at == created
        assert connection.execute(select(Order.total).where(Order.id == fulfilled_id)).scalar_one() == Decimal("25.50")


def test_simulator_cli_defaults_to_one_tick_then_exits(legacy_engine, monkeypatch, capsys):
    engine, upgrade = legacy_engine
    upgrade()
    with engine.connect() as connection:
        schema = connection.scalar(select(func.current_schema()))
    isolated_url = engine.url.update_query_dict({"options": f"-csearch_path={schema}"})
    monkeypatch.setenv("DATABASE_URL", isolated_url.render_as_string(hide_password=False))
    monkeypatch.setattr(sys, "argv", ["order_simulator"])
    assert run_simulator() == 0
    assert capsys.readouterr().out.strip() == "Tick 1/1: advanced 0 orders."
