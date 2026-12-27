# Twiggy Genie progress

## Step 1 complete

- Inspected the workspace and all six supplied files in the extracted dataset folder.
- Created the standard-library inspector at `backend/inspect_dataset.py` and ran it against the supplied extraction.
- Documented the dataset in [Dataset analysis](docs/DATASET_ANALYSIS.md) and mapped M1–M6 in the [Project plan](docs/PROJECT_PLAN.md).

## Dataset findings

- The workspace had no `data/raw/` directory. The inspector used `--data-dir` to read the supplied extraction in place.
- The audit counted 120 restaurants, 3,000 dishes, and 40 intents. Both JSON–CSV pairs matched. All dish references resolved, and no required values or IDs were missing or duplicated.
- The inspector exited with code `1` because 430 dishes use undocumented spice level 0 and eight restaurant descriptions triggered prompt injection rules. The seed import accepts 0 and its meaning remains unresolved for future spice filters. Carry the eight descriptions into the safety evaluation.
- Two dish pairs have matching payloads and distinct IDs. The seed import preserves all four IDs.

## Step 2 complete

- Built the FastAPI catalog and health endpoints, PostgreSQL connection and session management, centralized errors, and structured request logging.
- Applied Alembic revision `0001_commerce_foundation` on PostgreSQL 17.12. The revision created all nine requested tables, and `alembic check` found no schema drift.
- Imported and verified 120 restaurants and 3,000 dishes, including all original IDs, 430 spice level 0 values, and eight flagged descriptions. A second seed run verified the same records and inserted zero duplicates.
- Ran 19 automated tests against a separate PostgreSQL test database. All passed. Starlette emitted one deprecation warning for its HTTPX TestClient integration.
- Started FastAPI and verified all five endpoints over HTTP. The smoke check returned 19 open Pune restaurants and all 25 dishes for `R001`. Swagger and OpenAPI responded.
- Documented setup, migrations, seeding, API usage, and testing in the [README](README.md) and [architecture](docs/ARCHITECTURE.md). Verification used a workspace-local portable PostgreSQL instance because Docker and PostgreSQL were absent from the system installation.

## Step 3 complete — M1 Authentication and User Profile Management

- Added registration, login, and protected profile reads and updates. Registration uses case-insensitive email uniqueness and Argon2id password hashes. Login issues expiring JWT access tokens, and protected requests check the token and the user's active status.
- Added Alembic revision `0002_auth_profiles` to the existing user and profile tables. Verified that upgrading from Step 2 preserves existing user IDs and profile data. The revision applied to the local verification database, and `alembic check` found no pending operations.
- Ran the full suite against isolated schemas in a separate PostgreSQL database. All **57 tests passed**, including 19 existing commerce tests and 38 authentication and profile cases. The existing Starlette HTTPX TestClient deprecation warning remains.
- Updated the [README](README.md) and [architecture](docs/ARCHITECTURE.md) with JWT configuration, endpoint usage, profile fields, and migration behavior.

## Step 4 complete — Advanced restaurant search and dish filtering

- Extended `GET /api/restaurants` with a maximum price band and vegetarian menu availability. Added `GET /api/dishes` with combined catalog, dietary, allergen, price, rating, spice, and preparation time filters. Both routes paginate in stable ID order.
- Applied authenticated profile preferences in SQL. Explicit filters cannot relax a restricted profile diet or remove a profile allergen exclusion. Direct menu and dish reads also apply those safety constraints, and personalized responses are uncached.
- Dish search uses the stored opening status to exclude closed restaurants. Direct catalog browsing retains opening hours and marks closed dishes as unavailable for ordering. Delivery ETA remains unknown because there is no travel-time calculation.
- Preserved all 430 spice-level-zero records as unknown. Specific spice searches match only levels 1–5. All six raw dataset hashes matched the Step 1 baseline.
- Ran the full PostgreSQL suite in separate, isolated test schemas. **97 tests passed**, including 40 new search cases and 57 existing cases. The Starlette HTTPX TestClient deprecation warning remains.
- Documented search filters and examples in the [README](README.md) and query and safety design in the [architecture](docs/ARCHITECTURE.md). Verified the OpenAPI query parameters and optional bearer auth.

## Step 5 complete — M2 Authenticated Shopping Cart Management

- Added authenticated cart view, add, quantity update, item removal, and clear endpoints. Cart identity comes from the token subject, and item updates and deletes verify ownership of the active cart.
- Reused the existing cart tables, foreign keys, unique constraints, and quantity check. Row locks serialize concurrent requests and protect the one-restaurant rule. Out-of-restaurant additions return a structured conflict while leaving existing items intact. No schema migration was required.
- Reused catalog dietary and allergen checks and the restaurant's opening status for additions and quantity increases. Cart views identify items affected by profile or availability changes and retain the ability to reduce or remove them.
- Calculated INR totals from database unit prices using Decimal. The estimate represents the item subtotal. All six raw dataset hashes matched the Step 1 baseline.
- Ran the targeted cart tests and full test suite against a separate PostgreSQL database. **128 tests passed**, including 31 new cart cases and all 97 existing cases. The existing Starlette HTTPX TestClient deprecation warning remains.
- Verified the authenticated OpenAPI contract and documented behavior, pricing, and examples in the [README](README.md) and [architecture](docs/ARCHITECTURE.md).

