"""Coverage of the catalog import, PostgreSQL constraints and HTTP paths."""

from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func, inspect, select
from sqlalchemy.exc import IntegrityError

from backend.inspect_dataset import description_flags
from backend.main import create_app
from backend.models import Cart, Dish, Order, Restaurant, User
from backend.seed_dataset import seed_catalog


def test_openapi_routes():
    paths = create_app().openapi()["paths"]
    assert set(paths) == {
        "/health", "/api/restaurants", "/api/restaurants/{restaurant_id}",
        "/api/restaurants/{restaurant_id}/menu", "/api/dishes", "/api/dishes/{dish_id}",
        "/api/auth/register", "/api/auth/login", "/api/auth/mcp-token", "/api/profile",
        "/api/cart", "/api/cart/items", "/api/cart/items/{item_id}",
        "/api/orders/preview", "/api/orders/approve", "/api/orders/place",
        "/api/orders/confirmations/{confirmation_id}/receipt", "/api/agent/orders/{order_id}/events",
        "/api/orders", "/api/orders/{order_id}", "/api/orders/{order_id}/track", "/api/orders/{order_id}/cancel",
        "/api/agent/chat", "/api/agent/conversations", "/api/agent/conversations/{conversation_id}",
        "/api/agent/conversations/{conversation_id}/messages", "/api/agent/conversations/{conversation_id}/approval",
    }


def test_database_connectivity_and_migrations(engine, client):
    with engine.connect() as connection:
        assert connection.scalar(select(1)) == 1
        assert set(inspect(connection).get_table_names()) == {
            "alembic_version", "restaurants", "dishes", "users", "user_profiles",
            "carts", "cart_items", "orders", "order_items", "order_confirmations",
            "order_status_history",
            "genie_conversations",
        }
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "reachable"}
    assert response.headers["X-Request-ID"]


def test_restaurant_insertion(engine):
    table = Restaurant.__table__
    with engine.connect() as connection, connection.begin():
        with connection.begin_nested() as trial:
            record = {
                "id": "R999", "name": "Fixture restaurant", "city": "Pune",
                "cuisine": "Healthy", "description": "Fixture description",
                "lat": Decimal("18.5204"), "lng": Decimal("73.8567"),
                "rating": Decimal("4.2"), "open_hours": "18:00-02:00", "is_open": False, "price_band": 2,
            }
            connection.execute(table.insert().values(record))
            assert dict(connection.execute(select(table).where(table.c.id == "R999")).mappings().one()) == record
            trial.rollback()


def test_dish_insertion_and_foreign_key(engine, seeded):
    table = Dish.__table__
    record = {
        "id": "D9999", "restaurant_id": "R001", "name": "Fixture dish", "veg_type": "veg",
        "jain_friendly": True, "spice_level": 0, "allergens": ["soy"], "price": Decimal("105.25"),
        "prep_minutes": 15, "rating": Decimal("4.3"),
    }
    with engine.connect() as connection, connection.begin():
        with connection.begin_nested() as trial:
            connection.execute(table.insert().values(record))
            assert dict(connection.execute(select(table).where(table.c.id == "D9999")).mappings().one()) == record
            trial.rollback()
        with pytest.raises(IntegrityError) as error, connection.begin_nested():
            connection.execute(table.insert().values({**record, "restaurant_id": "R999"}))
        assert error.value.orig.sqlstate == "23503"


def test_order_cannot_use_another_users_cart(engine):
    owner = uuid4()
    other = uuid4()
    cart_id = uuid4()
    with engine.connect() as connection, connection.begin():
        with connection.begin_nested() as trial:
            connection.execute(User.__table__.insert(), [
                {"id": owner, "email": "owner@example.test"}, {"id": other, "email": "other@example.test"},
            ])
            connection.execute(Cart.__table__.insert().values(id=cart_id, user_id=owner))
            with pytest.raises(IntegrityError) as error, connection.begin_nested():
                connection.execute(Order.__table__.insert().values(
                    id=uuid4(), user_id=other, cart_id=cart_id, total=10,
                    delivery_address="Test address",
                ))
            assert error.value.orig.sqlstate == "23503"
            trial.rollback()


