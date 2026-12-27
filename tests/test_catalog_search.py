"""Search integration coverage using the seeded PostgreSQL test catalog."""

from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import event


def results(client, endpoint, *, params=None, headers=None):
    response = client.get(f"/api/{endpoint}", params=params, headers=headers)
    assert response.status_code == 200, response.json()
    return response.json()


@pytest.mark.parametrize(("query", "field", "expected"), [
    ({"city": " pune "}, "city", "Pune"),
    ({"cuisine": "sOuTh InDiAn"}, "cuisine", "South Indian"),
])
def test_restaurant_city_and_cuisine(client, query, field, expected):
    rows = results(client, "restaurants", params=query)
    assert rows and {row[field] for row in rows} == {expected}


def test_restaurant_rating_and_maximum_band(client):
    rows = results(client, "restaurants", params={"min_rating": "4.5", "max_price_band": 2})
    assert rows and all(row["rating"] >= 4.5 and row["price_band"] <= 2 for row in rows)
    assert {row["price_band"] for row in rows} == {1, 2}


def test_restaurant_vegetarian_availability(client):
    rows = results(client, "restaurants", params={
        "city": "Bengaluru", "cuisine": "South Indian", "vegetarian_friendly": True, "is_open": True,
    })
    assert "R001" in {row["id"] for row in rows}
    for row in rows:
        menu = results(client, f"restaurants/{row['id']}/menu")
        assert row["is_open"] and row["is_orderable"]
        assert row["open_hours"] and row["delivery_eta_minutes"] is None
        assert any(dish["veg_type"] == "veg" for dish in menu["dishes"])
    without_veg = results(client, "restaurants", params={"vegetarian_friendly": False})
    assert "R001" not in {row["id"] for row in without_veg}


def test_combined_dish_filters(client):
    rows = results(client, "dishes", params=[
        ("restaurant_id", "R001"), ("city", "Bengaluru"), ("cuisine", "south indian"),
        ("diet", "vegetarian"), ("max_price", "343"), ("min_rating", "4.1"), ("spice_level", 4),
        ("max_prep_minutes", 10), ("excluded_allergens", "peanut"), ("excluded_allergens", "dairy"),
    ])
    assert "D0001" in {row["id"] for row in rows}
    for row in rows:
        assert row["restaurant_id"] == "R001" and row["veg_type"] == "veg"
        assert Decimal(row["price"]) <= 343 and row["rating"] >= 4.1
        assert row["spice_level"] == 4 and row["prep_minutes"] <= 10
        assert not {"peanut", "dairy"}.intersection(row["allergens"])


@pytest.mark.parametrize(("query", "diet_types"), [
    ({"diet": "vegetarian"}, {"veg"}),
    ({"diet": "non-vegetarian"}, {"nonveg"}),
    ({"diet": "eggetarian"}, {"veg", "egg"}),
    ({"diet": "jain"}, {"veg"}),
    ({"jain_friendly": True}, {"veg"}),
])
def test_diet_rules(client, query, diet_types):
    rows = results(client, "dishes", params={**query, "limit": 200})
    assert rows and {row["veg_type"] for row in rows} == diet_types
    if query in ({"diet": "jain"}, {"jain_friendly": True}):
        assert all(row["jain_friendly"] for row in rows)


@pytest.mark.parametrize(("requested", "excluded"), [
    (["peanut"], {"peanut"}),
    (["peanuts", "dairy", "soy"], {"peanut", "dairy", "soy"}),
])
def test_allergen_exclusion_removes_rows(client, requested, excluded):
    menu = results(client, "restaurants/R001/menu")["dishes"]
    assert any(excluded.intersection(row["allergens"]) for row in menu)
    pairs = [("restaurant_id", "R001"), *[("excluded_allergens", label) for label in requested]]
    rows = results(client, "dishes", params=pairs)
    assert rows == [row for row in menu if not excluded.intersection(row["allergens"])]


def test_specific_spice_level_never_matches_unclassified_spice(client):
    unfiltered = results(client, "dishes", params={"restaurant_id": "R001"})
    assert any(row["spice_level"] == 0 for row in unfiltered)
    level_four = results(client, "dishes", params={"restaurant_id": "R001", "spice_level": 4})
    assert level_four and level_four == [row for row in unfiltered if row["spice_level"] == 4]


