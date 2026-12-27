# Twiggy Genie

Twiggy Commerce is the PostgreSQL-backed FastAPI backend for Twiggy Genie. It supports catalog search and recommendations, authenticated accounts, a shopping cart, order placement and tracking, and ten MCP tools. See the [architecture](docs/ARCHITECTURE.md), [dataset analysis](docs/DATASET_ANALYSIS.md), and [project progress](PROGRESS.md).

For the separate Vercel frontend, Render backend, and private PostgreSQL catalog seed, see the [deployment guide](DEPLOYMENT.md).

## Set up the backend

From the project root, create a Python virtual environment and install the dependencies. The commands below use PowerShell.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
Copy-Item .env.example .env
```

Edit `.env` and set `POSTGRES_PASSWORD` and `TEST_POSTGRES_PASSWORD` to different local passwords. Replace the corresponding password placeholders in the two URLs. Percent-encode reserved characters in the URL passwords.

| Variable | Purpose |
| --- | --- |
| `DATABASE_URL` | PostgreSQL connection for the API, migrations, and seed command. Use `postgresql+psycopg://`. |
| `TEST_DATABASE_URL` | Connection to a separate PostgreSQL test database. |
| `POSTGRES_PASSWORD`, `TEST_POSTGRES_PASSWORD` | Database container initialization passwords for Docker Compose. |
| `DATA_DIR` | Optional directory containing the v1 raw data. Relative paths are resolved from the project root. |
| `JWT_SECRET` | Private access-token signing key, with a minimum of 32 bytes. Generate a different random key for each environment with `python -c "import secrets; print(secrets.token_urlsafe(32))"`. When omitted, the catalog still runs and account endpoints return `503`. |
| `JWT_ACCESS_TOKEN_MINUTES` | Access-token lifetime, 1–1440 minutes. The default is 30. |
| `ORDER_CONFIRMATION_TTL_SECONDS` | Order confirmation lifetime, 1–900 seconds. The default is 300. |
| `MCP_ALLOWED_HOSTS`, `MCP_ALLOWED_ORIGINS` | JSON arrays controlling which hosts and browser origins may reach `/mcp`. The defaults allow loopback addresses. |

Start the development PostgreSQL instance with Docker Compose.

```powershell
docker compose up -d --wait db
```

With local PostgreSQL, create an application database and role and set `DATABASE_URL` to match. For tests, create a separate database and role with permission to create schemas in that database.

## Apply migrations and import the dataset

```powershell
python -m alembic upgrade head
python -m backend.seed_dataset
python -m alembic current
```

The seed command uses `DATA_DIR`, then `data/raw/` when present, then the supplied extraction at `1797832421911-twiggy_genie_v1/twiggy_genie_v1/`. To specify a folder for one run, use `python -m backend.seed_dataset --data-dir "path/to/dataset"`.

A first import into an empty catalog should insert and verify 120 restaurants and 3,000 dishes. A repeat import verifies the same IDs and payloads and inserts zero rows. If an existing record differs from the supplied data, the seed transaction rolls back and the command names the conflicting ID and fields.

## Start the API

```powershell
python -m backend.main
```

