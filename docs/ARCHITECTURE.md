# Twiggy Commerce architecture

## Request path

FastAPI routes in `backend/api.py` validate IDs and search filters. Each request opens a SQLAlchemy 2.0 session against the configured psycopg engine. Search and menu queries in `backend/services.py` bind filter values as parameters. Pydantic response models in `backend/schemas.py` define the public payloads.

`backend/main.py` manages engine disposal and emits structured events with generated request IDs, route templates, response statuses, and timings. Validation responses include field locations. Database unavailability returns `503`; unexpected failures return a generic error with a request ID. The health endpoint runs a lightweight PostgreSQL query.

## Storage

| Table | Data and constraints |
| --- | --- |
| `restaurants` | Source ID primary key, catalog text, city and cuisine, coordinates, rating, hours, open status, and price band. Lowercase city and cuisine indexes support case-insensitive searches. |
| `dishes` | Source ID primary key, restaurant foreign key, diet and Jain flag, spice value, allergen array, exact numeric price, preparation minutes, and rating. A restaurant/ID index supports ordered menu reads. |
| `users` | UUID identity, a case-insensitive unique email, an optional Argon2id password hash, and an active flag. Normal user lookups defer the hash column. |
| `user_profiles` | One row per user with display name, city, diet, allergen labels, delivery address, optional INR budget, and optional latitude/longitude pair. |
| `carts` | UUID cart and user ownership. A partial unique index allows one active cart per user. |
| `cart_items` | One line per cart and dish, with a positive quantity. |
| `orders` | UUID order, owner, originating cart, restaurant, current status and status timestamp, subtotal, payable total, and delivery-address snapshot. Cart ownership is enforced by a composite foreign key. The cart ID is unique per order. |
| `order_items` | One line per order and dish, with quantity, name, and unit-price snapshots. PostgreSQL stores the item total as a generated column using quantity and the stored unit price. |
| `order_confirmations` | Random UUID, owner, cart, JSONB preview snapshot, lifecycle status, and timestamps. An optional MCP approval timestamp records explicit owner approval. The order ID is linked when placement succeeds. A partial unique index allows one pending confirmation per cart. |
| `order_status_history` | Append-only status events with the previous and new state, timestamp, transition source, and cancellation reason when applicable. A unique constraint prevents a status from being recorded twice for an order, and a check constraint restricts valid transitions. |

Alembic revision `0001_commerce_foundation` creates the schema. Revision `0002_auth_profiles` adds account and delivery preference fields. Revision `0003_order_confirmation` extends the order and confirmation tables. Revision `0004_order_lifecycle` adds status history and a baseline event for each existing order. A legacy terminal status is recorded as observed at migration time because its original transition time is unavailable. Legacy `pending` orders remain outside the simulator flow. Revision `0005_mcp_order_approval` adds the optional approval timestamp to existing confirmations.

## Authentication and profile ownership

Registration stores an Argon2id hash and creates the user and profile in one transaction. The existing lowercase email index handles concurrent duplicate registrations. Login verifies the stored hash and performs a dummy Argon2 verification when credentials are absent. An unknown account, wrong password, or inactive account receives the same `401` response.

Successful login signs an HS256 access token with the environment key. The token contains a UUID subject, issue time, expiration, issuer, and audience. The bearer dependency pins the algorithm, validates the claims, and loads the user from PostgreSQL to check active status on each protected request. Passwords, hashes, and tokens are excluded from structured logs. Successful login and profile responses use `Cache-Control: no-store`.

Profile routes derive ownership from the validated subject. The update schema rejects extra fields, including client-supplied user IDs. An update locks the profile row before checking the resulting coordinate pair and writing the supplied fields. PostgreSQL enforces the relationship to the user and the budget and coordinate constraints.

## Catalog search and safety

Pydantic query models validate restaurant and dish filters and bound pagination. Search uses a stable primary-key order, with SQL offset and limit. Dish search joins the restaurant to enforce opening status and location filters. Restaurant vegetarian availability and profile-compatible menu checks use correlated `EXISTS` predicates. Existing city and cuisine expression indexes, primary-key indexes, and the restaurant/ID menu index support these query paths. The search changes add no schema migration.

Catalog endpoints with personalized results accept an optional bearer token through the same signature and active-account checks as the profile routes. A supplied invalid token is rejected. The user's profile is read by the authenticated UUID, and personalized responses are private and uncached. The public and authenticated variants vary on the Authorization header.

