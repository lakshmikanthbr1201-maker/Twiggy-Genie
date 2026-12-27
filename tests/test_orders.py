"""Order confirmation and placement against isolated PostgreSQL schemas."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from threading import Barrier
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import delete, event, func, select, text, update

from backend.main import create_app
from backend.models import Cart, CartItem, Dish, Order, OrderConfirmation, OrderItem, Restaurant, User, UserProfile
from backend.seed_dataset import seed_catalog


PREVIEW = "/api/orders/preview"
PLACE = "/api/orders/place"
ADDRESS = "17 Test Main Road, Bengaluru"


def sign_in(client):
    credentials = {"email": f"{uuid4().hex}@example.com", "password": "tamarind market fern tram"}
    registration = client.post("/api/auth/register", json={"name": "Order Tester", **credentials})
    assert registration.status_code == 201
    login = client.post("/api/auth/login", json=credentials)
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    assert client.put("/api/profile", headers=headers, json={"delivery_address": ADDRESS}).status_code == 200
    return UUID(registration.json()["id"]), headers


def add_dish(client, headers, dish_id="D0001", quantity=2):
    response = client.post("/api/cart/items", headers=headers, json={"dish_id": dish_id, "quantity": quantity})
    assert response.status_code == 200
    return response.json()


def quote(client, headers):
    response = client.post(PREVIEW, headers=headers)
    assert response.status_code == 200, response.json()
    assert response.headers["Cache-Control"] == "no-store"
    return response.json()


def place(client, headers, confirmation_id):
    return client.post(PLACE, headers=headers, json={"confirmation_id": confirmation_id})


def current_cart(client, headers):
    response = client.get("/api/cart", headers=headers)
    assert response.status_code == 200
    return response.json()


def order_count(engine, user_id):
    with engine.connect() as connection:
        return connection.scalar(select(func.count()).select_from(Order).where(Order.user_id == user_id))


@pytest.fixture
def shopper(auth_client, seeded):
    user_id, headers = sign_in(auth_client)
    cart = add_dish(auth_client, headers)
    return user_id, headers, cart


@pytest.fixture
def catalog_edit(engine):
    restore = []

    def edit(model, key, **values):
        columns = [getattr(model, name) for name in values]
        with engine.begin() as connection:
            original = dict(connection.execute(select(*columns).where(model.id == key)).mappings().one())
            connection.execute(update(model).where(model.id == key).values(**values))
        restore.append((model, key, original))

    try:
        yield edit
    finally:
        with engine.begin() as connection:
            for model, key, original in reversed(restore):
                connection.execute(update(model).where(model.id == key).values(**original))


@pytest.mark.parametrize("path", [PREVIEW, PLACE])
def test_order_endpoints_require_authentication(auth_client, path):
    response = auth_client.post(path, json={"confirmation_id": str(uuid4())})
    assert response.status_code == 401


def test_preview_snapshots_items_and_prices_without_creating_an_order(auth_client, shopper, engine):
    user_id, headers, cart = shopper
    add_dish(auth_client, headers, dish_id="D0002", quantity=1)
    preview = quote(auth_client, headers)
    assert UUID(preview["confirmation_id"]).version == 4
    assert preview["cart_id"] == cart["cart_id"] and preview["delivery_address"] == ADDRESS
    assert preview["restaurant"]["id"] == "R001" and preview["restaurant"]["is_open"]
    assert [item["dish_id"] for item in preview["items"]] == ["D0001", "D0002"]
    assert preview["items"][0] == {
        "dish_id": "D0001", "name": "Mysore Masala Dosa", "quantity": 2, "unit_price": "343", "item_total": "686",
    }
    assert Decimal(preview["subtotal"]) == sum(Decimal(item["item_total"]) for item in preview["items"])
    assert preview["total_payable"] == preview["subtotal"] and preview["total_basis"] == "item_subtotal"
    assert order_count(engine, user_id) == 0
    with engine.connect() as connection:
        stored = connection.execute(
            select(OrderConfirmation.__table__).where(OrderConfirmation.id == UUID(preview["confirmation_id"]))
        ).one()
    assert stored.user_id == user_id and stored.order_id is None and stored.status == "pending"
    assert stored.expires_at == datetime.fromisoformat(preview["expires_at"])
    assert stored.snapshot == {key: value for key, value in preview.items() if key not in {"confirmation_id", "expires_at"}}
    assert current_cart(auth_client, headers)["item_count"] == 3


def test_preview_rejects_missing_and_empty_cart(auth_client, seeded):
    _, headers = sign_in(auth_client)
    assert auth_client.post(PREVIEW, headers=headers).json()["error"]["code"] == "cart_empty"
    assert current_cart(auth_client, headers)["items"] == []
    response = auth_client.post(PREVIEW, headers=headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "cart_empty"


@pytest.mark.parametrize("address", [None, "   "])
def test_preview_rejects_missing_or_invalid_delivery_address(auth_client, shopper, engine, address):
    user_id, headers, cart = shopper
    with engine.begin() as connection:
        connection.execute(update(UserProfile).where(UserProfile.user_id == user_id).values(delivery_address=address))
    response = auth_client.post(PREVIEW, headers=headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "delivery_address_required"
    assert current_cart(auth_client, headers) == cart


def test_preview_rejects_a_closed_restaurant(auth_client, shopper, catalog_edit):
    _, headers, _ = shopper
    catalog_edit(Restaurant, "R001", is_open=False)
    response = auth_client.post(PREVIEW, headers=headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "restaurant_closed"


def test_preview_rejects_unavailable_dish_in_a_damaged_test_cart(legacy_engine, test_db_settings, auth_settings):
    engine, upgrade = legacy_engine
    upgrade()
    settings, _ = test_db_settings
    seed_catalog(engine, settings.seed_data_dir)
    with TestClient(create_app(engine, auth_settings=auth_settings)) as client:
        user_id, headers = sign_in(client)
        add_dish(client, headers)
        # Only this disposable schema is altered to simulate a legacy orphan.
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE cart_items DROP CONSTRAINT fk_cart_items_dish_id_dishes"))
            connection.execute(delete(Dish).where(Dish.id == "D0001"))
        response = client.post(PREVIEW, headers=headers)
        assert response.status_code == 409 and response.json()["error"]["code"] == "dish_unavailable"
        assert order_count(engine, user_id) == 0


def test_migration_preserves_legacy_order_item_and_confirmation(legacy_engine):
    engine, upgrade = legacy_engine
    user_id, cart_id, order_id, confirmation_id = (uuid4() for _ in range(4))
    now = datetime.now(timezone.utc)
    with engine.begin() as connection:
        connection.execute(User.__table__.insert().values(id=user_id, email="legacy-order@example.com"))
        connection.execute(Restaurant.__table__.insert().values(
            id="R990", name="Legacy restaurant", city="Pune", cuisine="Healthy", description="Test catalog",
            lat=18, lng=73, rating=4, open_hours="10:00-23:00", is_open=True, price_band=1,
        ))
        connection.execute(Dish.__table__.insert().values(
            id="D9900", restaurant_id="R990", name="Legacy dish", veg_type="veg", jain_friendly=True,
            spice_level=0, price=Decimal("20.25"), prep_minutes=10, rating=4,
        ))
        connection.execute(Cart.__table__.insert().values(id=cart_id, user_id=user_id, status="converted"))
        connection.execute(Order.__table__.insert().values(
            id=order_id, user_id=user_id, cart_id=cart_id, status="placed", total=Decimal("40.50"),
            delivery_address=ADDRESS,
        ))
        connection.execute(OrderItem.__table__.insert().values(
            order_id=order_id, dish_id="D9900", dish_name="Legacy dish", quantity=2, unit_price=Decimal("20.25"),
        ))
        connection.execute(OrderConfirmation.__table__.insert().values(
            id=confirmation_id, order_id=order_id, user_id=user_id, status="confirmed", created_at=now,
            responded_at=now, expires_at=now + timedelta(minutes=5),
        ))
    upgrade()
    with engine.connect() as connection:
        order = connection.execute(select(Order.__table__).where(Order.id == order_id)).one()
        item = connection.execute(select(OrderItem.__table__).where(OrderItem.order_id == order_id)).one()
        confirmation = connection.execute(select(OrderConfirmation.__table__).where(
            OrderConfirmation.id == confirmation_id,
        )).one()
    assert order.user_id == user_id and order.total == Decimal("40.50") and order.delivery_address == ADDRESS
    assert item.dish_id == "D9900" and item.unit_price == Decimal("20.25") and item.item_total == Decimal("40.50")
    assert confirmation.order_id == order_id and confirmation.status == "confirmed" and confirmation.cart_id is None


def test_preview_rechecks_diet(auth_client, shopper):
    _, headers, _ = shopper
    assert auth_client.put("/api/profile", headers=headers, json={"diet": "jain"}).status_code == 200
    response = auth_client.post(PREVIEW, headers=headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "dish_restricted"
    assert response.json()["error"]["details"]["dish_ids"] == ["D0001"]


def test_preview_and_placement_allow_legacy_allergens(auth_client, seeded):
    _, headers = sign_in(auth_client)
    rows = auth_client.get("/api/restaurants/R001/menu").json()["dishes"]
    peanut_dish = next(row["id"] for row in rows if "peanut" in row["allergens"])
    add_dish(auth_client, headers, dish_id=peanut_dish)
    assert auth_client.put("/api/profile", headers=headers, json={"allergens": ["peanut"]}).status_code == 200
    response = auth_client.post(PREVIEW, headers=headers)
    assert response.status_code == 200
    placed = place(auth_client, headers, response.json()["confirmation_id"])
    assert placed.status_code == 201


def test_successful_place_persists_snapshots_and_retires_cart(auth_client, shopper, engine, catalog_edit):
    user_id, headers, cart = shopper
    add_dish(auth_client, headers, dish_id="D0002", quantity=1)
    preview = quote(auth_client, headers)
    response = place(auth_client, headers, preview["confirmation_id"])
    assert response.status_code == 201 and response.headers["Cache-Control"] == "no-store"
    placed = response.json()
    assert placed["status"] == "placed" and placed["confirmation_result"] == "confirmed"
    assert placed["summary"] == {key: value for key, value in preview.items() if key not in {"confirmation_id", "expires_at"}}
    order_id, cart_id = UUID(placed["order_id"]), UUID(cart["cart_id"])
    catalog_edit(Dish, "D0001", price=Decimal("901.90"))
    with engine.connect() as connection:
        order = connection.execute(select(Order.__table__).where(Order.id == order_id)).one()
        lines = connection.execute(
            select(OrderItem.__table__).where(OrderItem.order_id == order_id).order_by(OrderItem.dish_id)
        ).all()
        confirmation = connection.execute(select(OrderConfirmation.__table__).where(
            OrderConfirmation.id == UUID(preview["confirmation_id"]),
        )).one()
        old_cart = connection.execute(select(Cart.status).where(Cart.id == cart_id)).scalar_one()
        assert connection.scalar(select(func.count()).select_from(CartItem).where(CartItem.cart_id == cart_id)) == 0
    assert order.user_id == user_id and order.cart_id == cart_id and order.restaurant_id == "R001"
    assert order.delivery_address == ADDRESS and order.status == "placed"
    assert order.created_at == datetime.fromisoformat(placed["created_at"])
    assert order.total == order.subtotal == Decimal(preview["subtotal"])
    assert [(line.dish_id, line.quantity, line.unit_price, line.item_total) for line in lines] == [
        (item["dish_id"], item["quantity"], Decimal(item["unit_price"]), Decimal(item["item_total"]))
        for item in preview["items"]
    ]
    assert lines[0].unit_price == Decimal("343")
    assert confirmation.order_id == order_id and confirmation.status == "confirmed"
    assert confirmation.responded_at == order.created_at and old_cart == "converted"
    fresh_cart = current_cart(auth_client, headers)
    assert fresh_cart["cart_id"] != cart["cart_id"] and fresh_cart["items"] == []


@pytest.mark.parametrize("payload", [{}, {"confirmation_id": "bad-id"}, {"confirmation_id": None}])
def test_place_requires_well_formed_confirmation(auth_client, shopper, payload):
    _, headers, cart = shopper
    assert auth_client.post(PLACE, headers=headers, json=payload).status_code == 422
    assert current_cart(auth_client, headers) == cart


def test_unknown_and_foreign_confirmations_return_same_error(auth_client, shopper):
    _, owner, _ = shopper
    _, outsider = sign_in(auth_client)
    preview = quote(auth_client, owner)
    foreign = place(auth_client, outsider, preview["confirmation_id"])
    unknown = place(auth_client, owner, str(uuid4()))
    assert foreign.status_code == unknown.status_code == 404
    assert foreign.json() == unknown.json()
    assert place(auth_client, owner, preview["confirmation_id"]).status_code == 201


def test_configurable_expiration_and_expired_confirmation(auth_client, shopper, engine, auth_settings, monkeypatch):
    user_id, headers, cart = shopper
    monkeypatch.setenv("ORDER_CONFIRMATION_TTL_SECONDS", "45")
    with TestClient(create_app(engine, auth_settings=auth_settings)) as client:
        preview = quote(client, headers)
    confirmation_id = UUID(preview["confirmation_id"])
    with engine.begin() as connection:
        created_at, expires_at = connection.execute(select(
            OrderConfirmation.created_at, OrderConfirmation.expires_at,
        ).where(OrderConfirmation.id == confirmation_id)).one()
        assert expires_at - created_at == timedelta(seconds=45)
        now = connection.scalar(select(func.clock_timestamp()))
        connection.execute(update(OrderConfirmation).where(OrderConfirmation.id == confirmation_id).values(
            created_at=now - timedelta(seconds=60), expires_at=now - timedelta(seconds=15),
        ))
    response = place(auth_client, headers, preview["confirmation_id"])
    assert response.status_code == 409 and response.json()["error"]["code"] == "confirmation_expired"
    assert order_count(engine, user_id) == 0 and current_cart(auth_client, headers) == cart


def test_reused_confirmation_cannot_create_another_order(auth_client, shopper, engine):
    user_id, headers, _ = shopper
    preview = quote(auth_client, headers)
    assert place(auth_client, headers, preview["confirmation_id"]).status_code == 201
    for _ in range(2):
        response = place(auth_client, headers, preview["confirmation_id"])
        assert response.status_code == 409 and response.json()["error"]["code"] == "confirmation_used"
    assert order_count(engine, user_id) == 1


def test_new_preview_supersedes_the_earlier_confirmation(auth_client, shopper):
    _, headers, _ = shopper
    first = quote(auth_client, headers)
    second = quote(auth_client, headers)
    assert first["confirmation_id"] != second["confirmation_id"]
    rejected = place(auth_client, headers, first["confirmation_id"])
    assert rejected.status_code == 409 and rejected.json()["error"]["code"] == "confirmation_invalidated"
    assert place(auth_client, headers, second["confirmation_id"]).status_code == 201


def test_cart_edit_invalidates_preview_even_when_original_quantity_is_restored(auth_client, shopper, engine):
    user_id, headers, cart = shopper
    preview = quote(auth_client, headers)
    path = f"/api/cart/items/{cart['items'][0]['item_id']}"
    assert auth_client.put(path, headers=headers, json={"quantity": 3}).status_code == 200
    assert auth_client.put(path, headers=headers, json={"quantity": 2}).status_code == 200
    rejected = place(auth_client, headers, preview["confirmation_id"])
    assert rejected.status_code == 409 and rejected.json()["error"]["code"] == "confirmation_invalidated"
    assert order_count(engine, user_id) == 0 and current_cart(auth_client, headers) == cart


@pytest.mark.parametrize("operation", ["add", "remove", "clear"])
def test_other_cart_mutations_invalidate_confirmations(auth_client, shopper, operation):
    _, headers, cart = shopper
    preview = quote(auth_client, headers)
    if operation == "add":
        add_dish(auth_client, headers, dish_id="D0002", quantity=1)
    elif operation == "remove":
        assert auth_client.delete(f"/api/cart/items/{cart['items'][0]['item_id']}", headers=headers).status_code == 200
    else:
        assert auth_client.delete("/api/cart", headers=headers).status_code == 200
    rejected = place(auth_client, headers, preview["confirmation_id"])
    assert rejected.status_code == 409 and rejected.json()["error"]["code"] == "confirmation_invalidated"


def test_unchanged_quantity_keeps_confirmation_valid(auth_client, shopper):
    _, headers, cart = shopper
    preview = quote(auth_client, headers)
    item = cart["items"][0]
    response = auth_client.put(f"/api/cart/items/{item['item_id']}", headers=headers, json={"quantity": item["quantity"]})
    assert response.status_code == 200
    assert place(auth_client, headers, preview["confirmation_id"]).status_code == 201


def test_place_detects_cart_mismatch_even_without_api_invalidation(auth_client, shopper, engine):
    _, headers, cart = shopper
    preview = quote(auth_client, headers)
    with engine.begin() as connection:
        connection.execute(update(CartItem).where(CartItem.cart_id == UUID(cart["cart_id"])).values(quantity=7))
    rejected = place(auth_client, headers, preview["confirmation_id"])
    assert rejected.status_code == 409 and rejected.json()["error"]["code"] == "cart_changed"
    assert current_cart(auth_client, headers)["item_count"] == 7


def test_price_change_rejects_and_retires_confirmation(auth_client, shopper, engine, catalog_edit):
    user_id, headers, cart = shopper
    preview = quote(auth_client, headers)
    catalog_edit(Dish, "D0001", price=Decimal("344.50"))
    rejected = place(auth_client, headers, preview["confirmation_id"])
    assert rejected.status_code == 409 and rejected.json()["error"]["code"] == "price_changed"
    assert current_cart(auth_client, headers)["items"][0]["unit_price"] == "344.50"
    catalog_edit(Dish, "D0001", price=Decimal("343"))
    rejected_again = place(auth_client, headers, preview["confirmation_id"])
    assert rejected_again.status_code == 409
    assert rejected_again.json()["error"]["code"] == "confirmation_invalidated"
    assert order_count(engine, user_id) == 0 and current_cart(auth_client, headers) == cart


def test_restaurant_closing_after_preview_preserves_cart(auth_client, shopper, engine, catalog_edit):
    user_id, headers, cart = shopper
    preview = quote(auth_client, headers)
    catalog_edit(Restaurant, "R001", is_open=False)
    rejected = place(auth_client, headers, preview["confirmation_id"])
    assert rejected.status_code == 409 and rejected.json()["error"]["code"] == "restaurant_closed"
    current = current_cart(auth_client, headers)
    assert current["item_count"] == cart["item_count"] and current["items"][0]["is_available"] is False
    assert order_count(engine, user_id) == 0


@pytest.mark.parametrize(("profile", "code"), [
    ({"delivery_address": "42 Changed Road, Bengaluru"}, "delivery_address_changed"),
    ({"diet": "jain"}, "dish_restricted"),
])
def test_place_rechecks_profile_after_preview(auth_client, shopper, profile, code):
    _, headers, _ = shopper
    preview = quote(auth_client, headers)
    assert auth_client.put("/api/profile", headers=headers, json=profile).status_code == 200
    rejected = place(auth_client, headers, preview["confirmation_id"])
    assert rejected.status_code == 409 and rejected.json()["error"]["code"] == code
    assert current_cart(auth_client, headers)["item_count"] == 2


def test_concurrent_placement_creates_one_order(auth_client, shopper, engine):
    user_id, headers, _ = shopper
    preview = quote(auth_client, headers)
    start = Barrier(2)

    def attempt():
        start.wait(timeout=10)
        return place(auth_client, headers, preview["confirmation_id"])

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.submit(attempt), pool.submit(attempt)
        responses = sorted((first.result(timeout=20), second.result(timeout=20)), key=lambda reply: reply.status_code)
    assert [response.status_code for response in responses] == [201, 409]
    assert responses[1].json()["error"]["code"] == "confirmation_used"
    assert order_count(engine, user_id) == 1 and current_cart(auth_client, headers)["items"] == []


def test_late_write_failure_rolls_back_order_confirmation_and_cart(auth_client, shopper, engine, auth_settings):
    user_id, headers, cart = shopper
    preview = quote(auth_client, headers)

    def fail_after_cart_delete(_connection, _cursor, statement, _parameters, _context, _many):
        if statement.startswith("DELETE FROM cart_items"):
            raise RuntimeError("Simulate failure after the transactional cart delete")

    event.listen(engine, "after_cursor_execute", fail_after_cart_delete)
    try:
        with TestClient(create_app(engine, auth_settings=auth_settings), raise_server_exceptions=False) as client:
            failed = place(client, headers, preview["confirmation_id"])
            assert failed.status_code == 500
    finally:
        event.remove(engine, "after_cursor_execute", fail_after_cart_delete)

    assert current_cart(auth_client, headers) == cart and order_count(engine, user_id) == 0
    with engine.connect() as connection:
        confirmation = connection.execute(select(OrderConfirmation.status, OrderConfirmation.order_id).where(
            OrderConfirmation.id == UUID(preview["confirmation_id"]),
        )).one()
    assert confirmation.status == "pending" and confirmation.order_id is None
    assert place(auth_client, headers, preview["confirmation_id"]).status_code == 201
