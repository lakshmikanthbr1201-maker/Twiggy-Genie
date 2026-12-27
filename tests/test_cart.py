"""Cart API tests using migrated and seeded isolated PostgreSQL schemas."""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, func, select, update

from backend.models import Cart, CartItem, Dish, Restaurant
from backend.schemas import MAX_CART_ITEM_QUANTITY


def sign_in(client, **profile):
    credentials = {"email": f"{uuid4().hex}@example.com", "password": "fern market cardamom parade"}
    registration = client.post("/api/auth/register", json={"name": "Cart User", **credentials})
    assert registration.status_code == 201
    login = client.post("/api/auth/login", json=credentials)
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    if profile:
        assert client.put("/api/profile", headers=headers, json=profile).status_code == 200
    return UUID(registration.json()["id"]), headers


@pytest.fixture
def shopper(auth_client, seeded):
    return sign_in(auth_client)


def add(client, headers, dish_id="D0001", quantity=1):
    return client.post("/api/cart/items", headers=headers, json={"dish_id": dish_id, "quantity": quantity})


def current_cart(client, headers):
    response = client.get("/api/cart", headers=headers)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    return response.json()


def other_open_dish(client):
    rows = client.get("/api/dishes", params={"limit": 200}).json()
    return next(row for row in rows if row["restaurant_id"] != "R001")


def test_view_empty_cart_and_add_first_dish(auth_client, shopper):
    _, headers = shopper
    empty = current_cart(auth_client, headers)
    assert empty == {
        "cart_id": empty["cart_id"], "restaurants": [], "items": [], "item_count": 0,
        "subtotal": "0", "estimated_total": "0", "total_basis": "item_subtotal",
    }
    response = add(auth_client, headers, quantity=2)
    assert response.status_code == 200
    cart = response.json()
    assert cart["cart_id"] == empty["cart_id"]
    assert cart["restaurants"] == [{
        "id": "R001", "name": "Chaat Hub 1", "city": "Bengaluru", "cuisine": "South Indian",
        "open_hours": "10:00-23:00", "is_open": True,
    }]
    assert cart["items"] == [{
        "item_id": f"{cart['cart_id']}:D0001", "dish_id": "D0001", "restaurant_id": "R001",
        "name": "Mysore Masala Dosa", "quantity": 2, "unit_price": "343", "item_total": "686",
        "is_available": True, "matches_profile": True, "allergen_data_available": False,
    }]
    assert cart["item_count"] == 2 and cart["subtotal"] == cart["estimated_total"] == "686"
    assert current_cart(auth_client, headers) == cart


def test_add_multiple_dishes_and_increment_existing_line(auth_client, shopper):
    _, headers = shopper
    first = add(auth_client, headers, quantity=2)
    assert first.status_code == 200
    assert add(auth_client, headers, dish_id="D0002").status_code == 200
    repeated = add(auth_client, headers, quantity=3)
    assert repeated.status_code == 200
    cart = repeated.json()
    assert cart["item_count"] == 6
    assert [(item["dish_id"], item["quantity"]) for item in cart["items"]] == [("D0001", 5), ("D0002", 1)]
    assert cart["items"][0]["item_id"] == first.json()["items"][0]["item_id"]
    assert Decimal(cart["subtotal"]) == sum(Decimal(item["unit_price"]) * item["quantity"] for item in cart["items"])


def test_update_quantity_recalculates_totals_and_is_idempotent(auth_client, shopper):
    _, headers = shopper
    item = add(auth_client, headers).json()["items"][0]
    path = f"/api/cart/items/{item['item_id']}"
    first = auth_client.put(path, json={"quantity": 4}, headers=headers)
    assert first.status_code == 200
    cart = first.json()
    assert cart["items"][0]["quantity"] == cart["item_count"] == 4
    assert cart["subtotal"] == cart["estimated_total"] == cart["items"][0]["item_total"] == "1372"
    assert auth_client.put(path, json={"quantity": 4}, headers=headers).json() == cart