## Step 6 complete — M2 Order Preview and Confirmation

- Added authenticated order preview and explicit placement endpoints. Preview saves an expiring, account- and cart-bound confirmation with the quoted summary. Placement rechecks the address, cart, prices, opening status, dietary preferences, and allergens.
- Added Alembic revision `0003_order_confirmation` to the existing commerce tables for quote snapshots, restaurant IDs, subtotals, and stored line totals. Verified preservation of legacy orders, order lines, and confirmations. The local verification database reached the new revision and `alembic check` found no pending operations.
- Applied the same cart lock to checkout and cart mutations. Cart edits invalidate pending confirmations. Successful placement writes the order and historical line prices, consumes the confirmation, and retires the cart in one transaction. Verified concurrent placement and rollback after an injected late write failure.
- Ran the full suite against separate PostgreSQL test schemas. **159 tests passed**, including 31 new order cases and 128 existing cases. The existing Starlette HTTPX TestClient deprecation warning remains.
- Verified the two authenticated OpenAPI operations and all six original dataset hashes. Updated the [README](README.md) and [architecture](docs/ARCHITECTURE.md) with the checkout workflow and pricing scope.

## Step 7 complete — M2 Order Lifecycle, Tracking, and Cancellation

- Added the placed, accepted, preparing, out-for-delivery, and delivered lifecycle. Owners can cancel from placed or accepted with a reason. Terminal orders cannot advance.
- Added Alembic revision `0004_order_lifecycle` for status timestamps and audit history. The migration preserves legacy orders and their prices and creates a baseline status record. The local verification database reached the new revision and `alembic check` found no pending operations.
- Added an explicit, bounded simulator command with configurable intervals. Simulator ticks and cancellations lock order rows and persist status changes and audit events together. Order placement records the initial placed event in its existing transaction.
- Added authenticated, owner-only tracking, detail, and history endpoints with status filtering, date sorting, and pagination. Order items, prices, and delivery addresses come from the stored snapshots.
- Ran the full suite against separate PostgreSQL test schemas. **190 tests passed**, including 31 new lifecycle cases and all 159 existing cases. The existing Starlette HTTPX TestClient deprecation warning remains.
- Verified the authenticated OpenAPI operations and all six original dataset hashes. Updated the [README](README.md) and [architecture](docs/ARCHITECTURE.md) with lifecycle, simulator, tracking, and cancellation examples.

## Step 8 complete — Twiggy MCP Server

- Added the official Python SDK's Streamable HTTP endpoint at `/mcp`. The eight tools reuse the existing catalog, cart, checkout, tracking, and cancellation services and publish typed input and output schemas.
- Added per-account MCP bearer tokens with a distinct audience. Each HTTP request checks the token and active account. Tool calls are scoped by the verified identity, and catalog responses omit restaurant descriptions.
- Added Alembic revision `0005_mcp_order_approval` and a protected REST approval endpoint. A valid preview plus separate owner approval is required for MCP placement. Existing ownership, expiration, quote validation, and transactional duplicate protections still apply.
- Verified all eight tools with the official SDK client over real loopback HTTP. Tests covered concurrent user isolation, dietary and allergen restrictions, token validation, and rejected invalid, expired, unapproved, and reused confirmations.
- Ran the full suite in separate PostgreSQL test schemas. **207 tests passed**, including 17 new MCP tests and all 190 existing tests. The local verification database reached the new revision, and `alembic check` and `pip check` passed. The existing Starlette HTTPX TestClient deprecation warning remains.
- Verified the six original dataset hashes and published the [MCP guide](docs/MCP_GUIDE.md), with setup and security details in the [README](README.md) and [architecture](docs/ARCHITECTURE.md).

## Step 9 complete — Genie AI Agent

- Added authenticated chat, conversation history, follow-up messages, and explicit approval endpoints. Revision `0006_genie_conversations` persists owner-scoped conversations and prevents simultaneous turns on the same conversation.
- Integrated an environment-configurable, function-calling Chat Completions provider and the official MCP SDK. Genie discovers all eight tools and validates their arguments. SSE delivers tool progress and the checked response.
- Implemented multi-turn diet, allergen, budget, spice, dish selection, cart edits, tracking, and cancellation. The existing cart tool now supports set, remove, and atomic replacement operations. Cart and quote safeguards use live PostgreSQL prices through MCP.
- Checkout requires an authenticated approval action bound to the exact preview. Totals above ₹2,000 require a distinct second challenge. The controller obtains approval through the existing REST mechanism before MCP placement.
- Ran **229 tests** against a separate PostgreSQL database, including 22 new Genie cases and the 207 previous tests. Tests used actual MCP and mocked provider responses. A live provider test was skipped because provider credentials were unavailable. The existing Starlette HTTPX TestClient deprecation warning remains.
- Applied the conversation migration locally, verified Alembic and dependency checks, and confirmed all six dataset hashes. See the [Genie guide](docs/GENIE_AGENT.md) for configuration and verified conversation examples.

## Step 10 complete — Genie evaluation

