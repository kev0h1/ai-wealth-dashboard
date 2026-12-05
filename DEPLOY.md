# Deployment runbook: Vercel (frontend) + Railway (backend) + Atlas M0

Target architecture:

```
Vercel  ──/api/* rewrite──▶  Railway "web"   (FastAPI, uvicorn, $PORT)
(Next.js frontend)          Railway "worker" (arq: sync + crons)
                            Railway "Redis"  (arq queue)
                                   │
                            MongoDB Atlas M0 (mongodb+srv://)
GitHub Actions (nightly) ──▶ Cloudflare R2   (mongodump backups)
```

The repo is already prepared: backend `Dockerfile` (+ `.dockerignore`), Mongo
pool capped at 20/process (`app/db/collections.py`), Next.js `output` gated for
Vercel, and the `/api/*` → backend rewrite in `frontend/next.config.ts`.

This file is the one-time setup: standing the infrastructure up the first
time. Once it exists, every later production deploy (promoting `main` to
the `release` branch Vercel and Railway actually run) goes through
`docs/ops/RELEASE.md` and `scripts/release.py`, never a manual `git push`
or CLI deploy command; see that runbook for the repeatable procedure.

---

## ⚠️ The one that will ruin your day: read first

`TOKEN_KEY` is the Fernet key that **encrypts every stored bank token**. The
migrated data contains those tokens as encrypted blobs. They decrypt at runtime
**only if the Railway backend's `TOKEN_KEY` env var equals the current key**.

If `TOKEN_KEY` is wrong/absent, the backend regenerates a new one and **every
bank connection becomes permanently undecryptable**, every user must reconnect
every bank. The same "regenerates on each deploy" trap applies to
`SESSION_SECRET`, `TRUELAYER_WEBHOOK_SECRET`, and `VAPID_PRIVATE_KEY`.

**Set all four from the current values before the first deploy.**

Retrieve the current values from this server (copy each directly into Railway,
do not paste them into chat/tickets):

```bash
cat backend/.token_key            # → TOKEN_KEY
cat backend/.session_secret       # → SESSION_SECRET
cat backend/.webhook_secret       # → TRUELAYER_WEBHOOK_SECRET
cat backend/.vapid_private_key     # → VAPID_PRIVATE_KEY (PEM; see note in env table)
grep -v '^#' backend/.env          # → all the API keys / client secrets below
```

---

## Step 1: Atlas M0

1. In the M0 cluster: **Network Access** → allow `0.0.0.0/0` (Railway egress IPs
   aren't static on the hobby plan), M0 access is still gated by the DB user
   credentials, so this is acceptable for M0.
2. **Database Access** → create a user with read/write on the `wealth` DB.
3. Copy the `mongodb+srv://…` connection string → this is `MONGO_URI`.

## Step 2: Migrate the data

A dump of the current DB is at `/root/wealth-migration/wealth-*.gz` (153 KB).
Restore it into M0 (run from this server; `<M0_SRV_URI>` is the string from Step 1):

```bash
mongorestore --uri="<M0_SRV_URI>" --gzip \
  --archive=/root/wealth-migration/wealth-20260718-195635.gz \
  --nsFrom='wealth.*' --nsTo='wealth.*'
```

Verify the counts match (should be ~1,896 transactions, 30 accounts, etc.):

```bash
mongosh "<M0_SRV_URI>" --quiet --eval \
  'db.getSiblingDB("wealth").transactions.countDocuments()'
```

## Step 3: Railway: Redis

Add the **Redis** plugin to the project. Railway exposes it as a reference
variable (e.g. `${{Redis.REDIS_URL}}`), use that for `REDIS_URL` on both
services below.

The API's rate limiter and the mobile login "pending" hand-off store are
both backed by this Redis (`REDIS_URL`), not in-process memory, so they work
correctly across multiple `web` replicas: a rate-limit hit and a mobile poll
can land on different instances and still see the same state. If Redis is
unreachable, the API degrades rather than failing: rate limits fall back to
a per-process count and the pending-login store falls back to a per-process
dict, both with the same limits and TTLs as the Redis-backed path. That
degraded mode is only correct with a single replica, so treat sustained
Redis unavailability as a page, not a shrug. With this in place, E2
(Railway Pro and replicas) can proceed.

## Step 4: Railway: web service

- **New service** → deploy from this GitHub repo.
- **Root directory:** `backend`  · **Builder:** Dockerfile (auto-detected).
- Railway sets `$PORT`; the Dockerfile already binds it. Health check path: `/health`.
- **The image contains `backend/` only** (Dockerfile `COPY app ./app`), so the backend must never read files outside it (H158: `shared/category-icons.json` was absent in production and `GET /categories` returned 500). The backend reads its own copy at `backend/app/data/category-icons.json`; `shared/category-icons.json` stays the source the frontend imports. `backend/tests/test_h158_category_icon_manifest.py` and `npm run check:h158-category-icons` fail if the copies differ, and a missing or invalid manifest aborts start-up of the web (API) service only; the arq worker does not run the check.
- Set the env vars from the **Backend env vars** table below.

## Step 5: Railway: worker service

- **New service** → same repo, **root directory `backend`**, same Dockerfile.
- **Override the start command:**
  `arq app.workers.sync_worker.WorkerSettings`
- Give it the **same env vars** as the web service (it needs Mongo, Redis,
  TOKEN_KEY, TrueLayer creds, OpenRouter, etc.). No `$PORT` needed.
- The 4-hourly reconcile and daily digest are in-process arq crons; the worker
  just needs to stay running. No external scheduler.
- On every start the worker also runs a background pass that recomputes the
  cashflow forecast for any user whose cache doc was written by a different
  engine build (G159, `app/services/derived_caches.py`). The build identity
  is a content hash of the backend's own `.py` files (`app/core/build.py`),
  the same on Railway and on UAT, so a restart without a deploy — for any
  reason, not just an intentional one — genuinely does nothing there
  either; a deploy costs roughly 1.5 s plus one Haiku call per user with a
  stale doc, sequentially, off the API's event loop. (An earlier version of
  this identity preferred `git rev-parse HEAD` on UAT, which moved on every
  board commit whether or not `backend/` changed and was dropped for that
  reason — see the module docstring.)

## Step 6: Vercel: frontend

- Import the repo, **root directory `frontend`**.
- Env var: `BACKEND_URL` = the Railway **web** service public URL
  (e.g. `https://wealth-web-production.up.railway.app`). The `/api/*` rewrite
  proxies to it, so the app stays same-origin (no CORS, cookie-ready).
- Deploy → note the Vercel URL (or attach your domain). This URL is `APP_URL`.

## Step 7: Point APP_URL + OAuth/webhook back

1. Set `APP_URL` on **both** Railway services to the Vercel URL, then redeploy them.
2. **Google Cloud Console** → OAuth client → Authorized redirect URIs → add
   `https://<APP_URL>/api/auth/google/callback` and
   `https://<APP_URL>/api/auth/google/mobile-callback`.
3. **TrueLayer console** → redirect URIs → add
   `https://<APP_URL>/api/auth/truelayer/callback` (this is also
   `TRUELAYER_REDIRECT_URI`). Webhook URI is
   `https://<APP_URL>/api/webhooks/truelayer/<TRUELAYER_WEBHOOK_SECRET>`.

## Step 8: Backups (Cloudflare R2)

- Create an R2 bucket + an API token (Access Key ID / Secret).
- Add these **repo secrets** (Settings → Secrets → Actions):
  `BACKUP_MONGO_URI` (the M0 SRV string), `R2_ACCESS_KEY_ID`,
  `R2_SECRET_ACCESS_KEY`, `R2_ENDPOINT`
  (`https://<account>.r2.cloudflarestorage.com`), `R2_BUCKET`.
- `.github/workflows/backup.yml` runs nightly (03:00 UTC) and on demand
  (Actions → run workflow). It dumps M0 → R2 and prunes >30-day-old archives.

## Step 9: Verify

```bash
curl -s https://<railway-web-url>/health          # {"status":"ok",...}
curl -s https://<APP_URL>/api/health              # same, via the Vercel proxy
```

Then in the app: sign in with Google, open a bank account detail (confirms the
migrated **encrypted tokens decrypt**, the TOKEN_KEY proof), trigger a sync
(confirms the worker + Redis), and check the worker logs show the reconcile cron.

---

## Railway Pro and replicas (E2)

Scaling the worker/web services past a single Railway instance each — the
item's own framing: "Railway Pro and replicas, once D4 is done". D4 is
done (Step 3 above): the rate limiter and the mobile login "pending"
hand-off store both live in Redis (`REDIS_URL`), not in-process memory, so
multiple `web` replicas already see consistent state. That's the blocker
E2 was waiting on; it's clear.

**What's Kevin's to do** (account actions, not code):

