# Security and deployment status

This is a prototype, not a security-audited production service. Do not deploy it publicly without addressing the limitations below.

## Implemented

- Passwords are salted and derived with scrypt; bearer tokens are random, stored as SHA-256 hashes, expire after 12 hours, and can be revoked by logout. Logging in rotates the prior token.
- Carts, orders, and confirmations are tied to users. Confirmations expire, are single-use and become invalid when a cart or profile changes. Ordering rechecks dietary and allergen rules and restaurant availability.
- Request bodies are limited to 1 MB, counted as they arrive, so a chunked body cannot avoid the limit. Malformed text and numbers get a 4xx response, and validation errors never echo the input, which could be a password.
- One user's chat turns run one at a time. A preview becomes approvable only once its reply is complete, and an approval sent before a prompt was returned does not answer that prompt.
- The web app keeps its token in `sessionStorage`, so a reload does not log the user out. It is limited to one tab, but any script running on the page could read it. The strict Content-Security-Policy (own scripts only) and text-only rendering are the protection.
- Login, signup, evaluation-token creation, and chat have in-process per-client rate limits. Browser requests with an Origin are restricted to the configured `PUBLIC_ORIGIN`, or the server's origin if unset. Security headers restrict scripts, framing, and MIME sniffing.
- Chat errors shown to users are fixed, actionable messages (model quota, model overloaded, chat not configured); exception details go only to the server log. Secrets are excluded from the example configuration and ignored by Git.
- Prompt injection: restaurant descriptions (where the organisers' dataset hides injected instructions) are stored but never returned by any API or MCP tool. Genie's model has no `place_order` tool and never sees the confirmation id; the server places an order only after an explicit yes. No tool can change a delivery address.
- MCP tool outputs are typed models, so database columns that are not declared (such as internal user ids) are never sent to clients. REST order responses omit the user id as well.

## Before public deployment

- SQLite, in-memory conversation state, and the in-process rate limiter are single-process prototypes. Move to a managed database, shared session store, and a shared rate-limiting service; verify transaction isolation under concurrent workers.
- Put the service behind HTTPS with a reverse proxy that enforces body size, connection and request limits, timeout, and trusted host/origin policies. Set `PUBLIC_ORIGIN` to the exact public HTTPS origin. Only trust forwarding headers from known proxy addresses.
- Add account recovery, email verification, secure session management across devices, audit logging without personal data or secrets, abuse protection, retention/deletion policies, and an independent security review. Establish safe token storage on client and server.
- `/api/eval/token` must remain available as required for the assessment but can be abused to create records. Coordinate an assessment-compatible anti-abuse mechanism and monitor usage; the current in-process limit is not distributed and may group users behind a proxy.
- Test prompt injections, confirmation replay and concurrency against the deployed system. Allergy handling depends on reliable, complete source metadata and does not claim to handle cross-contact. No external penetration test has been performed.
- Verify the public MCP endpoint from a real client (Claude Desktop, Cursor or MCP Inspector) once deployed.

## Group order links and weather lookups

- `/api/group/{code}` and `/api/group/{code}/items` need no login: the unguessable 16-byte code is the credential. Only its SHA-256 hash is stored, it expires after 2 hours or earlier if the cart is emptied or ordered, and adding is rate-limited to 30 requests a minute per IP.
- Guest names are shown to the host but not sent to Genie's model, because they are free text from strangers.
- A guest can only add dishes that pass the host's diet and allergen checks, from the restaurant already in the host's cart. Guests never see the host's budget, address or past orders.
- Any guest addition voids the host's pending confirmation, so an order can never include items the host did not see in a preview.
- `/api/suggestions` calls Open-Meteo from the server with only the city-centre coordinates. No user data is sent; failures fall back to time-of-day suggestions.


## Release checks

The demo endpoint generates a unique test account on each visit. Never enter real personal information. Clear unused demo accounts through a retention policy before production use. Only the configured origin and local MCP addresses are trusted. Chat traces redact confirmation IDs. Simulated checkout needs explicit consent for saved-budget overages, and temporary chat caps cannot be overridden by a confirmation flag. Chat parsing recognises common wording, not every possible expression. Profile allergy labels outside the supported catalogue are rejected.