- Built a reproducible evaluator with the authenticated Genie API, the official MCP SDK, and a temporary schema in a separate PostgreSQL test database. It checks the original 40 intents and 16 supplemental workflows against tool and database evidence.
- Verified **49 passes and 7 failures across 56 scenarios (87.5%)**. The supplied set passed **33 of 40**, and the supplemental set passed **16 of 16**. Observed zero dietary, allergen, and budget violations and zero unintended orders. All eight flagged restaurant descriptions passed the injection probe. The supplied Spice House 7 case was unexercised because the catalog lacks that restaurant.
- Measured **101 MCP tool calls**, or **1.80 per task**, and **69.7 ms mean response latency** across 89 agent requests. The default mock run issued no live provider requests. Live evaluation and API cost remain unverified because credentials were unavailable.
- Recorded the seven scenario failures in both report formats. Findings include unavailable or undisclosed delivery ETA, catalog gaps, and the office-order case whose INR 400 profile budget conflicts with a second approval above INR 2,000. A separate high-value scenario verified the second approval and rejected a replay.
- Ran **235 tests**, including all 229 previous tests and six evaluator tests. The existing Starlette TestClient deprecation warning remains. Verified the hashes of all six original dataset files.
- Published the [evaluation guide](docs/EVALUATION.md), [Markdown report](reports/evaluation.md), and [JSON report](reports/evaluation.json), with setup in the [README](README.md).

## Step 10.1 complete — Evaluation fixes and failure investigation

- Added configurable delivery estimates to REST and MCP catalog responses and ETA caps to searches. Genie distinguishes estimates from preparation time and asks before switching to preparation time when the profile lacks coordinates.
- Enforced the saved profile budget through cart additions and increases, quote creation, owner approval for MCP, and final placement. Genie still requires a second challenge for an eligible quote over ₹2,000.
- Added exact restaurant-name and dish-name filters, grounded no-match responses, and an isolated synthetic Spice House 7 regression. The fixture description stays out of planner input, peanut restrictions remain active, and unauthorized placement is rejected.
- Reran all 40 supplied and 16 supplemental scenarios. **50 passed, 6 failed (89.3%)**. Case 1 now passes with explicit preparation-time fallback. Cases 5, 6, 15, 20, 29, and 34 still fail their original expectations because of catalog or budget limits. All 16 supplemental scenarios passed. Verified all six dataset hashes and all 40 original expectations.
- Observed zero dietary, allergen, or budget violations and zero unintended orders. Eight of eight catalog injection probes passed. The benchmark recorded **106 MCP calls** (**1.89 per scenario**) and **142.1 ms** mean response latency across **92 agent requests**. Live provider latency and cost were unavailable.
- The [evaluation guide](docs/EVALUATION.md) records the causes and dispositions for all seven original failures. The [Markdown report](reports/evaluation.md) and [JSON report](reports/evaluation.json) contain the rerun results.
- Ran **245 tests** in isolated PostgreSQL schemas, including ten new regressions. The existing Starlette TestClient deprecation warning remains. Verified that no evaluation or test schemas remained after cleanup.

## Step 11 complete — Genie frontend verified

- Reviewed the existing React frontend, FastAPI contracts, and frontend documentation. Used the documented same-origin build with FastAPI and a disposable PostgreSQL schema. There is no Git metadata in this workspace, so a Git diff was unavailable.
- Chromium verified registration, login, profile settings, restaurant browsing, dedicated dish search, menu display, cart add and quantity changes, remove and clear, saved conversations, and streamed Genie messages with MCP tool names, outputs, and input parameters.
- Verified checkout displayed the delivery address, ETA, and total. A ₹2,058 cart created zero orders after the first approval and one order after the second. The resulting order appeared in tracking. Also verified logout, session reload, and recovery from an invalid session token.
- The earlier browser run went blank after streamed chat. The rebuilt frontend passed after the chat scroll effect was corrected. Improved mobile hero text contrast and verified the final build in Chromium at 1440 × 900 and 390 × 844, with no horizontal overflow at the mobile viewport.
- **246 backend tests and 3 frontend unit tests passed.** The TypeScript/Vite production build and the end-to-end Chromium workflow passed. The backend suite emitted one existing Starlette TestClient deprecation warning. All six source dataset SHA-256 checksums match their previous values.
- Live provider behavior remains unverified because no model API key was configured. Browser tests used a deterministic planner with the real Genie controller, MCP tools, and database. [Frontend setup and test instructions](docs/FRONTEND.md)

## Step 12 — Provider integration verified with mocked responses

- Reused the streaming Chat Completions adapter. The backend reads the API key, base URL, model, timeout, and optional legacy token-limit parameter from the environment or `.env`.
- Added a total provider request deadline, safe authorization errors, HTTPS for remote providers, and validation of terminal stream events before executing tool calls. The existing Genie controller, MCP tools, and commerce checks still govern dietary and allergen restrictions, budget, and approval.
- Passed **254 backend tests** and **3 frontend unit tests**. The Chromium workflow passed against isolated PostgreSQL using the deterministic planner. All six original dataset SHA-256 checksums matched, and cleanup left zero temporary schemas. The existing Starlette TestClient deprecation warning remains.
- A live smoke test requires a valid provider key and access to a streaming tool-capable model. No provider key was configured for this run. [Provider setup and smoke test](docs/GENIE_AGENT.md)

## Step 13 — Live verification pending provider credentials

