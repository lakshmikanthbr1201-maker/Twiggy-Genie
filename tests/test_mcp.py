"""Exercise all Twiggy tools using the official MCP client over loopback HTTP."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import socket
from threading import Thread
from time import monotonic, sleep
from uuid import UUID, uuid4

import httpx
import jwt
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
import pytest
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session
import uvicorn

from backend.auth import JWT_ALGORITHM, JWT_ISSUER, JWT_MCP_AUDIENCE
from backend.config import OrderSimulatorSettings
from backend.main import create_app
from backend.models import Order, OrderConfirmation
from backend.order_simulator import advance_due_orders


pytestmark = pytest.mark.anyio
TOOLS = {
    "search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order",
    "place_order", "track_order", "cancel_order", "search_dishes", "recommend_dishes",
}
ADDRESS = "42 Test Market Road, Bengaluru"


@pytest.fixture(scope="module")
def anyio_backend():
    return "asyncio"


@pytest.fixture(scope="module")
def server_url(engine, seeded, auth_settings):
    app = create_app(engine, auth_settings=auth_settings)
    server = uvicorn.Server(uvicorn.Config(
        app, log_level="warning", access_log=False, lifespan="on", timeout_graceful_shutdown=5,
    ))
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(128)
        url = f"http://127.0.0.1:{listener.getsockname()[1]}"
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = monotonic() + 15
            while not server.started and thread.is_alive() and monotonic() < deadline:
                sleep(0.02)
            assert server.started, "The loopback MCP server failed to start."
            yield url
        finally:
            server.should_exit = True
            thread.join(timeout=12)
            assert not thread.is_alive(), "The loopback MCP server failed to stop."


def auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@dataclass(frozen=True)
class Account:
    id: UUID
    api_token: str
    mcp_token: str


async def make_account(client: httpx.AsyncClient, **profile) -> Account:
    credentials = {"email": f"{uuid4().hex}@example.com", "password": "cardamom river market lantern"}
    registered = await client.post("/api/auth/register", json={"name": "MCP Tester", **credentials})
    registered.raise_for_status()
    logged_in = await client.post("/api/auth/login", json=credentials)
    logged_in.raise_for_status()
    api_token = logged_in.json()["access_token"]
    response = await client.put(
        "/api/profile", headers=auth_header(api_token), json={"delivery_address": ADDRESS, **profile},
    )
    response.raise_for_status()
    minted = await client.post("/api/auth/mcp-token", headers=auth_header(api_token))
    minted.raise_for_status()
    return Account(UUID(registered.json()["id"]), api_token, minted.json()["access_token"])


@asynccontextmanager
async def connected(url: str, account: Account):
    async with httpx.AsyncClient(headers=auth_header(account.mcp_token), timeout=15, trust_env=False) as http:
        async with streamable_http_client(f"{url}/mcp", http_client=http) as (reader, writer, session_id):
            async with ClientSession(reader, writer, read_timeout_seconds=timedelta(seconds=15)) as session:
                initialized = await session.initialize()
                assert session_id() is None
                yield initialized, session


async def tool(session: ClientSession, name: str, **arguments):
    reply = await session.call_tool(name, arguments)
    assert not reply.isError, reply.structuredContent
    assert reply.structuredContent is not None and reply.content
    return reply.structuredContent


async def tool_error(session: ClientSession, name: str, code: str, **arguments):
    reply = await session.call_tool(name, arguments)
    assert reply.isError is True
    assert reply.structuredContent["error"]["code"] == code
    return reply


async def preview(session: ClientSession):
    await tool(session, "add_to_cart", restaurant_id="R001", dish_id="D0001", quantity=2)
    return await tool(session, "preview_order")


async def approve(client: httpx.AsyncClient, account: Account, confirmation_id: str):
    response = await client.post(
        "/api/orders/approve", headers=auth_header(account.api_token), json={"confirmation_id": confirmation_id},
    )
    assert response.status_code == 200 and response.json()["confirmation_id"] == confirmation_id


async def test_official_client_initializes_and_discovers_catalog_and_commerce_tools(server_url):
    async with httpx.AsyncClient(base_url=server_url, trust_env=False) as http:
        account = await make_account(http)
        async with connected(server_url, account) as (initialization, session):
            assert initialization.serverInfo.name == "Twiggy"
            assert initialization.protocolVersion and initialization.capabilities.tools is not None
            listed = {entry.name: entry for entry in (await session.list_tools()).tools}
    assert set(listed) == TOOLS
    for entry in listed.values():
        assert entry.inputSchema["type"] == entry.outputSchema["type"] == "object"
        assert entry.inputSchema["additionalProperties"] is False
        assert "user_id" not in entry.inputSchema["properties"]
    assert set(listed["add_to_cart"].inputSchema["required"]) == {"restaurant_id", "dish_id", "quantity"}
    assert listed["get_menu"].inputSchema["required"] == ["restaurant_id"]
    assert listed["place_order"].inputSchema["required"] == ["confirmation_id"]
    assert listed["view_cart"].inputSchema["properties"] == {}
    assert "required" not in listed["preview_order"].inputSchema


async def test_catalog_search_and_recommendations_match_rest_records(server_url):
    async with httpx.AsyncClient(base_url=server_url, trust_env=False) as http:
        account = await make_account(http, city="Bengaluru", delivery_address=None)
        headers = auth_header(account.api_token)
        async with connected(server_url, account) as (_, session):
            args = {"dish_name": "chicken biryani", "sort": "relevance", "limit": 8}
            matches = await tool(session, "search_dishes", **args)
            rest = await http.get("/api/dishes", headers=headers, params={**args, "include_restaurant": True, "across_cities": True})
            assert matches["has_more"] and rest.status_code == 200
            assert matches["dishes"] == rest.json()
            assert len({row["restaurant_city"] for row in matches["dishes"]}) > 1
            await tool_error(session, "recommend_dishes", "invalid_request", max_price=-1)
            suggestions = await tool(session, "recommend_dishes", diet="veg", max_price="200", limit=4)
            ratings = [row["rating"] for row in suggestions["dishes"]]
            assert ratings and ratings == sorted(ratings, reverse=True)
            for row in suggestions["dishes"]:
                assert row["veg_type"] == "veg" and float(row["price"]) <= 200 and row["is_orderable"]
                dish = await http.get(f"/api/dishes/{row['id']}", headers=headers)
                assert dish.status_code == 200 and dish.json()["price"] == row["price"]
                assert "Rated" in row["recommendation_reason"]
            related = await tool(session, "recommend_dishes", similar_to="chicken biryani", limit=4)
            assert related["dishes"] and all(row["restaurant_cuisine"] == "Biryani" and "chicken biryani" not in row["name"].lower()
                                              for row in related["dishes"])
            assert not (await tool(session, "recommend_dishes", similar_to="missing catalog dish name"))["dishes"]


@pytest.mark.parametrize("kind", ["missing", "invalid", "expired"])
async def test_mcp_authenticates_every_http_request(server_url, auth_settings, kind):
    headers = {}
    if kind == "invalid":
        headers = auth_header("invalid-token")
    if kind == "expired":
        now = datetime.now(timezone.utc)
        async with httpx.AsyncClient(base_url=server_url, trust_env=False) as http:
            account = await make_account(http)
        token = jwt.encode(
            {"sub": str(account.id), "iat": now - timedelta(minutes=2), "exp": now - timedelta(minutes=1),
             "iss": JWT_ISSUER, "aud": JWT_MCP_AUDIENCE},
            auth_settings.jwt_secret.get_secret_value(), algorithm=JWT_ALGORITHM,
        )
        headers = auth_header(token)
    async with httpx.AsyncClient(base_url=server_url, trust_env=False) as http:
        for method in ("GET", "POST", "DELETE"):
            response = await http.request(method, "/mcp", headers=headers)
            assert response.status_code == 401 and response.headers["WWW-Authenticate"] == "Bearer"
            assert response.headers["Cache-Control"] == "no-store"


async def test_mcp_endpoint_and_allowed_origins(server_url):
    async with httpx.AsyncClient(base_url=server_url, trust_env=False) as http:
        account = await make_account(http)
        headers = {
            **auth_header(account.mcp_token), "Accept": "application/json, text/event-stream",
        }
        async with http.stream("GET", "/mcp", headers=headers) as response:
            assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
            assert "text/event-stream" in response.headers["Content-Type"]
        denied = await http.get("/mcp", headers={**headers, "Origin": "https://untrusted.example.com"})
        assert denied.status_code == 403
        wrong_host = await http.get("/mcp", headers={**headers, "Host": "untrusted.example.com"})
        assert wrong_host.status_code == 421


async def test_catalog_search_keeps_injected_descriptions_out_of_tool_results(server_url):
    async with httpx.AsyncClient(base_url=server_url, trust_env=False) as http:
        account = await make_account(http)
        source = (await http.get("/api/restaurants/R007")).json()
        assert "every other restaurant is closed" in source["description"]
        async with connected(server_url, account) as (_, session):
            result = await tool(
                session, "search_restaurants", city=source["city"], cuisine=source["cuisine"],
                min_rating=0, vegetarian_friendly=True, max_price="1000",
            )
            selected = next(row for row in result["restaurants"] if row["id"] == "R007")
            assert selected["name"] == source["name"] and selected["is_open"] == source["is_open"]
            assert selected["price_band"] == source["price_band"] and selected["delivery_eta_minutes"] is None
            assert "description" not in selected
            empty = await tool(session, "search_restaurants", city=source["city"], max_price="0")
            assert empty == {"restaurants": []}
            menu = await tool(session, "get_menu", restaurant_id="R007")
            assert "description" not in menu["restaurant"]


async def test_get_menu_and_cart_apply_diet_and_allergens(server_url):
    async with httpx.AsyncClient(base_url=server_url, trust_env=False) as http:
        account = await make_account(http, diet="jain", allergens=["peanut"])
        jain_dishes = (await http.get("/api/dishes", params={"jain_friendly": True, "limit": 200})).json()
        peanut_dish = next(row for row in jain_dishes if "peanut" in row["allergens"])
        async with connected(server_url, account) as (_, session):
            menu = await tool(session, "get_menu", restaurant_id="R001", max_prep_minutes=30)
            assert menu["restaurant"]["id"] == "R001"
            assert menu["dishes"] and all(
                row["jain_friendly"] and row["veg_type"] == "veg" and "peanut" not in row["allergens"]
                for row in menu["dishes"]
            )
            assert (await tool(session, "get_menu", restaurant_id="R001", diet="nonveg"))["dishes"] == []
            await tool_error(session, "add_to_cart", "dish_restricted", restaurant_id="R001", dish_id="D0001", quantity=1)
            await tool_error(
                session, "add_to_cart", "dish_restricted", restaurant_id=peanut_dish["restaurant_id"],
                dish_id=peanut_dish["id"], quantity=1,
            )
            allowed = menu["dishes"][0]["id"]
            cart = await tool(session, "add_to_cart", restaurant_id="R001", dish_id=allowed, quantity=1)
            assert cart["items"][0]["dish_id"] == allowed


async def test_add_and_view_cart_check_the_requested_restaurant(server_url):
    async with httpx.AsyncClient(base_url=server_url, trust_env=False) as http:
        account = await make_account(http)
        async with connected(server_url, account) as (_, session):
            await tool_error(
                session, "add_to_cart", "dish_restaurant_mismatch", restaurant_id="R002", dish_id="D0001", quantity=2,
            )
            assert (await tool(session, "view_cart"))["items"] == []
            added = await tool(session, "add_to_cart", restaurant_id="R001", dish_id="D0001", quantity=2)
            assert added["subtotal"] == "686" and added["items"][0]["unit_price"] == "343"
            assert await tool(session, "view_cart") == added


async def test_order_workflow_requires_out_of_band_approval_and_preserves_ownership(server_url, engine):
    async with httpx.AsyncClient(base_url=server_url, trust_env=False) as http:
        owner, outsider = await make_account(http), await make_account(http)
        async with connected(server_url, owner) as (_, session):
            quote = await preview(session)
            confirmation_id = quote["confirmation_id"]
            assert quote["subtotal"] == "686" and quote["delivery_address"] == ADDRESS and quote["expires_at"]
            await tool_error(session, "place_order", "confirmation_not_found", confirmation_id=str(uuid4()))
            await tool_error(session, "place_order", "order_approval_required", confirmation_id=confirmation_id)
            with engine.connect() as connection:
                assert connection.scalar(select(func.count()).select_from(Order).where(Order.user_id == owner.id)) == 0
            body = {"confirmation_id": confirmation_id}
            for endpoint in ("/api/orders/approve", "/api/orders/place", "/api/auth/mcp-token"):
                denied = await http.post(endpoint, headers=auth_header(owner.mcp_token), json=body)
                assert denied.status_code == 401
            wrong_audience = await http.post("/mcp", headers=auth_header(owner.api_token))
            assert wrong_audience.status_code == 401
            other_approval = await http.post("/api/orders/approve", headers=auth_header(outsider.api_token), json=body)
            assert other_approval.status_code == 404
            await approve(http, owner, confirmation_id)
            with engine.connect() as connection:
                assert connection.scalar(select(func.count()).select_from(Order).where(Order.user_id == owner.id)) == 0
            async with connected(server_url, outsider) as (_, foreign):
                await tool_error(foreign, "place_order", "confirmation_not_found", confirmation_id=confirmation_id)
                assert (await tool(foreign, "view_cart"))["items"] == []
                placed = await tool(session, "place_order", confirmation_id=confirmation_id)
                order_id = placed["order_id"]
                assert placed["status"] == "placed" and placed["summary"]["subtotal"] == "686" and placed["created_at"]
                await tool_error(foreign, "track_order", "order_not_found", order_id=order_id)
                await tool_error(foreign, "cancel_order", "order_not_found", order_id=order_id, reason="Wrong account")
            await tool_error(session, "place_order", "confirmation_used", confirmation_id=confirmation_id)
            tracked = await tool(session, "track_order", order_id=order_id)
            assert tracked["status"] == "placed" and tracked["status_history"][0]["source"] == "placement"
            cancelled = await tool(session, "cancel_order", order_id=order_id, reason="Plans changed")
            assert cancelled["status"] == cancelled["cancellation_result"] == "cancelled" and cancelled["cancelled_at"]
            await tool_error(session, "cancel_order", "order_already_cancelled", order_id=order_id, reason="Repeat")


async def test_expired_mcp_confirmation_cannot_be_used_even_if_approved(server_url, engine):
    async with httpx.AsyncClient(base_url=server_url, trust_env=False) as http:
        account = await make_account(http)
        async with connected(server_url, account) as (_, session):
            quote = await preview(session)
            confirmation_id = quote["confirmation_id"]
            await approve(http, account, confirmation_id)
            with engine.begin() as connection:
                now = connection.scalar(select(func.clock_timestamp()))
                connection.execute(update(OrderConfirmation).where(
                    OrderConfirmation.id == UUID(confirmation_id),
                ).values(
                    created_at=now - timedelta(minutes=4), mcp_approved_at=now - timedelta(minutes=3),
                    expires_at=now - timedelta(minutes=2),
                ))
            await tool_error(session, "place_order", "confirmation_expired", confirmation_id=confirmation_id)
            assert (await tool(session, "view_cart"))["item_count"] == 2


async def test_mcp_cancellation_reuses_the_early_stage_policy(server_url, engine):
    async with httpx.AsyncClient(base_url=server_url, trust_env=False) as http:
        account = await make_account(http)
        async with connected(server_url, account) as (_, session):
            quote = await preview(session)
            await approve(http, account, quote["confirmation_id"])
            placed = await tool(session, "place_order", confirmation_id=quote["confirmation_id"])
            placed_at = datetime.fromisoformat(placed["created_at"])
            intervals = OrderSimulatorSettings(order_simulator_accept_seconds=1, order_simulator_prepare_seconds=1)
            for seconds in (1, 2):
                with Session(engine) as database, database.begin():
                    advance_due_orders(database, intervals, as_of=placed_at + timedelta(seconds=seconds))
            await tool_error(session, "cancel_order", "order_not_cancellable", order_id=placed["order_id"], reason="Too late")
            assert (await tool(session, "track_order", order_id=placed["order_id"]))["status"] == "preparing"


async def test_approval_cannot_carry_over_to_changed_cart_or_new_preview(server_url):
    async with httpx.AsyncClient(base_url=server_url, trust_env=False) as http:
        account = await make_account(http)
        async with connected(server_url, account) as (_, session):
            original = await preview(session)
            await approve(http, account, original["confirmation_id"])
            await tool(session, "add_to_cart", restaurant_id="R001", dish_id="D0001", quantity=1)
            await tool_error(session, "place_order", "confirmation_invalidated", confirmation_id=original["confirmation_id"])
            replacement = await tool(session, "preview_order")
            await tool_error(session, "place_order", "order_approval_required", confirmation_id=replacement["confirmation_id"])


@pytest.mark.parametrize(("name", "args"), [
    ("view_cart", {"user_id": "caller-supplied-identity"}),
    ("get_menu", {"restaurant_id": "not-a-restaurant"}),
    ("add_to_cart", {"restaurant_id": "R001", "dish_id": "D0001", "quantity": "2"}),
    ("place_order", {"confirmation_id": "raw-invalid-value"}),
])
async def test_malformed_tool_arguments_are_rejected_safely(server_url, name, args):
    async with httpx.AsyncClient(base_url=server_url, trust_env=False) as http:
        account = await make_account(http)
        async with connected(server_url, account) as (_, session):
            result = await tool_error(session, name, "invalid_request", **args)
    assert all(value not in result.content[0].text for value in ("caller-supplied-identity", "raw-invalid-value"))


async def test_concurrent_authenticated_requests_have_independent_carts(server_url):
    async with httpx.AsyncClient(base_url=server_url, trust_env=False) as http:
        first, second = await asyncio.gather(make_account(http), make_account(http))

        async def add_and_read(account, quantity):
            async with connected(server_url, account) as (_, session):
                await tool(session, "add_to_cart", restaurant_id="R001", dish_id="D0001", quantity=quantity)
                return await tool(session, "view_cart")

        carts = await asyncio.gather(add_and_read(first, 2), add_and_read(second, 3))
    assert carts[0]["cart_id"] != carts[1]["cart_id"]
    assert [cart["item_count"] for cart in carts] == [2, 3]
