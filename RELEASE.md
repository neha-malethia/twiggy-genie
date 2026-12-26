# Twiggy Genie • Round 2 handoff

**Local build only.** No repository or live service has been published. The India AI Open dashboard gives a deadline of **27 December 2026 at 11:59 PM IST**. Submission locks the links. The hosted app must work without the developer until **31 January**.

## Local verification on 26 December

Measured on the build of that date, before the later backend audit. Rerun the checks in the README on the final build.

- The updated local build passed 59 tests and 25 synthetic MCP safety scenarios. The Python client exercised all eight required tools, isolation, rejected replay and cancelled a simulated order.
- A local HTTP check accepted the configured example HTTPS hostname and loopback, and rejected an unrelated Host header. This is a configuration test, not a public deployment.
- The browser showed a live Gemini preview for a ₹272 dosa, refused a second portion under a ₹300 cap, and showed the simulated placement after confirmation. Live tracking reached delivery. The trace omitted the confirmation ID.
- The 40-case run scored 37/40 with zero recorded constraint violations. The three-case recheck passed #6 and still failed #20 and #34. See the README for the exact evaluation versions and measurement limits.
- The Docker image, public deployment, real microphone input and external judging environment remain unverified.

## Three-line submission draft

Twiggy Genie lets people search 120 restaurants and 3,000 dishes, edit a cart and track simulated deliveries through chat or an MCP assistant.
The same commerce rules check diet, listed allergens and order limits, then require a fresh preview and explicit confirmation.
The web app streams tool calls and order updates, supports group carts and remembers past favourites.

## Opening demo for the walkthrough

Open `/?trace=1` for an expanded tool trace. On the regular home page the latest action and tool count stay visible. Start a fresh demo and say “make it two” before adding anything. Show the clarification, then order a dish and repeat the edit. Explain that the same command now has a clear target. The app can handle the edit through MCP even if Gemini is throttled. Review the new total and confirm only after the fresh preview.

The 40-intent report predates this fast cart path. The local integration test covers an empty cart, a preview, a quantity edit and approval with the model key disabled.

## Local demonstration

1. Start the app using the README. Open the home page and select **Try demo**. The profile is vegetarian, excludes peanuts and has a ₹500 default budget.
2. Ask “Order a vegetarian dosa under ₹300 without peanuts”. Compare the trace, cart, estimated delivery time and preview total.
3. Ask “Make it two”. If two would exceed ₹300, explain why the limit still applies. Ask for a new preview before approving. Once an order is placed, watch status changes every 15 seconds.
4. In a fresh demo, try “something nice”. Expect one clarifying question before cart changes. For a high-value test, ask for ten servings with a total above ₹2,000. Check that the first yes prompts for a second approval.
5. For group ordering, add one item, share the invitation only in a second local browser session, and add another dish. The earlier preview must no longer work. Never use real contact or payment information.

## Before publishing

- Use a public GitHub repository created after the contest unlocked on 21 December. Verify that the full history excludes secrets and private files. Keep the official dataset, README, architecture diagram, tests and evaluation reports.
- Run one Python 3.13 worker with the supplied Dockerfile or install the pinned dependencies and start with `python -m scripts.serve`. Run from the project root.
- Configure `GEMINI_API_KEY` as a private server secret. The app starts without it, with chat switched off, so check the log for the warning. Set `PUBLIC_ORIGIN` to the exact HTTPS origin without a path. For a native service set `HOST=0.0.0.0` and use the host's `PORT`. Leave `MCP_INTERNAL_URL` unset: the loopback address follows `PORT`, and a leftover loopback value is corrected.
- Provide a writable persistent volume for `TWIGGY_DB` (container default `/data/twiggy.db`). Check filesystem ownership and ensure the host supports streaming responses, long requests and sufficient uptime. Do not rely on a sleeping service for judging.
- Configure TLS and proxy forwarding. Preserve the public Host header and disable buffering for event streams. Restrict access to secrets, monitor model quota, and set abuse limits at the proxy. `/health` checks process liveness and `/healthz` checks the catalogue.
- Verify in a clean browser and run `python -m scripts.check_release --base-url https://your-host.example`. Check the real Gemini flow, group links, mobile layout, microphone permissions, the public repository and the public MCP endpoint. Ensure test accounts and data are isolated. Record live results and replace the local-only status in the README.
- Review the three lines above, read the contest declarations personally and verify each link immediately before submitting.

## Walkthrough preparation

**Why put confirmation in code?** The model can recommend and preview. The server owns the single-use confirmation and binds it to the user and exact cart for five minutes. Cart and profile changes invalidate it. The model cannot call the placement tool through Genie. External clients must obtain user consent before calling it.

**How does Genie decide to ask or act?** An actionable request starts a filtered search. A vague request or an edit with an empty cart calls for one question. The model chooses dishes. The commerce layer validates the actual cart. Profile restrictions persist, and a temporary chat limit survives edits until reset or checkout.

**What failed and what changed?** An early run repeated a malicious restaurant description. Prompt instructions alone failed. The search layer now removes descriptions before they can reach the model. The evaluation scans for injected phrases. See the historical reports in `evals/`.

**What would change at scale?** Replace the single SQLite connection and in-memory sessions with transactional shared storage, expiring session records and shared rate limiting. Preserve atomic confirmation checks. Replace city-centre travel estimates with routing if accurate addresses and consent are available.
