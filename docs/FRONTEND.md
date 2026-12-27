# Genie web app

The frontend uses React, TypeScript, Vite, and Tailwind CSS. It calls the existing authenticated FastAPI resources for profiles, catalog search, cart management, and orders. The only model-facing route is the existing Genie chat API on the backend.

## Local setup

1. Follow the repository [backend setup](../README.md) to configure PostgreSQL, apply migrations, seed the catalog, and start FastAPI.
2. Put `GENIE_LLM_API_KEY` in the backend `.env` or process environment. Model configuration stays on the server. The catalog, profile, and cart remain available when a provider is unavailable. Genie returns an error if a turn requires an unconfigured provider.
3. Install Node.js 22.12+ and npm. From `frontend` run `npm ci` followed by `npm run dev`. Open `http://127.0.0.1:5173`. Set `TWIGGY_API_ORIGIN` in the local Vite process environment when the API is on a different loopback port.

```powershell
cd frontend
npm ci
npm run dev
```

For local same-origin testing of the production build, run `npm run build` in `frontend`. Restart the already configured FastAPI server. It serves `frontend/dist` at `/` while retaining `/api`, `/mcp`, and the Swagger UI. The built HTML receives a same-origin Content Security Policy. `frontend/dist` and local dependencies are excluded from source control.

## Sessions and checkout

- The browser keeps its bearer token in tab-scoped session storage. Refresh uses that session until the server rejects it. Sign-out or a `401` clears the local token and account state. Existing backend access tokens expire according to `JWT_ACCESS_TOKEN_MINUTES`.
- Streaming chat uses authenticated POST requests and parses SSE messages incrementally. Tool activity shows sanitized input parameters, running and completed states, errors, and response summaries. Stream interruptions can be recovered by reopening the saved conversation. The final response and cart resource reconcile temporary stream state.
- The cart sidebar refreshes after a successful MCP edit and after chat completion. Its quantity, remove, and clear controls use the existing cart REST endpoints. The server keeps all state owner-scoped.
- Checkout requests a Genie quote. The dialog displays the restaurant, quantities, prices, address, the profile budget, payable total, and the estimated delivery time when coordinates are available. The quote uses the longest preparation time among the items, plus the configured delivery travel estimate. Estimates do not have live traffic or courier data.
- The approve button uses the active Genie challenge for that conversation and quote. A quote over ₹2,000 shows a distinct second approval action. A typed chat reply alone does not place an order. Backend checks still govern budget, availability, expiry, identity, and final placement.
- The order view reads the order snapshot and timeline from the backend. Updates are polled while an active order is selected, and users can refresh manually. Status advancement requires the backend simulator or another existing backend status update.
- Clearing chat history asks for confirmation and deletes only saved conversations for the signed-in user. The backend rejects the request while any of that user's stored turns hold an active lease.

## Tests

Run the frontend unit tests and TypeScript production build.

```powershell
cd frontend
npm ci
npm test
npm run build
```

From the repository root, configure a **separate** `TEST_DATABASE_URL` and run the Chromium workflow. The harness migrates and seeds a disposable PostgreSQL schema and starts a temporary loopback API using the built frontend. It uses a deterministic planner for model responses and exercises real Genie state, the MCP SDK, database writes, and approval checks. Set `TWIGGY_BROWSER_PATH` to a Chromium executable if Chrome, Edge, or Chromium is installed outside an autodetected location. Set `NODE_BINARY` if `node` is outside your `PATH`.

```powershell
python -m frontend.tests.run_browser
python -m pytest -q
```

Screenshots from the browser run are saved under `frontend/test-artifacts/`.