def test_remove_item_and_clear_cart(auth_client, shopper):
    _, headers = shopper
    assert add(auth_client, headers).status_code == 200
    before = add(auth_client, headers, dish_id="D0002", quantity=2).json()
    item_id = before["items"][0]["item_id"]
    response = auth_client.delete(f"/api/cart/items/{item_id}", headers=headers)
    assert response.status_code == 200
    remaining = response.json()
    assert remaining["item_count"] == 2 and remaining["items"] == [before["items"][1]]
    assert auth_client.delete(f"/api/cart/items/{item_id}", headers=headers).status_code == 404
    cleared = auth_client.delete("/api/cart", headers=headers)
    assert cleared.status_code == 200
    assert cleared.json() == current_cart(auth_client, headers) == {
        "cart_id": before["cart_id"], "restaurants": [], "items": [], "item_count": 0,
        "subtotal": "0", "estimated_total": "0", "total_basis": "item_subtotal",
    }
    second = other_open_dish(auth_client)
    assert add(auth_client, headers, dish_id=second["id"]).json()["restaurants"][0]["id"] == second["restaurant_id"]


def test_nonexistent_dish_rolls_back_cart_creation(auth_client, shopper, engine):
    user_id, headers = shopper
    response = add(auth_client, headers, dish_id="D9999")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "dish_not_found"
    with engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(Cart).where(Cart.user_id == user_id)) == 0


def test_closed_restaurant_dish_is_rejected(auth_client, shopper):
    _, headers = shopper
    closed_id = auth_client.get("/api/restaurants", params={"is_open": False}).json()[0]["id"]
    dish_id = auth_client.get(f"/api/restaurants/{closed_id}/menu").json()["dishes"][0]["id"]
    response = add(auth_client, headers, dish_id=dish_id)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "restaurant_closed"
    assert current_cart(auth_client, headers)["items"] == []


@pytest.mark.parametrize(("profile", "dish_filter"), [
    ({"diet": "veg"}, {"diet": "egg"}),
    ({"diet": "veg"}, {"diet": "nonveg"}),
    ({"diet": "egg"}, {"diet": "nonveg"}),
    ({"diet": "jain"}, {"diet": "veg", "jain_friendly": False}),
])
def test_incompatible_profile_cannot_add_dish(auth_client, seeded, profile, dish_filter):
    _, headers = sign_in(auth_client, **profile)
    rows = auth_client.get("/api/dishes", params={**dish_filter, "limit": 200}).json()
    if profile.get("diet") == "veg" and dish_filter["diet"] == "egg":
        rows = [row for row in rows if row["veg_type"] == "egg"]
    response = add(auth_client, headers, dish_id=rows[0]["id"])
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "dish_restricted"
    assert current_cart(auth_client, headers)["items"] == []


def test_legacy_allergy_does_not_prevent_adding_or_updating(auth_client, seeded):
    _, headers = sign_in(auth_client, allergens=["peanuts", "sesame"])
    menu = auth_client.get("/api/restaurants/R001/menu").json()["dishes"]
    dish = next(row for row in menu if "peanut" in row["allergens"])
    response = add(auth_client, headers, dish_id=dish["id"])
    assert response.status_code == 200
    line = response.json()["items"][0]
    updated = auth_client.put(f"/api/cart/items/{line['item_id']}", headers=headers, json={"quantity": 2})
    assert updated.status_code == 200
    assert Decimal(updated.json()["subtotal"]) == 2 * Decimal(dish["price"])


def test_restaurant_conflict_preserves_cart(auth_client, shopper):
    _, headers = shopper
    before = add(auth_client, headers, quantity=2).json()
    other = other_open_dish(auth_client)
    rejected = add(auth_client, headers, dish_id=other["id"])
    assert rejected.status_code == 409
    assert rejected.json()["error"] == {
        "code": "cart_restaurant_conflict", "message": "Your cart already contains items from another restaurant.",
        "details": {"current_restaurant_ids": ["R001"], "requested_restaurant_id": other["restaurant_id"]},
    }
    assert current_cart(auth_client, headers) == before