1. Upgrade the Railway project to the **Pro** plan (Hobby caps replicas
   and concurrent resources).
2. Turn on **replicas** for the `web` service in Railway's service
   settings (worker stays single-replica — see "why the worker stays
   single-replica" below).
3. Confirm both `web` replicas and the `worker` service still point at
   the **same** `REDIS_URL` and `MONGO_URI` (Railway reference variables
   already guarantee this if unchanged since Step 3/4/5 — nothing to
   re-enter, just worth eyeballing after the plan upgrade).

**Why the worker stays single-replica.** arq's cron jobs (including
`task_reconcile_truelayer`) run on every worker process that boots with
that `WorkerSettings`. Two worker replicas would double-fire the 4-hourly
reconcile (and every other cron), each building its own candidate list and
racing to enqueue the same jobs — the `_job_id` dedupe
(`reconcile:<id>`/`fx_reconcile:<id>`) stops the *sync* jobs from running
twice, but not the redundant Mongo scan/candidate-building work itself.
Scaling sync throughput is `max_jobs` (currently 5, in `WorkerSettings`)
and the spread below, not worker replica count. If reconcile ever needs to
run across multiple worker processes, that needs a leader-election step
first — out of scope for E2.

**What the code already does** (this item's own half, shipped): before E2,
`task_reconcile_truelayer` enqueued every stale connection's sync job in
one burst, every 4 hours. At today's connection counts that's harmless,
but the item's own arithmetic makes the risk concrete once the user base
(and therefore connection count) grows: **10,000 connections fired in one
burst is about 42 syncs a minute** if the worker could somehow process
them all inside one minute — an unknown but real risk against whatever
Finexer's actual (undocumented) rate limit turns out to be. So the burst
is now spread across a window instead:

| Env var | Default | What it controls |
|---|---|---|
| `RECONCILE_SPREAD_MINUTES` | `210` | How much of the window each job's `_defer_by` is allowed to use. Deliberately a little inside the connection's own 3h30 staleness window (`_DEFAULT_REFRESH_WINDOW` in `app/workers/sync_worker.py`), so a connection spread to the very end of one run is still safely re-evaluated as "due" by the next 4-hourly tick. |
| `RECONCILE_MAX_PER_MINUTE` | `40` | The Finexer-safe ceiling — 10,000 / 240 minutes ≈ 42/min; 40 leaves headroom. |
| `RECONCILE_MIN_GAP_SECONDS` | `2` | Floor on the gap between any two jobs, independent of the per-minute ceiling (matters if the ceiling above is ever raised a lot). |

The math to re-run if the connection count keeps growing: at the default
40/min ceiling, 10,000 connections takes 10,000 / 40 = **250 minutes** to
fully spread — already past the 210-minute default window. That's the
overflow path: nothing is dropped (every job still gets enqueued, just
later than the window), but `task_reconcile_truelayer`'s summary logs a
WARNING with the overflow count, and it's a sign either
`RECONCILE_MAX_PER_MINUTE` needs raising (once Finexer confirms a higher
real limit) or the cron's own 4-hourly interval needs widening so the
window has more room. `GET /admin/sync-stats` (bot or owner, same gate as
`/admin/llm-usage`) surfaces the last reconcile's summary (including
`overflow`) and the observed distribution of Finexer requests per sync
across all consents, so this can be watched rather than guessed at.

Finexer's own documented rate limit is unknown as of this writing — there's
nothing about it in their API docs available to this codebase. The 40/min
default is derived entirely from the item's own back-of-envelope sum, not
a number Finexer confirmed. `app/services/finexer_sync.py` now also
retries a real HTTP 429 (honouring `Retry-After`, capped at 30s, up to 3
retries before giving up on that one consent) and records
`last_sync_requests`/`last_sync_429s` on every consent it syncs, so the
first real 429 — or the `/admin/sync-stats` distribution creeping up — is
the signal to tighten `RECONCILE_MAX_PER_MINUTE` down from 40, not a
guess.

## MCP connector

F3 (2026-09-08): `/mcp` is a read-only Streamable HTTP MCP endpoint exposing
Penny's own read tools (never the propose/write tools) to a user's own AI
assistant. Included in the Connect and Max tiers only. See
`PENNY_TOOLS.md`'s "Not-MCP decision" section for the tool/scope/masking
rules and `app/routers/mcp.py` for the implementation.

F2 (2026-09-08): the OAuth 2.1 authorisation server shipped:
`app/routers/oauth.py`. `/mcp` now discovers OAuth automatically via RFC
9728 (`GET /.well-known/oauth-protected-resource`), so connecting Claude's
or ChatGPT's custom connector is just:

1. Add a custom connector pointing at `https://api.wealth.auriqltd.co.uk/mcp`
   (UAT: use the UAT host instead).
2. The client discovers `/.well-known/oauth-authorization-server`, registers
   itself dynamically (RFC 7591, no manual client setup), and opens the
   sign-in/consent flow in a browser: sign in with Google (or Apple), see
   the three scopes in plain language, approve. No pasting a token by hand.
3. `search_transactions` and every `propose_*` tool are still not offered
   at all; the 18 read tools that are offered never return raw transaction
   rows (see `app/services/mcp_mask.py`), only aggregates, verdicts and
   figures, and now the token itself is scoped to only what the user
   approved (`accounts:read` / `plans:read` / `insights:read`).

Tokens: access tokens last 1 hour, refresh tokens 30 days with rotation
(the old refresh token is revoked the instant a new one is issued); PKCE
(S256) is mandatory since every connector is a public client (no client
secret is ever issued, `token_endpoint_auth_method: "none"`). Revoke a
connection with `POST /auth/oauth/revoke` (RFC 7009) or, once F4 ships, from
Settings' "Connected assistants" list (`GET /oauth/connections`,
`DELETE /oauth/connections/{client_id}`, both session-authenticated today).

