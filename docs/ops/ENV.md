# Environment configuration manifest

This file is the source of truth for environment **variable names** across
UAT and production. It does not hold, and must never hold, any value.
Values live only in three places: `backend/.env` and `frontend/.env.local`
on this VPS (UAT), the two Railway services (`ai-wealth-dashboard`,
`worker`, project `gleaming-miracle`), and the Vercel project
`ai-wealth-dashboard`. `scripts/env_drift.py` reads this file's tables and
diffs them against what those four places actually have, by name only.

Columns:

- **Read in**: the module that calls `os.getenv`/`os.environ` or
  `process.env` for this name.
- **UAT** / **Production**: the expected presence in that environment,
  always starting with one of `present`, `absent` or `optional` (fine
  either way) so `scripts/env_drift.py` can parse it, followed in
  parentheses by a short reason when it isn't obvious (falls back to a
  gitignored file, has a hardcoded default, etc). When the Production cell
  starts with `present`, the variable is required there, and
  `env_drift.py check` exits non-zero if it is actually missing on either
  Railway service, whether or not it is present today; that is how the six
  "currently absent, see Known drift" rows below are meant to be read, and
  how they are worked back to green once set.
- **Notes**: also opens with `required`, `optional` or `flag` as a plain-
  English label for whoever is reading the table, but it is the
  Production cell above, not this word, that `env_drift.py` actually
  parses.

Last verified against live infrastructure: 2026-09-08 (TrueLayer rows re-specified 2026-09-21, A67) (`backend/.env`
names, `railway variables --service ai-wealth-dashboard|worker --kv`,
`vercel env ls production|preview`, project `kev0h1s-projects/ai-wealth-dashboard`).

## Backend

E10 (2026-10-22): the non-secret operational keys marked "Runtime setting"
below are editable by the account owner on `/ops/health` and stored in the
database; the environment value is only the fallback until a database row
exists, so these variables can be deleted from Railway after the release. Delete a variable from Railway only once its value has been set in /ops/health, or when the default is the value you want. Per key: production's `LLM_GLOBAL_MONTHLY_CALL_CEILING` (recommended 200000) must be set in `/ops/health` first, because deleting the env var alone returns the ceiling to 0 (disabled); `OPEN_SIGNUP`, `ALERTS_ENABLED` and the `ALERT_*` keys, `FINEXER_TEMPLATE_DARK`, `LLM_MONTHLY_BUDGET_USD` and `MONGO_STORAGE_LIMIT_MB` likewise need their value set first unless off or unset is what you want; the `RECONCILE_*` defaults match the documented values, so they are safe to delete as they stand; `APPLE_IAP_ENABLED` and `PLAY_IAP_ENABLED` are safest deleted only once set in `/ops/health`.
See docs/ops/RUNTIME_SETTINGS.md for the registry and what stays in env.