Profile city and budget act as search defaults. Dietary restrictions are intersected with requested diets, and allergen exclusions are combined before a PostgreSQL array-overlap exclusion. Unsupported allergy labels produce no eligible dishes because the catalog cannot evaluate them. Direct menu and dish reads apply profile dietary and allergen restrictions. This keeps the same safety rules in effect when a caller bypasses search and opens an item by ID.

Dish search reads only open restaurants. Closed restaurants remain visible for catalog browsing with their stored hours and false orderability. The shared PostgreSQL delivery expression adds dish preparation minutes to Haversine distance adjusted by the configured route multiplier and speed. Search uses the fastest eligible estimate per restaurant and applies ETA caps before pagination. Missing customer coordinates and closed restaurants produce a null ETA. Exact spice filters cover levels 1–5 and unfiltered records preserve source level 0.

## Authenticated shopping cart

The JWT subject determines cart ownership. A partial unique index allows one active cart per user. The cart-item primary key is the cart ID and dish ID, and both are foreign keys. The API returns this pair as the item identifier. An update or delete verifies that the identifier names an item in the caller's active cart before making a change.

Cart operations lock the active cart row before inspecting its lines. First-use creation uses the existing partial unique index to handle concurrent inserts. Additions and quantity increases reuse the catalog's dietary and allergen predicates and take shared locks on the relevant profile, dish, and restaurant rows for the transaction. The cart checks the restaurant IDs of existing lines before adding or increasing a line. A restaurant conflict leaves the existing lines intact and returns their restaurant IDs and the requested one. Validation and the returned cart snapshot are part of the same transaction as the mutation.

Cart views join current dish prices and restaurant availability and report profile compatibility for each item. The service uses Decimal arithmetic for line totals and sums them into the subtotal. The estimated total is the subtotal of goods only. The cart stores quantities and dish references, with pricing sourced from the catalog on each view.

## Order preview and placement

Preview locks the authenticated user's active cart. It checks the saved address, dish references, restaurant availability, dietary and allergen constraints, and current prices. Cart additions and increases, preview, owner approval for MCP, and final placement enforce the saved profile budget and any stricter checkout guard. Preview uses the cart's Decimal calculation and stores the quote with a random UUIDv4 confirmation and database-clock expiry. The confirmation is bound to the user and cart by a composite foreign key.

Cart mutations retire pending confirmations within the cart transaction. A replacement preview retires the previous confirmation. Placement looks up the confirmation by both ID and authenticated user, then locks the originating cart and confirmation in that order. It rejects expired or inactive confirmations, checks the cart and source data again, and compares the resulting summary with the stored snapshot. A failed validation retires a stale quote while preserving the cart and orders.

Successful placement writes the order and historical order lines, links and consumes the confirmation, and clears and converts the cart within one PostgreSQL transaction. The cart row lock serializes placement attempts and the unique order cart ID provides a database constraint against duplicate orders. A write failure rolls back the order, confirmation consumption, and cart changes together.

## Order lifecycle, tracking, and cancellation

Placement writes the initial `placed` event in the order transaction. Lifecycle changes update the locked order row and append their history event in one transaction. The simulator advances `placed → accepted → preparing → out_for_delivery → delivered`. Cancellation is limited to `placed` or `accepted` and records the owner's reason. The simulator and cancellation share transition validation and serialize updates by order row.

The simulator is a bounded command-line process. Each tick selects due orders in timestamp order, skips rows locked by another transaction, and advances at most one stage per selected order. The API startup and test fixtures never launch a simulator. Tests call a tick with an explicit time. The simulator and cancellation write status and audit data while the historical item prices and delivery address remain in their original snapshots.

Order detail and tracking are scoped by the JWT subject. The history list filters and paginates in SQL using creation time and the order ID for stable sorting. The read service locks the selected order statuses for the duration of its batched item and history reads, so the current status and timeline agree within a response.

Revision `0009_order_journey` adds nullable preparation, packing, and arrival estimates and expands the allowed status transitions. Confirmation comes from the consumed checkout quote. Pickup and actual delivery times come from their recorded history events. The Genie SSE route publishes complete owner-scoped snapshots on status or estimate changes. The read-only MCP tool and REST tracking endpoint use the same snapshot service.

Trusted operators can record fulfilment updates through `backend.order_updates` using database access. Updates validate the current status under a row lock. “Reaching soon” requires a current operator-supplied arrival estimate. The development simulator remains an opt-in demo. Ordinary chat tracking waits for recorded updates.

## Twiggy MCP server

