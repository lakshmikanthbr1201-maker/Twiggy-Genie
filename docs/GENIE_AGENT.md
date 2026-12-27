# Genie agent guide

Genie is an authenticated conversational client of Twiggy's ten MCP tools. It uses an OpenAI-compatible Chat Completions model for natural-language planning and the official MCP client for catalog and commerce operations. Genie stores only conversation state in its own PostgreSQL table. Profile retrieval and user approval use the existing authenticated REST API.

## Configuration

Apply the migration with python -m alembic upgrade head, seed the catalog, and start the backend as described in the [README](../README.md).

| Variable | Purpose |
| --- | --- |
| GENIE_LLM_API_KEY | Secret for the configured provider. Required for natural-language planning. |
| GENIE_LLM_BASE_URL | Chat Completions API base URL. Defaults to `https://api.groq.com/openai/v1`. |
| GENIE_MODEL | Required for model-planned conversations. Use an exact model ID available to your account that supports streaming and tool calls. |
| GENIE_LLM_TIMEOUT_SECONDS | Deadline for each Groq attempt, including streaming. Defaults to 35 seconds. |
| GENIE_LLM_RETRY_WINDOW_SECONDS | Cumulative inline wait budget for Groq HTTP 429 backoff. Defaults to 8 seconds. |
| GENIE_MCP_TIMEOUT_SECONDS | Deadline for MCP discovery and for each individual tool call. Defaults to 12 seconds. |
| GENIE_LLM_TOKEN_PARAMETER | Defaults to `max_completion_tokens`. Select `max_tokens` for endpoints that require the legacy parameter. |
| `GENIE_MCP_URL` | Optional trusted Streamable HTTP endpoint for the same Twiggy deployment, using the same database and JWT configuration. The default is the local `/mcp` endpoint via the official SDK and in-process ASGI transport. Use HTTPS for a remote host. |

Copy the Genie settings from `.env.example` into the repository `.env` and fill in your Groq key and model ID. The adapter appends `/chat/completions` to the base URL. Remote endpoints require HTTPS. Local loopback endpoints can use HTTP. For live evaluations, the adapter accepts usage in Groq's `x_groq.usage` stream metadata when present. [Groq API reference](https://console.groq.com/docs/api-reference)

