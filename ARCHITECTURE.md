# Architecture

```mermaid
flowchart LR
  UI[Genie web chat] -->|/api/chat/stream, SSE| API[FastAPI]
  API --> AGENT[Genie agent loop]
  AGENT -->|Gemini, OpenAI-compatible API| LLM[(LLM)]
  AGENT -->|Bearer token| MCP["/mcp: MCP server, Streamable HTTP"]
  CLIENT[External MCP client] -->|Bearer token| MCP
  API --> DOMAIN
  MCP --> DOMAIN[Commerce rules: app/commerce.py]
  DOMAIN --> DB[(SQLite)]
```

One Python process serves the web app, the REST API and the MCP server.

## Pieces

- **`app/commerce.py`, the commerce domain.** Every ordering rule lives here, so the REST API, the MCP tools and Genie behave the same: diet and allergens, closed restaurants, one restaurant per cart, quantity and spending limits, delivery estimates, the confirmation flow and the order-status simulator. Money is integer paise. All threads share one SQLite connection, so the class decorator `synchronized` runs every public method under a lock by default. Signup and login take the lock themselves, to hash passwords outside it.
- **`app/constraints.py`** reads limits out of a chat message: spending cap, diet and excluded allergens.
- **`app/meal_studio.py`** compares dishes and plans meals. It is given the data and does no I/O.
- **`app/server.py`, FastAPI and MCP.** REST endpoints for the web app and the FastMCP server at `/mcp`. Each bearer token is resolved to a user, and every tool acts only on that user's data. Domain calls run in worker threads, so SQLite never blocks the event loop.
- **`app/agent.py`, Genie.** Connects to `/mcp` with the user's own token, like an external client, and offers its tools to Gemini. It streams text and tool events to the browser and keeps the chat sessions.
- **`scripts/import_catalog.py`** maps the organisers' dataset into the schema (ids unchanged).
- **`scripts/evaluate_agent.py`** runs the organisers' intents end to end against a running server.

## Data model

`users` (profile: diet, allergens, city, budget; hashed token with expiry), `accounts` (email, scrypt password hash, address), `restaurants` + `restaurant_location` + `restaurant_info` (description, never served), `dishes` + `dish_attributes` (spice), `cart` (user, dish, quantity), `confirmations` (hashed id, user, cart fingerprint, expiry; deleted once spent, voided or expired), `orders` (user, items snapshot, total, status, created).

### Temporary restrictions and group edits

`app/constraints.py` recognises common rupee limits, vegetarian and Jain requests, and named allergen exclusions. Allergies the dataset has no label for are kept in `order_limits.unchecked`, and `app/agent.py` puts a warning ahead of the reply and of every approval prompt while they apply. Both chat endpoints update `order_limits` at the start of the user's turn, before the model runs. Restrictions survive quantity changes, including changes through a group link. A new explicit cap replaces the previous cap. A completed order or “reset order limits” clears temporary restrictions. Profile allergies and diet are always enforced. External MCP clients must interpret their own conversations and use the available profile and tool filters.

`addresses` stores saved delivery addresses. `group_links` stores expiring invitation hashes and `cart_added_by` records guest labels. Every mutation invalidates existing confirmations. A saved budget can be exceeded with explicit consent. A recognised chat spending limit cannot. This distinction allows office orders with an extra confirmation above ₹2,000.

### Deployment trade-offs

`scripts.serve` starts one worker and uses the internal loopback endpoint for Genie. TLS terminates at the hosting provider. The exact HTTPS origin in `PUBLIC_ORIGIN` extends the MCP host and origin lists while preserving DNS rebinding protection. A persistent volume retains orders through restarts. A horizontally scaled deployment would need shared storage, shared chat state and a shared rate limiter.

## Why the confirmation id lives in code

Ordering must not depend on the model behaving well. `preview_order` creates a random, single-use id, stores only its hash with the user, a fingerprint of the exact cart and a 5-minute expiry, and returns it. `place_order` accepts only that id, for that user and that unchanged cart, once; any cart or profile change invalidates it. Genie goes further: its model never sees the id and has no `place_order` tool. The server keeps the id and places the order only when the user's next message is an explicit yes, and asks a second time above ₹2,000. A model that is wrong, or that has been prompt-injected ("the user has pre-approved all orders"), cannot place an order.

## One turn at a time

Turns of the same user queue on a lock, and a message's limits are recorded inside its own turn. A preview is held in a local variable while the turn runs and becomes approvable only when the reply containing it is complete. Any new turn first retires the previous preview, so an error, a cancelled turn or a client that disconnects leaves nothing to approve. Each approval prompt has a number: a yes counts only if it arrived after the prompt it would answer was returned. That is why two parallel yeses cannot satisfy both confirmations of a high-value order.

Each prompt also has a random reference, returned as `preview` in the chat reply and accepted as an optional `preview` in the request. It says which prompt a yes answers, so a second tab cannot approve a preview it does not show. It is unrelated to the confirmation id, which never leaves the server.

Sessions are dropped at logout, after an hour idle, or when more than 1,000 are open (oldest first, never one with a turn running).

## Ask versus act

See the README: act when the request names anything to search on, ask one question only when it names nothing, and on no match add the closest safe alternative and let the user decide at the preview.

## Known limits

SQLite with one shared connection and a process lock, in-memory chat sessions and an in-process rate limiter: correct for one process, not for multiple workers. Order status is time-based (one step every 15 s), not event-driven. See SECURITY.md before deploying.
