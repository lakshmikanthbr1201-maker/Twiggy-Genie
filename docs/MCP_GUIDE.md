# Twiggy MCP guide

Twiggy exposes ten catalog and commerce tools through the Model Context Protocol. The official Python SDK serves Streamable HTTP at `/mcp` on the existing FastAPI app. Tool calls use the same PostgreSQL-backed services as the REST API. [MCP Streamable HTTP transport](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports) · [Official Python SDK](https://pypi.org/project/mcp/1.30.0/)

## Start the server and obtain a token

Set up PostgreSQL and generate `JWT_SECRET` as described in the [README](../README.md). Then install the dependencies, apply the migrations, and start the app.

```powershell
python -m pip install -r requirements.txt
python -m alembic upgrade head
python -m backend.seed_dataset
python -m backend.main
```

Register a test account using `POST /api/auth/register` if needed. Log in using your email and password. Run these commands in PowerShell after setting `$email` and `$password` to that account's credentials.

```powershell
$base = 'http://127.0.0.1:8000'
$login = Invoke-RestMethod "$base/api/auth/login" -Method Post -ContentType 'application/json' -Body (@{email=$email; password=$password} | ConvertTo-Json)
$apiHeaders = @{ Authorization = "Bearer $($login.access_token)" }
$mcp = Invoke-RestMethod "$base/api/auth/mcp-token" -Method Post -Headers $apiHeaders
$env:TWIGGY_MCP_TOKEN = $mcp.access_token
```

Use the regular API token to set a saved delivery address with `PUT /api/profile` before previewing an order. Keep this token and your password in the user-controlled application. Give the MCP client only the token minted by `/api/auth/mcp-token`.

## Connect an MCP client

Choose **Streamable HTTP**, set the URL to `http://127.0.0.1:8000/mcp`, and configure `Authorization: Bearer <mcp_token>` on every request. Use a client that supports custom bearer headers. Refresh the token by logging in and minting another token when it expires.

For remote access, use an HTTPS endpoint with your deployment's TLS configuration. Set `MCP_ALLOWED_HOSTS` and, when applicable, `MCP_ALLOWED_ORIGINS` as JSON arrays in the environment. The defaults allow loopback hosts and origins. Preserve the permitted public Host header in the proxy.

This example initializes a session and invokes restaurant search with the official Python client. [SDK client package](https://pypi.org/project/mcp/1.30.0/)

```python
import asyncio
import os

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def main():
    headers = {"Authorization": f"Bearer {os.environ['TWIGGY_MCP_TOKEN']}"}
    async with httpx.AsyncClient(headers=headers, timeout=15) as http:
        async with streamable_http_client("http://127.0.0.1:8000/mcp", http_client=http) as (reader, writer, _):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                print([tool.name for tool in (await session.list_tools()).tools])
                reply = await session.call_tool("search_restaurants", {"city": "Bengaluru", "is_open": True, "limit": 5})
                print(reply.structuredContent)


asyncio.run(main())
```

## Tools

Each tool publishes input and output schemas. Success responses contain `structuredContent`. Tool errors set `isError` and include a machine-readable code in `structuredContent.error`. Authentication failures occur at the HTTP layer.

| Tool | Input | Result |
| --- | --- | --- |
| `search_restaurants` | Optional `name`, `city`, `cuisine`, `dish_name`, `vegetarian_friendly`, `max_price`, `min_rating`, `price_band`, `max_price_band`, `is_open`, `max_delivery_eta`, `limit`, `offset` | A `restaurants` list with IDs, names, city, cuisine, rating, price band, hours, opening status, and the fastest eligible estimated delivery time when available. `max_price` is an INR cap for an eligible dish. |
| `get_menu` | Required `restaurant_id`. Optional `city`, `cuisine`, `diet`, `jain_friendly`, `max_price`, `min_rating`, `spice_level`, `excluded_allergens` array, `max_prep_minutes`, `limit`, `offset` | Restaurant information and available dishes with diet, Jain flag, spice, allergens, price, and preparation minutes. |
| `search_dishes` | Optional `dish_name`, `restaurant_name`, `restaurant_id`, `city`, `cuisine`, `diet`, `max_price`, `min_rating`, `sort`, `limit`, and `offset` | Available dishes with source IDs, prices, restaurant name, city, cuisine, and `has_more`. The default search covers all catalog cities. |
| `recommend_dishes` | Dish filters, optional `similar_to`, and optional `from_order_history` | Eligible dishes ranked by recorded ratings and saved preferences. History mode uses only the signed-in user's delivered orders and reports frequency and usual quantity. |
| `add_to_cart` | Required `restaurant_id`, `dish_id`, integer `quantity`. Optional `operation` (`add`, `increase`, `set_quantity`, `remove`, or `replace`), `replace_dish_id`, and `guard`. | Updated cart with line quantities, prices, totals, and subtotal. Confirmed allergen conflicts and unverifiable exclusions return structured errors. |
| `view_cart` | Empty object | The authenticated account's cart with live prices. |
| `preview_order` | Empty object, or optional `guard` with dietary, allergen, and subtotal constraints. | Expiring quote with restaurant, address, line prices and quantities, subtotal, and confirmation ID. Additional constraints are rechecked at placement. |
| `place_order` | Required `confirmation_id` | Order ID, placed status, summary, and creation timestamp after separate owner approval. |
| `track_order` | Required `order_id` | The account's order, saved delivery address, historical items, and status history. |
| `cancel_order` | Required `order_id` and `reason` | Cancellation result, updated status, and cancellation timestamp. |

Example arguments for `session.call_tool(name, arguments)`.

```text
search_restaurants {"city":"Bengaluru","max_price":350,"vegetarian_friendly":true,"is_open":true}
get_menu           {"restaurant_id":"R001","diet":"veg","excluded_allergens":["peanut"]}
search_dishes      {"dish_name":"chicken biryani","sort":"relevance","limit":8}
recommend_dishes   {"diet":"veg","max_price":"200","limit":8}
recommend_dishes   {"similar_to":"chicken biryani","limit":8}
recommend_dishes   {"from_order_history":true,"restaurant_name":"Chaat Hub 1","limit":8}
add_to_cart        {"restaurant_id":"R001","dish_id":"D0001","quantity":2}
view_cart          {}
preview_order      {}
place_order        {"confirmation_id":"<approved-confirmation-uuid>"}
track_order        {"order_id":"<order-uuid>"}
cancel_order       {"order_id":"<order-uuid>","reason":"Delivery plans changed"}
```

Price fields are decimal strings in INR. Menu results contain dishes from open restaurants and enforce profile dietary and allergen restrictions. Specific spice filters match only levels 1–5. `get_menu` accepts `dish_name` and `max_delivery_eta` and returns estimated delivery minutes per dish. Missing profile coordinates produce a null estimate. A maximum ETA excludes dishes with unknown estimates.

`add_to_cart` defaults to adding the requested quantity. Use `increase` to atomically add units to an existing line, `set_quantity` for an absolute quantity, or `remove` with `quantity: 1` to remove the line. For `replace`, pass the old line's dish ID as `replace_dish_id` and the chosen new dish as `dish_id`. A replacement applies in one transaction.

## Review and approve an order

1. Call `preview_order` and show the user the dishes, quantities, address, prices, and expiration.
2. After the user reviews the quote, submit the exact confirmation ID to the approval endpoint from the user-controlled REST client. This request uses the regular API token.
3. After approval succeeds, the MCP client can call `place_order` with that confirmation ID while the quote remains valid.

```powershell
# Run only after the account owner approves the displayed quote.
$approval = @{confirmation_id = $reviewedConfirmationId} | ConvertTo-Json
Invoke-RestMethod "$base/api/orders/approve" -Method Post -Headers $apiHeaders -ContentType 'application/json' -Body $approval
```

Approval applies to one exact preview. An expired or revised quote requires a new preview and approval. Placement rechecks the quote and consumes the confirmation atomically with creating the order. The MCP token cannot invoke the approval endpoint or the direct REST placement endpoint.

## Security boundaries

The server verifies the MCP token's audience, signature, expiry, and active account on each HTTP request. Tools get their user identity from this verification, and their schemas reject caller-supplied user IDs. The same cart, order ownership, restaurant availability, and food safety checks apply as in the commerce API.

Catalog names and labels are data. Restaurant descriptions are excluded from MCP results, including the known injected descriptions in the supplied dataset. Application logs exclude bearer tokens and tool arguments. Cancellation follows the existing early-stage policy and is limited to the order owner.