**Allowance and audit:** the connector shares the tier's own monthly call
allowance (`TIER_LIMITS[...]["mcp_tool_calls_per_month"]`: 2,000 on Connect,
5,000 on Max, 0 (not included) below that). Every `tools/call` writes one
audit doc to `mcp_calls_col` (tool, client, ok, timestamp, latency, count of
keys masked, never the values); a user can read their own rows back via
`GET /mcp/audit?month=` (F4's "Connected assistants" settings surface,
`components/ConnectedAssistantsCard.tsx`, renders it). F9 (2026-09-08)
surfaces the allowance itself on that same card ("N of 2,000 calls this
month, resets 1 Oct") from `app.core.subscription.mcp_allowance`, and adds
one MCP call pack (`MCP_CALL_PACKS`, 1,000 calls for £2.99, same 90-day
pack mechanics as the Penny top-up packs above, shared implementation via
`_settle_packs`). There is no purchase flow yet (billing is item B5);
until then the only way to grant a pack is `POST /subscription/admin/topup`
with `{"kind": "mcp", "pack_id": "mcp_1000"}` (bot-only, same auth as the
existing Penny grant path, `kind` defaults to `"penny"` when omitted).

**Rate limits (F7, 2026-09-08):** the connector used to key its rate limit
by IP, but Claude's and ChatGPT's connectors call from shared egress ranges,
so every user of the same assistant would have shared one bucket. `/mcp` is
authenticated on every call, so the old per-IP rule in `app/core/ratelimit.py`
is gone; instead `app/routers/mcp.py` applies two limits per *principal*
(OAuth `client_id` and uid together, F31; `/mcp` takes OAuth access tokens only since F37), after `resolve_mcp_principal` runs and before the tool
allowance check:

- **Burst**: `MCP_BURST_PER_MINUTE` (default 60) `tools/call`s per minute.
- **Daily soft cap**: `MCP_DAILY_SOFT_CAP` (default 500) `tools/call`s per
  calendar day (UTC), a coarser backstop so a runaway agent loop can't burn
  a whole month's allowance in an hour even while staying under the burst
  limit. Stored as a `mcp:day:<key>:<YYYY-MM-DD>` Redis counter with a 48h
  TTL (in-process fallback if Redis is down).
- `initialize`/`ping`/`tools/list` are cheap and not billed against either
  limit above, but still get their own generous per-principal ceiling,
  `MCP_CHEAP_METHOD_PER_MINUTE` (default 240), so a broken client's
  reconnect loop can't hammer them unbounded.

Either of the first two tripping returns HTTP 429 with a `Retry-After`
header (seconds to the next minute for burst, seconds to midnight UTC for
the daily cap) and a JSON-RPC error body (code `-32003`, `data.kind` is
`"burst"` or `"daily"`). A rate-limited call writes no audit doc and is
never counted against the monthly allowance. The old `/auth/oauth/register`
per-IP rule (unauthenticated by design, that's the point of dynamic client
registration) is unchanged, and `/auth/oauth/token` / `/auth/oauth/authorize`
now have their own explicit per-IP entries too (30/minute, same as the
generic `/auth/` rule they used to fall through to).

### MCP client allowlist (F24)

Dynamic client registration is no longer open. `POST /auth/oauth/register` only accepts a client whose redirect URIs ALL appear, exactly, in one entry of `backend/app/data/mcp_client_allowlist.json` (override the path with `MCP_CLIENT_ALLOWLIST_FILE`). The same check runs again at authorize, consent decision, code exchange, refresh and on every `/mcp` call, so removing an entry also cuts off clients registered earlier and their live tokens (their stored rows stay, but nothing is minted or accepted). The consent screen gets the verified name from the entry and the host from the matched redirect URI; the self-reported `client_name` is stored as `reported_client_name` for audit only. A missing, unreadable or malformed file, or an entry without a complete review record, is ignored (fail closed). The file lists exactly two assistants, chosen by Kevin on 2026-11-26: Claude (`https://claude.ai/api/mcp/auth_callback`) and ChatGPT (`https://chatgpt.com/connector_platform_oauth_redirect`); every other client, including the loopback local tools (OpenClaw, Codex) and Executor, is refused. ChatGPT only uses that stable redirect URI when authorization responses carry `iss` (RFC 9207) and the metadata sets `authorization_response_iss_parameter_supported`, so both are in place; its per-connector fallback `https://chatgpt.com/connector/oauth/{callback_id}` is deliberately not allowed. Perplexity is not listed: it publishes no redirect URI. Since F37 (2026-12-01) `/mcp` takes only these OAuth access tokens: a user's session bearer, and any demo, bot or docs token, gets a bare 401. For direct access during support or testing use the owner-only inspection (H164), not `/mcp`.

Adding an assistant (a pull request, never a runtime edit):

1. Review the provider's retention, training and international processing terms for data sent to it by a connector, and record the outcome.
2. Take the redirect URIs from the provider's own published documentation (exact https URIs, no wildcards, no loopback), not from an observed registration.
3. Add an entry: `id`, `name` (shown to customers), `redirect_uris`, and `review` with `reviewed_on`, `reviewed_by`, `terms_url` (and `notes`).
4. Get a second person to approve the pull request, then deploy. Removing an entry is the same file edit and takes effect on the next request.

Rollout: clients registered before F24 that are not listed (for example local tools such as OpenClaw, Codex or Executor on UAT) stop working until they are added with a reviewed entry, by design.

### MCP connector flag

A17 (2026-09-08): everything above is built, but not part of the Finexer
compliance answers yet (they say "planned", not live), so it must ship
absent from production, not merely unauthenticated. Two env vars gate it
and must be turned on together, or both left off:

| Var | UAT (this VPS) | Production (Railway / Vercel) |
|-----|-----------------|--------------------------------|
| `MCP_CONNECTOR_ENABLED` (backend `.env`, `app/core/config.py`) | `true` | unset |
| `NEXT_PUBLIC_MCP_CONNECTOR` (frontend `.env.local`, `lib/featureFlags.ts`) | `on` | unset |

With `MCP_CONNECTOR_ENABLED` unset (default false), `app/main.py` never
registers `app/routers/oauth.py` or `app/routers/mcp.py` at all, so no
`/mcp`, `/auth/oauth/*` or `/.well-known/oauth-*` routes exist, and
`app/core/auth.py`'s `/mcp`-specific `WWW-Authenticate` discovery header and
its `sorted_at_` bearer pass-through are both no-ops. With
`NEXT_PUBLIC_MCP_CONNECTOR` unset, Settings never renders "Connected
assistants" (or fetches connections/audit), `/oauth/consent` shows a calm
"not available yet" screen instead of running the consent flow, and the
Privacy/Terms "AI assistants" sections are stripped out of the rendered
legal pages (`lib/legalContent.ts`'s `stripMcpSections`, driven by the
`<!-- mcp-connector:start/end -->` markers in `content/privacy.md` and
`content/terms.md`). See `tests/test_mcp_connector_flag.py` for the
route-table and middleware assertions. (The connected-assistants and consent design previews that once rendered
regardless of the flag were deleted under H113.)

**Before the connector actually launches on production:** turn both vars on
in Railway and Vercel, then regenerate the legal PDFs with the flag on:
`MCP_CONNECTOR=on bash frontend/scripts/export-legal-pdfs.sh` (run it in a
worktree, never the shared tree; it builds, prints `/terms` and `/privacy` with
headless Chrome, rewrites `frontend/public/TERMS.pdf`, `PRIVACY.pdf`, the root
`TERMS.pdf`/`PRIVACY.pdf`/`SECURITY.pdf` and `frontend/public/legal-pdf-manifest.json`,
and cleans up `.next`, `out` and any stray `ai-wealth-dashboard/` dir). The
default run (flag unset) matches today's production. `npm run
check:legal-pdfs-fresh` fails when a legal markdown source changed after its PDF
was exported, or a PDF carries the pre-A109 90-day wording (A142). The root
`TERMS.pdf`/`PRIVACY.pdf`/`SECURITY.pdf` are the unstripped full-text copies
(connector sections included), while the public ones match production with the
connector off.

**Mobile builds (F17, 2026-09-10):** `frontend/.env.local` never reaches a
mobile bundle (Android APK or Codemagic TestFlight build) at all, so until
F17 `NEXT_PUBLIC_MCP_CONNECTOR` could never be "on" in one even when the
build targeted the UAT API. `frontend/scripts/build-mobile.sh` now derives
it itself, same UAT/prod split and same precedent as the
`NEXT_PUBLIC_TRUELAYER_PICKER` block right above it in that script: "on" by
default (day-to-day Android APKs and the `ios-capacitor` TestFlight
workflow), explicitly `off` when the build targets prod (`MOBILE_TARGET=prod`,
set by the `ios-capacitor-prod` Codemagic workflow, or `MOBILE_API_BASE`
pointing at a production API base). `codemagic.yaml`'s `ios-capacitor`
workflow also sets `NEXT_PUBLIC_MCP_CONNECTOR: "on"` explicitly in its own
`environment.vars`, belt and braces alongside the script's own derivation;
`ios-capacitor-prod` sets neither this nor `NEXT_PUBLIC_MCP_URL`, ever.

### MCP connector URL

F8 (2026-09-08): the connector's own public URL is a separate setting from
`API_PUBLIC_URL`, so it can be pointed at a dedicated hostname (e.g.
`https://mcp.wealth.auriqltd.co.uk/mcp`) without moving the API's own
domain, once that host is DNS-provisioned — that's a Kevin task, alongside
`API_PUBLIC_URL`'s own missing DNS record (see backlog A18: production is
currently only reachable via the Vercel `/api` rewrite, `api.wealth.auriqltd.co.uk`
has no DNS record at all yet). This backend answers on any hostname routed
to it, so pointing the connector at a new host needs no code change, only
the env var below plus the DNS/reverse-proxy record.

| Var | Default | Purpose |
|-----|---------|---------|
| `MCP_PUBLIC_URL` (backend `.env`, `app/core/config.py`) | `${API_PUBLIC_URL}/mcp` | the connector's full URL: `resource` in the RFC 9728 protected-resource metadata. `authorization_servers` (and every OAuth endpoint, authorize/token/register/revoke) stays on `API_PUBLIC_URL`; only `resource` moves. |
| `NEXT_PUBLIC_MCP_URL` (frontend `.env.local`, `lib/featureFlags.ts`) | `https://api.wealth.auriqltd.co.uk/mcp` | copy only, the address Settings' "Connected assistants" empty state (`components/ConnectedAssistantsCard.tsx`) tells a user to point Claude/ChatGPT at. Must be kept in sync with the backend's `MCP_PUBLIC_URL` by hand; the frontend never calls `/mcp` itself. |

Until the dedicated hostname exists, set **UAT**'s `frontend/.env.local` to
`NEXT_PUBLIC_MCP_URL=https://uat.wealth.auriqltd.co.uk/api/mcp` (UAT's
nginx only exposes one public host, `uat.wealth.auriqltd.co.uk`, proxying
`/api/` to the backend on `:8000`, there is no separate UAT API
subdomain), and leave the backend's `MCP_PUBLIC_URL` matching (same value,
in `backend/.env`) so the metadata `resource` a connector discovers agrees
with the URL the card tells the user to add. Leave both unset in
production until A18 gives `api.wealth.auriqltd.co.uk` (or a dedicated
`mcp.` host) a real DNS record.

Mobile builds get the same UAT value the same way as
`NEXT_PUBLIC_MCP_CONNECTOR` above (F17, 2026-09-10): `build-mobile.sh` sets
`NEXT_PUBLIC_MCP_URL=https://uat.wealth.auriqltd.co.uk/api/mcp` itself for
non-prod targets (unset, falling back to the compiled-in prod default, for
prod targets — harmless since the connector flag is off there too), and
`codemagic.yaml`'s `ios-capacitor` workflow sets it explicitly as well;
`ios-capacitor-prod` never sets it.

