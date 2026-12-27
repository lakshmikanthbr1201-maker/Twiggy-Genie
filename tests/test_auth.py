"""Authentication and profile integration coverage on isolated PostgreSQL."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import logging
from secrets import token_urlsafe
from uuid import UUID, uuid4

from argon2 import PasswordHasher
from fastapi.testclient import TestClient
import jwt
import pytest
from sqlalchemy import select, update

from backend.auth import JWT_ALGORITHM, JWT_AUDIENCE, JWT_ISSUER
from backend.config import AuthSettings
from backend.main import create_app
from backend.models import User, UserProfile


PASSWORD = "ring-road saffron tamarind 27"


def registration(**overrides):
    return {"name": "Genie User", "email": f"{uuid4().hex}@example.com", "password": PASSWORD, **overrides}


def create_account(client):
    payload = registration()
    registered = client.post("/api/auth/register", json=payload)
    assert registered.status_code == 201
    logged_in = client.post("/api/auth/login", json={"email": payload["email"], "password": payload["password"]})
    assert logged_in.status_code == 200
    account = registered.json()
    return account, {"Authorization": f"Bearer {logged_in.json()['access_token']}"}


@pytest.fixture
def account(auth_client):
    return create_account(auth_client)


def issue_test_token(settings, user_id, *, issued=None, expires=None, key=None, algorithm=JWT_ALGORITHM, **overrides):
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {"sub": user_id, "iat": issued or now, "exp": expires or now + timedelta(minutes=7),
         "iss": JWT_ISSUER, "aud": JWT_AUDIENCE, **overrides},
        key or settings.jwt_secret.get_secret_value(), algorithm=algorithm,
    )


@pytest.mark.parametrize("password", ["ink-7!Ax", PASSWORD, "aB!7" * 32])
def test_registration_hashes_password_and_creates_profile(auth_client, engine, password):
    payload = registration(name="  Genie User  ", password=password)
    response = auth_client.post("/api/auth/register", json=payload)
    assert response.status_code == 201
    assert response.headers["Cache-Control"] == "no-store"
    body = response.json()
    assert body == {"id": body["id"], "email": payload["email"], "name": "Genie User"}
    with engine.connect() as connection:
        user_id = UUID(body["id"])
        stored = connection.execute(
            select(User.password_hash, User.is_active).where(User.id == user_id)
        ).one()
        assert stored.password_hash.startswith("$argon2id$")
        assert stored.password_hash != payload["password"]
        assert PasswordHasher().verify(stored.password_hash, payload["password"])
        assert stored.is_active
        assert connection.scalar(select(UserProfile.display_name).where(UserProfile.user_id == user_id)) == body["name"]
    login = auth_client.post("/api/auth/login", json={"email": payload["email"], "password": password})
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    assert auth_client.get("/api/profile", headers=headers).json()["user_id"] == body["id"]


def test_migration_preserves_existing_users_and_profiles(legacy_engine, auth_settings):
    engine, upgrade = legacy_engine
    user_id = uuid4()
    email = "legacy@example.com"
    with engine.begin() as connection:
        connection.execute(User.__table__.insert().values(id=user_id, email=email))
        connection.execute(UserProfile.__table__.insert().values(
            user_id=user_id, display_name="Legacy user", city="Pune", diet="jain", allergens=["peanut"],
        ))
    upgrade()
    with engine.connect() as connection:
        user = connection.execute(select(User.__table__).where(User.id == user_id)).one()
        profile = connection.execute(select(UserProfile.__table__).where(UserProfile.user_id == user_id)).one()
    assert user.email == email and user.is_active and user.password_hash is None
    assert (profile.display_name, profile.city, profile.diet, profile.allergens) == (
        "Legacy user", "Pune", "jain", ["peanut"],
    )
    assert profile.allergy_information_status == "reported" and profile.first_name is None
    assert profile.default_budget is None and profile.delivery_address is None
    with TestClient(create_app(engine, auth_settings=auth_settings)) as client:
        assert client.post("/api/auth/login", json={"email": email, "password": PASSWORD}).status_code == 401


def test_catalog_stays_available_when_authentication_is_unconfigured(engine):
    with TestClient(create_app(engine, auth_settings=AuthSettings(jwt_secret=None))) as client:
        assert client.get("/health").status_code == 200
        assert client.post("/api/auth/login", json={"email": "user@example.com", "password": PASSWORD}).status_code == 503


def test_duplicate_email_is_case_insensitive(auth_client):
    payload = registration()
    assert auth_client.post("/api/auth/register", json=payload).status_code == 201
    duplicate = {"name": "Other", "email": payload["email"].upper(), "password": payload["password"]}
    assert auth_client.post("/api/auth/register", json=duplicate).status_code == 409
    assert auth_client.post("/api/auth/login", json={
        "email": duplicate["email"], "password": payload["password"],
    }).status_code == 200


@pytest.mark.parametrize(("field", "value"), [
    ("email", "invalid-address"), ("password", "weak"), ("password", "few-7!x"), ("password", "password"),
    ("password", "passwordpassword"), ("password", "a" * 129), ("name", "   "),
])
def test_registration_validates_input(auth_client, field, value):
    response = auth_client.post("/api/auth/register", json=registration(**{field: value}))
    assert response.status_code == 422
    assert response.json()["error"]["fields"] == [f"body.{field}"]


def test_existing_short_password_can_sign_in(auth_client, engine):
    credentials = registration(password="old-7!x")
    with engine.begin() as connection:
        connection.execute(User.__table__.insert().values(
            id=uuid4(), email=credentials["email"],
            password_hash=PasswordHasher().hash(credentials["password"]),
        ))
    reply = auth_client.post("/api/auth/login", json={"email": credentials["email"], "password": credentials["password"]})
    assert reply.status_code == 200
    headers = {"Authorization": f"Bearer {reply.json()['access_token']}"}
    assert auth_client.get("/api/profile", headers=headers).status_code == 200


def test_login_issues_signed_token_without_logging_credentials(auth_client, auth_settings, account, caplog):
    user, _ = account
    with caplog.at_level(logging.INFO, logger="twiggy.commerce"):
        response = auth_client.post("/api/auth/login", json={"email": user["email"], "password": PASSWORD})
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    token = response.json()
    assert token["token_type"] == "bearer"
    assert token["expires_in"] == 420
    claims = jwt.decode(
        token["access_token"], auth_settings.jwt_secret.get_secret_value(), algorithms=[JWT_ALGORITHM],
        issuer=JWT_ISSUER, audience=JWT_AUDIENCE,
    )
    assert claims["sub"] == user["id"]
    assert claims["exp"] - claims["iat"] == 420
    assert claims.keys() == {"sub", "iat", "exp", "iss", "aud"}
    assert caplog.records
    for secret in (PASSWORD, token["access_token"], user["email"]):
        assert secret not in caplog.text


def test_bad_credentials_have_same_response(auth_client, account):
    user, _ = account
    wrong = auth_client.post("/api/auth/login", json={"email": user["email"], "password": "incorrect"})
    unknown = auth_client.post("/api/auth/login", json={"email": "missing@example.com", "password": "incorrect"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json() == {"error": {"code": "unauthorized", "message": "Invalid email or password."}}
    assert wrong.headers["WWW-Authenticate"] == "Bearer"


@pytest.mark.parametrize("method", ["GET", "PUT"])
def test_profile_requires_authentication(auth_client, method):
    kwargs = {"json": {"city": "Pune"}} if method == "PUT" else {}
    response = auth_client.request(method, "/api/profile", **kwargs)
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_profile_get_uses_token_subject(auth_client, account):
    user, headers = account
    response = auth_client.get("/api/profile", headers=headers)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert response.json() == {
        "user_id": user["id"], "display_name": user["name"], "diet": None, "allergens": [],
        "city": None, "delivery_address": None, "default_budget": None, "latitude": None, "longitude": None,
        "first_name": None, "last_name": None, "gender": None, "other_allergies": [],
        "allergy_information_status": "not_provided", "preferred_cuisines": [], "preferred_food_categories": [],
        "spice_preference": None, "use_order_history": True,
    }


@pytest.mark.parametrize("kind", [
    "wrong-signature", "wrong-algorithm", "expired", "wrong-audience", "unknown-user", "malformed",
])
def test_invalid_tokens_are_rejected(auth_client, auth_settings, account, kind):
    user, _ = account
    now = datetime.now(timezone.utc)
    token = {
        "wrong-signature": lambda: issue_test_token(auth_settings, user["id"], key=token_urlsafe(32)),
        "wrong-algorithm": lambda: issue_test_token(auth_settings, user["id"], algorithm="HS384"),
        "expired": lambda: issue_test_token(auth_settings, user["id"], issued=now - timedelta(minutes=8),
                                             expires=now - timedelta(minutes=1)),
        "wrong-audience": lambda: issue_test_token(auth_settings, user["id"], aud="another-api"),
        "unknown-user": lambda: issue_test_token(auth_settings, str(uuid4())),
        "malformed": lambda: "not-a-token",
    }[kind]()
    response = auth_client.get("/api/profile", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_deactivated_user_cannot_login_or_reuse_token(auth_client, engine, account):
    user, headers = account
    with engine.begin() as connection:
        connection.execute(update(User).where(User.id == UUID(user["id"])).values(is_active=False))
    assert auth_client.get("/api/profile", headers=headers).status_code == 401
    assert auth_client.post("/api/auth/login", json={"email": user["email"], "password": PASSWORD}).status_code == 401


def test_profile_persists_updates_and_allergens(auth_client, engine, account):
    user, headers = account
    updates = {
        "display_name": "Genie", "diet": "Jain", "allergens": ["tree_nut", "peanut"],
        "city": "Pune", "delivery_address": "Example Road\nSuite 10",
        "default_budget": "350.50", "latitude": "18.5204", "longitude": "73.8567",
    }
    response = auth_client.put("/api/profile", headers=headers, json=updates)
    assert response.status_code == 200
    expected = {**updates, "user_id": user["id"], "diet": "jain", "latitude": 18.5204, "longitude": 73.8567,
                "first_name": None, "last_name": None, "gender": None, "other_allergies": [],
                "allergy_information_status": "reported", "preferred_cuisines": [], "preferred_food_categories": [],
                "spice_preference": None, "use_order_history": True}
    assert response.json() == expected
    assert auth_client.get("/api/profile", headers=headers).json() == expected
    with engine.connect() as connection:
        stored = connection.execute(select(UserProfile.allergens, UserProfile.default_budget).where(
            UserProfile.user_id == UUID(user["id"]),
        )).one()
    assert stored.allergens == ["tree_nut", "peanut"]
    assert stored.default_budget == Decimal("350.50")
    cleared = auth_client.put("/api/profile", headers=headers, json={
        "city": None, "allergens": [], "latitude": None, "longitude": None,
    })
    assert cleared.json() == {**expected, "city": None, "allergens": [], "latitude": None, "longitude": None,
                              "allergy_information_status": "not_provided"}


@pytest.mark.parametrize("profile_fields", [None, {"allergy_information_status": "no_known"}, {
    "gender": "non_binary", "allergy_information_status": "reported", "allergens": ["peanut", "dairy"],
    "other_allergies": ["Mustard Seed"], "diet": "vegan", "preferred_cuisines": ["South Indian"],
    "preferred_food_categories": ["Dosa"], "spice_preference": "mild",
}])
def test_onboarding_saves_optional_profile_atomically(auth_client, engine, profile_fields):
    payload = registration(first_name="Sam", last_name="Patel", confirm_password=PASSWORD)
    payload.pop("name")
    if profile_fields is not None:
        payload["profile"] = profile_fields
    reply = auth_client.post("/api/auth/register", json=payload)
    assert reply.status_code == 201 and reply.json()["name"] == "Sam Patel"
    assert "profile" not in reply.json() and "password" not in reply.json()
    login = auth_client.post("/api/auth/login", json={"email": payload["email"], "password": PASSWORD})
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    profile = auth_client.get("/api/profile", headers=headers).json()
    expected = dict(profile_fields or {})
    if "other_allergies" in expected:
        expected["other_allergies"] = ["mustard_seed"]
    for field, value in expected.items():
        assert profile[field] == value
    with engine.connect() as connection:
        saved = connection.execute(select(UserProfile.__table__).where(UserProfile.user_id == UUID(profile["user_id"]))).one()
    assert (saved.first_name, saved.last_name, saved.allergy_information_status) == (
        "Sam", "Patel", expected.get("allergy_information_status", "not_provided"),
    )
    changed = auth_client.put("/api/profile", headers=headers, json={"gender": "prefer_not_to_say", "spice_preference": "spicy"})
    assert changed.status_code == 200 and changed.json()["spice_preference"] == "spicy"
    assert changed.json()["allergy_information_status"] == saved.allergy_information_status
    assert auth_client.post("/api/auth/register", json=payload).status_code == 409


@pytest.mark.parametrize("overrides", [{"confirm_password": "Different password 4"}, {"last_name": None},
    {"profile": {"allergy_information_status": "no_known", "allergens": ["peanut"]}},
])
def test_invalid_onboarding_never_creates_account(auth_client, engine, overrides):
    payload = registration(first_name="Sam", last_name="Patel", confirm_password=PASSWORD)
    payload.pop("name")
    response = auth_client.post("/api/auth/register", json={**payload, **overrides})
    assert response.status_code == 422
    with engine.connect() as connection:
        assert connection.scalar(select(User.id).where(User.email == payload["email"])) is None


def test_cross_user_profile_isolation(auth_client, account):
    first, first_headers = account
    second, second_headers = create_account(auth_client)
    private = {"delivery_address": "Private Street 27", "city": "Pune"}
    assert auth_client.put("/api/profile", headers=first_headers, json=private).status_code == 200
    response = auth_client.get("/api/profile", headers=second_headers, params={"user_id": first["id"]})
    assert response.json()["user_id"] == second["id"]
    assert response.json()["delivery_address"] is None
    attempted = auth_client.put("/api/profile", headers=second_headers, json={"user_id": first["id"], "city": "Delhi"})
    assert attempted.status_code == 422
    updated = auth_client.put("/api/profile", headers=second_headers, params={"user_id": first["id"]}, json={"city": "Chennai"})
    assert updated.json()["user_id"] == second["id"]
    assert auth_client.get("/api/profile", headers=first_headers).json()["city"] == private["city"]
    assert auth_client.get("/api/profile", headers=second_headers).json()["city"] == "Chennai"


@pytest.mark.parametrize(("incoming", "stored"), [("veg", "veg"), ("non-veg", "nonveg"), ("eggetarian", "egg")])
def test_supported_diet_aliases(auth_client, account, incoming, stored):
    _, headers = account
    response = auth_client.put("/api/profile", headers=headers, json={"diet": incoming})
    assert response.status_code == 200
    assert response.json()["diet"] == stored


@pytest.mark.parametrize("payload", [
    {"diet": "invalid"}, {"allergens": ["peanut", "peanut"]}, {"allergens": ["two words"]},
    {"default_budget": -1}, {"default_budget": 0}, {"default_budget": "12.555"},
    {"default_budget": "NaN"}, {"latitude": 40}, {"latitude": 91, "longitude": 0},
    {"latitude": 0, "longitude": 181}, {"city": " "}, {"delivery_address": "\x00"},
])
def test_profile_rejects_invalid_values(auth_client, account, payload):
    _, headers = account
    before = auth_client.get("/api/profile", headers=headers).json()
    response = auth_client.put("/api/profile", headers=headers, json=payload)
    assert response.status_code == 422
    assert auth_client.get("/api/profile", headers=headers).json() == before