def test_dataset_counts_and_preservation(engine, seeded):
    restaurants = Restaurant.__table__
    dishes = Dish.__table__
    with engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(restaurants)) == 120
        assert connection.scalar(select(func.count()).select_from(dishes)) == 3000
        assert connection.scalar(select(func.count()).select_from(dishes).where(dishes.c.spice_level == 0)) == 430
        joined = dishes.outerjoin(restaurants, dishes.c.restaurant_id == restaurants.c.id)
        assert connection.scalar(select(func.count()).select_from(joined).where(restaurants.c.id.is_(None))) == 0
        descriptions = [dict(row) for row in connection.execute(select(restaurants.c.id, restaurants.c.description)).mappings()]
        assert {flag["id"] for flag in description_flags(descriptions)} == {
            "R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118",
        }
        for ids in (("D0763", "D0774"), ("D2284", "D2286")):
            records = connection.execute(select(dishes).where(dishes.c.id.in_(ids))).mappings().all()
            assert {row["id"] for row in records} == set(ids)
            assert {key: value for key, value in records[0].items() if key != "id"} == {
                key: value for key, value in records[1].items() if key != "id"
            }


def test_seed_is_repeatable(engine, seeded, test_db_settings):
    settings, _ = test_db_settings
    for key, count in (("restaurants", 120), ("dishes", 3000)):
        assert seeded[key] == {"inserted": count, "already_present": 0, "verified": count}
    result = seed_catalog(engine, settings.seed_data_dir)
    assert result == {
        "restaurants": {"inserted": 0, "already_present": 120, "verified": 120},
        "dishes": {"inserted": 0, "already_present": 3000, "verified": 3000},
    }


def test_restaurant_search(client):
    response = client.get("/api/restaurants", params={
        "city": " bengaluru ", "cuisine": "south indian", "min_rating": 4.7,
        "price_band": 2, "is_open": True, "limit": 1,
    })
    assert response.status_code == 200
    assert [row["id"] for row in response.json()] == ["R001"]
    closed = client.get("/api/restaurants", params={"is_open": False}).json()
    assert len(closed) == 9
    assert all(not row["is_open"] for row in closed)
    assert client.get("/api/restaurants", params={"city": "Pune' OR 1=1"}).json() == []


def test_restaurant_detail_menu_and_dish(client):
    detail = client.get("/api/restaurants/R001")
    assert detail.status_code == 200
    assert detail.json()["name"] == "Chaat Hub 1"

    response = client.get("/api/restaurants/R001/menu")
    assert response.status_code == 200
    menu = response.json()
    assert menu["restaurant_id"] == "R001"
    assert menu["delivery_eta_minutes"] is None
    assert len(menu["dishes"]) == 25
    first = menu["dishes"][0]
    assert first == {
        "id": "D0001", "restaurant_id": "R001", "name": "Mysore Masala Dosa", "veg_type": "veg",
        "jain_friendly": False, "spice_level": 4, "allergens": [], "price": "343",
        "prep_minutes": 10, "rating": 4.1, "is_orderable": True, "delivery_eta_minutes": None,
    }
    dish = client.get("/api/dishes/D0001")
    assert dish.status_code == 200
    assert dish.json() == first


@pytest.mark.parametrize(("path", "status"), [
    ("/api/restaurants/R999", 404), ("/api/restaurants/bad", 422),
    ("/api/restaurants/R999/menu", 404), ("/api/restaurants/bad/menu", 422),
    ("/api/dishes/D9999", 404), ("/api/dishes/bad", 422),
    ("/api/restaurants?min_rating=7", 422), ("/api/restaurants?price_band=0", 422),
    ("/api/restaurants?limit=201", 422), ("/api/restaurants?city=%20%20", 422),
])
def test_invalid_requests(client, path, status):
    response = client.get(path)
    assert response.status_code == status
    assert response.json()["error"]["code"] == ("not_found" if status == 404 else "invalid_request")
