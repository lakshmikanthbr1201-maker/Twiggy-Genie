# Twiggy Genie project plan

The module names below map the requested features to implementation steps. M6 includes the evaluation requirement identified in the dataset README.

| Module | Step and deliverables | Completion check |
| --- | --- | --- |
| M1 — Project initialization and dataset inspection | Step 1. Inventory raw inputs, build a read-only inspector, verify integrity, record findings, and plan the implementation. | Inspector runs on all six files, reports data issues, and preserves source files and IDs. |
| M2 — Twiggy Commerce Backend | Step 2. Resolve spice level 0 handling before seeding. Define FastAPI catalog, cart, and order contracts with stable source IDs. Implement menu filtering, cart totals, ETA calculation, and availability enforcement. | Verify catalog lookups by source ID, cart totals, ETA inputs, and rejection of orders from closed restaurants. |
| M3 — Twiggy MCP Server | Step 3. Define and expose eight typed MCP tools over M2. Include the dataset README's `get_menu` and `add_to_cart` contracts. Confirm the full tool names and schemas against the project brief before implementation. | Verify tool discovery, argument validation, output contracts, error handling, and backend integration for all eight tools. |
| M4 — Genie AI Agent | Step 4. Use MCP tools for natural-language discovery and ordering. Respect diet, Jain preferences, allergens, budget, and ETA. Handle ambiguity and alternatives. Require confirmation before order placement and cover the above-INR-2,000 confirmation case in the supplied intents. | Exercise complete conversations and verify that tool calls and resulting cart or order state reflect the user's constraints and confirmation. |
| M5 — React frontend | Step 5. Build streaming chat, live cart updates, loading and error states, and an explicit order confirmation flow. | Verify streamed replies, cart synchronization, editable cart state, and the confirmation flow. |
| M6 — Authentication, guardrails, and evaluation | Step 6. Complete authentication and per-user cart and order authorization. Verify prompt injection handling and protect state-changing tools. Run at least 25 supplied intents end to end with recorded pass/fail criteria. | Check per-user isolation, order authorization and confirmation, and evaluation cases covering dietary and allergen constraints, budget, clarification, alternatives, and injected descriptions. |

Design authentication and state-changing tool boundaries alongside M2–M4 so M6 can verify those controls across the completed flow.