| Variable | Read in | UAT (VPS backend/.env) | Production (Railway, both services) | Notes |
|---|---|---|---|---|
| `MONGO_URI` | `core/config.py` | present | present | required everywhere, but not the same value or even the same kind of database: production's is an Atlas SRV string, UAT's is a local `mongod` on this VPS (`mongodb://localhost:27017`, no authentication configured). UAT and production do not share a database. |
| `MONGO_DB` | `core/config.py`, `db/collections.py` | present (`wealth`) | absent (defaults to `wealth`) | optional; the database NAME within whatever `MONGO_URI` points at. H90 (2026-09-28) wired this up — it used to sit in `backend/.env` unread (see `git log` before H90 for the old "vestigial" note), coincidentally already set to the same value the code hardcoded. `backend/tests/conftest.py` is the one thing that actually relies on this now: it defaults the whole backend suite to `MONGO_DB=wealth_test` before any test can create a collection handle, so the suite runs against a disposable database in the SAME deployment rather than the real one. Do not remove `MONGO_DB=wealth` from UAT's `backend/.env` (no longer vestigial); leaving production unset is fine, its Atlas database is also named `wealth`. |
| `OPENROUTER_API_KEY` | `core/config.py` | present | present | required; Penny + categorisation + savings insights all call OpenRouter. |
| `LLM_GLOBAL_MONTHLY_CALL_CEILING` | `core/config.py` | absent (0, disabled) | absent (0, disabled) — recommend `200000` once enabled | **Runtime setting (database first), env fallback, deletable after release once set in /ops/health or the default is wanted (E10).** optional, default `0` (disabled). A80 (pentest LLM-07): a service-wide monthly ceiling on OpenRouter calls, on top of (not instead of) the per-user allowances in `core/subscription.py`'s `TIER_LIMITS`; enforced in `core/llm.py`'s `openrouter_chat`, the one shared call path every pipeline uses, so it bounds total spend regardless of which pipeline drives it. Counts calls, not dollars, because calls are what's already metered per user. Recommended production value `200000`: the highest per-user allowance is Max tier's 400 Penny messages/month; at a plausible ~250 paying users that is 250 × 400 = 100,000 baseline Penny-message calls/month, doubled to 200,000 to leave headroom for a Penny message spanning several tool-calling rounds (each its own OpenRouter call) and for the non-Penny pipelines sharing this same counter (categorisation, savings-insight research, receipts, recurring-series judging, ...) that have no per-user message cap at all. This is meant as a circuit breaker for a bug or a bot running up many accounts, not a routine throttle, so it is set well above realistic legitimate volume rather than tight to it; revisit once real production usage data exists. |
| `TAVILY_API_KEY` | `core/config.py` | present | present | required for savings-insight web lookups. |
| `LOG_LEVEL` | `core/log_config.py` (called from `main.py` and `workers/sync_worker.py` at import) | absent (default `INFO`) | absent (default `INFO`) | optional, A190. Level for the Finexer diagnostic loggers only (`FINEXER_DIAGNOSTIC_LOGGERS`: finexer_sync, finexer_webhooks, finexer_consent, finexer_event_reconcile, routers.webhooks, account_refresh), applied regardless of uvicorn's `--log-level warning`, which stays so request and access logs remain quiet. Invalid values fall back to `INFO`. A stdout handler is attached only when root has none. No secrets. |
| `VENDOR_LADDER_ENABLED` | `core/config.py` | absent (default `false`) | absent (default `false`) | master switch, G316. Ships OFF: the vendor-directory ladder does not run and categorisation is exactly as before G316. Kevin sets it to `true` per host after signing off a real vendor-directory report. Only users with custom categories are ever affected once on. |
| `VENDOR_LOOKUP_CAP_PER_SYNC` | `core/config.py` | absent (default `5`) | absent (default `5`) | optional, G316. New web lookups (one Tavily search plus one reasoning-model write-up each) a single sync may start. |
| `VENDOR_LOOKUP_CAP_PER_DAY` | `core/config.py` | absent (default `100`) | absent (default `100`) | optional, G316. New lookups the whole service may start per UTC day, across all users. `0` disables lookups. Shown on `/ops/health` as `vendor_lookups.lookups_today` against `cap_per_day`. |
| `VENDOR_MATCH_CAP_PER_SYNC` | `core/config.py` | absent (default `40`) | absent (default `40`) | optional, G316. Merchants one user's sync may match to that user's categories with the cheap model. |
| `VENDOR_REFRESH_DAYS` | `core/config.py` | absent (default `365`) | absent (default `365`) | optional, G316. A directory entry (found, not found or not a business) is looked up again after this many days. |
| `VENDOR_CLAIM_TTL_SECONDS` / `VENDOR_FAILURE_COOLDOWN_SECONDS` | `core/config.py` | absent (defaults `120` / `3600`) | absent (same defaults) | optional, G316. How long one process may hold the in-flight claim on a merchant, and how long a merchant rests after a failed write-up. |
| `VENDOR_BACKOFF_HOURS` | `core/config.py` | absent (default `24`) | absent (default `24`) | optional, G316. Tavily quota (HTTP 432), auth and rate failures stop vendor lookups for this long, then one attempt is made. Surfaces as `vendor_lookups.backoff_until` on `/ops/health`. |
| `VENDOR_REASONING_MODEL` / `VENDOR_MATCH_MODEL` | `core/config.py` | absent (defaults `anthropic/claude-sonnet-4-5` / `anthropic/claude-haiku-4-5`) | absent (same defaults) | optional, G316 model tiering. The reasoning model writes the shared description once per merchant; the cheap model matches a description to one user's categories. |
| `LOGODEV_TOKEN` | `core/config.py` | present | present | optional; merchant logos degrade to initials without it. |
| `APP_URL` | `core/config.py` | present | present | required; CORS origin + OAuth/webhook base. |
| `API_PUBLIC_URL` | `core/config.py` | present (`https://uat.wealth.auriqltd.co.uk/api`) | absent (default `https://api.wealth.auriqltd.co.uk` has no DNS record, see A18) | required on UAT (F11): the WWW-Authenticate discovery header (RFC 9728, `core/auth.py`'s `MCP_WWW_AUTHENTICATE`) is built path-aware from this value, so it must include UAT's `/api` prefix (the path nginx actually forwards to this service) rather than a bare origin. Production has no DNS record for `api.wealth.auriqltd.co.uk` yet; A18 tracks whether to provision that DNS record or repoint this default at the Vercel-proxied host. This change alone does not fix production, prod still needs A18 resolved (or its own `API_PUBLIC_URL` override) before its MCP connector works end to end. |
| `MCP_PUBLIC_URL` | `core/config.py` | present (`https://uat.wealth.auriqltd.co.uk/api/mcp`) | absent (same default, `${API_PUBLIC_URL}/mcp`) | required on UAT (F8/F11); the connector's own public URL, returned as `resource` in the protected-resource metadata document (`routers/oauth.py`). Meant for a dedicated hostname (e.g. `https://mcp.wealth.auriqltd.co.uk/mcp`) once DNS exists. Production is unaffected until A18 resolves `API_PUBLIC_URL`'s own missing DNS record; see that row. |
| `PRIMARY_EMAIL` | `core/config.py` | optional (default is the owner's address) | optional (same default) | A174: the account owner, the ONLY env-level identity. Always allowed to sign in (even with an empty or unreachable allow list) and cannot be revoked. Replaces the old rule "first entry of `ALLOWED_EMAILS`"; if production's first `ALLOWED_EMAILS` entry was not the owner's default address, set `PRIMARY_EMAIL` on Railway before deleting `ALLOWED_EMAILS`. The default is the owner's address as a literal in code (pre-existing, it was already the `ALLOWED_EMAILS` default); making `PRIMARY_EMAIL` env-only is a Kevin decision. |
| `DEFAULT_TIER` | `core/config.py` | absent (default `plus`) | absent (default `plus`) | optional; deliberately top-tier pre-launch. B53 (2026-10-18): the default moved from `max` to `plus`; a leftover `max` or `connect` value still resolves to Plus. C37: stays an environment-only switch on purpose (a database-writable default tier would let anyone who can write settings entitle every account, so it is denylisted in `runtime_settings.py`). It is the deliberate lever for the no-subscription fallback: once a store channel is live (Google Play or Apple, see `billing_channels` in `GET /subscription`), set `DEFAULT_TIER=statements` on Railway so new accounts stop sitting on Plus by default. Onboarding's skip path already lands on Statements whenever any channel is live (it calls `POST /subscription/select-free`); with no channel live it writes nothing and the user stays on this default. The default value itself is unchanged. |
| `REDIS_URL` | `core/config.py` | present | present | required; queue + cache. |
| `ENGINE_BUILD_ID` | `core/build.py` | absent (falls back to a content hash of `app/**/*.py`) | absent (falls back to the same content hash) | optional; G159, chain revised by the same item's review. An explicit override for the running forecast-engine build identity that `compute_and_cache_cashflow` stamps on every `cashflow_cache` doc and that the worker's startup pass and the reconcile compare against to recompute docs an older build produced. Never needed on UAT or Railway: the fallback is a hash of this package's own `.py` bytes, deterministic across processes and immune to a commit that never touches `backend/` (a board commit, a frontend-only integrate), unlike the `git rev-parse HEAD` this used to prefer on UAT — see `core/build.py`'s module docstring for the incident that dropped it. `RAILWAY_GIT_COMMIT_SHA` was in this fallback chain too until the same review; it was never actually confirmed present on Railway (no one had checked), and would have shared `git rev-parse HEAD`'s failure shape if Railway ever redeploys on a change outside `backend/`, so it was removed rather than kept as an unverified middle rung. Set `ENGINE_BUILD_ID` only where the source hash itself is not wanted. |
| `TRUSTED_PROXY_HOPS` | `core/config.py` | absent (default `0` is safe but coarse today; Kevin should set `1`, see note) | present, `1` | optional (default `0`); A92, hop count revised by A110. The number of trusted reverse-proxy hops in front of this app that themselves append the real client address to `X-Forwarded-For`; `core/ratelimit.py`'s `client_ip()` reads exactly that many entries from the right-hand end of the header instead of trusting a caller-supplied value (`X-Real-IP` is no longer read at all). Default `0` means "trust no forwarded header, use the raw socket peer", the safe fallback: it can only under-differentiate clients sharing one proxy (one shared rate-limit bucket), never let a caller pick its own bucket. **UAT = `1`, confirmed**: this host's nginx site config (`/etc/nginx/sites-enabled/uat.wealth.auriqltd.co.uk`) unconditionally overwrites `X-Real-IP` with `$remote_addr` and sets `X-Forwarded-For` via `$proxy_add_x_forwarded_for`, which appends nginx's own observed address after anything a client sent rather than replacing it, so the rightmost entry is always nginx's own, one hop. **Production = `1`**: A110 established that production has TWO ingress paths with different real hop counts (see `TRUSTED_PROXY_HOPS_WEB` below), which a single `TRUSTED_PROXY_HOPS` value can never serve correctly on its own, so this variable is now the fallback used for every request that does NOT carry a verified `X-Sorted-Proxy-Auth` header, which in practice is the mobile apps calling `api.wealth.auriqltd.co.uk` (Railway) directly, one real hop, same shape as UAT's nginx. **The two misconfiguration directions are not equally safe, unlike REDIS_URL-style "just imprecise" settings: setting the hop count LOWER than the true number of appending hops is always safe** (it reads an entry an upstream proxy itself wrote, at worst the outer proxy's own address shared by everyone behind it, i.e. a coarser but still caller-proof bucket); **setting it HIGHER than the true number reopens the exact spoofing bypass this fix exists to close**, because it walks past the hops that actually append and reads an entry the caller supplied itself. If in doubt, set it one lower than the count observed, not higher. Verify with `GET /diagnostics/proxy` from the mobile app after release (expect `via_web_proxy: false`, `hops_applied: 1`), see `RELEASE.md`. |
| `TRUSTED_PROXY_HOPS_WEB` | `core/config.py` | absent (`0`, disabled, UAT's single nginx hop never needs this second path) | present, `2` | optional (default `0`, disabled); A110. The trusted hop count used ONLY for a request that carries a valid `X-Sorted-Proxy-Auth` header matching `TRUSTED_PROXY_SECRET` (see that row), i.e. one that genuinely came through `frontend/proxy.ts`'s `/api/*` rewrite, not a caller that merely guessed the header name. **Production = `2`**: the chain is client → Vercel's `/api/*` rewrite (`frontend/next.config.ts`) → Railway's own edge → this app, both hops appending to `X-Forwarded-For`. `0` (the default) means "never trust the web path specially", so a request whose header check fails, or on any environment that leaves this and `TRUSTED_PROXY_SECRET` unset (UAT), always falls back to plain `TRUSTED_PROXY_HOPS`; this variable can only ever add a second, narrower trust path on top of that fallback, never widen it. Verify with `GET /diagnostics/proxy` from the web app after release (expect `via_web_proxy: true`, `hops_applied: 2`), see `RELEASE.md`. |
| `TRUSTED_PROXY_SECRET` | `core/config.py` | absent | present (Railway, both services) | optional (default `""`, disabled); A110. Shared secret `frontend/proxy.ts` (Vercel, `API_PROXY_SECRET` below) sends as the `X-Sorted-Proxy-Auth` request header on every request its own `/api/*` rewrite forwards to the backend, so `core/ratelimit.py`'s `client_ip()` can tell "this genuinely came through my own Vercel rewrite" apart from any other caller (including one that spoofs the header name) before it trusts `TRUSTED_PROXY_HOPS_WEB` for that request. Compared with `hmac.compare_digest`, never logged, never echoed in any response (see `GET /diagnostics/proxy`). Must be the same value as Vercel's `API_PROXY_SECRET`; generate with `openssl rand -hex 32`. Leave absent on UAT and anywhere else this two-path split does not apply: an unset secret makes the whole web-path check a no-op, never a wider trust. |
| `GOOGLE_CLIENT_ID` | `core/config.py` | present | present | required; Google sign-in. |
| `GOOGLE_CLIENT_SECRET` | `core/config.py` | present | present | required; Google sign-in. |
| `APPLE_BUNDLE_ID` | `core/config.py` | absent (default `co.uk.auriqltd.sorted` is correct) | absent (same default) | optional. |
| `APPLE_SERVICES_ID` | `core/config.py` | absent | absent | optional; only needed once the web "Services ID" Apple flow ships. |
| `OPEN_SIGNUP` | `core/config.py` | absent (default `false`) | absent (default `false`) | **Runtime setting (database first), env fallback, deletable after release once set in /ops/health or the default is wanted (E10).** flag; unset keeps registration allow-list-only, the current intended state everywhere. |
| `MCP_CONNECTOR_ENABLED` | `core/config.py` | present (`true`, UAT testing) | **absent, must stay absent** | flag; A17 doctrine: the `/mcp` connector must ship entirely absent in production until sign-off, so "absent" here is correct and intentional, not drift. |
| `TIPS_ENABLED` | `core/config.py` | present (`true`) | **absent, must stay absent** | flag; G455: tips (the savings-insights routes, the weekly tip research and refresh job with its Tavily and OpenRouter calls, the "New money insight" push, Penny's and the MCP connector's tip tools, and every tip surface in the web and both apps) are off unless this is `1`/`true`/`on`. Clients read the effective value as `tips_enabled` on `GET /preferences`, so flipping it needs a backend restart only, no app rebuild. Stored tip data and each user's `show_tips` preference are never touched; turning it on restores tips. Kevin to confirm production has no `TIPS_ENABLED` set (absent there is intentional, not drift). |
| `DEMO_LOGIN_ENABLED` | `core/config.py`, `core/demo.py`, `routers/auth.py` | absent | **set `true` in production only while App Review needs it** | flag; C43: switches on `POST /auth/demo/login` and `GET /auth/demo/enabled` for the one synthetic App Review user. Off or absent, demo login answers 404 and demo `enabled` is false. A198's Continue with email option is controlled separately by the effective email sign-in configuration below. Set on both Railway services. |
| `DEMO_PASSWORD_HASH` | `core/config.py`, `core/demo.py` | absent | **set in production only** | secret; C43: the scrypt hash (`scrypt$n$r$p$salt$hash`) of the demo password, made by `backend/scripts/make_demo_password_hash.py`. Never the password itself. Empty means demo login is off even when the flag is on. Set on both Railway services. See `docs/ops/APP_REVIEW_DEMO.md`. |
| `EMAIL_SIGNIN_ENABLED` | `core/config.py`, `services/email_provider.py`, `routers/auth.py` | absent | **absent until Kevin has verified the sending domain, then `true`** | flag; A197: switches on email sign-in (`GET /auth/email/enabled`, `POST /auth/email/request`, `POST /auth/email/verify`). Off, or any of the four settings below missing or `EMAIL_PROVIDER` unrecognised, the endpoints answer 404 and `enabled` is false; Google and Apple sign-in are never affected. Set on both Railway services. |
| `EMAIL_PROVIDER` | `core/config.py`, `services/email_provider.py` | absent | `resend` (live configuration; `postmark` is also supported in code) | setting; A197: the one-setting provider choice. |
| `EMAIL_PROVIDER_API_KEY` | `core/config.py` | absent | **set in production only** | secret; A197: the provider's server API key (Postmark server token, or Resend API key). Never logged or returned. |
| `EMAIL_FROM` | `core/config.py` | absent | e.g. `Sorted <signin@auriqltd.co.uk>` | setting; A197: sender, on a domain verified at the provider (SPF and DKIM). |
| `EMAIL_REPLY_TO` | `core/config.py` | absent | optional | setting; A197: reply-to address, omitted when empty. |
| `POLICY_NOTICE_ENABLED` | `core/config.py`, `services/policy_notices.py` | absent | **absent until Kevin triggers a notice** | flag; F45: while off, `POST /ops/policy-notices/{id}/publish` refuses a real publish (409); dry runs and composing still work. Nothing sends automatically. Emails use the A197 provider settings above. |
| `MCP_ONLY` | `core/config.py`, `app/main.py` (`build_app`'s `mcp_only` param) | absent | absent | optional (F10); not read by either of today's two Railway services (`ai-wealth-dashboard`, `worker`) or UAT — it's meant for a THIRD, not-yet-deployed Railway service on a dedicated `mcp` hostname that would run this same image with only the connector (oauth + mcp routers, plus `/health`) mounted, sharing Mongo/Redis with the main services, to isolate assistant traffic once the first Connect customer or visible load arrives. `MCP_ONLY=true` implies `MCP_CONNECTOR_ENABLED=true` (coerced with a startup warning if that var isn't also set there). See DEPLOY.md's "MCP-only service mode". |
| `MCP_AUDIT_TTL_DAYS` | `core/config.py` | absent (default 90 is correct) | absent (default 90 is correct) | optional; how long `/mcp` connector audit rows (`mcp_calls` collection) are kept before the TTL index reaps them. Does not affect the monthly call allowance, which is tracked separately in `mcp_call_counters` and never expires. |
| `SESSION_SECRET` | `core/config.py` | absent (falls back to `backend/.session_secret`, gitignored) | present | optional on UAT (file fallback), present on Railway because there is no persistent filesystem between deploys. |
| `SESSION_SECRET_PREVIOUS` | `core/config.py` | absent | absent (set only during a rotation) | optional; A171. The outgoing session key, accepted for VERIFICATION only (never signs), and only until `SESSION_SECRET_PREVIOUS_UNTIL`. See Secret rotation below. |
| `SESSION_SECRET_PREVIOUS_UNTIL` | `core/config.py` | absent | absent (set only during a rotation) | optional; A171. ISO date (`YYYY-MM-DD`), the last day (UTC, inclusive) the previous session key is still accepted. Missing or malformed means the previous key is ignored. |
| `TRUELAYER_CLIENT_ID` | `core/config.py` | present | **absent, must stay absent** (A67) | required on UAT only; TrueLayer is a UAT-only provider and Finexer is the only one production connects through. Not a flag: `core/config.py`'s `TRUELAYER_ENABLED` is derived from `APP_URL`'s host, so production mounts no TrueLayer routes whatever these variables say (see `app/main.py`'s `_routers`). Still set on both Railway services today; clearing them is Kevin's own step on live infrastructure, and `scripts/release.py check`'s `truelayer_absent` row is RED until he does, which is the intended state, not a broken check. |
| `TRUELAYER_CLIENT_SECRET` | `core/config.py` | present | **absent, must stay absent** (A67) | see `TRUELAYER_CLIENT_ID` above. |
| `TRUELAYER_WEBHOOK_SECRET` | `core/config.py` | absent (falls back to `backend/.webhook_secret`) | **absent, must stay absent** (A67) | optional on UAT (file fallback). Production mounts no `POST /webhooks/truelayer/{secret}` route at all (A67 split it onto `webhooks.truelayer_router`), so there is nothing there for this secret to gate. See `TRUELAYER_CLIENT_ID` above. |
| `TRUELAYER_REDIRECT_URI` | `core/config.py` | present | **absent, must stay absent** (A67) | required on UAT only; must match the TrueLayer console redirect URI. See `TRUELAYER_CLIENT_ID` above. |
| `VAPID_SUBJECT` | `core/config.py` | absent (default `mailto:admin@wealthdashboard.app`) | absent (same default) | optional; a real contact address is nicer but not required. |
| `VAPID_PRIVATE_KEY` | `core/config.py` | absent (falls back to `backend/.vapid_private_key`) | present | optional on UAT (file fallback), present on Railway (no persistent filesystem). |
| `APNS_KEY_ID` | `core/config.py` | present | present (required, currently absent, see "Known drift" below) | required for iOS push in production. |
| `APNS_TEAM_ID` | `core/config.py` | present | present (required, currently absent, see "Known drift" below) | required for iOS push in production. |
| `APNS_BUNDLE_ID` | `core/config.py` | absent (default `co.uk.auriqltd.sorted` is correct) | absent (same default) | optional. |
| `APNS_USE_SANDBOX` | `core/config.py` | absent (default `false`) | absent (default `false`) | flag; leave unset for the production APNs environment. |
| `APNS_AUTH_KEY_PATH` | `core/config.py` | absent (default file `backend/.apns_auth_key.p8` is used) | absent | optional; only needed to point at a non-default file path. |
| `APNS_AUTH_KEY` | `core/config.py` | absent (UAT uses the `.apns_auth_key.p8` file directly) | present (required, currently absent, see "Known drift" below) | required in production (no persistent filesystem to hold the `.p8` file); set the key contents as this env var, not a path. |
| `FCM_PROJECT_ID` | `core/config.py` | present | present (required, currently absent, see "Known drift" below) | required for Android push in production. |
| `FCM_SERVICE_ACCOUNT_PATH` | `core/config.py` | absent (default file `backend/.fcm_service_account.json` is used) | absent | optional; only needed to point at a non-default file path. |
| `FCM_SERVICE_ACCOUNT_JSON` | `core/config.py` | absent (UAT uses the `.fcm_service_account.json` file directly) | present (required, currently absent, see "Known drift" below) | required in production (no persistent filesystem); set the whole service-account JSON as this env var, not a path. |
| `FINEXER_API_KEY` | `core/config.py` | present | present | required; primary bank-connect provider. |
| `FINEXER_RETURN_URL` | `core/config.py` | present | absent (default matches production URL) | optional; UAT pins it explicitly. |
| `FINEXER_APP_ID` | `core/config.py` | absent | absent | optional; A143, the app id from the Finexer app settings. Needed by `backend/scripts/finexer_template.py` (or its `--app-id`) and by the dark-template check. Per environment: UAT = the sandbox app (acc_GA5guMoUxCWpDfSy6ShPbiHZ), Railway/production = the production app (acc_DqPCRpHskkjNy7uYa1wv7mSv). Finexer scopes templates by API key, not by the app id in the URL, so each environment needs the key that belongs to its own app. |
| `FINEXER_TEMPLATE_DARK` | `core/config.py` | absent | absent | **Runtime setting (database first), env fallback, deletable after release once set in /ops/health or the default is wanted (E10).** optional; A143, the 12-character id of the "Sorted dark" consent template. When set and it validates against `GET /apps/{app_id}/templates/{id}`, `finexer_link` appends `&template=<id>` for users whose dark_mode preference is on. Unset or invalid means the default template, never a bad id (an invalid id stops the consent page opening). Differs per environment (each Finexer app has its own "Sorted dark" id). |
| `FINEXER_WEBHOOK_SECRET` | `core/config.py` | optional (falls back to a generated `backend/.finexer_webhook_secret` file, UAT only) | **present, required** (A171) | required in production: there is NO file fallback and nothing is generated there. Railway's filesystem does not persist, so a generated value would change every deploy and silently break the registered webhook URL. With it unset in production the webhook route answers 503 (disabled), an error is logged at startup, and `/ops/health` reports `finexer_webhooks.path_secret_configured: false`. Set the same value on both Railway services and register `.../webhooks/finexer/<value>` in Finexer. |
| `FINEXER_WEBHOOK_SIGNING_SECRET` | `core/config.py` | absent | absent | optional until Finexer's dashboard issues one; empty means "not registered yet": the path secret is the only gate and startup logs that once. When set, the signature is mandatory and fails closed (A167). Tunables (`FINEXER_WEBHOOK_SIGNATURE_HEADER/_SCHEME`, `_TIMESTAMP_HEADER`, `_TOLERANCE_SECONDS`, `_EVENT_ID_FIELD`, `_EVENT_TYPE_FIELDS`, `_EVENT_ACTIONS`, `_DEBOUNCE_SECONDS`, `_MAX_BODY_BYTES`, `FINEXER_POLL_INTERVAL_HOURS`, `FINEXER_WEBHOOK_STALE_HOURS`) are documented in docs/ops/FINEXER_WEBHOOKS.md. |
| `FINEXER_PROVIDERS_TTL_HOURS` | `core/config.py` | absent (default `24`) | absent (default `24`) | optional; H19 — how long `list_providers()`'s Mongo-backed cache of GET /providers is trusted before a consent sync re-walks the full paginated list. |
| `STRIPE_SECRET_KEY` | `core/config.py` | absent | absent | optional; B5 billing, test-mode only today, no Stripe account exists yet (see DEPLOY.md's "Stripe setup checklist"). Never auto-generated, must come from Stripe's dashboard. Combined with `STRIPE_PRICE_IDS` below to derive `BILLING_ENABLED`. |
| `STRIPE_WEBHOOK_SECRET` | `core/config.py` | absent | absent | optional; the signing secret Stripe's dashboard issues once `POST /webhooks/stripe` is registered as an endpoint. Empty means the webhook route rejects every delivery with a 400 (fails closed, same shape as the missing-signature case) rather than skip verification the way `FINEXER_WEBHOOK_SIGNING_SECRET` does, since a Stripe webhook can grant real entitlements. |
| `STRIPE_PRICE_IDS` | `core/config.py` | absent | absent | optional; comma-separated `key=price_id` pairs. Each paid tier needs monthly (`lite`, `standard`, `connect`, `max`) plus `_annual` recurring prices (three_months dropped 2026-09-12, six_months dropped 2026-12-03 by B62; `<tier>_six_months` keys may stay set, they are read only so the webhook maps an existing six-month subscription, never for a new checkout); packs use `penny_small`, `penny_medium`, `penny_large`, `mcp_1000`. Statements is free. `BILLING_ENABLED` only goes true once `STRIPE_SECRET_KEY` and all 10 required price keys are present, so partial configuration stays "not live". |
| `PLAY_IAP_ENABLED` | `core/play_config.py` | absent (off) | absent (off) | **Runtime setting (database first), env fallback, deletable after release once set in /ops/health or the default is wanted (E10).** optional; C24 Google Play Billing master switch, default OFF (fail closed). Kevin turns it on once the products exist in Play Console, the service account has API access and the Pub/Sub push subscription is live. While off, `GET /billing/play/config` says `enabled: false`, and `POST /webhooks/google-play` and `POST /billing/play/purchase` answer 503. Setup list: docs/pricing/store-billing-c13.md section 9.6. |
| `PLAY_PACKAGE_NAME` | `core/play_config.py` | absent (default `co.uk.auriqltd.sorted` is correct) | absent (same default) | optional; the Android package the Developer API is queried for. A notification for any other package is refused (400). |
| `PLAY_PRODUCT_IDS` | `core/play_config.py` | absent | absent | optional; comma-separated `key=product_id` overrides of the shared store catalogue (`core/store_catalogue.py`: `sorted.<tier>.<period>`, `sorted.penny.<messages>`), same key vocabulary as `STRIPE_PRICE_IDS` (`lite`, `lite_annual`, ..., `penny_small`, `penny_medium`, `penny_large`; `<tier>_six_months` only overrides the legacy id). Only needed if a product was created under a different id. 6 subscriptions on sale (plus 3 legacy six-month ids resolved but never offered) and 3 one-time products, no Connect, no MCP pack. |
| `PLAY_SERVICE_ACCOUNT_FILE` | `core/play_config.py` | absent | absent | optional; absolute path to the Google Cloud service-account JSON key that has Play Developer API access (Play Console, Users and permissions). Preferred over `PLAY_SERVICE_ACCOUNT_JSON`. A secret: keep it outside the repo, mode 600, never printed. |
| `PLAY_SERVICE_ACCOUNT_JSON` | `core/play_config.py` | absent | absent | optional; the same key as inline JSON, for Railway where a file is awkward. A secret. Ignored when `PLAY_SERVICE_ACCOUNT_FILE` is set. |
| `PLAY_RTDN_OIDC_AUDIENCE` | `core/play_config.py` | absent | absent | optional; the audience set on the Pub/Sub push subscription's authentication (use the full push endpoint URL). With `PLAY_RTDN_OIDC_EMAIL` this makes the receiver require a Google-signed OIDC token. Setting only one of the two is treated as misconfigured (503), never as "no check". |
| `PLAY_RTDN_OIDC_EMAIL` | `core/play_config.py` | absent | absent | optional; the service-account email the push subscription authenticates as. The token's verified email must equal it. |
| `PLAY_RTDN_SHARED_SECRET` | `core/play_config.py` | absent | absent | optional fallback used only when OIDC is not configured: a token carried as `?token=` on the push URL (or the `X-Play-Rtdn-Secret` header), compared in constant time. A secret. With neither mode configured the receiver answers 503. |
| `PLAY_ACCOUNT_ID_SALT` | `core/play_config.py` | absent | absent | optional but required for Play purchases; the salt of the obfuscatedAccountId (a 64-character salted sha256 of the user id, never the email). Generate once (`openssl rand -hex 32`), never rotate (minted ids are stored, but a rotation would give the same user a different id for new purchases). A secret. |
| `PLAY_ALLOW_TEST_PURCHASES` | `core/play_config.py` | absent (default on: UAT host) | absent (default off: production host) | optional; whether licence-tester purchases (`testPurchase`) are accepted. Default is derived from `APP_URL` like `TRUELAYER_ENABLED`. Set `1` on production only to run the internal-track test script (docs/pricing/store-billing-c24-testplan.md) against it, and unset it afterwards. |
| `PLAY_TRIAL_OFFER_ID` | `core/play_config.py` | absent (default `free-trial`) | absent (same default) | optional; the offer id of the 14-day free-trial offer on every base plan. A purchase whose offer id (or offer tag) equals it, on its first billing cycle only (latest order id without a `..N` renewal suffix), is stored as `trialing` with `trial_ends_at` taken from `expiryTime`; the trial length is not checked. Must match what Kevin typed in Play Console. |
| `APPLE_IAP_ENABLED` | `core/config.py` | absent (off) | absent (off) | **Runtime setting (database first), env fallback, deletable after release once set in /ops/health or the default is wanted (E10).** optional; C21 master switch for iOS in-app purchase, default off (fail closed). While off `GET /billing/apple/account-token` mints nothing and says so, and `POST /webhooks/apple` answers 503. Turn on only once the 12 products exist in App Store Connect and Apple's root certificate is in `backend/app/certs/apple_roots/`. |
| `APPLE_PRODUCT_IDS` | `core/config.py` | absent | absent | optional; C21 overrides for individual store product ids, comma-separated `key=product_id` in the `STRIPE_PRICE_IDS` key vocabulary (`lite`, `lite_annual`, ..., `penny_small`, `penny_medium`, `penny_large`; `<tier>_six_months` only overrides the legacy id). Absent means the deterministic ids in `core/store_catalogue.py` (`sorted.<tier>.<period>`, `sorted.penny.<n>`). No Connect or MCP product exists. |
| `APPLE_BUNDLE_ID` | `core/config.py` | absent (default `co.uk.auriqltd.sorted` is correct) | absent (same default) | optional; C21 bundle id every App Store notification and transaction must carry. |
| `APPLE_ALLOWED_ENVIRONMENTS` | `core/config.py` | absent (derived: Sandbox) | absent (derived: Sandbox and Production) | optional; C21/C46 comma list of `Sandbox`, `Production`. Default is derived from `APP_URL`: UAT and local take Sandbox only, any other host takes both. Production accepts Sandbox on purpose (C46, Kevin's decision, 2026-11-20): TestFlight testers and App Review buy through Apple's Sandbox, so their purchases grant REAL access in production, recorded as test purchases (`is_test` and `apple_environment` on the subscription document, "Test purchase (Sandbox)" on /ops/people, never counted as paying, expiring on Apple's short sandbox schedule). A test purchase never replaces or outranks a live real subscription or a manual grant. Every other check (Apple JWS chain, bundle id, product id, appAccountToken) applies to Sandbox unchanged. Set `Production` only to turn this off. |
| `APPLE_ROOT_CERTS_DIR` | `core/config.py` | absent (default `backend/app/certs/apple_roots`) | absent (same default) | optional; C21 directory of pinned Apple root certificates (`.cer`, `.der`, `.crt`, `.pem`). Empty means every Apple payload is rejected and the receiver answers 503. |
| `IAP_REFUND_CLAWBACK` | `core/config.py` | absent (off) | absent (off) | optional; C21 / C13 section 8, Kevin's open decision. Off (the proposal): a refunded Penny pack keeps its remaining messages and the refund is only recorded. On: the pack's remaining balance is set to zero. Never affects subscription refunds. |
| `RECONCILE_SPREAD_MINUTES` | `core/config.py` | absent (default `210`) | absent (default `210`) | **Runtime setting (database first), env fallback, deletable after release once set in /ops/health or the default is wanted (E10).** optional; E2 — how many minutes of `task_reconcile_truelayer`'s 4-hourly run the spread is allowed to use. See DEPLOY.md's "Railway Pro and replicas (E2)" section. |
| `RECONCILE_MAX_PER_MINUTE` | `core/config.py` | absent (default `40`) | absent (default `40`) | **Runtime setting (database first), env fallback, deletable after release once set in /ops/health or the default is wanted (E10).** optional; E2 — the Finexer-safe sync-job ceiling per minute. Raise only once Finexer confirms a higher real rate limit. |
| `RECONCILE_MIN_GAP_SECONDS` | `core/config.py` | absent (default `2`) | absent (default `2`) | **Runtime setting (database first), env fallback, deletable after release once set in /ops/health or the default is wanted (E10).** optional; E2 — floor on the gap between any two spread-out reconcile jobs. |
| `SYNC_POLL_HOURS` | `services/runtime_settings.py` | absent (default `4`) | absent (default `4`) | **Runtime setting (database first), env fallback (E11).** optional; Finexer reconcile window in hours (1 to 24). The default equals today's 3 h 30 tier window; raising it widens the window for the paid tiers. Never polls a tier more often than its own window. |
| `SYNC_WEBHOOK_SAFETY_NET_HOURS` | `services/runtime_settings.py` | absent (default `0`, off) | absent (default `0`, off) | **Runtime setting (database first), env fallback (E11).** optional; 0 to 48. Above 0, polling only syncs a Finexer consent with no webhook and no sync in that many hours. Set from /ops/health only after production webhooks are measured (docs/ops/SYNC-STRATEGY.md). |
| `FINEXER_AUTO_SYNC_HOURS` | `services/runtime_settings.py` | absent (default `6`) | absent (default `6`) | **Runtime setting (database first), env fallback (A176).** optional; 0 to 720, 0 off. Hours Finexer waits between its own automatic bank syncs; set on each account at consent and by the backfill script. 6 keeps unattended access within four a day. |
| `FINEXER_RETRO_MONTHS` | `services/runtime_settings.py` | absent (default `0`, off) | absent (default `0`, off) | **Runtime setting (database first), env fallback (A182).** optional; 0 to 60, 0 sends nothing (the default until the contract is confirmed against the sandbox). Months of history requested as `retro_date` when a bank connection is made, so a connection can read more than Finexer's default 90 days. The bank's own maximum applies. New connections only. |
| `FINEXER_RECONFIRM_PROMPT_ENABLED` | `services/runtime_settings.py` | absent (default off) | absent (default off) | **Runtime setting (database first), env fallback (A182).** optional; bool. Switches on the in-app 90-day bank reconfirmation prompt, its push and `POST /auth/finexer/consents/{id}/reconfirm`. Leave off until Finexer approves the exact wording in writing (A6.2A); the stored date and the information lines stay live either way. |
| `MIN_APP_VERSION_IOS` | `services/runtime_settings.py` | absent (default empty, off) | absent (default empty, off) | **Runtime setting (database first), env fallback (H168).** optional; empty or a version such as `1.4.0`. iOS builds below it see the update screen. Fails open; only builds released after H168 send a version. |
| `MIN_APP_VERSION_ANDROID` | `services/runtime_settings.py` | absent (default empty, off) | absent (default empty, off) | **Runtime setting (database first), env fallback (H168).** optional; as `MIN_APP_VERSION_IOS`, for Android builds. |
| `LATEST_APP_VERSION_IOS` | `services/runtime_settings.py` | absent (default empty, off) | absent (default empty, off) | **Runtime setting (database first), env fallback (H172).** optional; empty or a version such as `1.5.0`. iOS builds below it get `update_available` and a gentle dismissible prompt. Fails open. |
| `LATEST_APP_VERSION_ANDROID` | `services/runtime_settings.py` | absent (default empty, off) | absent (default empty, off) | **Runtime setting (database first), env fallback (H172).** optional; as `LATEST_APP_VERSION_IOS`, for Android builds. |
| `SENTRY_DSN` | `core/observability.py` (via `main.py`) | absent | absent | optional; E6. Error monitoring is initialised only when this is set, with strict scrubbing, no session replay and traces at 0.1 at most. See `docs/ops/OBSERVABILITY.md`. |
| `APP_ENV` | `core/observability.py` | absent (derived from `APP_URL`, so `uat`) | absent (derived, `production`); set `production` explicitly | optional; E6. Sentry environment tag, `uat` or `production`. |
| `RELEASE_SHA` | `core/observability.py` | absent (falls back to `git rev-parse HEAD`) | absent (Railway's `RAILWAY_GIT_COMMIT_SHA` is used) | optional; E6. Full git SHA tagged on every Sentry event and shown on `/ops/health`. |
| `SENTRY_ORG`, `SENTRY_PROJECTS` | `services/host_metrics.py` | absent | absent | optional; E6. Org slug and comma-separated project slugs used to build the "Sentry issues" links on `/ops/health`. Not secrets. |
| `SENTRY_USER_HASH_SALT` | `core/observability.py` | absent (set it whenever a DSN is set) | absent (set it whenever a DSN is set) | **required wherever `SENTRY_DSN` is set**; E6. Salt for the pseudonymous user id on Sentry events and `uid_hash`. Unset means no user id is tagged (a warning is logged at start-up). |
| `NEXT_PUBLIC_SENTRY_DSN`, `NEXT_PUBLIC_APP_ENV`, `NEXT_PUBLIC_RELEASE_SHA` | `frontend/instrumentation-client.ts`, `next.config.ts`, `build-mobile.sh` | absent | absent | optional; E6. Web and app Sentry DSN (build time), environment tag and release SHA (derived when unset). `SENTRY_AUTH_TOKEN` enables source map upload at build time only. |
| `RAILWAY_API_TOKEN` | `services/health/external.py` | absent | absent | optional; E7. Railway *project* token for the read-only service and deployment status on `/ops/health`. Unset means "Not configured". Never logged or returned. `RAILWAY_API_URL` overrides the GraphQL endpoint. |
| `VERCEL_API_TOKEN`, `VERCEL_PROJECT_ID`, `VERCEL_TEAM_ID` | `services/health/external.py` | absent | absent | optional; E7. Read-only deployment status and counts on `/ops/health` (both token and project id are needed; team id optional). The billing API is not called. `VERCEL_API_URL` overrides the endpoint. |
| `HEALTH_EXTERNAL_CALLS` | `services/health/base.py` | absent | absent | optional; E7. Set to `0` to stop every third-party call from the health collectors (the tests set it). |
| `LLM_MONTHLY_BUDGET_USD`, `MONGO_STORAGE_LIMIT_MB` | `services/health/llm.py`, `mongo.py` | absent | absent | **Runtime setting (database first), env fallback, deletable after release once set in /ops/health or the default is wanted (E10).** optional; E7. Turn model spend and database size into warn (75%) and crit (100% / 90%) statuses on `/ops/health`; unset means the figures are shown without a status. |
| `HEALTH_API_SAMPLER` | `main.py` | absent | absent | optional; E7. Set to `0` to stop the API process writing its 5 minute `api_latency` trend sample. |
| `ALERTS_ENABLED`, `ALERT_COOLDOWN_HOURS`, `ALERT_WARN_STREAK`, `ALERT_HOURLY_CAP` | `services/health/alerts.py` | absent (off) | absent (off) | **Runtime setting (database first), env fallback, deletable after release once set in /ops/health or the default is wanted (E10).** optional; E8. Master switch (default off) and throttle for push alerts to the account owner: hours before the same alert repeats (default 6), consecutive warn samples before a warn alerts (default 3), and the cap of alert pushes per hour (default 5). Disabled sends nothing and writes no alert state; the new-error-type baseline (`error_types_seen`) is still recorded so enabling later is silent. |
| `ALERT_ERROR_RATE`, `ALERT_SYNC_FAILURES` | `services/health/alerts.py` | absent | absent | **Runtime setting (database first), env fallback, deletable after release once set in /ops/health or the default is wanted (E10).** optional; E8. Thresholds for the API 5xx share (default 0.10) and failed bank-sync connections in 24 h (default 5). |
| `SENTRY_ENV` | `core/observability.py` | absent | absent | legacy name for `APP_ENV`; `vps` maps to `uat`. Only read when `SENTRY_DSN` is set. |
| `ENABLE_API_DOCS` | `routers/truelayer.py` | absent | absent, must stay absent | flag; H164: no longer controls `/docs`, `/redoc` or `/openapi.json`. Those are served in every environment (UAT and production alike) to the verified `PRIMARY_EMAIL` owner session only, 404 for everyone else (`routers/api_docs.py`); setting this flag does not open them to anyone. It now only registers the dev-only TrueLayer test-callback route. Keep unset on deployed environments. The owner opens the docs in a browser by `POST /ops/docs-session` (bearer, sets a 1 hour HttpOnly cookie read by the three docs routes only), or with a bearer header. Read-only inspection of the owner's own documents: `GET /ops/inspect` (fixed list, limit up to 100, 30 requests a minute). |
| `DEV_MODE` | `main.py` | absent | absent, must stay absent | flag; dev-only behaviour. Keep unset in production. |
| `TOKEN_ENCRYPTION_KEY` | `core/crypto.py` | absent (falls back to `backend/.token_key`) | present | optional on UAT (file fallback), present on Railway (no persistent filesystem), encrypts stored bank tokens at rest. |
| `TOKEN_ENCRYPTION_KEY_PREVIOUS` | `core/crypto.py` | absent | absent (set only during a rotation) | optional; A171. The outgoing token key: ciphertext under it stays readable, new ciphertext is written under `TOKEN_ENCRYPTION_KEY` only. Remove once `backend/scripts/reencrypt_tokens.py` reports zero remaining. |
| `REPO_ROOT` | `routers/ops.py` | absent (defaults to this repo) | absent | optional; test/override only, not meant to be set in either real environment. |
| `BACKLOG_ROOT` | `services/backlog.py` | absent (defaults to `/root/ai-wealth-dashboard`) | absent | optional; test override only, never meant to be set outside pytest. |

**Finexer consent revocation (A157).** Every revoke (disconnect, account erasure, last-account delete, B45 downgrade, nightly orphan sweep) goes through `retention.revoke_finexer_consent_remote`, which calls Finexer's documented `POST /consents/{id}/revoke` (Basic auth, `FINEXER_API_KEY` as username); `DELETE /consents/{id}` is not a Finexer endpoint and must not be used. A revoke counts as success only when the response is 2xx and the returned consent `status` is `canceled`, or on a 404 that a follow-up `GET /consents/{id}` confirms is gone or canceled; anything else leaves an `orphaned_revocations` retry marker.

### Bot/service credentials (A28, replaces `BOT_SECRET`)

Not an environment variable at all, so it doesn't appear in the table
above or get tracked by `scripts/env_drift.py`. A28 (2026-09-14) replaced
the single static `BOT_SECRET` — one shared string, no expiry, no
scoping, and (the actual defect) `core/auth.py` resolved it to Kevin's
own identity, `{"email": "kevin.maingi12@gmail.com", ...}`, so the same
string could read or write anything Kevin's own session could — with
named, scoped, individually revocable credentials stored in Mongo
(`bot_credentials` collection, see `app.core.bot_credentials`'s module
docstring for the full design).

A resolved bot credential principal is `{"name": "Bot", "email": None,
"bot_name": <name>, "scopes": {...}}` — `email` is always `None`, never a
real address, which is what stops a credential impersonating a real user:
almost every route in this app scopes its Mongo reads/writes to
`user["email"]`, and a bot credential simply cannot supply one. A bot
credential can only ever reach the small, explicit list of routes in
`app.core.bot_credentials.ROUTE_SCOPES` (today: `POST /admin/sync-all`,
`GET /admin/llm-usage`, `GET /admin/sync-stats`,
`POST /admin/finexer/providers/refresh`,
`PATCH /subscription/admin/set-tier`, `POST /subscription/admin/topup`,
`/admin/broadcast*`, `/admin/allowlist*`), each gated by one of the
scopes in `app.core.bot_credentials.SCOPES`; every other route (including
`POST /admin/fix-card-transactions`, which acts on "the caller's own
account", and `GET /mcp` / `GET /mcp/audit`, which used to be reachable
with `BOT_SECRET` and read Kevin's own MCP data) closes the door on a bot
credential entirely, however broad its scopes.

**Rotation** (no redeploy, no env var, no restart):

```bash
# mint (prints the raw token exactly once, never stored anywhere)
backend/.venv/bin/python scripts_bot_credential.py create --name usage-dashboard --scopes admin:usage
# hand the new token to whatever was calling the old one, then:
backend/.venv/bin/python scripts_bot_credential.py revoke --name usage-dashboard-old
# list every credential (name/scopes/timestamps, never the token itself)
backend/.venv/bin/python scripts_bot_credential.py list
```

Every lookup is a live Mongo read (`bot_credentials_col.find_one`, keyed
by the SHA-256 hash of the token, same doctrine as `oauth_tokens_col`), so
a `create` or `revoke` takes effect on the very next request — there is
nothing cached, nothing to restart.

**Break-glass for Kevin**: every bot-eligible route also accepts Kevin's
own real session (the normal Google/Apple sign-in flow everything else in
this app already uses, itsdangerous-signed, expiring, never a static
secret) as a fallback if every bot credential were ever revoked or the
credential store were unreachable — see `admin.py`'s `admin_sync_all`,
`subscription.py`'s `admin_set_tier`/`admin_topup`, and the existing
bot-or-owner gates in `admin_usage.py`/`broadcast.py`/`admin_allowlist.py`.
This is not "the old secret under a new name": it requires a real,
already-authenticated owner login, it only ever resolves to Kevin's own
identity (never a bot masquerading as him), and it's the exact same
break-glass every other owner-only surface in this app (`/ops/go-live`)
already relies on — nothing new was added to make this possible, A28 just
made sure it stayed available on the two routes (`admin_sync_all`,
`subscription` admin) that had previously been bot-only with no owner
fallback at all.

### Present but not read by `backend/app` (legacy / standalone scripts)

These names show up in `backend/.env` and/or Railway today but are not
read anywhere under `backend/app`, they belong to standalone collector
scripts run outside the API process, or are orphaned. Listed here so
`env_drift.py` has a complete manifest and doesn't flag them as unknown
forever.

| Variable | Read in | UAT (VPS backend/.env) | Production (Railway, both services) | Notes |
|---|---|---|---|---|
| `FUEL_FINDER_CLIENT_ID` | `backend/fuel_finder_collector.py`, `backend/spike_fuel_finder*.py` | present | present | optional; standalone fuel-price collector script, not part of the API process. |
| `FUEL_FINDER_CLIENT_SECRET` | same as above | present | present | optional; see above. |
| `ALLOWED_EMAILS` | removed in A174, no longer read by `backend/app` (`core/config.py` only logs a one-line warning if it is still set) | absent | absent | REMOVED, delete it. The sign-up allow list lives only in the `allowed_signups` Mongo collection (managed from `/ops/go-live`'s Allowlist section). `env_drift.py` flags it as `unexpected` while it is still set. Runbook, same order for UAT and production: (0) compare the environment's first `ALLOWED_EMAILS` entry with the `PRIMARY_EMAIL` default and, if they differ, set `PRIMARY_EMAIL` on Railway (both services) first. (1) BEFORE releasing, run `backend/.venv/bin/python backend/scripts/migrate_allowed_emails.py` against that environment (needs only its `MONGO_URI`/`MONGO_DB` and the old `ALLOWED_EMAILS` exported; dry run first, then `--apply`; idempotent, counts only, never prints addresses, skips the owner); the invited docs are harmless to old code. (2) Release. (3) Verify the entries on `/ops/go-live`. (4) Delete `ALLOWED_EMAILS` on Railway (both services), Vercel and UAT `backend/.env`. Migrated entries are ordinary revocable entries; only `PRIMARY_EMAIL` is protected. |
| `TOKEN_KEY` | not read anywhere under `backend/` (the real name is `TOKEN_ENCRYPTION_KEY`, see above) | absent | absent, removable | orphaned (A171 re-confirmed by grep): delete it from both Railway services. `backend/.token_key` (the FILE) is NOT orphaned: it is UAT's live encryption key, `core/crypto.py` still falls back to it, so it stays. |
| `YAPILY_APP_UUID` | removed by A171 (no reader remains) | absent | absent, removable | Yapily code deleted; delete from `backend/.env` and Railway. The `yapily_*` collections remain as data only. |
| `YAPILY_SECRET` | removed by A171 | absent | absent, removable | as above. |
| `YAPILY_BASE_URL` | removed by A171 | absent | absent, removable | as above. |
| `MONO_SECRET_KEY` | removed (Kenya removed by A98, no reader) | absent | absent, removable | delete from `backend/.env` and Railway. |
| `MONO_PUBLIC_KEY` | removed (A98) | absent | absent, removable | as above. |
| `BOT_SECRET` | removed (A28 replaced it; nothing reads it) | absent | absent, removable | delete from `backend/.env` and Railway. |

## Frontend

| Variable | Read in | UAT (frontend/.env.local, build-time) | Production (Vercel) | Notes |
|---|---|---|---|---|
| `BACKEND_URL` | `next.config.ts` (API rewrite target), `app/auth/*/callback/route.ts` | absent (defaults to `http://localhost:8000`, correct on this VPS) | present | required on Vercel: serverless functions can't reach `localhost`; optional on UAT because the default is already correct. |
| `API_PROXY_SECRET` | `frontend/proxy.ts` | absent | present (production only) | optional; A110, the frontend half of backend's `TRUSTED_PROXY_SECRET` (see that row in the Backend table above), same value on both platforms, generate once with `openssl rand -hex 32`. Server-only: deliberately NOT a `NEXT_PUBLIC_` variable, so it is never bundled into client JavaScript. `frontend/proxy.ts` (matched to `/api/:path*` only) reads it fresh per request and, when set, adds it as the `X-Sorted-Proxy-Auth` request header on the outgoing rewrite to the backend; when unset (UAT, local dev) the proxy adds no header and every request behaves exactly as it did before A110. Never runs at all under `MOBILE_EXPORT` (a static export has no server, hence no proxy/middleware step), which is fine: the mobile apps reach the backend directly and are meant to fall back to plain `TRUSTED_PROXY_HOPS`, not this header. |
| `NEXT_PUBLIC_API_URL` | `lib/api.ts` | absent (defaults to `/api`, proxied by the rewrite) | absent (same default) | optional; leave unset everywhere. |
| `NEXT_PUBLIC_BUILD_TAG` | `lib/buildTag.ts`, `next.config.ts` | absent (computed automatically from git SHA) | absent (computed from `VERCEL_GIT_COMMIT_SHA`) | optional; only set to override the computed build tag. |
| `NEXT_PUBLIC_TRUELAYER_PICKER` | `next.config.ts` (A67 moved it here from `lib/featureFlags.ts`) | present (`on`) | **absent, must stay absent** (A67) | flag; UAT keeps the legacy TrueLayer picker reachable for testing, production does not have it at all. Read at config-load time and inlined as `NEXT_PUBLIC_LEGACY_BANK_ID` / `NEXT_PUBLIC_LEGACY_BANK_NAME` (empty strings when off) rather than as a boolean a component branches on, because a boolean did not achieve absence: a production build still shipped the menu entry, its "Add Bank via TrueLayer" label and `/auth/truelayer/*` endpoint paths verbatim, gated only by a `&&`. `frontend/lib/legacyBankProvider.ts` derives everything from those two values. `frontend/scripts/build-mobile.sh` and `codemagic.yaml` set this exactly as before; only the module that reads it changed. Not set on Vercel production, and `scripts/release.py check` now goes RED if it ever is. |
| `NEXT_PUBLIC_MCP_CONNECTOR` | `lib/featureFlags.ts` | present (`on`) | **absent, must stay absent** | flag; A17 doctrine: the MCP connector UI must stay off in production until sign-off. UAT having it on is expected and fine. Mobile builds (Codemagic, local Android APK) don't read `frontend/.env.local` at all, `frontend/scripts/build-mobile.sh` sets this itself per `MOBILE_TARGET`/`MOBILE_API_BASE` (same UAT-on/prod-off split), and `codemagic.yaml`'s `ios-capacitor` workflow sets it explicitly too, `ios-capacitor-prod` never does (F17, 2026-09-10; before that the flag could never reach a mobile bundle at all). |
| `NEXT_PUBLIC_MCP_URL` | `lib/featureFlags.ts` | absent today (default `https://api.wealth.auriqltd.co.uk/mcp`); should be set to `https://uat.wealth.auriqltd.co.uk/api/mcp` alongside `NEXT_PUBLIC_MCP_CONNECTOR=on` | absent (same default) | optional (F8); the connect-instructions URL shown in Settings' "Connected assistants" empty state, mirrors the backend's `MCP_PUBLIC_URL`. Same mobile-build story as `NEXT_PUBLIC_MCP_CONNECTOR` above: `build-mobile.sh` and the `ios-capacitor` Codemagic workflow set it to `https://uat.wealth.auriqltd.co.uk/api/mcp` for UAT mobile targets, unset (falls back to the prod default, harmless since the connector is off) for prod (F17). |
| `NEXT_PUBLIC_WEB_PRODUCT` | `lib/webProduct.ts` | absent | absent | set to `off` on Vercel production (owner-only web app, A10); takes effect at the next release (a frontend build-time flag, so it needs a fresh production build). Never set it on UAT or a mobile build, see DEPLOY.md "Web product flag". The owner signs in at the unlinked path `/owner` (`OWNER_SIGNIN_PATH` in `lib/ownerSignIn.ts`, A206). |
| `NEXT_PUBLIC_APP_STORE_URL` | `lib/webProduct.ts` | absent | absent | optional; unset until the App Store listing exists. |
| `NEXT_PUBLIC_PLAY_STORE_URL` | `lib/webProduct.ts` | absent | absent | optional; unset until the Play Store listing exists. |

Vercel carries only `BACKEND_URL` in both Production and Preview today
(confirmed 2026-09-08 via `vercel env ls production` / `vercel env ls
preview`, project `kev0h1s-projects/ai-wealth-dashboard`), every
`NEXT_PUBLIC_*` flag above is unset there, which is the intended state for
all of them right now.

A97: `/design` and its preview routes are available anonymously on UAT only.
With `NEXT_PUBLIC_APP_ENV=production` or `VERCEL_ENV=production`, the build
replaces preview route modules with 404s before resolving their imports, so
preview clients and fixture prose are absent from the emitted bundles. This
applies to Turbopack, webpack and production mobile exports. Vercel's production
marker takes precedence over a conflicting public environment tag. Local and
self-hosted builds keep the existing UAT default; set `NEXT_PUBLIC_APP_ENV=production`
when building a production deployment outside Vercel. Board preview fixtures must
use synthetic examples: the `check:design-no-live-data` gate rejects live data access and
recognisable pasted internal board text.

## Release tooling (`scripts/release.py` only, not tracked by `env_drift.py`)

These two names live only in the shell environment of whatever runs
`scripts/release.py deploy` from the shared tree (this VPS, operator shell);
they are not part of `backend/.env`, `frontend/.env.local`, a Railway
service, or the Vercel project, so `env_drift.py` (which only diffs those
four places) does not know about them and never will. Listed here anyway so
the manifest has a complete picture of everything `deploy` reads.

| Variable | Read in | Present today | Notes |
|---|---|---|---|
| `CODEMAGIC_API_TOKEN` | `scripts/release.py` (`_codemagic_trigger_prod_build` / equivalent helper) | absent | optional; a Codemagic personal API token. When set together with `CODEMAGIC_APP_ID`, `deploy` POSTs to `https://api.codemagic.io/builds` after tagging a successful release to start the `ios-capacitor-prod` workflow on `release`, then `android-capacitor-prod` (C11) the same way (see DEPLOY.md's "Release trigger"). Missing it just means `deploy` warns and skips the trigger, it never fails the deploy. Never printed or logged by `release.py`. |
| `CODEMAGIC_APP_ID` | `scripts/release.py` | absent | optional; the Codemagic application id for this repo (Codemagic UI: App settings -> General -> App ID), paired with `CODEMAGIC_API_TOKEN` above. |

## Edge and transport hardening (A27, 2026-09-14)

Not an environment variable either — recorded here for the same reason as
the A28 section above (this file is where operational decisions like this
get written down). Closes three gaps found by probing both live hosts on
2026-09-14: production sent only `Strict-Transport-Security` (no
`includeSubDomains`/`preload`, no CSP, no frame protection, no
`X-Content-Type-Options`, no `Referrer-Policy`, no `Permissions-Policy`);
the Railway API sent no security headers at all; and `core/ratelimit.py`'s
`RULES` covered only seven auth/webhook/push prefixes, so every data
endpoint was unlimited (masked only by `ALLOWED_EMAILS` keeping sign-up
closed to ten addresses — a protection D1 will remove).

**Frontend headers** (`frontend/next.config.ts`'s `securityHeaders()`,
production builds only): HSTS with `includeSubDomains; preload`,
`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`,
`Referrer-Policy: strict-origin-when-cross-origin`, a `Permissions-Policy`
that locks down every browser feature this app doesn't use, and a CSP.
**The CSP's `script-src` and `style-src` both need `'unsafe-inline'`** —
verified against a real build in headless Chrome, console inspected
2026-09-14. `style-src` needs it because this app sets React
`style={{...}}` on 150+ components (renders as inline `style="..."`
attributes, no practical hash/nonce mechanism for that). `script-src` needs
it because Next.js's own App Router injects `self.__next_f.push(...)`
React Server Components flight-data scripts inline on every page, with
content that differs per page/build — a hash allow-list can't cover that,
and the nonce-based fix (`middleware.ts` + `headers()` read in
`app/layout.tsx`) would force this app's ~80 currently-statically-generated
routes into per-request dynamic rendering (layout.tsx wraps every route),
which is a real performance regression this item judged not worth paying
for a header that's defence in depth, not the only thing between an
attacker and a script tag. If that tradeoff is ever revisited, the nonce
pattern is documented at
https://nextjs.org/docs/app/guides/content-security-policy. Every other CSP
directive is `'self'`-only (no external script/style/image/font/connect
targets — bank logos, API calls and everything else this app loads are
same-origin). `output: 'export'` (Capacitor/MOBILE_EXPORT) doesn't support
`headers()` at all, so the mobile shells carry whatever headers wrap the
static bundle, not these.

**Backend headers** (`backend/app/core/security_headers.py`, registered as
the OUTERMOST middleware in `app.main.build_app` — every response this
process sends carries these, including a 401 from `auth_middleware` and a
429 from the rate limiter): the same HSTS/nosniff/DENY/Referrer-Policy/
Permissions-Policy as the frontend, plus a CSP of
`default-src 'none'; frame-ancestors 'none'; base-uri 'none'` — the
strictest possible shape, since this API only ever serves JSON (to the
Next.js `/api` rewrite or the MCP connector), never HTML for a browser to
render. CSP is skipped specifically for `/docs`/`/redoc`/`/openapi.json`
(Swagger UI, `ENABLE_API_DOCS`-gated, must stay unset in production) so it
doesn't break if that flag is ever turned on locally.

**Catch-all rate limit** (`app.core.ratelimit`
`CATCH_ALL_IP_LIMIT`/`CATCH_ALL_USER_LIMIT`/`EXPENSIVE_PREFIXES`, wired into
`app.core.auth.auth_middleware`): every request reaching a protected route
not already covered by a `RULES` entry is now bounded two ways on the same
request — 600/60s keyed by IP (checked before the bearer token is even
validated, so a caller spamming garbage tokens is bounded too, not just one
who resolves to a real identity), and 300/60s keyed by the resolved
identity (a real user's email, or a bot credential's name — A28) once the
token validates, tighter to 30/60s for a named set of expensive endpoints
(`/transactions/search`, `/safe-to-spend`, `/cashflow`, `/spend/verdict`,
`/money-shape`, `/savings-insights`). Chosen against a real reading of a
Home screen load (`app/components/HomePage.tsx` alone issues 6 requests on
mount, plus its child components and the idle `/spend` prefetch — on the
order of 10-15 total): the general limit leaves roughly 20x that headroom
for a few reloads inside a minute, the expensive-endpoint limit still
covers several page loads. `/mcp` is deliberately excluded — F7 already
gave the MCP connector its own per-principal burst/daily limits, keyed by
OAuth `client_id`/`uid`, tuned for that surface; stacking an uncoordinated
second limit on the same traffic would just be confusing.

**Redis-unavailable fallback, chosen direction: degrade, not fail open or
fail closed.** When Redis is unreachable, every rule in `ratelimit.py`
(the pre-existing auth/webhook rules and this catch-all alike) falls back
to an in-process deque — this was already true before A27, and A27
deliberately keeps it rather than changing direction. Concretely: a rate
limit check NEVER raises (a Redis exception is caught and treated as "use
the local path"), and the local path still enforces the SAME limit, just
per-process rather than shared. On today's single Railway replica that is
exactly as safe as the Redis path; once E5 adds replicas, a Redis outage
would let the effective limit become (per-replica limit × replica count)
for as long as it lasts — looser than intended, but never unenforced, and
never a hard failure. The alternative (fail closed: reject every request
while Redis is down) was rejected for a financial app specifically because
this rate limiter is defence in depth behind real authentication and
authorisation, not the primary access control — turning a transient Redis
blip into a total outage for every real user trying to see their own bank
data is a worse failure mode than a temporarily looser abuse bound.

**Explicitly NOT done here, Kevin's own decisions**: Vercel Firewall rule
configuration, and whether Cloudflare goes in front of the Railway API.
Both are infrastructure/vendor decisions outside this item's scope; see the
A27 backlog note.

## Known drift (2026-09-08)

- **`FCM_PROJECT_ID`, `APNS_KEY_ID`, `APNS_TEAM_ID`, `APNS_AUTH_KEY`**:
  present on UAT (the APNs key is the `.p8` file on this VPS, not an env
  var), absent on Railway. Railway has no persistent filesystem, so the
  file-based fallback that works on UAT does nothing in production: set
  `APNS_AUTH_KEY` (the `.p8` file's contents, not a path) alongside
  `APNS_KEY_ID` and `APNS_TEAM_ID` on both Railway services.
- **`FCM_SERVICE_ACCOUNT_JSON`** same shape as above: UAT uses the
  `.fcm_service_account.json` file, production needs the whole JSON body
  set as this env var (`FCM_PROJECT_ID` is already present on UAT but
  still needs setting on Railway too).
- **`BOT_SECRET`**: retired 2026-09-14 (A28). It is no longer read anywhere
  in `backend/app` — see "Bot/service credentials" below for its
  replacement. If it is still set in `backend/.env` or on either Railway
  service, that is harmless (nothing reads it) but should be cleared out
  next time either is touched, so it doesn't get mistaken for something
  live.
- Net effect of the first two points above: **production push
  notifications are unconfigured** (`APNS_CONFIGURED` / `FCM_CONFIGURED`
  both evaluate false with these unset). Not a regression, production has
  simply never had these set, but it blocks real push delivery once
  traffic moves off UAT.
- **`MCP_CONNECTOR_ENABLED`** (Railway) and **`NEXT_PUBLIC_MCP_CONNECTOR`**
  (Vercel) being absent is *intentional*, not drift, see A17 in the
  backlog. Do not "fix" this by setting them.
- **`STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, `STRIPE_PRICE_IDS`** being
  absent everywhere is also *intentional*, not drift, B5 (2026-09-09): no
  Stripe account exists yet. `BILLING_ENABLED` correctly evaluates false
  with these unset, and GET /subscription's `billing_live` follows it, so
  the frontend keeps showing "Available soon". See DEPLOY.md's "Stripe
  setup checklist" for what to do once the account exists.
- **`TOKEN_KEY`** (Railway only) is an orphaned name nothing in
  `backend/app` reads; see the legacy-scripts table above. `MONGO_DB` used
  to sit alongside it (nothing read it either) but H90 (2026-09-28) wired
  it up — see its own row in the Backend table above — so it is no longer
  in this bucket.
- **`TRUELAYER_CLIENT_ID`, `TRUELAYER_CLIENT_SECRET`,
  `TRUELAYER_REDIRECT_URI`, `TRUELAYER_WEBHOOK_SECRET`** are still set on
  both Railway services and are now expected `absent` there (A67,
  2026-09-21), so `env_drift.py` reports them as `unexpected` rather than
  `ok`. That is real drift to be worked off, not a manifest mistake:
  TrueLayer is a UAT-only provider. Clearing them off Railway is Kevin's
  own step on live infrastructure; nothing in this repo does it, and
  `scripts/release.py check` shows a RED `truelayer_absent` row until it
  happens. Production is already safe in the meantime — the backend mounts
  no TrueLayer routes when `APP_URL` is the production host, and a
  production frontend build contains no TrueLayer identifier at all — so
  these are unused credentials sitting on live infrastructure, not a live
  code path. This entry also resolves the contradiction this file used to
  carry, where the four backend rows said `present` in production while the
  `NEXT_PUBLIC_TRUELAYER_PICKER` row said production was Finexer-only.
- Vercel was previously unverifiable from this VPS because the CLI
  wasn't linked; it now is (`vercel link --yes --project
  ai-wealth-dashboard` from a scratch directory, never `frontend/`), and
  confirms Vercel production/preview carry only `BACKEND_URL`.

## Secret rotation (A26)

Names only below, as everywhere else in this file — never a value.

**Mechanics common to every row in the table:** a secret lives in up to
three places (UAT's `backend/.env`/`frontend/.env.local` on this VPS, the
two Railway services, the Vercel project); rotating it means generating a
new value, writing it to every place that variable is `present` per the
tables above, and restarting/redeploying so the new value is actually
picked up: `systemctl restart wealth-api`/`wealth-worker`/`wealth-frontend`
on the VPS (per CLAUDE.md, only after the corresponding code change, but a
plain env-value rotation with no code change still needs the restart to
pick up the new value), `railway variables set --service <name> KEY=...`
(or the Railway dashboard) followed by a redeploy of that service, and
`vercel env rm`/`vercel env add` (or the dashboard) followed by a Vercel
redeploy. **Who can do it, for every row below:** today, only Kevin — he is
the sole operator with VPS root, Railway project, Vercel project and every
third-party dashboard access; there is no delegated ops role yet, and
`BOT_SECRET`'s replacement (A28) doesn't change who administers secrets,
only how the bot-route credential itself works.

| Variable | How to rotate | What breaks while rotating |
|---|---|---|
| `MONGO_URI` | Production only, via the Atlas dashboard: create a new database user (or rotate the existing user's password), update the connection string on both Railway services, then remove the old user once both are confirmed on the new one. UAT's `mongod` has no authentication configured, so there is no credential to rotate there; if that ever changes, rotate it independently, it is a separate database, not the same value. | Every DB-touching request on the service being rotated fails until every process (API, worker) has the new URI and has restarted; do not remove the old Atlas user until both are confirmed rotated, or you can lock yourself out mid-rotation. |
| `OPENROUTER_API_KEY` | OpenRouter dashboard: generate a new key, update everywhere, revoke the old key once confirmed. | Penny chat, categorisation, savings insights and every other LLM call fail (each has its own try/except, so this degrades those features rather than crashing the whole app, but it's a real feature outage while unrotated). |
| `TAVILY_API_KEY` | Tavily dashboard: generate a new key, update, revoke old. | Savings-insight web lookups fail; the rest of the app is unaffected. |
| `LOGODEV_TOKEN` | Logo.dev dashboard: generate a new token, update, revoke old. | Merchant logos silently degrade to initials (this is the documented no-token fallback, so a rotation gap here is low-severity by design). |
| `REDIS_URL` | Two separate instances, rotated independently: production's is the Railway Redis plugin, provisioned for both Railway services (`ai-wealth-dashboard`, `worker`); UAT's is a local, Docker-proxied `redis:7-alpine` container on this VPS, started with `--requirepass`, so UAT's `REDIS_URL` also carries a credential. Rotating either means recreating/repointing that instance and updating this URI wherever it's `present` for that environment; on UAT specifically, that means changing the container's `--requirepass` value and `backend/.env`'s `REDIS_URL` together, then restarting `wealth-api` and `wealth-worker` to pick up the new value. | Rate limiting falls back to the in-process, per-replica approximation (A27's territory); the OAuth pending-request store and any other Redis-backed cache fall back to their own in-process equivalents; background job queueing (arq) has no in-process fallback and stops working entirely until every worker has the new URL. |
| `BOT_SECRET` | Retired (A28): nothing reads it. Do not rotate, delete it from `backend/.env` and both Railway services. | Nothing. |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` | Google Cloud Console (the OAuth 2.0 client under this project): rotate the client secret (the client ID itself rarely needs to change), update everywhere. | New Google sign-ins fail until rotated; existing signed-in sessions are unaffected (this is only used at the sign-in exchange, not on every request). |
| `SESSION_SECRET` | Dual-key window (A171), so a rotation does not sign everyone out. Runbook: (1) generate a new value; (2) on every service that has it, set `SESSION_SECRET_PREVIOUS` to the OLD value, `SESSION_SECRET_PREVIOUS_UNTIL` to a date (`YYYY-MM-DD`) no later than 7 days ahead (the session lifetime, `SESSION_MAX_AGE`), and `SESSION_SECRET` to the NEW value; (3) redeploy/restart every service together; (4) after that date the previous key is ignored automatically even if still set, so remove both `_PREVIOUS` variables at the next deploy. The previous key only verifies, nothing is ever signed with it, and the current key always verifies. This is the only HMAC use of `SESSION_SECRET` (webhook secrets and signing secrets are separate variables). On UAT the key is `backend/.session_secret` unless the env var is set; rotate there by writing the old value to `SESSION_SECRET_PREVIOUS` first. If the old key was LEAKED, do not use a window: set the new key only and accept the sign-out of every user. | Within the window: nothing. A token signed by the previous key stops working the day after `SESSION_SECRET_PREVIOUS_UNTIL`, so that user signs in again. With no window: every signed-in user, on every surface, is signed out. |
| `TRUELAYER_CLIENT_ID` / `TRUELAYER_CLIENT_SECRET` | TrueLayer console: rotate the client secret, update everywhere, and confirm the redirect URI registration still matches `TRUELAYER_REDIRECT_URI`. | New bank connections via TrueLayer fail (invalid_client) until rotated; existing connections' stored, encrypted access/refresh tokens are unaffected (they were issued under the old credential but TrueLayer doesn't invalidate already-issued user tokens when the *app's own* client secret rotates). |
| `TRUELAYER_WEBHOOK_SECRET` | Generate a new random value, update the URL-embedded secret in TrueLayer's webhook configuration (console) and here at the same time — they must change together, since the value IS the URL path segment. On UAT this falls back to `backend/.webhook_secret` if unset. | TrueLayer webhook deliveries 401 and are dropped until both sides (TrueLayer's console and our env var) agree on the new value; syncs still happen on the next scheduled reconcile job, so this degrades freshness, it doesn't lose data. |
| `VAPID_PRIVATE_KEY` | Generate a fresh VAPID keypair (`py_vapid` or any standard tool), update. On UAT this falls back to `backend/.vapid_private_key` if unset. | Every existing web-push subscription becomes invalid (VAPID keys are what browsers use to verify the push sender) — users need to be re-subscribed; there is no seamless rotation for web push, this is an expected one-time break. |
| `APNS_KEY_ID` / `APNS_TEAM_ID` / `APNS_AUTH_KEY` (the `.p8` key, held as a file on UAT and as this env var's contents on Railway) | Apple Developer portal: revoke the old key, create a new APNs Auth Key, update `APNS_KEY_ID` and the key contents everywhere (`backend/.apns_auth_key.p8` on UAT, `APNS_AUTH_KEY` on Railway). `APNS_TEAM_ID` itself never needs rotating (it's the Apple team id, not a secret). | iOS push notifications fail until rotated; nothing else. |
| `FCM_SERVICE_ACCOUNT_JSON` (and the file-fallback `.fcm_service_account.json` on UAT) | Firebase console: create a new service account key for the project, update everywhere, then revoke the old key. | Android push notifications fail until rotated; nothing else. |
| `FINEXER_API_KEY` | Finexer dashboard: rotate, update. | Every Finexer call fails — new consents, syncs, and webhook-triggered resyncs all stop working until rotated. This is the primary bank-connect provider, so this is a full open-banking outage while unrotated. |
| `FINEXER_WEBHOOK_SECRET` (env var; UAT alone falls back to a generated `backend/.finexer_webhook_secret` file) | Same shape as `TRUELAYER_WEBHOOK_SECRET`: generate a new value (`python -c "import secrets; print(secrets.token_urlsafe(32))"`), set it on BOTH Railway services, redeploy, then register the new URL (`.../webhooks/finexer/<value>`) in Finexer's webhook configuration straight after, since the value IS the path segment. In production the variable must always be set: it is never generated there, and unset disables the route (503). | Finexer webhook deliveries 401 (or 503 if unset) and are dropped until both sides agree; Finexer retries and eventually pauses the webhook after 10 consecutive non-2xx responses (per `routers/webhooks.py`'s own docstring), so keep the gap short or re-register by hand. The polling safety net keeps data flowing meanwhile. |
| `FINEXER_WEBHOOK_SIGNING_SECRET` | Finexer dashboard issues this once the webhook endpoint is registered; rotate by regenerating it there and updating here. Currently unset everywhere (Finexer hasn't issued one yet), which means signature verification is skipped with a logged warning — see the "what no log line or error response can carry" findings in the A26 completion report for why this specific gap is already flagged. | While unset: no signature check at all on Finexer webhooks (only the URL secret above gates them). While mid-rotation with a mismatched value on either side: every delivery 401s the same way as the URL-secret case above. |
| `STRIPE_SECRET_KEY` / `STRIPE_WEBHOOK_SECRET` | Stripe dashboard: roll the secret key, and re-register/re-fetch the webhook signing secret if the webhook endpoint itself is ever recreated. Not yet set anywhere (no live Stripe account), so this is forward-looking. | Once billing is live: `STRIPE_SECRET_KEY` rotation breaks checkout/portal session creation; `STRIPE_WEBHOOK_SECRET` rotation makes every webhook delivery fail closed (400, per `services/billing.py`'s own doctrine that a Stripe webhook can grant real entitlements, so it never skips verification the way the Finexer signing secret does pre-registration). |
| `SENTRY_DSN` | Sentry project settings: regenerate the DSN if it's ever suspected leaked (a DSN isn't a high-value secret — it can only be used to submit fake error events, not read data — but Sentry supports rotating it). Not currently set in either environment. | Error monitoring stops receiving events; no user-facing impact. |
| `TOKEN_ENCRYPTION_KEY` (falls back to `backend/.token_key` on UAT) | Dual-key rotation with re-encryption (A171), no bank reconnects. Runbook: (1) generate a new Fernet key (`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`); (2) on BOTH Railway services set `TOKEN_ENCRYPTION_KEY_PREVIOUS` to the OLD key and `TOKEN_ENCRYPTION_KEY` to the NEW key, redeploy (from here new tokens use the new key and old ones still decrypt); (3) BOTH Railway services must be redeployed with NEW and PREVIOUS in place before you run `--apply`, otherwise a service still on the old key writes fresh old-key ciphertext behind the script; then from `backend/` with `MONGO_URI` (and `MONGO_DB`, if the database name is not the default) plus the same two key variables in the environment, run `.venv/bin/python scripts/reencrypt_tokens.py` (dry run: counts per collection and field, writes nothing), then `.venv/bin/python scripts/reencrypt_tokens.py --apply`; rerun until it prints `remaining under previous key or unreadable: 0` (idempotent and resumable; a value neither key opens is reported as `unknown` and left untouched, so inspect those by count rather than looping on the script, which exits 1 while any remain); (4) only once the script has exited 0, remove `TOKEN_ENCRYPTION_KEY_PREVIOUS` and redeploy; that exit code gates the removal. Covers `connections.access_token`, `connections.refresh_token` and `yapily_consents.token`. Never run `--apply` against a database without having taken a backup. On UAT the key is the `backend/.token_key` file unless the env var is set; to rotate there put the old file's value in `TOKEN_ENCRYPTION_KEY_PREVIOUS` and the new one in `TOKEN_ENCRYPTION_KEY`. | While `_PREVIOUS` is set: nothing. If the old key is removed before the script reports zero, every token still under it becomes undecryptable (`decrypt_token` returns `None`, i.e. unusable, not a crash) and that user must reconnect that bank. |
| `CODEMAGIC_API_TOKEN` / `CODEMAGIC_APP_ID` | Codemagic account settings: regenerate the personal API token, update the shared tree's operator shell environment (not part of any `.env` file, see the table above). | `scripts/release.py deploy`'s post-release TestFlight trigger silently skips (logs a warning, never fails the deploy) until rotated; start `ios-capacitor-prod` and `android-capacitor-prod` by hand meanwhile. |
| `FUEL_FINDER_CLIENT_ID` / `FUEL_FINDER_CLIENT_SECRET` | Fuel Finder open data portal: rotate, update `backend/.env` (these aren't read by the API process, only by the standalone collector scripts). | The standalone fuel-price collector scripts fail; no impact on the API, worker, or any user-facing feature. |

**Not secrets, no rotation procedure needed:** every other name in the
tables above is either a non-sensitive config value (`APP_URL`,
`API_PUBLIC_URL`, `MCP_PUBLIC_URL`, `DEFAULT_TIER`,
`APPLE_BUNDLE_ID`, `APPLE_SERVICES_ID`,
`FINEXER_RETURN_URL`, `FINEXER_PROVIDERS_TTL_HOURS`,
`RECONCILE_SPREAD_MINUTES`, `RECONCILE_MAX_PER_MINUTE`,
`RECONCILE_MIN_GAP_SECONDS`, `SENTRY_ENV`, `APNS_BUNDLE_ID`,
`APNS_AUTH_KEY_PATH`, `APNS_USE_SANDBOX`, `FCM_PROJECT_ID`,
`FCM_SERVICE_ACCOUNT_PATH`, `VAPID_SUBJECT`, `REPO_ROOT`, `BACKLOG_ROOT`,
`STRIPE_PRICE_IDS`, `MONGO_DB` — a database NAME, not a credential), a
boolean/flag switching behaviour on or off rather than authenticating
anything (`OPEN_SIGNUP`, `MCP_CONNECTOR_ENABLED`, `TIPS_ENABLED`, `MCP_ONLY`,
`ENABLE_API_DOCS`, `DEV_MODE`, and every `NEXT_PUBLIC_*` flag — these ship
to the browser by definition, so they were never secret), or already
documented above as orphaned/vestigial (the stray `TOKEN_KEY` name on
Railway, and the removed `YAPILY_*`, `MONO_*` and `BOT_SECRET`). `BACKEND_URL` and `NEXT_PUBLIC_API_URL` are
routing configuration, not credentials, changing them is a redeploy, not a
rotation.

### Incident: Railway disclosure, 2026-10-21 (A171)

On 2026-10-21 Railway disclosed that decrypted customer environment variables
had been obtained. Treat every production variable as exposed. Code side (A171):
`TOKEN_ENCRYPTION_KEY` and `SESSION_SECRET` are now rotatable without reconnecting
banks or a mass sign-out (rows above), the dead credential variables
(`YAPILY_*`, `MONO_*`, `BOT_SECRET`, `TOKEN_KEY`) have no remaining reader and
should be deleted from Railway, and production no longer mints a
`FINEXER_WEBHOOK_SECRET` (it must be set). Rotate the third-party keys
(`MONGO_URI`, `FINEXER_API_KEY` and the rest) with their own rows. For a key
believed leaked, rotate it rather than waiting out a window.

## UAT-only: reset the introductory trial (B47)

`POST /subscription/admin/uat-trial-reset` exists only on UAT (the route is
mounted when `APP_URL` is a non-production host, the same derivation as
TrueLayer, and it also refuses at call time otherwise), so production can
never be reset. Owner session only (no bot scope). In one update it `$unset`s
`trial_used_at` and `trial_ends_at` and `$set`s `trial_reset_at` (aware now) on
the subscription document, nothing else; Stripe fields are never touched, and
live Stripe-backed subscriptions (active/trialing/past_due) are skipped.
`billing._validate_subscription_checkout` treats a non-live Stripe-backed doc
carrying `trial_reset_at` as trial-eligible again (unless a trial was used
after the reset). Only this UAT-only endpoint writes `trial_reset_at`, so it
is inert in production. Only the 22 users on the
frozen snapshot `backend/app/data/uat_trial_reset_allowlist.json` (SHA-256 of
lower-cased email, captured 2026-10-05) can be reset; anyone else gets 403.

```bash
# one user (TOKEN is Kevin's own session token)
curl -sS -X POST https://uat.wealth.auriqltd.co.uk/api/subscription/admin/uat-trial-reset \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"user_id": "someone@example.com"}'
# every allow-listed user
curl -sS -X POST https://uat.wealth.auriqltd.co.uk/api/subscription/admin/uat-trial-reset \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"all": true}'
```

Response: `{"ok": true, "modified": N, "skipped_live_stripe": M}`.