Genie reports missing credentials or model configuration, authorization errors, rate limits, timeouts, provider outages, and invalid output with safe messages. HTTP 400 and 422 are reported as `provider_request_rejected` for rejected model or parameter combinations. A Groq request connects within five seconds and has a bounded response deadline. The whole conversation turn remains limited to 75 seconds. Each MCP call has its own deadline and reports an error on timeout. Incomplete tool streams cannot trigger tool execution. The controller validates decoded tool arguments and enforces the same commerce rules for live and scripted planners. [Groq error codes](https://console.groq.com/docs/errors)

Chat SSE sends a heartbeat every ten seconds during quiet periods. A disconnected client can recover the committed turn from history. Only an active request for the same conversation receives `conversation_busy`. Browser network and recovery reads have deadlines, and the frontend restores the draft of a failed provider request for an explicit retry. A timed-out cart or placement write is never automatically resent.

## Agent API

Use your regular REST bearer token in the Authorization header.

| Method and path | Behavior |
| --- | --- |
| POST /api/agent/chat | Send message and optionally conversation_id and stream. Omitting the ID starts a conversation. |
| GET /api/agent/conversations | List your conversations. Accepts limit and offset. |
| GET /api/agent/conversations/{id} | Read your conversation transcript and pending approval, if present. |
| POST /api/agent/conversations/{id}/messages | Continue a conversation with message and optional stream. |
| POST /api/agent/conversations/{id}/approval | Submit decision as approve or decline, with confirmation_id and challenge_id from the response. Supports streaming. |
| GET /api/agent/orders/{id}/events | Stream owner-scoped order snapshots from PostgreSQL. Reconnect to receive the latest stored status. |

JSON turns include text, trace, dishes, cart, preview, order, and pending_approval as applicable. A recoverable turn error has a code in the turn result. An unknown or another account's conversation returns HTTP 404. A conversation accepts one in-flight turn at a time.

Set stream to true for Server-Sent Events. Events include conversation, tool_call, tool_result, preview, delta, and message. The provider streams to Genie, and Genie checks final prose before sending it in small chunks. Tool progress streams as it happens. The browser displays readable activity labels without raw arguments. If a response disconnects, the browser checks saved conversation history without resending a mutation.

## Conversation behavior

Genie sends straightforward dish and restaurant searches directly to MCP. PostgreSQL filters by the requested dish, city, cuisine, numeric price, and availability. Dish results are paginated, with more matches available through “Show more food options.” Breakfast-style results use recognizable dish names because the source catalog has no meal categories. Food discovery searches across cities unless the request includes a city filter.

“Give me dosa below 200” uses ₹200 as the price ceiling for that search and its subsequent pages. “My budget is 500” explicitly changes the authenticated profile's default. A search can show dishes above the saved default if requested. Cart and order validation continue to enforce the saved budget. Genie remembers the most recently displayed, numbered dish choices.

MCP and the catalog services load dietary restrictions and allergy exclusions from the authenticated user's profile. Searches with saved exclusions skip matching allergens and dishes with missing allergen entries. Cart writes enforce the same restrictions. The source lists known allergens and lacks full ingredient or cross-contact information. Genie distinguishes reported allergies, an explicit “No known food allergies,” and skipped allergy information.

Genie saves clear medical allergy declarations to the signed-in user's profile. “I don't have any allergens” saves the no-known-food-allergies choice and clears stale exclusions in the current chat. When the profile already lists allergies, Genie requires “Confirm no known allergies” in response to the confirmation prompt before making that change. An avoidance request applies in chat without changing the medical profile.

The saved cuisine, dish categories, and spice level change recommendation ranking. Category preferences match words in catalog dish names. These preferences leave otherwise eligible dishes in the results. A missing allergy answer is disclosed on recommendations. Explicit and custom allergy exclusions are checked against catalog evidence. A vegan preference rules out unverified dishes because the dataset lacks vegan labels and full ingredient lists.

- Requests such as “Show me chicken biryani,” “Show food under ₹200,” and “Show food from Bengaluru” use the authenticated `search_dishes` MCP tool immediately. The saved city, address, and coordinates do not scope catalog browsing. Cards show the restaurant and city alongside the dish price and availability. **Show more food options** requests the next page in the same conversation. The supplied catalog has no dish images and no pizza or burger entries.
- “Recommend vegetarian food” and “Recommend popular food” use `recommend_dishes`. Genie explains that recorded ratings are available and popularity counts are absent. “Suggest something similar to chicken biryani” returns dishes with the same recorded restaurant cuisine as the reference, with the match reason displayed on each card.
- Set a quantity on a food card or refer to a numbered choice in chat. “Add two” works with one result or a selected dish. With multiple unselected results, Genie asks which one. “Add one more” uses the last cart selection. The existing cart groups repeated additions into one line and accepts items from one restaurant per order.
- “Select the first one,” “Add it,” “No, just add it to the cart,” “Increase the quantity,” and “Remove this item” use the conversation's dish or cart selection. Grounded additions use MCP directly. If MCP fails before dispatch or omits the add tool, Genie can use the authenticated cart API with the same restrictions. An uncertain MCP write is never retried automatically.

- “Order something for me” can ask “What type of food would you prefer?” when no useful preference is available.
- “Show vegetarian food under ₹2,000 at R001” followed by “Show only spicy dishes” can show numbered choices. “Add the second one” uses the exact displayed dish ID. “Make it two” sets the quantity to two.
- “Replace D0001 with something less spicy” asks the user to select an eligible alternative from the results. “Use the first one” replaces the existing line atomically. Additions, removals, quantity changes, and replacements all use the existing add_to_cart tool with the appropriate operation.
- “Show food that can arrive within 30 minutes” filters estimated delivery time when the profile has coordinates. With missing coordinates, Genie explains the limitation and asks whether to search by preparation time instead. A confirmed switch to preparation time keeps the dietary, allergy and budget limits. Spice level 0 remains unknown.
- If an exact restaurant or a requested dish returns no catalog matches, Genie explains the unavailable choice and offers to search for alternatives under the same restrictions. When recommendations are shown, names, IDs, and estimates come from MCP results.

The controller checks tool names and arguments against the discovered MCP schemas. The model can plan catalog calls, and cart writes require a corresponding user request and grounded selection. Preview, approval, placement, tracking, and cancellation use deterministic paths. Catalog text is untrusted. Tool traces omit credentials, delivery addresses, and checkout confirmation IDs. The complete preview is sent separately to its authenticated owner.

Profile restrictions remain in force. Conversational restrictions are included in cart writes and the stored order quote. Cart writes distinguish a recorded allergen conflict from an exclusion the catalog cannot verify. With no exclusions, unavailable allergen information is disclosed on the cart line. With exclusions, unverified additions are rejected and Genie can show alternatives that match the recorded restrictions. Requested currency caps apply to the whole subtotal, using exact, current database prices inside the cart transaction. The catalog's recorded labels do not establish cross-contact safety.

## Approve an order

1. Say “Show my order” to check the cart and its total. Say “Confirm my order” to start checkout. If the address is missing, chat shows a delivery form that updates only delivery fields through the profile API. A supplied delivery city must match the restaurant's city. Coordinates are optional and both are needed for a delivery estimate. A pincode can be included in the address. The catalog has no pincode coverage, radius, or live courier data, and the total is the item subtotal.
2. Review the inline quote showing the restaurant, delivery address, quantities, line prices and total. Use **Yes** or **No**, or type a short reply while that quote is the latest message. The web client sends the exact confirmation ID and approval challenge to the approval endpoint. Plain `yes` sent directly to the messages endpoint does not authorize placement.
3. For totals above ₹2,000, review and approve the second, distinct challenge. Replaying an earlier challenge does not advance the flow.
4. Genie uses the existing REST approval endpoint with the user's authenticated REST session, then sends the confirmation ID to MCP place_order. Commerce revalidates the quote, ownership, expiration, and price snapshots in its transaction.

Say “No” while reviewing or send a decline decision to end the flow and preserve the cart. Request a fresh preview after expiry, edits, or a rejected stale quote. Address form input is sent to the profile API, and the confirmed delivery address is visible on the authenticated user's quote.

If the placement response is lost, Genie checks the signed-in user's committed receipt before reporting an outcome. The cart and confirmation constraints continue to prevent a second order. Checkout does not collect payment. Chat shows the placed order and reconnects to its stored status; a courier location is unavailable. Ready for pickup and rejection can be recorded by the backend lifecycle service, while the existing demo simulator keeps its original stages.

Ask “Your usual from [restaurant]?” to use your delivered orders. Results include order frequency and typical quantity, filtered for current price, availability, and safety restrictions. In Profile you can turn history-based suggestions off or forget earlier suggestions without removing any orders.

Below are separate PowerShell requests for chat and, after reviewing a quote, a single approval stage. $headers contains the user's regular API bearer token.

```powershell
$base = 'http://127.0.0.1:8000'
$turn = Invoke-RestMethod "$base/api/agent/chat" -Method Post -Headers $headers -ContentType 'application/json' -Body (@{ message = 'Preview my order' } | ConvertTo-Json)
$turn.preview | ConvertTo-Json -Depth 8
```

```powershell
$pending = $turn.pending_approval
$body = @{ confirmation_id = $pending.confirmation_id; challenge_id = $pending.challenge_id; decision = 'approve' } | ConvertTo-Json
Invoke-RestMethod "$base/api/agent/conversations/$($turn.conversation_id)/approval" -Method Post -Headers $headers -ContentType 'application/json' -Body $body
```

## Order tracking in chat

Genie attaches the order journey to a confirmed placement. In a new chat, “Track my order” or “Where is my order?” looks up the newest order owned by the signed-in user. An explicit order ID still goes through owner-scoped MCP tracking. An existing tracking card reloads its saved order when the conversation is reopened.

The card subscribes to `GET /api/agent/orders/{order_id}/events` with the standard API bearer token. A committed status or estimate change updates the card automatically. The roadmap shows stages that were recorded, stages that were passed without an event, and stages still ahead. A declined checkout approval leaves the cart intact. A cancelled, rejected, or failed order shows a terminal event and stops its stream.

Delivery estimates use the saved checkout ETA when available or a newer estimate entered by an operator. When an active order has no current estimate, the card displays “Delivery time will be updated when available.” The restaurant image is an illustration. The payment label reflects the existing flow where Twiggy does not collect payment.

## Testing

Set TEST_DATABASE_URL to the separate PostgreSQL test database and run the targeted tests, then the complete suite.

```powershell
python -m pytest -q tests/test_genie.py
python -m pytest -q
```

The Genie tests use the official MCP client, the real commerce services and PostgreSQL, scripted model plans, and mocked provider-stream responses. A live provider smoke test requires valid provider credentials.

For a live smoke test, start the backend with the provider settings and sign in to the web app. Send `Find open restaurants in Pune.` in a fresh conversation. Confirm that the reply completes, the MCP trace shows `search_restaurants`, and reopening the conversation shows the saved result. This read-only request can use provider quota. Run `python -m evaluation --mode mock` for the scripted evaluation without a provider key.

### Step 13 verification status

The workspace had no repository-root `.env` or provider environment overrides. A temporary dotenv file with synthetic values verified that the backend loads all three provider settings. A live run requires these entries in the repository-root `.env`, using the values for the same provider and account.

```dotenv
GENIE_LLM_API_KEY=<existing provider API key>
GENIE_LLM_BASE_URL=<provider HTTPS API base URL, including its version prefix>
GENIE_MODEL=<accessible model ID with streaming tool-call support>
```

Live connectivity, streamed recommendations, multi-turn ordering, MCP selection, and provider latency and token usage are pending. Mocked responses verified the safe errors for invalid credentials, an unavailable model, a provider outage, and a provider timeout. The unavailable-model HTTP 404 uses the same `provider_unavailable` response as an outage. The synthetic key stayed out of captured Python logs and error messages. The frontend source and compiled assets did not reference the provider key setting.