**WWW-Authenticate header (F11, 2026-09-08):** the `WWW-Authenticate`
header an unauthenticated `/mcp` 401 carries (`app/core/auth.py`'s
`MCP_WWW_AUTHENTICATE`, RFC 9728) is built from `API_PUBLIC_URL`, not
`MCP_PUBLIC_URL`, and it preserves that value's path (for example
`.../api/.well-known/oauth-protected-resource`, not just the bare origin).
This is required precisely so discovery still works behind a reverse proxy
that only exposes `/.well-known/*` under a path prefix like `/api` (nginx
on UAT, Vercel's `/api` rewrite in production once A18 lands): a header
built from the bare origin would 404 against such a proxy, since it never
routes `/.well-known/*` at the site root.

`API_PUBLIC_URL` and `MCP_PUBLIC_URL` are both required on UAT for this
reason, see `docs/ops/ENV.md`.

For full RFC 9728 compliance, an MCP client is technically entitled to try
unauthenticated discovery at the resource's own root (`/.well-known/...`
with no `/api` prefix at all), not just under `/api`. Claude's connector
already works today hitting `/api/.well-known/...` directly, so this is
optional spec-polish, not required for the fix in this section. If Kevin
wants that root-level path to also resolve, the following nginx snippet
(applied on the actual nginx host, outside this repo, not part of any
deploy script here) proxies the root-level well-known paths through to the
backend's existing `/api`-prefixed handlers:

```
location = /.well-known/oauth-authorization-server/api { proxy_pass http://127.0.0.1:8000/.well-known/oauth-authorization-server; }
location = /.well-known/oauth-protected-resource/api/mcp { proxy_pass http://127.0.0.1:8000/.well-known/oauth-protected-resource; }
location = /.well-known/oauth-protected-resource { proxy_pass http://127.0.0.1:8000/.well-known/oauth-protected-resource; }
```

### MCP-only service mode

F10 (2026-09-08): the same backend image (`backend/Dockerfile`, unchanged)
can run as a second service that mounts ONLY the connector (`app/routers/
mcp.py` and `app/routers/oauth.py`, which between them also cover the
`/.well-known/oauth-*` discovery paths) plus `/health` — none of the app API
(`/accounts`, `/profile`, `/can-i`, everything else `app/main.py`'s
`_routers()` normally builds). This exists so a second Railway service on a
dedicated `mcp` hostname can isolate assistant traffic (Claude/ChatGPT
connector calls) from the main app API once the first Connect customer or
any meaningful load arrives, without a second image, a second codebase, or
a second deploy pipeline — it's the same container, one env var different.
**Not deployed anywhere yet** as of this writing; this section documents
how the second service would be configured when it is.

Set `MCP_ONLY=true` (`app/core/config.py`'s `_parse_flag`, same truthy set
as `MCP_CONNECTOR_ENABLED`: `1`/`true`/`on`, case-insensitive) on that
service only, never on the main `ai-wealth-dashboard` or `worker` services.
`MCP_ONLY=true` implies the connector itself must be on: if
`MCP_CONNECTOR_ENABLED` isn't also explicitly truthy there, `config.py`
logs a startup warning and treats it as enabled anyway (a connector-only
service with the connector disabled would boot with almost no routes at
all, so this fails soft, not fast — see `app/core/config.py`'s comment by
`MCP_ONLY`). In practice set both on the new service:

| Var | Second (`mcp`) service | Main `ai-wealth-dashboard` / `worker` services |
|-----|--------------------------|--------------------------------------------------|
| `MCP_ONLY` | `true` | unset (or `false`) |
| `MCP_CONNECTOR_ENABLED` | `true` | per the "MCP connector flag" table above (unset in production until launch) |
| `MCP_PUBLIC_URL` | the service's own public URL, e.g. `https://mcp.wealth.auriqltd.co.uk/mcp` (F8, see "MCP connector URL" above; needs its own DNS record, same open item as `API_PUBLIC_URL`/A18) | unchanged |
| `MONGO_URI`, `REDIS_URL` | same values as the main services — one Mongo, one Redis, shared | unchanged |
| every other backend var (`APP_URL`, `TOKEN_KEY`, `GOOGLE_CLIENT_ID`/`_SECRET`, etc.) | same values as the main services, the connector's OAuth flow and session/bearer auth need them too | unchanged |

What an `MCP_ONLY` instance skips at startup: the one-time migrations and
cache seeds in `app/main.py`'s `_migrate` handler (user_id backfill,
category-kind migration, subscription seeding, stale-connection/Yapily
cleanup, cashflow cache warm-up, penny top-up pack migration) — the main
app service already runs these on every boot against the same shared
Mongo, so an MCP-only instance skipping them is not a missed migration.
Index creation (`_create_indexes`) still runs unconditionally: it's
idempotent, cheap, and the connector reads the same collections the
indexes cover. `GET /health` on an `MCP_ONLY` instance reports
`{"status": "ok", "mode": "mcp-only"}` (no `truelayer_configured` /
`finexer_configured` fields, since those only mean something for the app
API) — useful for telling the two services apart from a health check alone.
See `backend/tests/test_mcp_only_mode.py` for the route-table, `/health`,
and startup-skip assertions, extending `tests/test_mcp_connector_flag.py`'s
A17 coverage.

---

## Backend env vars (Railway: web AND worker)

`docs/ops/ENV.md` is the canonical, exhaustive list of every backend
variable name (with the expected presence per environment); the table
below is the deploy-time quick reference, run `backend/.venv/bin/python
scripts/env_drift.py` to check the two against what Railway actually has.

| Var | Source | Notes |
|-----|--------|-------|
| `MONGO_URI` | Atlas M0 SRV string | Step 1 |
| `REDIS_URL` | Railway Redis reference | `${{Redis.REDIS_URL}}` |
| `TOKEN_KEY` | `cat backend/.token_key` | 🔴 must match, see top |
| `SESSION_SECRET` | `cat backend/.session_secret` | 🔴 or everyone re-logs-in |
| `TRUELAYER_WEBHOOK_SECRET` | `cat backend/.webhook_secret` | 🔴 in the webhook URL |
| `VAPID_PRIVATE_KEY` | `cat backend/.vapid_private_key` | PEM. Paste multiline, or replace newlines with `\n` (config.py un-escapes `\n`) |
| `VAPID_SUBJECT` | `mailto:you@domain` | |
| `APP_URL` | Vercel URL | Step 6/7 |
| `TRUELAYER_REDIRECT_URI` | `https://<APP_URL>/api/auth/truelayer/callback` | |
| `TRUELAYER_CLIENT_ID` / `_SECRET` | from `backend/.env` | |
| `GOOGLE_CLIENT_ID` / `_SECRET` | from `backend/.env` | |
| `OPENROUTER_API_KEY` | from `backend/.env` | Penny + categorisation |
| `TAVILY_API_KEY` | from `backend/.env` | savings insights |
| `LOGODEV_TOKEN` | from `backend/.env` | merchant logos |
| `PRIMARY_EMAIL` | optional, defaults to the owner's address | the account owner, always allowed in; the sign-up allow list itself lives in Mongo (A174, `ALLOWED_EMAILS` is removed), see "Sign-up mode" below |
| `OPEN_SIGNUP` | unset (defaults false) | see "Sign-up mode" below |
| `FUEL_FINDER_CLIENT_ID` / `_SECRET` | from `backend/.env` | fuel prices |
| `YAPILY_*` | from `backend/.env` | only if using the dormant Yapily provider |
| `SENTRY_DSN` | optional | error monitoring |
| `API_PUBLIC_URL` | optional, defaults to `https://api.wealth.auriqltd.co.uk` | the API's own domain, reached directly by Capacitor mobile builds (`build:mobile:prod`); added to CORS alongside `APP_URL` |
| `STRIPE_SECRET_KEY` | Stripe dashboard, test mode first | B5 billing, unset today, see "Stripe setup checklist" below |
| `STRIPE_WEBHOOK_SECRET` | Stripe dashboard, issued once the endpoint is registered | B5, unset today |
| `STRIPE_PRICE_IDS` | Stripe dashboard, `key=price_id,...` | B5, unset today |

**Do NOT set** `PORT` (Railway injects it). Do not set the secret *file* paths,
env vars take precedence and the files are excluded from the image.

### Sign-up mode