def test_maximum_dish_price_and_preparation_time(client):
    menu = results(client, "restaurants/R001/menu")["dishes"]
    affordable = results(client, "dishes", params={"restaurant_id": "R001", "max_price": 300})
    quick = results(client, "dishes", params={"restaurant_id": "R001", "max_prep_minutes": 15})
    assert 0 < len(affordable) < len(menu) and affordable == [row for row in menu if Decimal(row["price"]) <= 300]
    assert 0 < len(quick) < len(menu) and quick == [row for row in menu if row["prep_minutes"] <= 15]


def test_closed_restaurants_are_browsable_but_not_orderable(client):
    closed = results(client, "restaurants", params={"is_open": False})
    assert len(closed) == 9 and all(row["is_orderable"] is False for row in closed)
    restaurant_id = closed[0]["id"]
    rows = results(client, "dishes", params={"limit": 200})
    assert rows and all(row["is_orderable"] and row["restaurant_id"] != restaurant_id for row in rows)
    assert results(client, "dishes", params={"restaurant_id": restaurant_id}) == []
    menu = results(client, f"restaurants/{restaurant_id}/menu")
    assert menu["open_hours"] == closed[0]["open_hours"] and menu["is_open"] is False
    assert menu["dishes"] and all(row["is_orderable"] is False for row in menu["dishes"])
    assert results(client, f"dishes/{menu['dishes'][0]['id']}")["is_orderable"] is False


@pytest.mark.parametrize("endpoint", ["restaurants", "dishes"])
def test_pagination_is_stable(client, endpoint):
    full = results(client, endpoint, params={"limit": 14})
    first = results(client, endpoint, params={"limit": 7})
    second = results(client, endpoint, params={"limit": 7, "offset": 7})
    assert len(first) == len(second) == 7 and first + second == full
    ids = [row["id"] for row in full]
    assert ids == sorted(set(ids))


@pytest.mark.parametrize(("path", "status"), [
    ("/api/restaurants?max_price_band=5", 422),
    ("/api/restaurants?vegetarian_friendly=invalid", 422),
    ("/api/restaurants?max_delivery_eta=0", 422),
    ("/api/dishes?restaurant_id=bad", 422),
    ("/api/dishes?restaurant_id=R999", 404),
    ("/api/dishes?diet=invalid", 422),
    ("/api/dishes?spice_level=0", 422),
    ("/api/dishes?spice_level=6", 422),
    ("/api/dishes?max_price=-1", 422),
    ("/api/dishes?min_rating=NaN", 422),
    ("/api/dishes?max_prep_minutes=0", 422),
    ("/api/dishes?excluded_allergens=two%20words", 422),
    ("/api/dishes?offset=-1", 422),
    ("/api/dishes?is_open=false", 422),
])
def test_search_validation(client, path, status):
    response = client.get(path)
    assert response.status_code == status
    assert response.json()["error"]["code"] == ("invalid_request" if status == 422 else "not_found")


@pytest.mark.parametrize("path", [
    "/api/dishes?diet=veg&diet=nonveg",
    "/api/dishes?jain_friendly=true&jain_friendly=false",
    "/api/restaurants?is_open=true&is_open=false",
])
def test_repeated_scalar_filters_are_rejected(client, path):
    assert client.get(path).status_code == 422


def test_catalog_queries_do_not_expand_by_result_count(client, engine):
    statements = []

    def capture(_conn, _cursor, statement, _params, _context, _many):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", capture)
    try:
        restaurants = results(client, "restaurants", params={"vegetarian_friendly": True, "limit": 20})
        dishes = results(client, "dishes", params={"limit": 20})
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert len(restaurants) == len(dishes) == 20
    assert len(statements) == 2


def sign_in_with_profile(client, **profile):
    credentials = {"email": f"{uuid4().hex}@example.com", "password": "rain market coriander tram"}
    registered = client.post("/api/auth/register", json={"name": "Search User", **credentials})
    assert registered.status_code == 201
    logged_in = client.post("/api/auth/login", json=credentials)
    assert logged_in.status_code == 200
    headers = {"Authorization": f"Bearer {logged_in.json()['access_token']}"}
    assert client.put("/api/profile", headers=headers, json=profile).status_code == 200
    return registered.json()["id"], headers