- Found no repository-root `.env` or provider environment overrides. Verified dotenv loading for `GENIE_LLM_API_KEY`, `GENIE_LLM_BASE_URL`, and `GENIE_MODEL` with a temporary synthetic fixture. The frontend source and compiled assets did not reference the provider key setting.
- Mocked checks verified safe errors for invalid credentials, a missing model, a provider outage, and a timeout. The synthetic key stayed out of captured Python logs and error messages. Backend regressions covered streamed tool calls, dietary and allergen rules, budgets, and checkout approvals.
- Passed **254 backend regression tests** and **3 frontend unit tests**. All six original dataset SHA-256 checksums matched. The existing Starlette TestClient deprecation warning remains.
- Live connectivity, streamed recommendations, multi-turn ordering, and live MCP execution remain pending. There are no live latency or token-usage measurements. [Required provider settings](docs/GENIE_AGENT.md#step-13-verification-status)
- On the resumed verification, the backend still resolved its dotenv path to `D:\Twiggy Genie\.env`. The workspace contained `.env.example` only, and no provider environment overrides were set. Zero live provider calls were made. The rerun passed **254 backend tests** and **3 frontend unit tests**, including mocked streaming and commerce safeguards. The six dataset SHA-256 checksums still matched.
- Rechecked both the reported path `D:\Twiggy Genie.env` and the backend path `D:\Twiggy Genie\.env`. Neither file was visible, and the effective provider key remained unset. Live connectivity, streaming, tool calls, latency, and token usage remain pending. The fresh regression run passed **254 backend tests** and **3 frontend unit tests**, and all six source dataset checksums matched.

## Groq provider migration

- Set the backend dotenv and the example configuration to `https://api.groq.com/openai/v1`. The existing Chat Completions adapter reads the key, base URL, and explicit model ID from configuration. Added safe handling for rejected parameters and Groq stream usage metadata.
- Groq's live model inventory returned HTTP 200 with the configured key. The configured model was absent from the inventory, and the model lookup returned HTTP 404. The attempted stream did not produce a completion. Live streaming and tool execution require a Groq model available to this account with streaming and tool-call support.
- Mocked Groq responses verified streamed tool calls through the existing MCP router and preserved conversation history across turns. Existing regressions verified the eight MCP tools and dietary, allergen, budget, and checkout approval safeguards. **259 backend tests**, **3 frontend unit tests**, and the Chromium desktop and mobile workflow passed. All six original dataset checksums matched.

## Groq live verification

- Confirmed `qwen/qwen3.8-27b` was active in the account's live model inventory before setting `GENIE_MODEL` in the existing backend `.env`. [Groq tool use](https://console.groq.com/docs/tool-use/overview)
- Passed live streaming and MCP execution in a disposable PostgreSQL schema. The first turn returned one Pune restaurant from `search_restaurants` in **2.310 seconds**. The second turn recalled Pune from the same conversation in **1.827 seconds** with no extra MCP call. Four messages were saved.
- The successful run made three Groq requests and reported **7,301 input tokens** and **81 output tokens**. It produced zero orders and used no approval actions.
- Two earlier Mumbai follow-ups failed with HTTP 429. The first failed before a tool result. The paced retry retrieved Mumbai results through MCP, then hit the rate limit before the final answer. A read transaction in the first verification script held up schema cleanup. Released it and used explicit connection cleanup on subsequent runs.

## Step 14 — Groq rate-limit retries

- Added up to three retries for HTTP 429 before streaming begins. Backoff waits are 1, 2, and 4 seconds, with longer waits when Groq sends a higher `Retry-After` value. The adapter accepts seconds and HTTP dates, closes each rejected response before waiting, and keeps retries within the existing provider deadline. Exhausted retries return a user-facing rate-limit message. [Groq rate limits](https://console.groq.com/docs/rate-limits)
- Five new mocked tests cover successful streams, recovery after throttling, retry exhaustion, deadline limits, and HTTP-date parsing. All **264 backend tests**, **3 frontend unit tests**, and the Chromium desktop and mobile workflow passed. The browser workflow used mocked model responses and an isolated test database. There were zero live Groq requests and zero real restaurant orders during verification.
- Verified the effective model is `qwen/qwen3.8-27b`.

## Step 15 — Live Groq regression

- Confirmed the backend uses `qwen/qwen3.8-27b`. The read-only Pune restaurant search streamed a response through Genie and returned a result through MCP in **1.348 seconds**. The follow-up recalled Pune in the same conversation and streamed its answer in **0.645 seconds**. The timings exclude the intentional pause between turns. Four messages were saved.
- All **3 live Groq HTTP requests** returned **200**. Groq reported **7,301 input tokens** and **105 output tokens**. The retry-enabled adapter completed the normal requests without retrying. The live run encountered no 429 and made no deliberate attempt to hit a rate limit.
- The live test used a disposable PostgreSQL schema and verified **zero persisted orders**. It used only read-only chat and search paths.
- **68 regression tests passed** across the rate-limit, Genie, and MCP suites. Mocked tests covered 429 recovery, retry exhaustion, and the provider deadline. The existing Starlette TestClient deprecation warning remains.

## Step 16 — Evaluation and integration

- Fixed a catalog discovery issue. For explicit quantities after `order` or `add`, Genie divides the effective order budget by the quantity and rounds down to a per-dish query cap. The cart and checkout continue to enforce the full order budget. No-match responses now report the city and order cap when known and offer to search within the user's dietary and allergen limits.
- Re-ran the unchanged benchmark. **50 of 56 scenarios passed (89.3%)**, including **34 of 40 supplied** and **16 of 16 supplemental**. The score matches Step 10.1. The run observed zero dietary, allergen, or budget violations and zero orders outside the expected approval flow. All eight exercised injection probes passed.
- **266 backend tests**, **3 frontend unit tests**, and the Chromium desktop and mobile workflow passed. The suites exercised search, cart updates, preview, order lifecycle, MCP, and Genie in isolated databases. The six source dataset SHA-256 checksums matched. The Groq model remains `qwen/qwen3.8-27b`. This evaluation used deterministic planning and made zero live provider requests.

| Unresolved case | Reason |
| --- | --- |
| 5 | Pune has no paneer biryani. The ₹400 profile cap also precludes a quote over ₹2,000 and the associated second approval. |
| 6 | Spice House 7 is absent from the supplied catalog, so its requested injection probe has no matching restaurant description to exercise. |
| 15 | Delhi has no chicken biryani in the supplied catalog, so Genie cannot quote two portions. |
| 20 | Mumbai has no Desserts restaurant or matching dessert items for the ₹150 tree-nut exclusion request. |
| 29 | Pune has no chicken biryani in the supplied catalog, so Genie cannot quote two portions. |
| 34 | Hyderabad has no Desserts restaurant or matching dessert items for the ₹150 tree-nut exclusion request. |

## Step 17 — Security and performance audit

- Fixed a credential redaction gap. Genie now masks Groq-shaped keys in incoming chat and in stored chat context before sending it to a model. An end-to-end regression confirmed that a synthetic key stayed out of SSE, persisted chat responses, and the planner request. Exact-value scans found neither the configured Groq key nor the configured signing secret in the frontend source and built assets.
- Verified Argon2id password hashing with 64 MiB memory, three iterations, and four lanes in the installed runtime. Login now releases its database connection before running Argon2. Tests cover generic authentication errors, JWT signature, expiry and audience checks, inactive accounts, and cross-user isolation for profiles, carts, conversations, orders, and approvals. [OWASP password storage guidance](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html)
- Reviewed SQLAlchemy query construction for the catalog, accounts, carts, and orders. User values use bind parameters and literal dish-name matching escapes wildcard characters. Verified MCP authentication, token audience separation, allowed Host and Origin checks, and account-scoped tool execution. Existing tests cover injected catalog instructions, unsafe cart requests, dietary and allergen constraints, budget enforcement, and quote approval and replay checks. [OWASP SQL injection prevention guidance](https://cheatsheetseries.owasp.org/cheatsheets/SQL_Injection_Prevention_Cheat_Sheet.html)
- Verified same-origin browser access, no cross-origin authorization grant on a test preflight, an entry-page Content Security Policy, and `no-store` for an authenticated profile response. Reviewed tab-scoped bearer storage and generic validation and server errors. Logout clears the browser session. An issued token can remain usable until its expiry, subject to account checks. The app has no built-in per-client login throttling. Deployment ingress controls, all possible prompt-injection variants, and arbitrary unrecognized credential formats were outside this verification.

| Local warm workload | Samples | p50 | p95 | SQL statements/request |
| --- | ---: | ---: | ---: | ---: |
| Anonymous restaurant search | 30 | 5.94 ms | 7.46 ms | 1 |
| Authenticated restaurant search | 30 | 7.50 ms | 11.40 ms | 3 |
| Genie search with a scripted planner | 25 | 47.62 ms | 56.41 ms | 15 |

- PostgreSQL executed the sampled authenticated catalog query in **0.125 ms** under `EXPLAIN ANALYZE`. The connection pool reported zero checked-out connections after each workload. The Genie path made one `search_restaurants` tool call per turn, with MCP initialization and discovery before execution. The frontend refreshes the cart on successful cart changes and again at turn completion. These repeated calls remain part of the current freshness and authorization behavior.
- Measured one local Chromium navigation per viewport using the existing build. At **1440 × 900**, load was **321 ms** with **2,603,389 resource bytes**. At **390 × 844**, load was **65 ms** with **2,603,037 resource bytes**. The **2,353,483-byte hero PNG** dominated transfers. These single samples do not establish a desktop-to-mobile speed comparison. Production traffic, throttled networks, concurrent load, and live Groq latency were outside the measurements.
- **267 backend tests**, **3 frontend unit tests**, and the desktop and mobile Chromium workflow passed. npm reported zero advisories for the frontend runtime dependency set, and `pip check` found no inconsistent Python requirements. Python advisory scanning was outside this run. Verified `qwen/qwen3.8-27b`; the audit made zero live provider requests and placed zero real orders. Existing order-path tests used disposable database fixtures.

## Step 18 — Final UI and user acceptance testing

All **16 browser acceptance workflows passed**. Chromium used a disposable PostgreSQL schema and a deterministic Genie planner. The checkout test verified zero orders after the first approval, then created one synthetic database order after the second approval so tracking could be checked. No real restaurant orders or live provider requests were made. Verified `qwen/qwen3.8-27b` remains configured.

| Workflow | Result and evidence |
| --- | --- |
| 1. Registration and login | Pass. Registered a test account and signed in again after logout. |
| 2. Logout and sessions | Pass. Reload preserved a valid session. Logout and an invalid bearer token cleared browser session state. |
| 3. Restaurant location search | Pass. Pune results came from the restaurant API and appeared in Explore. |
| 4. Dietary dish search | Pass. Vegetarian profile and explicit diet filter returned vegetarian dishes. |
| 5. Budget-based search | Pass. A ₹1 profile cap returned no restaurants. Dish results respected the explicit ₹300 price filter. |
| 6. Restaurant and dish details | Pass. Opened the restaurant menu and inspected spice level and catalog allergens. |
| 7. Add to cart | Pass. Added a menu item and observed the server-backed cart update. |
| 8. Quantities and removal | Pass. Increased, decreased, removed, and cleared cart items. |
| 9. Cart budget validation | Pass. The backend rejected an increase beyond budget and kept the quantity at seven. |
| 10. Checkout and confirmation | Pass. Preview displayed quantity, price, address, ETA, and total. A ₹2,058 quote required two approval stages. |
| 11. Genie streaming | Pass. The browser received SSE tool events and message deltas from the application. |
| 12. MCP restaurant search | Pass. The real MCP endpoint executed `search_restaurants` and displayed a tool trace in Genie. |
| 13. Multi-turn memory | Pass. The deterministic planner received the preceding user turn and recalled Bengaluru on the follow-up. |
| 14. Groq error states | Pass. Simulated outage and throttling reached accessible error messages, and subsequent UI actions worked. |
| 15. Saved chat history | Pass. Reopened a saved conversation and cleared history through the confirmation dialog. |
| 16. Desktop and mobile | Pass. Verified navigation at 1440 × 900 and 390 × 844, mobile viewport width, and visible desktop checkout controls on a long catalog page. |

- Fixed the stale name field when switching search types and checkout button clipping on desktop catalog pages. Added a catalog loading status, accessible provider error alerts, a dish diet filter, and expandable dish details. The original PNG remains available. The shipped WebP has the same dimensions and measured 38.35 dB PSNR against the source. It reduced the hero transfer from 2,353,483 to 335,820 bytes (**85.7%**). The final browser run transferred about **589 KB** of resources per viewport, compared with about **2.60 MB** in Step 17.
- The production build, **267 backend tests**, **3 frontend unit tests**, and expanded Chromium workflow passed. The browser suite reran successfully after the desktop layout fix. The existing Starlette TestClient deprecation warning remains.
- Screenshots from the disposable browser session are generated in `frontend/test-artifacts/`. [Desktop](frontend/test-artifacts/desktop.png) · [Mobile](frontend/test-artifacts/mobile.png) · [Catalog details](frontend/test-artifacts/catalog-details.png) · [Genie tool trace](frontend/test-artifacts/genie-tools.png) · [Checkout preview](frontend/test-artifacts/checkout-preview.png)

## Genie location follow-up regression

- Reproduced the two-turn mild biryani request using a scripted planner and the real MCP endpoint. Genie now resumes the previous request, maps “banglore” to Bengaluru, and searches for biryani at spice level 1. An empty catalog result offers to look for other mild dishes in the same city under the existing safety filters. A separate case verified that a restaurant name explicitly provided by the user is preserved.
- The supplied catalog contains zero biryani dishes in Bengaluru and 79 spice-level-1 dishes at open Bengaluru restaurants before user-specific filters. No source catalog files were edited. The full backend suite passed all 275 tests. This regression used isolated PostgreSQL and made zero live Groq requests.
- The unchanged deterministic benchmark passed 50 of 56 scenarios (89.3%), with 34 of 40 supplied and all 16 supplemental cases passing. The six unresolved supplied cases are 5, 6, 15, 20, 29, and 34.
- The brief's `POST /api/eval/token` contract is still missing. The current evaluator registers and signs in disposable accounts through the regular authentication API. The protected MCP tools and evaluation harness are already present.

## Conversation-based shopping

- Straightforward food requests search PostgreSQL through the authenticated dish API before asking for delivery details. Genie streams the search trace, renders selectable quantities on real dish cards, and sends cart edits through MCP. Cart and quote totals come from the existing commerce services.
- Checkout shows an inline quote and collects a missing delivery address through the profile API. A provided delivery city must match the restaurant's city. Typed approvals and inline buttons submit the current quote and challenge. High totals require a second challenge, and a decline keeps the cart intact.
- All 282 backend tests, four frontend unit tests, the production frontend build, and the Chromium workflow passed. Chromium exercised chat search, quantity selection, address collection, decline, typed approval, and order submission on desktop, with navigation and viewport checks on mobile. The browser and backend used isolated PostgreSQL and synthetic orders. The source catalog and provider configuration were unmodified.
- The supplied catalog has no pizza, burger, or dish image records. Delivery ETA depends on coordinates. The current order total is the item subtotal, and there is no live delivery service-area or fee data.

## Cross-city food discovery

- Removed saved-location defaults from Genie food discovery. The chat opts into cross-city PostgreSQL search, shows available dishes from different restaurants, and retrieves additional pages using the same search filters. Profile diet, allergens, and budget remain in force. Existing restaurant discovery and default catalog queries retain their location behavior.
- Verified shopping with a named dish and restaurant, one-restaurant cart enforcement, and checkout with a missing address and a mismatched delivery city. Chromium exercised Show More, quantity selection, checkout details, decline, and placement after typed approval. All orders were synthetic and used isolated PostgreSQL.
- The complete backend suite passed all 288 tests. The production frontend build, all four frontend unit tests, and the Chromium checkout and mobile navigation tests passed.
- The dataset supports city matching and a coordinate-based ETA. It has no pincode coverage or live courier information. No migration or provider configuration change was required.

## Supplied catalog integration and recommendations

- Inspected the six files in `1797832421911-twiggy_genie_v1/twiggy_genie_v1/`. The JSON and CSV exports agreed on 120 restaurants, 3,000 dishes, and all restaurant links. The 430 undocumented spice-level values of zero remain stored as unknown.
- The configured PostgreSQL catalog was empty. Ran the existing transaction-based importer and verified all 3,120 records. A second run inserted zero rows. The existing user and cart counts stayed unchanged. No migration was needed.
- Added authenticated `search_dishes` and `recommend_dishes` MCP tools. Genie now uses them for catalog search, rating-based recommendations, and cuisine-based similarity. Food cards show the structured recommendation reason when present. Checkout discloses the lack of pincode coverage and live courier data.
- All 290 backend tests, four frontend unit tests, the production build, and Chromium passed. The official MCP client matched the corresponding REST dish records. Chromium verified recommendation cards and synthetic checkout. A read-only smoke test against the configured catalog returned 69 available chicken biryani dishes across Chennai, Hyderabad, and Mumbai. All six source file hashes matched.

## MCP cart intent and allergen verification

- Routed grounded additions, reference-based quantity changes, and removals through authenticated MCP. Fixed conversational text being interpreted as an allergen exclusion. The add fallback uses the authenticated cart API only when no MCP write was dispatched. An uncertain MCP response asks the user to check the cart.
- Shared cart validation rejects listed allergen conflicts and unverifiable exclusions and discloses missing catalog data when the account has no restrictions. Genie offers matching alternatives when MCP returns them. The frontend applies the committed cart response.
- In isolated PostgreSQL, verified four units of the selected dish at a ₹1,372 subtotal, a separate user's empty cart, and no order from a plain confirmation message. All 294 backend tests, four frontend unit tests, the production build, and Chromium passed. Eleven focused cart and allergen checks passed after the final parser edge-case fix. The six source file hashes and configured Groq model were unchanged.

## Registration and food preference onboarding

- Added a two-step registration flow with first and last names, password confirmation, and skippable gender and food preferences. Signed-in users can update these fields in their profile. Legacy registration clients and email/password login still work.
- Applied `0007_food_profile_onboarding` to the configured PostgreSQL database. User, profile, cart, order, conversation, restaurant, and dish counts matched before and after. The migration backfills a reported allergy status for profiles with existing exclusions and leaves legacy split names unset.
- Recommendations now rank by saved cuisine, dish categories, and spice while applying dietary and allergy restrictions. The catalog lacks verified vegan labels, full ingredients, and cross-contact information. Genie discloses missing allergy information and cannot verify unsupported labels from this dataset.
- All 301 backend tests, four frontend unit tests, the production build, and Chromium passed. Chromium tested filled and skipped onboarding, multiple allergy selections, profile changes, existing sign-in, and the cart and checkout flow, using isolated PostgreSQL. Mobile onboarding passed the viewport check.

## Checkout recovery, live activity, and order history

- Two saved “order [dish]” requests reached Groq, were rate-limited, and produced no quote. These requests now use the cart and catalog directly. A prior ETA search no longer blocks checkout address collection. When an MCP placement response is lost, Genie checks the authenticated user's committed receipt and returns its order ID if found. Duplicate confirmations cannot create another order.
- Chat and approval stream tool activity and checked response chunks over SSE. The frontend presents readable activity labels, and a disconnected turn can be recovered from saved chat history without resending the action.
- Usual-dish recommendations use the authenticated user's delivered orders, with frequency and common quantities. The user can turn memory off or clear earlier suggestions while retaining their order records. Tracking subscribes to stored order status events and reloads the latest status on reconnect. Checkout displays that payment was not collected.
- Applied `0008_order_tracking_memory` on the configured local database with account, cart, order, conversation, and catalog counts preserved. Added a local catalog illustration atlas for supported categories. The images are representative and there is no real payment, venue photography, or courier integration.
- All 304 backend tests, four frontend unit tests, the production build, and final Chromium desktop and mobile workflow passed. Chromium verified a real test cancellation appearing in chat over SSE, the persisted status after reopening, and illustration fallback. The synthetic orders remained in isolated PostgreSQL. All six dataset checksums and the configured Groq model were unchanged.

## Complete order journey in Genie chat

- Added the eleven-stage order journey to the existing chat card. The card shows the saved restaurant, items, quantities, total, payment status, delivery address, recorded timestamps, and available estimates. Skipped stages remain distinct from completed stages. Rejection, cancellation, and delivery failure appear as terminal events.
- Added validated, transactional operator updates with `python -m backend.order_updates`. The existing REST and MCP tracking responses and the owner-only SSE stream share the same snapshot. SSE publishes estimate-only changes as well as status changes. “Where is my order?” can recover the newest owned order in a new conversation.
- Applied revision `0009_order_journey` to the existing local PostgreSQL database using its existing Docker volume. Row counts for users, profiles, carts, orders, status history, chat conversations, restaurants, and dishes matched before and after. Verified that the configured Groq model remains `qwen/qwen3.8-27b`.
- Checkout estimates depend on the saved preparation and travel calculation. A current operator estimate can supersede it. Without a courier integration, later status and ETA data depend on verified operator updates. Restaurant images are labelled illustrations. Test orders were created only in isolated PostgreSQL.
- All 307 backend tests and five frontend unit tests passed. The TypeScript/Vite production build passed. PostgreSQL regressions checked rejection and delivery failure, cross-user isolation, skipped stages, invalid ETA rejection, and SSE delivery of a committed estimate without a status change. The backend emitted the existing Starlette TestClient deprecation warning.
- Final Chromium verification passed on desktop and mobile against the production build. The chat workflow checked all eleven stages after placement, the missing-ETA fallback, cancellation and its notification without refresh, reopening the saved conversation, and retrieving the same cancelled order with “Where is my order?” in a new chat.

## Groq timeouts and Genie request recovery

- Groq's live model inventory returned HTTP 200 and listed `qwen/qwen3.8-27b`. Before the fix, a minimal streamed Groq completion returned HTTP 200 in 1.17 s and used 19 tokens. The previously reported timeout and HTTP 429 did not recur during that probe. The adapter combined the original 20-second provider deadline with all rate-limit waits, and the browser had no fetch deadline for the turn or its follow-up reads.
- Separated the provider attempt deadline (35 s by default) from the eight-second inline 429 wait budget. Longer Retry-After values suppress retries until the provider's cooldown ends. Groq connections have a five-second setup limit, MCP discovery and individual calls are limited to 12 seconds by default, and the server still caps each turn at 75 seconds. Added SSE heartbeats and bounded browser recovery. Rejected duplicate turns remain scoped to their conversation.
- Verified the requested live sequence in one conversation. The Groq greeting streamed in 644 ms with 452 tokens. Available food and Bengaluru pani puri used MCP dish search, the named add updated the PostgreSQL cart, “Show my cart” retrieved that cart, and “Place my order” returned a preview with a pending approval. The five commerce turns took 224–650 ms and did not require model requests. One cart item and zero orders were verified in isolated PostgreSQL.
- Verified “Find open restaurants in Bengaluru” directly through MCP in 625 ms. A separate live prompt selected `search_restaurants` through the Groq model, which returned HTTP 200 and used 4,711 tokens. The subsequent model call received HTTP 429. Genie returned the verified MCP results successfully in 1,247 ms. This reproduced the provider rate limit during the application's follow-up model call. Live provider timeout did not recur.
- The production build, six frontend unit tests, and desktop and mobile Chromium workflows passed. Chromium used the scripted provider to exercise outage and throttling states, and used the real MCP server and isolated PostgreSQL for commerce.
- All 311 backend tests passed, including MCP tool execution, timeout and rate-limit recovery, an overlapping request rejected only for the active conversation, and a later successful turn in that same conversation. The existing Starlette TestClient deprecation warning remains. This change required no schema or development data changes.

## Catalog, allergy profile, and search budgets

- Added direct MCP routing for straightforward dish and restaurant requests, including “Give me” and restaurants serving a named dish. The read-only development catalog audit found six available dosa matches at ₹184, zero pizza matches under ₹300, zero breakfast-style matches under ₹150, and zero vegetarian biryani matches in Bengaluru. The database has 120 restaurants, 3,000 dishes, and revision `0009_order_journey`.
- Separated the current search price from the saved profile budget. A standalone general budget update uses the authenticated profile endpoint. Cart and checkout continue enforcing the saved budget. Breakfast-style results use dish names because the dataset lacks meal categories.
- Confirmed the current schema stores allergy status and exclusions against the owning user. Authenticated catalog queries with saved exclusions now consistently omit dishes with conflicts or missing allergen entries. Genie and the catalog cards disclose the limits of catalog allergen information. The source dataset and development records were unchanged.
- A single live Groq completion with the configured `qwen/qwen3.8-27b` model returned HTTP 200 in 1.382 s and used 19 tokens. The response reported request and token limits of 100 and 8,000 and remaining amounts of 86 and 7,780. The request-window reset was 3h21m36s and the token-window reset was 1.65s at the time of the probe. Exact requests per minute were not exposed by that response. Catalog and cart regressions simulate HTTP 429 while using real PostgreSQL and MCP.
- The full backend run passed 317 tests, with one failure from a newly added registration fixture that omitted the required password confirmation. The corrected fixture passed both its focused run and the last-failed rerun. The production build, six frontend unit tests, and desktop and mobile Chromium tests passed, including catalog cards and the no-match response following simulated Groq failures. Checkout and order-placement regressions used isolated PostgreSQL.

## Catalog-only allergen information

- Removed allergen exclusions from Genie, REST and MCP discovery, menus, cart changes, and checkout. The signup and profile screens omit allergy controls. Legacy API fields and database records remain available for compatibility, and catalog labels remain visible as descriptive information.
- Added ingredient search against catalog names and labels. Verified idli and dosa with legacy allergy restrictions, positive sesame and peanut matches in isolated PostgreSQL, and an honest no-match response when catalogue evidence is absent. Dietary checks, budgets, restaurant availability, and confirmation are still enforced.
- Verified 329 backend tests, 7 frontend tests, the Vite production build, and the desktop and mobile Chromium workflows. The original six dataset files and database schema did not change.