`OPEN_SIGNUP` controls whether new accounts can be created at all. Default
`false` (unset) keeps registration restricted to the owner plus the
in-app allow list (see below), unchanged behaviour, the safe default until
public launch. Set `true` to let any
verified Google or Apple identity create an account. Either way, sign-in
resolves through one identity path (`app/core/identity.py`): a verified
email's first-seen spelling is remembered (Gmail dot-insensitive) so later
sign-ins with a different dot spelling land on the same account, and an
Apple Hide My Email relay sign-in auto-links to the account it created so a
later explicit link (Settings → linked identities) can claim/re-point it.
New accounts and auto-links created this way are recorded as alias/link
documents in the `linked_identities` Mongo collection, same collection
Phase 1's explicit Apple linking already used.

The sign-up allow list lives only in the `allowed_signups` Mongo collection
(A174; the old `ALLOWED_EMAILS` env var is no longer read). The `/ops/go-live`
page's Allowlist section (bot-or-owner-only `GET`/`POST`/`DELETE
/admin/allowlist`, `app/routers/admin_allowlist.py`) adds and revokes
addresses, consulted by `app/core/allowlist.py` on every sign-in with
Gmail dot-insensitive matching. The owner (`PRIMARY_EMAIL`) is always
allowed in and cannot be revoked. One-off import of the old env list: `backend/scripts/migrate_allowed_emails.py`.
Order: (0) if the first `ALLOWED_EMAILS` entry differs from the `PRIMARY_EMAIL` default, set `PRIMARY_EMAIL` on Railway (both services); (1) run the migration against the target BEFORE releasing (needs only its `MONGO_URI`/`MONGO_DB` and the old variable exported; dry run, then `--apply`); (2) release; (3) verify on `/ops/go-live`; (4) delete `ALLOWED_EMAILS` on Railway, Vercel and UAT `.env`. Same order for UAT. See `docs/ops/ENV.md`.

### Stripe setup checklist

B5: billing is built end to end (checkout, customer portal, webhook
receiver, the "Your plan" Settings card and the previously "Available
soon" rows) but ships everywhere with `STRIPE_SECRET_KEY` unset, so
`BILLING_ENABLED` (`app/core/config.py`) evaluates false and nothing above
is reachable yet, no Stripe account exists as of this writing (Kevin,
2026-09-09). This is the checklist for the day one does:

1. Create the Stripe account, **stay in test mode** for the whole first
   pass (test mode has its own separate keys and price ids from live mode
   — nothing here is a "go live" step by itself).
2. **Steps 2 to 4 (creating the products/prices and assembling
   `STRIPE_PRICE_IDS`) are done by `scripts/stripe_bootstrap.py` (B25),
   not by hand in the dashboard.** It reads `TIER_BILLING_PRICES_GBP`,
   `SUBSCRIPTION_PERIODS_ENABLED`, `SUBSCRIPTION_BILLING_PERIODS`,
   `PENNY_TOPUP_PACKS` and `MCP_CALL_PACKS` straight from
   `backend/app/core/subscription.py` (so it can never drift from the
   price table below, and only ever creates a Price for a period that is
   actually enabled — `SUBSCRIPTION_PERIODS_ENABLED` dropped
   `three_months` 2026-09-12, see that tuple's own comment), is idempotent
   (a second run creates nothing; a changed price in the table gets a
   replacement Stripe price with the corrected amount and the stale one
   archived, printed loudly), and refuses to run against anything but a
   `sk_test_...` key. Preview the plan with no Stripe calls at all via:

   ```bash
   STRIPE_SECRET_KEY=sk_test_dummy backend/.venv/bin/python scripts/stripe_bootstrap.py --dry-run
   ```

   then run it for real once the test-mode secret key from step 5 below
   is exported as `STRIPE_SECRET_KEY`:

   ```bash
   STRIPE_SECRET_KEY=sk_test_... backend/.venv/bin/python scripts/stripe_bootstrap.py
   ```

   It prints a ready-to-paste `STRIPE_PRICE_IDS=key=price_id,...` line
   covering all 16 required keys at the end — paste that straight into
   the `STRIPE_PRICE_IDS` env var (step 4 below is then already done).

   Every price it creates is marked `tax_behavior="inclusive"`
   (`docs/pricing/tiering-unit-economics-mcp-2026-09.md` treats the
   advertised amounts as VAT-inclusive throughout, and this has to be set
   at creation since Stripe prices are immutable afterwards). This only
   controls how Stripe reads the amount already on the price — it does
   **not** enable Stripe Tax or register for VAT. Whether to turn on
   Stripe Tax, and any VAT registration, stays Kevin's own account-level
   decision, made separately from this script.

   The manual fallback, if the dashboard is ever needed directly (the
   script above is the normal path): in the Stripe dashboard, create one
   **Product** per paid tier (Lite, Standard, Connect, Max; Statements is
   free and never needs a Stripe price). Give each product three
   recurring Prices: monthly, every 6 months and yearly (three_months was
   dropped 2026-09-12, see
   `app.core.subscription.SUBSCRIPTION_PERIODS_ENABLED`'s own comment for
   why — no Product needs a three-month Price). Match
   `TIER_BILLING_PRICES_GBP` in `backend/app/core/subscription.py`
   exactly. Until Kevin agrees longer-term discounts, those totals are the
   monthly price multiplied by the term. The 14-day introductory offer
   uses the same yearly Price with a server-set Stripe trial, not a
   fourth Price.
3. Manual fallback for the pack products (the script above does this
   too): create one Product with three one-off **Prices** for the Penny
   top-up packs (`PENNY_TOPUP_PACKS`: small 20 messages/£0.99, medium 100
   messages/£2.99, large 200 messages/£4.99), and one Product with one
   one-off Price for the MCP call pack (`MCP_CALL_PACKS`: mcp_1000, 1000
   calls/£2.99).
4. Manual fallback for wiring up the env var (the script above prints
   this line for you): copy each Price's id (`price_...`) into
   `STRIPE_PRICE_IDS` as `key=price_id` pairs, comma-separated. Monthly
   uses the bare tier key, for example `lite`; longer terms use
   `lite_six_months` and `lite_annual`, repeated for Standard, Connect and
   Max. Packs remain `penny_small`, `penny_medium`, `penny_large` and
   `mcp_1000`. All 16 keys are required; `BILLING_ENABLED` stays false if
   even one is missing (fail closed, see `docs/ops/ENV.md`'s
   `STRIPE_PRICE_IDS` row).
5. Copy the test-mode **Secret key** (`sk_test_...`) into
   `STRIPE_SECRET_KEY` (the same env var `scripts/stripe_bootstrap.py`
   reads in step 2 above — it is never passed as a command-line argument,
   so it never lands in shell history).
6. Register a webhook endpoint pointing at
   `<APP_URL or API_PUBLIC_URL>/webhooks/stripe` (same public-path
   convention as the TrueLayer/Finexer receivers — no path secret needed,
   the signature check is what authenticates Stripe), either in the
   Stripe dashboard or via the API (`stripe.WebhookEndpoint.create`,
   checking `stripe.WebhookEndpoint.list()` first since Stripe only
   returns the signing secret at creation time — a second create against
   the same URL makes a duplicate endpoint rather than recovering it).
   UAT's endpoint (`https://uat.wealth.auriqltd.co.uk/api/webhooks/stripe`)
   was created this way on 2026-09-13 (B25): id `we_1UFGYIJiJ5QYCFZ8m40XX92X`.
   Enable these events: `checkout.session.completed`,
   `customer.subscription.created`, `customer.subscription.updated`,
   `customer.subscription.deleted`, `invoice.payment_failed`. Copy the
   endpoint's **Signing secret** (`whsec_...`) into
   `STRIPE_WEBHOOK_SECRET`.
7. Configure Stripe's customer portal to allow switching between every
   paid product and all three recurring Prices (three_months was dropped
   2026-09-12, see step 2 above), cancellation and payment-method
   updates. Existing subscribers always use the portal for changes;
   Checkout is server-blocked from creating a second active subscription.
8. Redeploy (or restart, on UAT) with the three env vars set.
   `GET /subscription`'s `billing_live` (and `GET /billing/status`) flips
   true, and the frontend swaps every "Available soon" row for a real
   button. Test the whole loop with Stripe's test card numbers before
   touching anything live-mode.
9. App Store and Play subscription products are a deliberately separate
   pass (they need the store listings, A9/C5) — the seam for them is
   `POST /billing/checkout`'s `kind`/`target` contract and
   `app.services.billing.grant_pack`/the `subscriptions_col` shape, which
   a native purchase-receipt verifier can write to the same collections
   without touching the Stripe-specific code path.

## Frontend env vars (Vercel)

`docs/ops/ENV.md` is the canonical, exhaustive list of every frontend
variable name, including all the `NEXT_PUBLIC_*` flags below; the table
here is the deploy-time quick reference.

| Var | Value |
|-----|-------|
| `BACKEND_URL` | Railway **web** public URL (no trailing slash) |

Leave `NEXT_PUBLIC_API_URL` unset, it defaults to `/api`, which the rewrite proxies.