@pytest.mark.parametrize("quantity", [0, -1, 1.25, "2", True, MAX_CART_ITEM_QUANTITY + 1])
def test_invalid_quantities_rejected_when_adding_and_updating(auth_client, shopper, quantity):
    _, headers = shopper
    before = add(auth_client, headers).json()
    item_id = before["items"][0]["item_id"]
    assert add(auth_client, headers, quantity=quantity).status_code == 422
    assert auth_client.put(f"/api/cart/items/{item_id}", headers=headers, json={"quantity": quantity}).status_code == 422
    assert current_cart(auth_client, headers) == before


def test_quantity_overflow_and_client_prices_are_rejected(auth_client, shopper):
    _, headers = shopper
    before = add(auth_client, headers, quantity=MAX_CART_ITEM_QUANTITY).json()
    rejected = add(auth_client, headers)
    assert rejected.status_code == 422 and rejected.json()["error"]["code"] == "cart_quantity_limit"
    tampered = auth_client.post("/api/cart/items", headers=headers, json={
        "dish_id": "D0002", "quantity": 1, "unit_price": "0.01", "cart_id": before["cart_id"],
    })
    assert tampered.status_code == 422
    assert current_cart(auth_client, headers) == before


def test_totals_are_exact_for_fractional_and_wide_database_prices(auth_client, shopper, engine):
    _, headers = shopper
    fixtures = [
        {"id": "D9901", "name": "Fractional price fixture", "price": Decimal("0.10")},
        {"id": "D9902", "name": "Wide price fixture", "price": Decimal("12345678901234567890.123456789")},
    ]
    ids = [fixture["id"] for fixture in fixtures]
    with engine.begin() as connection:
        connection.execute(Dish.__table__.insert(), [
            {**fixture, "restaurant_id": "R001", "veg_type": "veg", "jain_friendly": True,
             "spice_level": 0, "allergens": [], "prep_minutes": 10, "rating": Decimal("4.0")}
            for fixture in fixtures
        ])
    try:
        first = add(auth_client, headers, dish_id=ids[0], quantity=3)
        assert first.status_code == 200 and first.json()["subtotal"] == "0.30"
        second = add(auth_client, headers, dish_id=ids[1], quantity=3)
        assert second.status_code == 200
        assert second.json()["subtotal"] == second.json()["estimated_total"] == "37037036703703703670.670370367"
    finally:
        auth_client.delete("/api/cart", headers=headers)
        with engine.begin() as connection:
            connection.execute(delete(Dish).where(Dish.id.in_(ids)))


def test_cart_rechecks_increases_after_profile_or_availability_changes(auth_client, shopper, engine):
    _, headers = shopper
    line = add(auth_client, headers, quantity=2).json()["items"][0]
    path = f"/api/cart/items/{line['item_id']}"
    assert auth_client.put("/api/profile", headers=headers, json={"diet": "jain"}).status_code == 200
    assert current_cart(auth_client, headers)["items"][0]["matches_profile"] is False
    blocked = auth_client.put(path, headers=headers, json={"quantity": 3})
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "dish_restricted"
    assert auth_client.put("/api/profile", headers=headers, json={"diet": None}).status_code == 200
    with engine.begin() as connection:
        connection.execute(update(Restaurant).where(Restaurant.id == "R001").values(is_open=False))
    try:
        assert current_cart(auth_client, headers)["items"][0]["is_available"] is False
        blocked = auth_client.put(path, headers=headers, json={"quantity": 3})
        assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "restaurant_closed"
        decreased = auth_client.put(path, headers=headers, json={"quantity": 1})
        assert decreased.status_code == 200 and decreased.json()["item_count"] == 1
        assert auth_client.delete(path, headers=headers).json()["items"] == []
    finally:
        with engine.begin() as connection:
            connection.execute(update(Restaurant).where(Restaurant.id == "R001").values(is_open=True))


