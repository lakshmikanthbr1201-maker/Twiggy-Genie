# Twiggy Genie deployment

Source is the [Twiggy Genie GitHub repository](https://github.com/lakshmikanthbr1201-maker/Twiggy-Genie), branch `main`. The frontend uses Vite on Vercel. Render runs the FastAPI API, the authenticated Streamable HTTP MCP endpoint, and PostgreSQL.

## Production endpoints

Both hosting projects use the existing `main` branch.

| Endpoint | URL |
| --- | --- |
| Vercel frontend | [Twiggy Genie](https://twiggy-genie-frontend-gules.vercel.app) |
| Render backend | [API documentation](https://twiggy-genie-qglr.onrender.com/docs) |
| Backend health | [Health](https://twiggy-genie-qglr.onrender.com/health) |
| MCP | [Streamable HTTP endpoint](https://twiggy-genie-qglr.onrender.com/mcp) |

Production smoke tests passed for PostgreSQL health, the allowed Vercel CORS origin, rejection of an unlisted origin, the restaurant catalog and menus, registration, login, authenticated profile, cart persistence, Groq streaming, and authenticated MCP discovery and tool execution. The official seed verified 120 restaurants and 3,000 dishes. Genie's budget-filtered dosa search returned six matching dishes through MCP. The smoke test cleared its cart and placed zero orders. The Render PostgreSQL instance accepts private connections. Public internet ingress is disabled.

Local verification passed the production-mode Vite build, seven frontend unit tests, and desktop and mobile Chromium tests. A fresh isolated PostgreSQL schema migrated to `0009_order_journey` and seeded 120 restaurants and 3,000 dishes. Re-seeding inserted zero records. The full backend run recorded 321 passes and two loopback transport errors. Both cases passed in the subsequent 24-test MCP and deployment run. A minimal live Groq stream passed using the locally configured model.

## 1. Render backend and PostgreSQL

Use the Blueprint in `render.yaml` for a new stack. Check the Render workspace for Twiggy Genie resources before creating anything. The Blueprint proposes a free backend and database in Singapore, an internal database connection, automatic deploys from `main`, and a generated signing secret.

For an existing Twiggy Genie service use the repository root, Python 3.14.0, build command `pip install -r requirements.txt`, and start command `sh scripts/start-render.sh`. That script runs `python -m alembic upgrade head` then starts Uvicorn on `0.0.0.0:$PORT`. The health check at `/health` queries PostgreSQL. Run migrations against the intended database and keep its data on upgrades.

| Variable | Setting |
| --- | --- |
| `DATABASE_URL` | The dedicated Render PostgreSQL internal URL. The backend converts Render's standard PostgreSQL URL to the psycopg driver. |
| `JWT_SECRET` | Generate a new production signing secret. The Blueprint generates one for a new service. |
| `JWT_ACCESS_TOKEN_MINUTES`, `ORDER_CONFIRMATION_TTL_SECONDS` | Defaults are 30 minutes and 300 seconds. |
| `DELIVERY_SPEED_KMH`, `DELIVERY_ROUTE_MULTIPLIER` | Defaults are 20 and 1.3. |
| `GENIE_LLM_BASE_URL`, `GENIE_MODEL` | Groq OpenAI-compatible base URL and the verified model ID. The Blueprint uses `qwen/qwen3.8-27b`. |
| `GENIE_LLM_API_KEY` | Enter the existing Groq key as a Render environment secret. Keep it out of Vercel and Git. |
| `GENIE_LLM_TIMEOUT_SECONDS`, `GENIE_LLM_RETRY_WINDOW_SECONDS`, `GENIE_MCP_TIMEOUT_SECONDS` | Defaults are 35, 8, and 12 seconds. |
| `GENIE_LLM_TOKEN_PARAMETER` | Defaults to `max_completion_tokens`. |
| `CORS_ALLOWED_ORIGINS`, `MCP_ALLOWED_ORIGINS` | JSON arrays with the actual Vercel production origin, without a trailing slash. |
| `MCP_ALLOWED_HOSTS` | JSON array of exact authorized public hosts when needed. The application adds Render's assigned hostname and uses it for Genie's in-process MCP requests. |
| `GENIE_MCP_URL` | Leave unset to use the existing in-process MCP transport. |

Order simulation settings are optional. Starting the web service does not run the simulator.

## 2. Initialize the official catalog

The ignored local dataset contains `restaurants.json` and `dishes.json`, the two files required by the seed command. They are 35,463 and 720,446 bytes respectively. The dataset README directs use of these files to seed Twiggy. Its redistribution terms are unspecified. Seed from the workstation into the dedicated PostgreSQL database so the source files stay out of GitHub and hosting build logs.

The Render dashboard can also upload the two JSON files as service-scoped secret files with their original names. Set `SEED_CATALOG_ON_STARTUP=true` for the seeding deploy. The startup script reads the two files from `/etc/secrets` and seeds through the internal database connection. Turn off startup seeding after verifying the row counts. For Groq, use the service environment variable or upload a private file named `genie-llm-api-key` containing only the existing key. The startup script loads that file when the variable is unset. [Render secret files](https://render.com/docs/configure-environment-variables#secret-files)

On Render, temporarily allow the workstation's public IP in the new database's external access settings. Use the database's external connection URL with TLS for this seed step only. Enter it in a masked prompt from the repository root. The application continues using the internal connection URL.

```powershell
$twiggyPreviousDatabase = $env:DATABASE_URL
try {
    $env:DATABASE_URL = Read-Host 'Render PostgreSQL external URL with sslmode=require' -MaskInput
    python -m backend.seed_dataset --data-dir '1797832421911-twiggy_genie_v1/twiggy_genie_v1'
    if ($LASTEXITCODE -ne 0) { throw 'Twiggy catalog seed failed.' }
} finally {
    $env:DATABASE_URL = $twiggyPreviousDatabase
}
```

Verify the seed reports 120 restaurant IDs and 3,000 dish IDs and check total row counts on the database. A second seed run should insert zero rows. The seeder validates original IDs and existing values and aborts on conflicting data. Return external access to its prior restrictions after the check. [Render Postgres connections](https://render.com/docs/postgresql-creating-connecting)

## 3. Vercel frontend and cross-origin access

Import the same repository and choose `frontend` as the root. Use Vite, branch `main`, Node 22 or a compatible newer version, `npm ci`, `npm run build`, and output directory `dist`. Set the production build variable `VITE_API_BASE_URL` to the real HTTPS backend origin. It is public configuration. The Vite dev proxy continues serving local development, and `frontend/vercel.json` provides SPA fallback routing. [Vite on Vercel](https://vercel.com/docs/frameworks/frontend/vite)

Copy the assigned Vercel production origin into the Render CORS and MCP origin settings. Match scheme and hostname exactly. Redeploy Render after changing its settings. Trigger a fresh Vercel build after changing `VITE_API_BASE_URL` because Vite embeds it at build time.

## 4. Smoke tests and redeploys

- Check that the Render health endpoint reports a reachable database. Verify row counts and catalog pagination.
- Open the Vercel domain on desktop and mobile. Check homepage, direct route refresh, food images, search and menus. In browser network logs, verify API calls reach Render and preflight responses allow the Vercel origin.
- Register a disposable test account, sign in, refresh, and check its profile. Exercise budget, allergy and dietary filters, cart add/update/remove, totals, and an explicit checkout preview. Keep live orders outside deployment verification.
- Verify a streamed `POST /api/agent/chat` turn and its MCP trace. Use a regular API bearer token to mint an MCP token via `POST /api/auth/mcp-token`. Test authenticated tool discovery and a read-only catalog or cart tool through Streamable HTTP.
- For deployments from `main`, confirm the commit SHA shown in both dashboards. In Vercel, open the deployment's Build Logs or Runtime Logs. In Render, check the service's Events and Logs tabs for migrations, health checks, and request failures. Keep credentials out of diagnostic output.

## Free-tier limitations

Render's free service sleeps after 15 idle minutes and can take about a minute to wake. The free PostgreSQL instance expires after 30 days. Its disk is separate from the web service filesystem. For lasting production storage, choose a persistent plan with approval and establish backups. Groq quotas also apply to the deployed application. [Render free tier](https://render.com/docs/free)