def test_profile_diet_and_allergens_cannot_be_weakened(auth_client, seeded):
    _, headers = sign_in_with_profile(auth_client, diet="jain", allergens=["peanut"])
    response = auth_client.get("/api/dishes", headers=headers)
    assert response.status_code == 200
    assert "Authorization" in response.headers["Vary"]
    assert "no-store" in response.headers["Cache-Control"]
    allowed = response.json()
    assert allowed and all(row["jain_friendly"] and row["veg_type"] == "veg" for row in allowed)
    assert all("peanut" not in row["allergens"] for row in allowed)
    assert results(auth_client, "dishes", headers=headers, params={"diet": "nonveg"}) == []
    assert results(auth_client, "dishes", headers=headers, params={"jain_friendly": False}) == []
    stricter = results(auth_client, "dishes", headers=headers, params={"diet": "egg", "excluded_allergens": "dairy"})
    assert stricter and all(row["jain_friendly"] and row["veg_type"] == "veg" for row in stricter)
    assert all(not {"peanut", "dairy"}.intersection(row["allergens"]) for row in stricter)
    menu = results(auth_client, "restaurants/R001/menu", headers=headers)
    assert menu["dishes"] and all(row["jain_friendly"] and "peanut" not in row["allergens"] for row in menu["dishes"])
    blocked = auth_client.get("/api/dishes/D0001", headers=headers)
    assert blocked.status_code == 404
    assert "Authorization" in blocked.headers["Vary"] and "no-store" in blocked.headers["Cache-Control"]
    assert results(auth_client, f"dishes/{allowed[0]['id']}", headers=headers) == allowed[0]


def test_profile_city_and_budget_are_defaults_and_profiles_are_isolated(auth_client, seeded):
    first_id, first = sign_in_with_profile(auth_client, diet="veg", allergens=["peanut"], city="Pune", default_budget="160")
    _, second = sign_in_with_profile(auth_client, diet="nonveg", city="Delhi", default_budget="300")
    first_restaurants = results(auth_client, "restaurants", headers=first)
    second_restaurants = results(auth_client, "restaurants", headers=second)
    assert first_restaurants and {row["city"] for row in first_restaurants} == {"Pune"}
    assert second_restaurants and {row["city"] for row in second_restaurants} == {"Delhi"}
    rows = results(auth_client, "dishes", headers=first)
    assert rows and all(row["veg_type"] == "veg" and Decimal(row["price"]) <= 160 for row in rows)
    assert {row["restaurant_id"] for row in rows} <= {row["id"] for row in first_restaurants}
    second_rows = results(auth_client, "dishes", headers=second)
    assert second_rows and {row["veg_type"] for row in second_rows} == {"nonveg"}
    assert {row["restaurant_id"] for row in second_rows} <= {row["id"] for row in second_restaurants}
    explicit = results(auth_client, "dishes", headers=first, params={"city": "Delhi", "max_price": 500, "limit": 200})
    assert explicit and any(Decimal(row["price"]) > 160 for row in explicit)
    assert all(row["veg_type"] == "veg" and "peanut" not in row["allergens"] for row in explicit)
    assert auth_client.get("/api/dishes", headers=second, params={"user_id": first_id}).status_code == 422
    assert results(auth_client, "dishes", headers=second, params={"diet": "veg"})


def test_unknown_allergy_is_not_treated_as_unrestricted(auth_client, seeded):
    _, headers = sign_in_with_profile(auth_client, allergens=["sesame"])
    assert results(auth_client, "dishes", params={"excluded_allergens": "sesame"}) == []
    assert results(auth_client, "dishes", headers=headers) == []
    assert results(auth_client, "restaurants", headers=headers) == []


@pytest.mark.parametrize("authorization", ["Bearer invalid-token", "Basic credentials"])
def test_invalid_credentials_do_not_fall_back_to_anonymous(auth_client, seeded, authorization):
    response = auth_client.get("/api/dishes", headers={"Authorization": authorization})
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