### Web product flag

`NEXT_PUBLIC_WEB_PRODUCT=off` turns the deployed web build into an
app-download page: every product route renders "Sorted is an app" with
store badges instead of the real dashboard, for any visitor who isn't
signed in as the owner (`PRIMARY_EMAIL`, see `backend/app/core/config.py`).
The owner can still sign in and use the full product on the web, at the
unlinked path `/owner` (`OWNER_SIGNIN_PATH` in `frontend/lib/ownerSignIn.ts`, A206);
the app-only page does not link to it, and the route is `noindex`.

Set this on the **Vercel production project** only (it is set to `off` there as of H164, owner-only web app A10; it is a build-time flag, so it takes effect at the next production release). Leave it unset on UAT
(this VPS) so the whole team keeps testing the real app there, and never set
it for a mobile build; `frontend/scripts/build-mobile.sh` already forces
`NEXT_PUBLIC_WEB_PRODUCT=on` on its own `next build`, so a Capacitor export
can never ship locked regardless of what's in the environment that invokes
it.

`/terms`, `/privacy`, the design previews (`/design/*`), and the
OAuth/webhook return routes (`app/auth/*/callback/route.ts`) stay reachable
either way, they don't go through the product gate at all.

Optional companion vars, read by `components/StoreBadges.tsx`
(`frontend/lib/webProduct.ts`): `NEXT_PUBLIC_APP_STORE_URL` and
`NEXT_PUBLIC_PLAY_STORE_URL`. Leave unset until the store listings exist;
the badge renders a "coming soon" placeholder instead of a dead link.

### TrueLayer picker flag

`NEXT_PUBLIC_TRUELAYER_PICKER=on` (read in `frontend/next.config.ts`) shows
the legacy "Add Bank via TrueLayer" entry in the Accounts "Add" menu,
alongside the primary "Add Bank" (Finexer) entry. Set it on the **UAT
frontend service** (this VPS's `wealth-frontend` systemd unit) so the old
flow stays reachable for testing. Leave it unset on the **Vercel production
project**, where "Add Bank" (Finexer) is the only connect path.

A67 (2026-09-21) changed what "unset" does, on both sides:

- **Frontend.** The flag used to be a `TRUELAYER_PICKER` boolean in
  `frontend/lib/featureFlags.ts` that components branched on. That hid the
  entry without removing it: a production build still contained the menu
  item, the label "Add Bank via TrueLayer", the "Powered by TrueLayer"
  subtitle and the `/auth/truelayer/*` endpoint paths, gated only by a `&&`
  (measured, not assumed, against a real `next build`). `next.config.ts`
  now reads the flag at config-load time and inlines
  `NEXT_PUBLIC_LEGACY_BANK_ID` / `NEXT_PUBLIC_LEGACY_BANK_NAME` as empty
  strings when it is off; `frontend/lib/legacyBankProvider.ts` derives the
  identifier, labels and URL paths from those, so with the flag unset none
  of those strings exist in the bundle at all. Nothing about how you SET
  the flag changed, including in `build-mobile.sh` and `codemagic.yaml`.
- **Backend.** `app/main.py` mounts `truelayer.router` and
  `webhooks.truelayer_router` only when `app.core.config.TRUELAYER_ENABLED`
  is true, which is derived from `APP_URL`'s host (UAT and localhost, never
  the production host) rather than from a flag of its own — deliberately,
  so there is no switch that could turn TrueLayer on in production. Finexer
  and its webhook are mounted unconditionally.
- **Release gate.** `scripts/release.py check` fails RED if any of
  `TRUELAYER_CLIENT_ID`, `TRUELAYER_CLIENT_SECRET`, `TRUELAYER_REDIRECT_URI`
  or `TRUELAYER_WEBHOOK_SECRET` is still set on either Railway production
  service, or if `NEXT_PUBLIC_TRUELAYER_PICKER` is set on Vercel production.
  It is RED today: those four are still on Railway, and clearing them is
  Kevin's own step. See docs/ops/ENV.md's "Known drift".