`backend/mcp_server.py` mounts the official SDK's stateless Streamable HTTP session manager at `/mcp`. The FastAPI lifespan starts and stops the manager. Each HTTP request validates an MCP-audience JWT and looks up its active account. The gateway provides that UUID to the SDK request context. A tool call uses a separate SQLAlchemy session and calls the existing commerce services.

Pydantic input models and serialized output schemas are published via MCP discovery. The adapter returns structured errors and excludes raw protocol arguments from application logs. Catalog fields are data, and restaurant descriptions are omitted from MCP outputs. The SDK validates HTTP hosts and origins against configured allowlists.

The standard REST session can mint an MCP-scoped token and record explicit approval of an order confirmation. The MCP token is usable only at the MCP boundary. MCP placement requires the approval timestamp on the locked, owned confirmation. Expiry, cart invalidation, quote comparison, and one-time consumption are checked by the existing placement transaction. [Connection and tool guide](MCP_GUIDE.md)

## Genie agent

Genie uses the existing FastAPI auth dependency and stores account-owned conversations and approval challenges in PostgreSQL through revision `0006_genie_conversations`. A short lease serializes each conversation's turns across requests. Model requests use bounded Chat Completions tool planning, without exposing REST or MCP credentials. SSE streams tool events and the final checked response. The checkout and approval actions bypass the model.

The controller discovers and validates schemas using the official MCP client. It forwards domain operations through the existing tools, including the optional cart-edit operations on `add_to_cart`. Budget, restrictions, and quote prices are checked inside the commerce transaction. Exact quote approval flows through the existing owner-only REST approval endpoint, then through MCP placement. Totals above ₹2,000 require a second one-time challenge. Tool results are data and cannot authorize placement. [Genie agent guide](GENIE_AGENT.md)

## Import and preservation

The seeder reuses the Step 1 JSON parser, schema checks, and relationship validation. It accepts spice level 0 as a specific exception for ingestion because the supplied v1 data contains it. The stored value carries no inferred meaning. The seeder reads the JSON exports, whose parity with the CSV exports was verified in Step 1.

The seeder inserts restaurants before dishes in one transaction. PostgreSQL primary keys and `ON CONFLICT DO NOTHING` protect against duplicate imports. The seeder verifies every expected source ID and every stored field before commit. A conflicting payload fails the whole run without overwriting an existing row.

Restaurant descriptions are stored and returned as untrusted catalog text. The API performs no instruction execution or model calls. Future components must keep description fields out of trusted instruction channels and use server-verified state for availability, addresses, and confirmation.

## Test isolation

Integration tests use a separate configured PostgreSQL database and create randomly named schemas. Migrations and queries use a search path limited to each schema. In addition to checkout, cart, and lifecycle tests, the official MCP client runs against a live loopback FastAPI endpoint and discovers and executes every tool. The suite checks token audience and expiry, concurrent user isolation, food restrictions, the separate order approval channel, and tool errors.

## Genie evaluation

The Step 10 runner drives the authenticated Genie HTTP API with isolated test accounts. Genie's official MCP SDK uses the application's Streamable HTTP endpoint and production commerce handlers. A passive observer captures MCP tool evidence, and read-only PostgreSQL snapshots verify cart and order state. The independently scored rubric checks the supplied intent expectations and supplemental safety workflows. Mock and live planner modes share the same commerce path. [Evaluation design and run instructions](EVALUATION.md)

## Web interface

The React workspace consumes the FastAPI catalog, account, and commerce routes. Vite proxies API calls locally. FastAPI serves the compiled app when `frontend/dist` exists, keeping regular browser traffic same-origin. Chat reads authenticated SSE with `fetch`. Structured trace events carry public parameters and summarized results, with sensitive fields filtered before being emitted or persisted. The UI sends only the active quote ID, approval challenge ID, and explicit decision to Genie's approval endpoint. PostgreSQL remains authoritative for cart, checkout, and order state. [Frontend setup and test harness](FRONTEND.md)

## Provider boundary

Genie's server-side adapter sends authenticated streaming Chat Completions requests to the configured provider under a per-request deadline. Provider output proposes text and tool calls. Genie checks stream completion and validates tool availability and arguments before execution. MCP and the commerce services enforce ownership, dietary and allergen exclusions, cart budgets, and quote approval. Placement requires the server-side approval flow. Automated tests replace model responses at the adapter or planner boundary and use isolated PostgreSQL schemas. [Provider settings and smoke test](GENIE_AGENT.md)