@pytest.mark.parametrize(("method", "path", "body"), [
    ("GET", "/api/cart", None),
    ("POST", "/api/cart/items", {"dish_id": "D0001", "quantity": 1}),
    ("PUT", "/api/cart/items/11111111-1111-1111-1111-111111111111:D0001", {"quantity": 1}),
    ("DELETE", "/api/cart/items/11111111-1111-1111-1111-111111111111:D0001", None),
    ("DELETE", "/api/cart", None),
])
def test_cart_routes_require_authentication(auth_client, method, path, body):
    response = auth_client.request(method, path, json=body)
    assert response.status_code == 401 and response.headers["WWW-Authenticate"] == "Bearer"


def test_cross_user_cart_isolation_with_the_same_dish(auth_client, shopper):
    first_id, first_headers = shopper
    _, second_headers = sign_in(auth_client)
    first = add(auth_client, first_headers, quantity=3).json()
    second = add(auth_client, second_headers, quantity=2).json()
    assert first["cart_id"] != second["cart_id"]
    stolen_path = f"/api/cart/items/{first['items'][0]['item_id']}"
    assert auth_client.get("/api/cart", headers=second_headers, params={"user_id": str(first_id)}).json() == second
    assert auth_client.put(stolen_path, headers=second_headers, json={"quantity": 10}).status_code == 404
    assert auth_client.delete(stolen_path, headers=second_headers).status_code == 404
    assert current_cart(auth_client, second_headers) == second
    assert auth_client.delete("/api/cart", headers=second_headers).json()["item_count"] == 0
    assert current_cart(auth_client, first_headers) == first


def test_invalid_or_missing_item_ids(auth_client, shopper):
    _, headers = shopper
    cart = current_cart(auth_client, headers)
    assert auth_client.delete("/api/cart/items/not-an-id", headers=headers).status_code == 422
    missing = auth_client.put(f"/api/cart/items/{cart['cart_id']}:D0001", headers=headers, json={"quantity": 1})
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "cart_item_not_found"
    assert add(auth_client, headers, dish_id="dish").status_code == 422


def test_concurrent_first_adds_increment_one_active_cart_and_line(auth_client, shopper, engine):
    user_id, headers = shopper
    workers = 6
    start = Barrier(workers)

    def increment():
        start.wait(timeout=10)
        return add(auth_client, headers)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        replies = [future.result(timeout=20) for future in [pool.submit(increment) for _ in range(workers)]]
    assert all(response.status_code == 200 for response in replies)
    carts = [response.json() for response in replies]
    assert len({cart["cart_id"] for cart in carts}) == 1
    assert sorted(cart["item_count"] for cart in carts) == list(range(1, workers + 1))
    final = current_cart(auth_client, headers)
    assert len(final["items"]) == 1 and final["items"][0]["quantity"] == workers
    with engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(Cart).where(
            Cart.user_id == user_id, Cart.status == "active",
        )) == 1
        assert connection.scalar(select(func.count()).select_from(CartItem).where(
            CartItem.cart_id == UUID(final["cart_id"]),
        )) == 1


def test_concurrent_restaurant_conflict_does_not_mix_carts(auth_client, shopper):
    _, headers = shopper
    foreign = other_open_dish(auth_client)
    start = Barrier(2)

    def attempt(dish_id):
        start.wait(timeout=10)
        return add(auth_client, headers, dish_id=dish_id)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(attempt, "D0001")
        second = pool.submit(attempt, foreign["id"])
        replies = sorted((first.result(timeout=20), second.result(timeout=20)), key=lambda reply: reply.status_code)
    assert [reply.status_code for reply in replies] == [200, 409]
    assert replies[1].json()["error"]["code"] == "cart_restaurant_conflict"
    assert current_cart(auth_client, headers) == replies[0].json()