Mobile builds derive it automatically in `frontend/scripts/build-mobile.sh`:
"on" by default (day-to-day Android APKs and the `ios-capacitor` TestFlight
workflow), explicitly `off` when the build targets prod (`MOBILE_TARGET=prod`,
set by the `ios-capacitor-prod` Codemagic workflow, or `npm run
build:mobile:prod`'s `MOBILE_API_BASE`). No `codemagic.yaml` changes were
needed for this. The script's scratch-dir rsync also excludes `.env.local`,
so a prod mobile build built on this VPS can't pick up the UAT frontend's
gitignored `.env.local` (which carries `NEXT_PUBLIC_TRUELAYER_PICKER=on`)
either.

`build-mobile.sh` also refuses to run at all unless its own resolved
directory contains `package.json`, `next.config.ts` and `app/`, and refuses
to let its scratch directory resolve outside that directory, a guard added
after a copy of the script run from `/tmp` on 2026-09-08 `cd`'d to `/` and
started mirroring the root filesystem into `/.mobile-build` before being
killed (`npm run check:build-mobile-guard` tests the guard in isolation).

## Android release signing

C2 (2026-09-09): `capacitor-spike/android/app/build.gradle` reads a release
`signingConfig` from `capacitor-spike/android/keystore.properties`, a file
generated per-machine and never committed. The whole `capacitor-spike/android/`
tree is gitignored (line 65 of the root `.gitignore`), so this covers the
keystore and properties file automatically, no extra `.gitignore` entry was
needed.

- **Keystore path:** `capacitor-spike/android/keys/upload-keystore.jks`
  (PKCS12, alias `upload`, 2048-bit RSA, 10,000-day validity,
  `CN=AURIQ LTD, O=AURIQ LTD, L=London, C=GB`).
- **Properties file:** `capacitor-spike/android/keystore.properties`
  (`storeFile`, `storePassword`, `keyAlias`, `keyPassword`). PKCS12 keystores
  require the store and key password to match, both are set to the same
  randomly generated value (`openssl rand -base64 24`).
- Both files are `chmod 600` and gitignored. The durable copy lives on this
  VPS at `/root/ai-wealth-dashboard/capacitor-spike/android/keys/` and
  `/root/ai-wealth-dashboard/capacitor-spike/android/keystore.properties`
  (worktrees under `/root/worktrees/` are deleted after each item merges, so
  the keystore must live in the shared tree to survive, not in a worktree).
  Kevin should also keep his own offline copy (password manager or an
  encrypted archive), since a lost upload key means falling back to Play's
  key-reset process via Play App Signing support.
- **Play App Signing:** this is the **upload key**, not the app signing key.
  Google holds the app signing key once Play App Signing is enabled on the
  listing (tracked as compliance item A9); every AAB uploaded to Play must be
  signed with this upload key, Google then re-signs it with the app signing
  key before distributing to devices.
- `build.gradle` fails soft when `keystore.properties` is absent: it logs
  `logger.warn(...)` and builds an unsigned release artifact instead of
  breaking the build (`bundleRelease`/`assembleRelease` for anyone without
  the keystore locally). Debug builds are unaffected either way.
- C11 (2026-10-17): the Android Codemagic workflows exist (see "Android:
  Codemagic Play builds" below). `capacitor-spike/scripts/setup-android-signing.sh`
  re-applies this signing patch to any freshly generated `android/` project
  (it is the last step of `setup-android-push.sh`, a no-op against an
  already patched `build.gradle`), so a regenerated project, a worktree or
  Codemagic no longer builds an unsigned release. On Codemagic it also writes
  `keystore.properties` from the keystore reference's `CM_KEYSTORE_*`
  variables. Kevin still has to add this keystore to Codemagic (C12).
- H66 (2026-09-17): the project now builds two Gradle product flavours,
  `sorted` (Sorted, `co.uk.auriqltd.sorted`, everything above unchanged) and
  `board` (Board, `co.uk.auriqltd.sorted.board`, a separate ops-board app,
  see `capacitor-spike/scripts/apply-board-flavor.sh`). `signingConfig` and
  `keystore.properties` are shared across both flavours, so the paths below
  now carry the flavour name. `bundleRelease`/`assembleDebug` still exist
  as aggregate tasks, but calling them "harmless" would be wrong (review
  round 4, 2026-09-17): they now also build Board's variant alongside
  Sorted's, and Board's own preBuild depends on `verifyBoardWebAssets`
  (see `README.md`'s Board section), which throws if
  `build-board-web-assets.sh` hasn't been run — so the plain, unqualified
  `assembleDebug` can fail the WHOLE build over a Board-only precondition
  even when all you wanted was Sorted's own APK. Use the flavour-qualified
  task (`assembleSortedDebug`/`bundleSortedRelease`) for Sorted alone.

Build the signed AAB (from `capacitor-spike/android`, keystore.properties
must be present). Each of the three snippets below anchors via `git
rev-parse --show-toplevel` rather than a bare relative `cd
capacitor-spike/...`, so each is safe to run on its own AND safe to paste
straight after the one before it: a bare relative `cd` would work the
first time (from a fresh shell at the repo root) but fail on the next
snippet, since the previous one leaves you inside `capacitor-spike/android`
and neither `capacitor-spike/android` nor `capacitor-spike` exists inside
that directory (review finding P3/FIX4, 2026-09-17 round 3 — an earlier
version applied this fix to only the third snippet, so reading top to
bottom the second one still failed the same way the third used to):

Before any build from a freshly generated `android/` project, run
`bash capacitor-spike/scripts/setup-android-push.sh`; its steps include
`setup-android-privacy.sh` (A122), which installs the `PrivacyScreen` plugin
that keeps live figures out of the recents thumbnail while the biometric lock
is on (skipping it ships an APK without the plugin, the app logs a
`console.warn` naming A122, nothing else fails), and, as its last step,
`setup-android-signing.sh` (C11), which re-applies the release signing patch
described above.

```bash
cd "$(git rev-parse --show-toplevel)/capacitor-spike/android"
./gradlew bundleSortedRelease
# output: app/build/outputs/bundle/sortedRelease/app-sorted-release.aab
```

Rebuild the debug APK and publish it to the UAT download link (unsigned
debug build, separate from the Play upload key above):

```bash
cd "$(git rev-parse --show-toplevel)/capacitor-spike/android"
./gradlew assembleSortedDebug
cp app/build/outputs/apk/sorted/debug/app-sorted-debug.apk /var/www/wealth-downloads/wealth.apk
```

Board's own debug APK (see `capacitor-spike/README.md` for the full build
flow, including the web-asset and icon steps that must run first;
`build-board-web-assets.sh` refreshes `src/board/assets/` from `www/`, and
`app/build.gradle`'s `verifyBoardWebAssets` task fails the build if that
step is skipped or the copy is stale relative to `www/`):

```bash
cd "$(git rev-parse --show-toplevel)/capacitor-spike"
bash scripts/build-board-web-assets.sh
cd android
./gradlew assembleBoardDebug
cp app/build/outputs/apk/board/debug/app-board-debug.apk /var/www/wealth-downloads/board.apk
```

## Mobile: Codemagic TestFlight builds

`codemagic.yaml` (repo root) defines two iOS workflows, both producing a
Capacitor TestFlight build from the same pipeline (Capacitor sync,
entitlements, signing, IPA, App Store Connect publish); they differ in which
backend the static export bakes in, which branch triggers them, and which
TestFlight beta group they publish to:

| Workflow | API baked in | Triggers on push to | TestFlight beta group | When to use |
|----------|--------------|----------------------|------------------------|-------------|
| `ios-capacitor` | `https://uat.wealth.auriqltd.co.uk/api` (`npm run build:mobile`) | `main` | "UAT testers" | day-to-day TestFlight builds while testing |
| `ios-capacitor-prod` | `https://wealth.auriqltd.co.uk/api` (`npm run build:mobile:prod`; the Vercel-proxied base, until A18 gives `api.wealth.auriqltd.co.uk` its own DNS record) | `release` | "Production" | the production TestFlight build used as Q5 compliance evidence, and for the real App Store release |

Both workflows fire automatically on a push to their branch (`triggering:` in
`codemagic.yaml`, with `cancel_previous_builds: true`), and also stay
manually startable: start a Codemagic build and pick the workflow (Codemagic
UI's "Start new build" workflow dropdown, or `--workflow ios-capacitor-prod`
via the Codemagic API/CLI) to run either one on demand regardless of which
branch triggered the last automatic build. Both TestFlight beta groups ("UAT
testers" and "Production") must already exist in App Store Connect (TestFlight
tab -> group name -> +) before the corresponding workflow's publish step
runs; if a group doesn't exist, Codemagic fails that build step with a "beta
group not found" error rather than silently publishing to internal testing or
the other group.

`scripts/release.py deploy` triggers `ios-capacitor-prod` (and then
`android-capacitor-prod`, see "Android: Codemagic Play builds" below) via the
Codemagic API after tagging a successful release (see "Release trigger" below); it does
not push directly to `release` itself for mobile purposes, that's a side
effect of the fast-forward `main` -> `release` push the deploy already does,
which is what the workflow's `triggering:` block reacts to.

**Changeset filter on `ios-capacitor` (C30, 2026-10-20).** The push-to-`main`
trigger carries a workflow-level `when: changeset:` condition that only builds
when `frontend/**`, `capacitor-spike/**` or `codemagic.yaml` changed since the
last successful build (Markdown files and the sideload `sorted.apk` /
`sorted-apk.json` are excluded). `origin/main` takes about 227 pushes a day,
about 168 of them board-only `backlog:` commits, so a board-only commit no
longer starts a build; Codemagic marks it skipped after fetching sources. A
manual "Start new build" is not documented either way by Codemagic (its docs
say the condition is evaluated after cloning and only skips when it is false),
so treat "manual start ignores the filter" as unverified; the first build after
the filter is added always runs. `ios-capacitor-prod` has no filter.

Both workflows build the app iPhone-only (`TARGETED_DEVICE_FAMILY = 1`), because Capacitor's iOS template targets iPhone and iPad by default and that would require iPad screenshots at App Store review for an app that is not adapted for iPad.

### Build tag

The small whisper on the login and biometric-lock screens (for example
`build 2026-09-07 9763f81`, or `uat build 2026-09-07 9763f81 #42` /
`prod build 2026-09-07 9763f81 #7` on a Codemagic build) is derived
automatically at build time, not hand-edited. It is the UTC build date plus
the git short SHA, with the CI build number appended when one exists, and an
environment prefix (`uat ` / `prod `) prepended when `BUILD_TAG_ENV` is set.
On Vercel and UAT, `frontend/next.config.ts` computes it from
`VERCEL_GIT_COMMIT_SHA` or a local `git rev-parse --short HEAD` (no
`BUILD_TAG_ENV`, so no prefix). On Codemagic and local Android APK builds,
`frontend/scripts/build-mobile.sh`'s `compute_build_tag` function computes it
before its rsync step (the mobile build runs from a scratch copy with no
`.git`), preferring `git rev-parse` when available and falling back to
Codemagic's `CM_COMMIT`; `codemagic.yaml` sets `BUILD_TAG_ENV: "uat"` on
`ios-capacitor` and `BUILD_TAG_ENV: "prod"` on `ios-capacitor-prod`, so the
two TestFlight builds are visibly told apart on device (this was previously
the only way to tell a UAT TestFlight build from a production one, since both
published to the same beta group; see the table above for how that's now
also separated by group and branch). Any environment can override the whole
thing by setting `NEXT_PUBLIC_BUILD_TAG` explicitly before the build runs.

### Release trigger

`scripts/release.py deploy` (see `docs/ops/RELEASE.md`) fast-forwards
`main` -> `release` as its one deliberate production act. After tagging a
successful deploy, if both `CODEMAGIC_API_TOKEN` and `CODEMAGIC_APP_ID` are
set in the shared tree's environment, it also POSTs to the Codemagic API
(`https://api.codemagic.io/builds`) to start an `ios-capacitor-prod` build on
`release`, so a production release also produces a fresh production
TestFlight build without a manual step. C11: it then makes the same call for
`android-capacitor-prod` (a Play production draft), with the same warn-only
semantics, each trigger reported on its own line. This is best-effort: if the token or
app id isn't set, or the API call fails, `deploy` logs a warning and still
exits 0 for that part (the trigger failing never fails the deploy itself,
which has already fully landed by that point) — start `ios-capacitor-prod`
by hand from the Codemagic UI in that case (likewise `android-capacitor-prod`).
`--dry-run` prints the two requests it would make instead of sending them. Neither `CODEMAGIC_API_TOKEN` nor
`CODEMAGIC_APP_ID` is committed anywhere; see `docs/ops/ENV.md`.

## Android: Codemagic Play builds

C11 (2026-10-17): `codemagic.yaml` also defines two Android workflows, the
Play twin of the TestFlight pair above. Both build a signed AAB from the same
static export (`MOBILE_TARGET` pattern) and publish it with Codemagic's
`google_play` publishing:

| Workflow | API baked in | Play track | When to use |
|----------|--------------|------------|-------------|
| `android-capacitor` | `https://wealth.auriqltd.co.uk/api` (`npm run build:mobile:prod`; production API since C31, 2026-10-21) | `internal` | day-to-day Android testers without the sideload APK |
| `android-capacitor-prod` | `https://wealth.auriqltd.co.uk/api` (`npm run build:mobile:prod`) | `production`, `submit_as_draft: true` | the real Play release; nothing reaches users until Kevin reviews and rolls the draft out in Play Console |

Unlike `ios-capacitor`, `android-capacitor` bakes the production API even
though it builds every qualifying push to `main`: Play internal testers are the
sideload `sorted.apk` audience and Play Billing is wired to production, so
internal testers run unreleased main code against production data, as the
sideload APK has since C20, by Kevin's decision of 2026-10-20 (repeated
2026-10-21). Its `environment.vars` therefore set `MOBILE_TARGET: "prod"`,
`BUILD_TAG_ENV: "prod"` and `NEXT_PUBLIC_APP_ENV: "production"`, and never set
the `NEXT_PUBLIC_MCP_*` connector flags (A17).

`scripts/release.py deploy` starts `android-capacitor-prod` right after
`ios-capacitor-prod` (see "Release trigger").

**Instance type: `mac_mini_m2` (C28, 2026-10-20).** Both Android workflows run
on the same Apple silicon Mac mini as the iOS pair, not on Linux. Codemagic's
free personal plan has no Linux builders (`linux_x2` and `linux_x4` need
billing enabled), and the first manual start of `android-capacitor` on
`linux_x2` was refused with "The selected instance type is not available with
the current billing plan". Consequences for anyone editing these steps or the
`capacitor-spike/scripts/` they call: the build machine is macOS, so use
portable shell. No `sed -i` without a suffix (BSD sed reads the next argument
as the backup suffix; use `perl -pi -e`, as `set-android-version.sh` does), no
`base64 -w` (use `base64 --decode` to decode, and
`base64 < file | tr -d '\n'` to encode), no `apt-get` (use Homebrew; the
workflow runs `brew install imagemagick` for `apply-icons.sh` because the
image does not list ImageMagick), and nothing that needs bash 4 (macOS
`/bin/bash` is 3.2: no `declare -A`, no `${var^^}`). Java is pinned with
`java: 21` because the macOS image's default is 17. The Android SDK is
preinstalled (platforms and build-tools up to 36.x) and Codemagic exports
`ANDROID_SDK_ROOT`; the bundle step writes it to `android/local.properties`
and does not hardcode a path. The scripts still run unchanged on the Linux VPS.

**Triggers (C30, 2026-10-20).** `android-capacitor` is now push-triggered on
`main`, with the same `triggering:` block as `ios-capacitor` (it reuses the
`uat_triggering` YAML anchor, with `cancel_previous_builds: true`), and it
stays manually startable. `android-capacitor-prod` stays manual-start on
purpose: `scripts/release.py deploy` starts it through the Codemagic API, so a
push trigger on `release` as well (still present in `codemagic.yaml`, commented
out) would build twice per release. The evidence for switching on the UAT
trigger is the first manual run on 2026-10-20 (C11, C28), which built on
`mac_mini_m2`, signed with `sorted_upload_keystore`, took Play's latest
versionCode plus one and published versionCode 6 to the internal testing
track. Minutes budget: both push-triggered workflows share one changeset filter (the
`uat_changeset` YAML anchor, a workflow-level `when: changeset:` that includes
`frontend/**`, `capacitor-spike/**` and `codemagic.yaml` and excludes
`**/*.md`, `frontend/public/sorted.apk` and `frontend/public/sorted-apk.json`),
because `origin/main` takes about 227 pushes a day, about 168 of them
board-only, and each Mac build is about 10 to 15 of the 500 free macOS minutes a
month. A board-only commit no longer starts either build, and republishing the
sideload APK does not spend a Play versionCode. Whether a manual "Start new
build" ignores the filter is unverified (the Codemagic docs do not say). Unlike the iOS workflows, the Android ones import
a variable group (`environment: groups: [google_play]`); the iOS workflows
still have no `groups:` key.

**What Kevin had to add in Codemagic** (exact names; all in place since 2026-10-20):

1. **Keystore reference `sorted_upload_keystore`**: Team settings -> Code
   signing identities -> Android keystores. Upload
   `capacitor-spike/android/keys/upload-keystore.jks`, key alias `upload`, and
   the store/key password from `capacitor-spike/android/keystore.properties`
   (one value serves both; PKCS12). This is the Play **upload** key (Play App
   Signing holds the app signing key); see "Android release signing" and C12.
   If the key password is left blank at upload, `setup-android-signing.sh`
   uses the store password for it (C29), since PKCS12 requires the two to
   match; a missing store password or alias still fails the build.
2. **Variable group `google_play`** (mark both secure):
   - `GCLOUD_SERVICE_ACCOUNT_CREDENTIALS`: the Play service-account JSON,
     pasted as is.
   - `GOOGLE_SERVICES_JSON_BASE64`: `base64 < capacitor-spike/google-services.json | tr -d '\n'`
     (single-line output; works on macOS and Linux).
     The file is gitignored, so CI restores it from this variable (the build
     fails loudly if it is unset).
3. **The Play service account** behind (2). In Google Cloud (the project
   linked to Play Console) create a service account, enable the Google Play
   Android Developer API, and create a JSON key. In Play Console -> Users and
   permissions, invite the service account's email and grant it the app
   `co.uk.auriqltd.sorted` with the permissions to view app information and
   to release to testing tracks and to production (or Release manager). It can
   take a few hours for the permissions to apply.

**What each build does** (after the shared "Build web" step): restores
`google-services.json`, runs `npm ci`, `npx cap add android` (only if
`android/` is absent), `apply-icons.sh`, `setup-android-push.sh` (FCM,
privacy, backup, and release signing, writing `keystore.properties` from the
keystore reference), `npx cap sync android`, sets the version, applies
`debugSymbolLevel SYMBOL_TABLE` (`setup-android-debug-symbols.sh`), runs
`./gradlew bundleRelease` (CI has no product flavours, so not
`bundleSortedRelease`, and Board is not built), and refuses to publish an
unsigned bundle. Java 21 (Capacitor 8's Android library compiles at Java 21;
the macOS image defaults to 17, so `java: 21` is set explicitly).
Artifacts: the `.aab`, plus `native-debug-symbols.zip` when a bundled native
library still carries symbols (today the only native library, androidx
datastore, is already stripped, so no zip is produced).

**Two notes on the first CI publish.** If the first publish to the `internal`
track fails with Play's "only releases with status draft may be created on
draft app" error, set `submit_as_draft: true` on `android-capacitor` until the
listing has passed its first review. The `--credentials` flag on
`google-play get-latest-build-number` is optional, since the CLI reads
`GCLOUD_SERVICE_ACCOUNT_CREDENTIALS` from the environment; the YAML passes it
explicitly and is left as is.

**First upload was manual.** Play requires the first release of an app to be
uploaded by hand: versionCode 3 / versionName 1.0.0 went to the internal
testing track on 2026-10-17, which also registered our AURIQ LTD keystore as
the upload key. Codemagic only publishes from the second release on.

**versionCode rule.** Play rejects any reused versionCode across all tracks.
In CI the versionCode is **Play's latest + 1**
(`google-play get-latest-build-number --package-name co.uk.auriqltd.sorted`,
then `VERSION_CODE=<n> bash scripts/set-android-version.sh`), with the same
refuse-to-guess handling as the iOS build number step: a missing credential, a
failed lookup or a non-numeric answer fails the build rather than falling back
to Codemagic's per-workflow `$BUILD_NUMBER`. `versionName` is not overridden:
it comes from the required `versionName` in `frontend/public/sorted-apk.json`
(currently `1.0.0`), as for the sideload APK. The manual sideload APK flow
(`capacitor-spike/README.md` "Published APK") takes its versionCode from that
same JSON: any hand-built APK or AAB must use a versionCode **above Play's
latest**, so bump `sorted-apk.json` past it before building, otherwise a later
Play build and the sideload APK collide, and a sideload APK with a lower
versionCode than the Play install cannot update it.

## GitHub Actions secrets (backups)

`BACKUP_MONGO_URI`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_ENDPOINT`, `R2_BUCKET`.

---

## Cutover & rollback

This section is the one-time VPS-to-cloud migration cutover. For rolling
back a normal production *release* once the infrastructure above exists,
use `docs/ops/RELEASE.md`'s rollback section and `scripts/release.py
rollback <tag-or-sha>`, not the steps below.

- The old VPS keeps running until you flip DNS / update the OAuth+TrueLayer URLs.
  Do the migration + Railway/Vercel deploy first, verify on the temporary URLs,
  then switch OAuth/TrueLayer redirect URIs and DNS last.
- **Rollback:** the VPS + its Mongo are untouched by the migration (dump is a
  copy). If anything fails, revert the OAuth/TrueLayer URIs and DNS to the VPS.
- Capacity headroom on M0: data is ~3.6 MB of 512 MB. You'll hit M0's throttled
  throughput or the 500-connection cap long before storage, move to M2/M10 then.
```