Swagger UI is at [localhost:8000/docs](http://127.0.0.1:8000/docs) and the OpenAPI document is at [localhost:8000/openapi.json](http://127.0.0.1:8000/openapi.json).

| Endpoint | Response |
| --- | --- |
| `GET /health` | Checks PostgreSQL connectivity. Returns `503` if the database cannot be reached. |
| `GET /api/restaurants` | Restaurant search with location, rating, price band, opening status, and vegetarian availability filters. |
| `GET /api/restaurants/{restaurant_id}` | Restaurant details, including the current open flag and hours from the dataset. |
| `GET /api/restaurants/{restaurant_id}/menu` | Restaurant ID, opening status and hours, and menu dishes available under the current profile's dietary and allergen restrictions. |
| `GET /api/dishes` | Search dishes from open restaurants using dietary, allergen, spice, price, rating, preparation time, and location filters. |
| `GET /api/dishes/{dish_id}` | A single dish and its restaurant ID. |

## Search restaurants and dishes

Both searches accept `city`, `cuisine`, `min_rating`, `limit`, and `offset`. City and cuisine are case-insensitive exact matches. Minimum rating is inclusive and ranges from 0 to 5. Results are ordered by ID. The default page sizes are 120 restaurants and 100 dishes, with a maximum of 200. Filters combine with AND, and only `excluded_allergens` can appear more than once.

| Restaurant filter | Behavior |
| --- | --- |
| `price_band`, `max_price_band` | Exact band and inclusive upper bound, respectively. Both take values from 1 to 4. |
| `is_open` | Matches the stored opening status. If omitted, the results can include closed restaurants marked `is_orderable: false`. |
| `vegetarian_friendly` | Set to `true` to require a vegetarian menu item satisfying the caller's dietary, allergen, and budget constraints. Set to `false` to require the absence of such an item. Opening status remains a separate filter. |

Restaurant responses include coordinates and opening hours. For a signed-in profile with delivery coordinates, the estimated delivery time is the dish's preparation time plus distance-based travel time, rounded up to minutes. Restaurant search shows the fastest eligible dish's estimate. `DELIVERY_SPEED_KMH` (default `20`) and `DELIVERY_ROUTE_MULTIPLIER` (default `1.3`) configure travel time. Missing coordinates and closed restaurants return `delivery_eta_minutes: null`. The estimate uses straight-line distance adjusted by the route multiplier and has no live traffic or courier data.

Use `max_delivery_eta` on restaurant or dish searches to require a known estimate within that many minutes. `name` filters restaurants by exact name without case sensitivity, and `dish_name` filters dishes by a case-insensitive name phrase.

| Dish filter | Behavior |
| --- | --- |
| `restaurant_id` | Restricts results to one restaurant. A well-formed ID with no restaurant returns `404`. |
| `diet` | `veg` matches vegetarian only, `nonveg` matches nonvegetarian only, `egg` matches vegetarian and egg, and `jain` requires vegetarian and `jain_friendly: true`. The aliases `vegetarian`, `non-vegetarian`, `non-veg`, and `eggetarian` are accepted. |
| `jain_friendly` | Matches the recorded Jain flag. |
| `max_price`, `max_prep_minutes` | Inclusive upper bounds in INR and whole minutes, respectively. Prices in responses are decimal strings. |
| `spice_level` | Exact match from 1 to 5. The 430 source values of `0` stay in the catalog as unknown and are excluded from every specific spice-level search. Requesting `0` returns `422`. |
| `excluded_allergens` | Repeat this parameter for each prohibited label. A dish is excluded if its recorded labels overlap with any exclusion. |

Dish search returns only dishes from open restaurants. Existing menu and dish detail endpoints still display catalog records from closed restaurants with `is_orderable: false`. Invalid IDs and query values return `422`.

```powershell
Invoke-RestMethod 'http://127.0.0.1:8000/api/restaurants?city=Pune&max_price_band=2&vegetarian_friendly=true&is_open=true&limit=20'
Invoke-RestMethod 'http://127.0.0.1:8000/api/dishes?restaurant_id=R001&diet=veg&max_price=350&spice_level=4&max_prep_minutes=15&excluded_allergens=peanut&excluded_allergens=dairy'
```

To personalize search, send the bearer token. Profile city and budget supply search defaults. An explicit city or dish price cap can replace those defaults for catalog browsing. In Genie, “Give me dosa below 200” applies a ₹200 search filter, while “My budget is 500” saves the profile budget. Cart additions, quantity increases, checkout, and order placement still use the lower of any current order budget and the saved profile budget. Restricted profile diets and allergen exclusions apply to every authenticated search. Request diets can only narrow allowed types, and request allergens are added to profile exclusions. A nonvegetarian profile defaults to nonvegetarian results and can request another diet.

The catalog labels are `dairy`, `egg`, `gluten`, `peanut`, `shellfish`, `soy`, and `tree_nut`. The search also recognizes `milk`, `eggs`, `peanuts`, `soya`, and `tree_nuts` as aliases. For an account with saved exclusions, dishes with conflicting labels or missing allergen entries are excluded from results. An unsupported exclusion yields no compatible dishes. The catalog cannot verify full ingredient lists or cross-contact.

## Register, log in, and manage a profile

Run `python -m alembic upgrade head` before using account endpoints on an existing database. Revision `0002_auth_profiles` preserves existing user and profile records. Existing users without password credentials cannot log in.

| Endpoint | Request and result |
| --- | --- |
| `POST /api/auth/register` | Send `first_name`, `last_name`, `email`, `password` (8–128 characters), and matching `confirm_password`. An optional `profile` object holds food and personal preferences. The previous `name`, `email`, and `password` request remains supported. A duplicate email returns `409`. |
| `POST /api/auth/login` | Send JSON with `email` and the existing account password. Registration strength rules do not apply. A successful response contains `access_token`, `token_type`, and `expires_in` in seconds. Incorrect credentials return `401`. |
| `GET /api/profile` | Send the bearer token to read the signed-in user's profile. |
| `PUT /api/profile` | Send the bearer token and a JSON object containing the profile fields to update. Omitted fields retain their values. |

Send the token in the `Authorization: Bearer <access_token>` header, or paste it into Swagger's **Authorize** dialog. Missing, expired, or invalid tokens return `401`. Send protected requests over HTTPS outside local development.

| Profile field | Accepted value |
| --- | --- |
| `display_name`, `city` | Nonblank text of up to 100 characters, or `null` to clear. |
| `diet` | `veg`, `nonveg`, `jain`, or `egg`. The API also accepts `non-veg` and `eggetarian`. Use `null` to clear. |
| `allergens` | Up to 32 distinct lowercase labels such as `peanut`, `dairy`, and `tree_nut`. A label starts with a letter and contains up to 40 letters, digits, or underscores. Use `[]` to clear. |
| `delivery_address` | Nonblank text of up to 500 characters, or `null` to clear. |
| `default_budget` | Positive amount in INR, up to two decimal places, or `null` to clear. It is returned as a decimal string. |
| `latitude`, `longitude` | Optional coordinate pair, with latitude from −90 to 90 and longitude from −180 to 180. Supply both when setting or clearing a location. |

The profile response includes a read-only `user_id`. A profile update containing `user_id` fails validation.

Run `python -m alembic upgrade head` to apply `0007_food_profile_onboarding` before launching the updated API. First and last names, optional gender, allergy answers, dietary preference, cuisines, food categories, and spice are stored in the existing `user_profiles` table. The migration keeps legacy display names and accounts. `allergy_information_status` distinguishes `not_provided`, `no_known`, and `reported`. Use `other_allergies` for custom exclusions and update both allergy lists when clearing a reported allergy profile.

Genie applies saved dietary restrictions and allergy exclusions, then ranks recommendations using preferred cuisines, categories, and spice alongside catalog ratings. The dataset has no verified vegan labels. A vegan preference stays in effect, and Genie explains why it has no verified matches.

For example, after login, use the token from the response to update dietary and delivery preferences.

```powershell
$headers = @{ Authorization = "Bearer $($login.access_token)" }
$profile = @{ diet = "jain"; allergens = @("peanut"); city = "Pune"; default_budget = "350.50" }
Invoke-RestMethod 'http://127.0.0.1:8000/api/profile' -Method Put -Headers $headers -ContentType 'application/json' -Body ($profile | ConvertTo-Json)
```

## Manage the cart

All cart endpoints require `Authorization: Bearer <access_token>`. The server uses the signed-in account to find its active cart. The first view or add can create the cart. Clearing it keeps its ID.

| Endpoint | Behavior |
| --- | --- |
| `GET /api/cart` | Return the active cart, current restaurant and dish information, and item totals. |
| `POST /api/cart/items` | Accept `dish_id` and integer `quantity`. Add the dish, or increase its quantity if it is already present. |
| `PUT /api/cart/items/{item_id}` | Accept integer `quantity` and replace the line quantity. Use the `item_id` from the cart response. |
| `DELETE /api/cart/items/{item_id}` | Remove the specified line from the signed-in user's cart. |
| `DELETE /api/cart` | Clear the signed-in user's active cart. |

Each successful request returns the resulting cart. Quantities must be integers between 1 and 2,147,483,647, including the combined quantity after repeated adds. A nonexistent dish or an item outside your active cart returns `404`. Closed restaurants and dishes that conflict with the current profile are rejected on add and quantity increases. Existing items reflect changes to availability and profile compatibility, and can still be reduced, removed, or cleared.

Cart writes reject a recorded allergen conflict with `dish_restricted`. If an exclusion cannot be verified from the available catalog data, the response uses `allergen_unverified`. Cart lines expose `allergen_data_available` so the UI can disclose missing evidence even when the user has no exclusions. Genie uses the same checks through MCP and its authenticated add fallback.

A cart accepts items from one restaurant at a time. An otherwise eligible dish from another restaurant returns `409` with the code `cart_restaurant_conflict` and the current and requested restaurant IDs in `error.details`. The existing cart stays intact. The client can use this response to ask the user how they want to proceed.

The server multiplies each database unit price by its quantity using decimal arithmetic. Prices and totals are decimal strings in INR. `item_count` is the sum of quantities. `estimated_total` equals `subtotal` and has `total_basis: "item_subtotal"`. Delivery charges, tax, and discounts are outside this estimate.

```powershell
$cart = Invoke-RestMethod 'http://127.0.0.1:8000/api/cart/items' -Method Post -Headers $headers -ContentType 'application/json' -Body '{"dish_id":"D0001","quantity":2}'
```

An eligible account adding two copies of `D0001` to an empty cart receives the following response.

```json
{
  "cart_id": "8b431109-762e-4fa2-9ad8-25243fe71f90",
  "restaurants": [
    {"id":"R001","name":"Chaat Hub 1","city":"Bengaluru","cuisine":"South Indian","open_hours":"10:00-23:00","is_open":true}
  ],
  "items": [
    {
      "item_id": "8b431109-762e-4fa2-9ad8-25243fe71f90:D0001",
      "dish_id": "D0001",
      "restaurant_id": "R001",
      "name": "Mysore Masala Dosa",
      "quantity": 2,
      "unit_price": "343",
      "item_total": "686",
      "is_available": true,
      "matches_profile": true
    }
  ],
  "item_count": 2,
  "subtotal": "686",
  "estimated_total": "686",
  "total_basis": "item_subtotal"
}
```

## Preview and place an order

Apply Alembic revision `0003_order_confirmation` with `python -m alembic upgrade head`. Both endpoints require the signed-in user's bearer token. Set a delivery address via `PUT /api/profile` and add eligible dishes to the cart before previewing.

Request a preview to see the restaurant, saved delivery address, dishes, quantities, unit prices, line totals, subtotal, total payable, confirmation ID, and expiry. The preview saves the quote and leaves the cart intact.

```powershell
$preview = Invoke-RestMethod 'http://127.0.0.1:8000/api/orders/preview' -Method Post -Headers $headers
$preview | ConvertTo-Json -Depth 6
```

After the user reviews the quote and approves it, send a separate placement request with its confirmation ID.

```powershell
$approval = @{ confirmation_id = $preview.confirmation_id } | ConvertTo-Json
$placed = Invoke-RestMethod 'http://127.0.0.1:8000/api/orders/place' -Method Post -Headers $headers -ContentType 'application/json' -Body $approval
```

A successful placement returns `201` with `order_id`, `status: "placed"`, `confirmation_result: "confirmed"`, the order `summary`, and `created_at`. The order keeps the previewed address and prices. The placement transaction clears and converts the originating cart, so a later cart view can start a new cart.

| Condition | API behavior |
| --- | --- |
| Empty cart, missing or invalid delivery address, unavailable restaurant or dish, or profile conflict | Preview returns `409`. Resolve the issue before requesting another preview. |
| Unknown confirmation ID or one owned by a different user | Placement returns `404`. |
| Expired, superseded, invalidated, or used confirmation | Placement returns `409`. A new order attempt needs a fresh preview. |
| Cart, price, saved address, availability, or profile eligibility changes after preview | Placement rejects a stale quote and preserves the cart. Request a new preview after resolving the issue. |

Creating a new preview supersedes the previous one. A real cart mutation invalidates outstanding confirmations even if the original contents are later restored. Money is represented as decimal strings in INR. `total_payable` equals the item subtotal. Delivery charges, tax, and discounts are outside that amount.

## Track, review, and cancel orders

Apply `python -m alembic upgrade head` to install revision `0004_order_lifecycle`. A new order starts at `placed` and advances one stage at a time.

```text
placed -> accepted -> preparing -> out_for_delivery -> delivered
```

The API uses lowercase status values. An owner can move an order to `cancelled` from `placed` or `accepted`. Once preparation starts, cancellation returns `409`. Both `delivered` and `cancelled` are terminal. An existing `fulfilled` order is migrated to `delivered`, and legacy `pending` orders remain visible without entering the simulator lifecycle.

All four endpoints require the owner's bearer token. A missing or foreign order ID returns `404`.

| Endpoint | Behavior |
| --- | --- |
| `GET /api/orders` | List the signed-in user's orders. Use `status` for an optional filter, `sort=desc` for newest first or `sort=asc` for oldest first, and `limit` and `offset` to paginate. The default page size is 50, with a maximum of 100. |
| `GET /api/orders/{order_id}` | Read the order, restaurant, saved delivery address, item quantities and historical prices, subtotal, and status history. |
| `GET /api/orders/{order_id}/track` | Read the same order snapshot and timeline for tracking. |
| `POST /api/orders/{order_id}/cancel` | Send JSON with a `reason` of 1–500 characters. A successful response includes the updated status and the recorded cancellation event with its timestamp and reason. |

```powershell
Invoke-RestMethod 'http://127.0.0.1:8000/api/orders?status=delivered&sort=desc&limit=20&offset=0' -Headers $headers
Invoke-RestMethod "http://127.0.0.1:8000/api/orders/$($placed.order_id)/track" -Headers $headers
```

To cancel an eligible order at the user's request, send its ID and reason.

```powershell
$reason = @{ reason = "Delivery plans changed" } | ConvertTo-Json
Invoke-RestMethod "http://127.0.0.1:8000/api/orders/$($placed.order_id)/cancel" -Method Post -Headers $headers -ContentType 'application/json' -Body $reason
```

### Run the demo simulator

The simulator starts only when explicitly launched. It checks the configured database for due orders, advances each selected order by one stage per tick, and persists the audit event. Run it against a demo database.

```powershell
python -m backend.order_simulator
python -m backend.order_simulator --ticks 60 --poll-seconds 2 --batch-size 50
```

The first command runs one tick and exits. The second stops after 60 ticks. Press **Ctrl+C** to stop it early. The interval settings in `.env` are elapsed seconds since the last recorded status change.

| Setting | Next stage | Default seconds |
| --- | --- | ---: |
| `ORDER_SIMULATOR_ACCEPT_SECONDS` | Accepted | 5 |
| `ORDER_SIMULATOR_PREPARE_SECONDS` | Preparing | 10 |
| `ORDER_SIMULATOR_DISPATCH_SECONDS` | Out for delivery | 20 |
| `ORDER_SIMULATOR_DELIVER_SECONDS` | Delivered | 30 |

## Connect an MCP client

The server provides ten tools over Streamable HTTP at `http://127.0.0.1:8000/mcp`. Log in through the REST API and use that session to mint a scoped MCP token with `POST /api/auth/mcp-token`. Configure the MCP client to send this token as a bearer header. Use `search_dishes` for catalog filtering and `recommend_dishes` for suggestions ranked by recorded dish rating. The supplied data has no popularity counts. [MCP tool arguments](docs/MCP_GUIDE.md)

An MCP order quote needs owner approval via `POST /api/orders/approve` using the regular API token. After approval, the MCP client can place the exact unexpired quote. See the [MCP guide](docs/MCP_GUIDE.md) for connection examples, tool schemas, remote deployment settings, and the approval workflow.

## Chat with Genie

Set `GENIE_LLM_API_KEY` to your Groq key in the backend `.env`. Use `GENIE_LLM_BASE_URL=https://api.groq.com/openai/v1` and set `GENIE_MODEL` to an exact model ID available to your Groq account that supports streaming and local tool calling. Apply migrations and run the backend. Use the regular API bearer token with `POST /api/agent/chat`, and send `"stream": true` to receive a tool trace over SSE. [Groq OpenAI compatibility](https://console.groq.com/docs/openai) · [Groq tool use](https://console.groq.com/docs/tool-use/overview)

```powershell
$body = @{ message = "Show vegetarian dishes under ₹300 in Bengaluru." } | ConvertTo-Json
Invoke-RestMethod 'http://127.0.0.1:8000/api/agent/chat' -Method Post -Headers $headers -ContentType 'application/json' -Body $body
```

Continue using the returned conversation ID. Ordering requires reviewing the preview and submitting its explicit approval challenge. See the [Genie agent guide](docs/GENIE_AGENT.md) for the conversation API, model configuration, MCP integration, and order approval examples.

## Evaluate Genie end to end

Configure `TEST_DATABASE_URL` to point to a separate PostgreSQL database. Run the deterministic evaluation from the repository root.

```powershell
docker compose --profile test up -d --wait db-test
python -m evaluation
```

The evaluator runs all 40 supplied intents and 16 supplemental workflows through the authenticated Genie API, the official MCP client, and the commerce database. Step 16 passed **50 of 56 scenarios (89.3%)**, matching the previous benchmark. Genie now accounts for the requested quantity when converting an order budget to a per-dish search cap. The six unresolved cases require missing catalog entries or an approval above the supplied budget. The run observed zero dietary, allergen, and budget violations and zero orders outside the expected approval flow. [Evaluation guide](docs/EVALUATION.md) · [Failure analysis](PROGRESS.md#step-16--evaluation-and-integration) · [Markdown report](reports/evaluation.md) · [JSON report](reports/evaluation.json)

## Run the tests

```powershell
docker compose --profile test up -d --wait db-test
python -m pytest -q
```

The suite creates a uniquely named schema in the database identified by `TEST_DATABASE_URL`, applies Alembic migrations there, seeds it, and drops only that schema afterward. Without a test database URL, PostgreSQL integration tests are skipped. To verify the database acceptance criteria, run with that URL configured and check that there are no skips.

## Security and performance audit

Step 17 added Groq key redaction before chat storage and model forwarding and released the login database connection before Argon2 verification. The audit checked authenticated data isolation, MCP token scope, parameterized SQL, prompt-injection safeguards, and order approvals. Local warm p95 was **7.46 ms** for anonymous restaurant search, **11.40 ms** for authenticated search, and **56.41 ms** for Genie search with scripted planning. The desktop and mobile Chromium workflows passed using the existing build. [Audit measurements and limits](PROGRESS.md#step-17--security-and-performance-audit)

## Run the Genie web app

Step 18 passed all **16 browser acceptance workflows** using isolated PostgreSQL and a deterministic Genie planner. The browser suite includes budget rejection, checkout approval stages, and simulated Groq outages and throttling. The hero now loads as a **336 KB WebP**, down from the **2.35 MB PNG**. [Acceptance results and screenshots](PROGRESS.md#step-18--final-ui-and-user-acceptance-testing)

For live planning, configure `GENIE_LLM_API_KEY`, `GENIE_LLM_BASE_URL`, and `GENIE_MODEL` in the backend `.env`. The adapter uses the provider's streaming Chat Completions endpoint. Live verification with `qwen/qwen3.8-27b` passed streamed chat, the `search_restaurants` MCP call, and a context follow-up in the same conversation. A separate two-city search hit Groq's rate limit. [Genie provider setup](docs/GENIE_AGENT.md) · [Verification details](PROGRESS.md#groq-live-verification)

When Groq returns HTTP 429, Genie makes up to three retries with exponential backoff. The default inline wait budget is eight seconds. A longer `Retry-After` returns a rate-limit message promptly and suppresses further Groq requests during the advertised cooldown. Catalog, cart, and checkout commands still use MCP during that cooldown. A separate 35-second default covers each provider attempt, and the entire turn has a 75-second deadline. [Genie timeout settings](docs/GENIE_AGENT.md) · [Groq rate limits](https://console.groq.com/docs/rate-limits)

After the retry change, the live `qwen/qwen3.8-27b` smoke test passed streaming, an MCP restaurant search, and a conversation-memory follow-up. All three Groq requests returned HTTP 200. Rate-limit recovery and exhaustion are covered by mocked tests. [Live regression results](PROGRESS.md#step-15--live-groq-regression)

Install Node.js 22.12+ and npm. Start PostgreSQL and FastAPI using the setup above. Configure `GENIE_LLM_API_KEY` in the backend environment for model-planned conversations.

```powershell
cd frontend
npm ci
npm run dev
```

Open `http://127.0.0.1:5173`. Vite proxies `/api` to `http://127.0.0.1:8000` by default. Set `TWIGGY_API_ORIGIN` before starting Vite if the API uses another loopback port. To serve the built app on the same origin as FastAPI, run `npm run build` in `frontend`, then restart FastAPI and open `http://127.0.0.1:8000`.

The app supports sign-in, profile preferences, streaming Genie conversations with MCP traces, catalog browsing, an authenticated cart, explicit checkout approval, and order tracking. [Web app setup and verification](docs/FRONTEND.md)

Run `python -m alembic upgrade head` to enable the order journey. After approval and placement, Genie shows the complete timeline inside the chat and refreshes it as PostgreSQL status and estimate updates arrive. “Track my order” or “Where is my order?” retrieves your latest order in a new chat. Recorded events supply timestamps. The card distinguishes skipped and upcoming stages and shows the latest available delivery estimate.

Operators with authorized access to the configured database can record verified fulfilment updates. Use `python -m backend.order_updates --help` for status and estimate options. For a restaurant acceptance that has actually been received, run `python -m backend.order_updates --order-id <order-uuid> --status accepted`. Enter estimated arrival and packing times with an ISO 8601 timezone offset. Without a courier integration, updates depend on the operator and the checkout ETA is available only when the necessary delivery coordinates are known. Restaurant images are labelled illustrations. [Genie agent guide](docs/GENIE_AGENT.md)

When Genie asks for a city, a reply such as “Bangalore” or “banglore” continues the previous search in Bengaluru. For a mild dish request, Genie searches spice level 1 and offers to look for other mild dishes when the requested dish has no match. Spice level 0 remains unknown. Alternatives retain the user's dietary, allergen, and budget limits.

Start a shopping chat with “Show me chicken biryani” or “Show me dosa” to see live food cards across cities, regardless of your saved address. Use **Show more food options** to page through matches. Choose quantities on the cards, then say “Show my order” for the cart or “Confirm my order” for checkout. Genie collects missing delivery details in chat and shows a final quote with **Yes** and **No**. **Yes** approves the current quote, with a second confirmation above ₹2,000. **No** keeps the cart. [Conversation and approval guide](docs/GENIE_AGENT.md)
