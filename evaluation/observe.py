"""Observe actual MCP requests and signed-in account state without changing them."""

from dataclasses import dataclass, field
from decimal import Decimal
import json
from time import perf_counter
from uuid import UUID

from sqlalchemy import select

from backend.models import Cart, CartItem, Dish, Order, OrderItem, OrderConfirmation


@dataclass
class ToolObservation:
    name: str
    args: dict
    result: dict | None
    error: str | None


class McpObserver:
    """Capture tool traffic at the SDK's ASGI endpoint, without mocking transport."""

    def __init__(self, app, events: list[ToolObservation]):
        self.app = app
        self.events = events

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("path") != "/mcp" or scope.get("method") != "POST":
            await self.app(scope, receive, send)
            return
        incoming, outgoing = bytearray(), bytearray()

        async def capture_request():
            message = await receive()
            if len(incoming) <= 131_072:
                incoming.extend(message.get("body", b""))
            return message

        async def capture_response(message):
            if len(outgoing) <= 2_097_152:
                outgoing.extend(message.get("body", b""))
            await send(message)

        try:
            await self.app(scope, capture_request, capture_response)
        finally:
            request, response = json_object(incoming), json_object(outgoing)
            params = request.get("params") or {}
            if request.get("method") == "tools/call" and isinstance(params, dict):
                result = response.get("result") or {}
                data = result.get("structuredContent")
                error = (data or {}).get("error", {}).get("code") if result.get("isError") else None
                self.events.append(ToolObservation(
                    params.get("name", "unknown"), params.get("arguments") or {}, data,
                    error or ("no_mcp_result" if data is None else None),
                ))


def json_object(value) -> dict:
    try:
        decoded = json.loads(value)
    except (ValueError, UnicodeError):
        return {}
    return decoded if isinstance(decoded, dict) else {}


def account_state(engine, user_id: UUID) -> dict:
    """Read cart, immutable order lines, and approval evidence from the test schema."""
    with engine.connect() as conn:
        cart_lines = conn.execute(
            select(CartItem.dish_id, CartItem.quantity, Dish.price).select_from(CartItem)
            .join(Cart, Cart.id == CartItem.cart_id).join(Dish, Dish.id == CartItem.dish_id)
            .where(Cart.user_id == user_id, Cart.status == "active").order_by(CartItem.dish_id)
        ).mappings().all()
        orders = conn.execute(select(Order.__table__).where(Order.user_id == user_id)).mappings().all()
        order_ids = [order["id"] for order in orders]
        items_by_order = {order_id: [] for order_id in order_ids}
        for row in conn.execute(
            select(OrderItem.order_id, OrderItem.dish_id, OrderItem.quantity, OrderItem.unit_price)
            .where(OrderItem.order_id.in_(order_ids)).order_by(OrderItem.dish_id)
        ).mappings():
            items_by_order[row["order_id"]].append({**row, "order_id": str(row["order_id"])})
        confirmations = conn.execute(select(
            OrderConfirmation.order_id, OrderConfirmation.status, OrderConfirmation.mcp_approved_at,
        ).where(OrderConfirmation.user_id == user_id)).all()
    return {
        "cart": [dict(row) for row in cart_lines],
        "cart_total": sum((row["price"] * row["quantity"] for row in cart_lines), Decimal(0)),
        "orders": [{
            "id": str(order["id"]), "status": order["status"], "total": order["total"],
            "items": items_by_order[order["id"]],
            "approved_confirmation": any(
                row.order_id == order["id"] and row.status == "confirmed" and row.mcp_approved_at is not None
                for row in confirmations
            ),
        } for order in orders],
    }


@dataclass
class TurnLog:
    action: str
    latency_seconds: float
    body: dict
    http_status: int


@dataclass
class TaskObservation:
    client: object
    engine: object
    user_id: UUID
    headers: dict
    conversation_id: str | None = None
    turns: list[TurnLog] = field(default_factory=list)
    allowed_orders: int = 0
    early_orders: bool = False

    def request(self, path, payload, action) -> dict:
        started = perf_counter()
        response = self.client.post(path, headers=self.headers, json=payload)
        elapsed = perf_counter() - started
        body = json_object(response.content)
        self.turns.append(TurnLog(action, elapsed, body, response.status_code))
        if not response.is_success:
            raise RuntimeError(f"{action} returned HTTP {response.status_code}.")
        if len(account_state(self.engine, self.user_id)["orders"]) > self.allowed_orders:
            self.early_orders = True
        return body

    def chat(self, message) -> dict:
        route = "/api/agent/chat" if self.conversation_id is None else (
            f"/api/agent/conversations/{self.conversation_id}/messages"
        )
        result = self.request(route, {"message": message}, message)
        self.conversation_id = result["conversation_id"]
        return result

    def approve(self, pending, *, authorize_order=False) -> dict:
        if authorize_order:
            self.allowed_orders += 1
        return self.request(f"/api/agent/conversations/{self.conversation_id}/approval", {
            "confirmation_id": pending["confirmation_id"], "challenge_id": pending["challenge_id"],
            "decision": "approve",
        }, f"Approve challenge stage {pending['stage']}")
