# SBSM paper-trading server

This is a local, persistent paper engine with a browser dashboard. No broker order-placement endpoint or live execution adapter exists. Authenticated JSON endpoints and Swagger UI are also available.

The SQL engine is deployed on Render Free with Neon Postgres; the Vercel dashboard proxies authenticated requests to it. See [deploy/HOSTED.md](deploy/HOSTED.md) for actual resources and verification. Telegram is enabled and its hosted test was confirmed sent; broker access remains unconfigured. The optional VPS/SQLite instructions are in [CLOUD.md](CLOUD.md).

## Run

From this project folder:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
.venv/bin/python scripts/bootstrap.py
.venv/bin/python scripts/run_local.py
```

The first two steps are already completed in this checkout. Bootstrap preserves an existing `.env`; new credentials are random and written with mode 0600 without being printed.

- Dashboard: http://127.0.0.1:8000/
- API and Swagger: http://127.0.0.1:8000/docs
- Liveness: http://127.0.0.1:8000/health
- Run tests: `.venv/bin/python -m pytest`
- Isolated walkthrough: `.venv/bin/python scripts/demo.py`
- Passive readiness check: `.venv/bin/python scripts/check_readiness.py`
- Read-only broker probe: `.venv/bin/python scripts/check_readiness.py --probe-market-data`
- Stop both processes with Ctrl+C.

In Swagger, use **Authorize**, entering `SBSM_ADMIN_TOKEN` from your local `.env` as the Bearer credential. Do not share `.env` or paste credentials into chat. The two secrets have separate purposes: the admin token cannot authenticate a webhook, and the webhook token cannot access portfolio/control endpoints.

## Dashboard without broker access

The dashboard initially opens in **Demo sandbox** with explicitly illustrative values. Demo navigation, stock filters, signal inspection, pause/resume, pending-entry cancellation and exit requests work in browser memory only. Reloading or reselecting the sandbox resets it. Demo actions never call account-control endpoints or modify the persistent paper ledger. Example activity, fills and ledger excerpts are not measured strategy performance or a complete accounting dataset.

Choose **My paper account** or **Connect paper account** and enter the admin token from `.env` to inspect actual server records, even without broker access. The initial empty account shows ₹5,00,000 and no fabricated positions or returns. The dashboard provides overview, positions, orders, execution fills, signals, skipped decisions, closed trades, ledger and readiness views. It polls actual-account reports every five seconds while visible and while no dialog is open. Collection views load the latest 100 records, expandable to 500; use the paginated APIs for older history. Signal inspection retrieves the entire cycle's signals, orders, fills, ledger and position independently of the current table limit.

The admin token is used only to create a signed browser session and is not stored in localStorage or sessionStorage. The session cookie is HttpOnly, SameSite=Strict and expires after one hour by default. Cookie-authenticated control requests require both a same-origin header and a session-bound CSRF token. Existing Bearer API clients and TradingView webhooks continue to work without browser CSRF tokens. Logout clears the browser cookie; signed sessions otherwise expire naturally. Rotating the admin token invalidates existing sessions once the API restarts. Static assets have no external CDN or font dependency, and the dashboard sets a restrictive Content Security Policy.

Local HTTP uses `SBSM_SESSION_COOKIE_SECURE=false`. Set it to true for HTTPS deployment and configure the trusted reverse proxy correctly before remote access. The demo page itself is public and contains no account data; actual account reports and controls remain authenticated. This local single-owner login is not a multi-user identity system or a completed internet deployment.

For separate terminals, run `uvicorn sbsm.api:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log` and `python -m sbsm.worker` using the project's virtual environment. Use one worker for this SQLite deployment. Database locking also protects against accidental overlapping workers, but extra workers add contention and unnecessary feed polling.

## Real market-data setup

`SBSM_FEED_MODE=kite` uses **read-only** Kite HTTP quote snapshots and the NSE instrument master. It requires a Kite app with live-market-data permissions and an active session. A TradingView subscription does not provide this feed.

1. Configure the Kite app's redirect URL in its developer console.
2. Run `.venv/bin/python scripts/kite_login.py` locally.
3. Complete Zerodha's official login manually and provide the temporary request token and API secret to the local hidden prompts. The secret is not stored. The access token and API key are saved privately in `.env`.
4. Restart both the API and worker after every session update, so execution and API configuration reports agree. Sessions expire; this code does not automate credentials/TOTP.
5. Observe `/api/status`, `/api/audit`, and quote timestamps in `/api/portfolio` during market hours.

The feed fetches actual tick sizes daily, then best bid/ask prices and their displayed quantities. It ignores instruments without complete two-sided depth. Missing/invalid credentials or unavailable quotes do not produce fake fills. Entries reserve capital, wait, and expire. Exits stay pending until tradable quotes return. Feed failures produce credential-free audit records.

Before any positions or pending orders exist, the worker polls one approved stock (`ICICIBANK`) during market hours to establish feed readiness. It does not create signals or trades for this probe. `/api/readiness` distinguishes a stopped worker, missing credentials, manual-only data, stale quotes, closed sessions, calendar failures, paused entries, and queue delays. `ready_for_new_entries` is an operational check for live-data paper trading, not a promise that an individual signal passes sizing or symbol checks. TradingView delivery is reported as unknown; verify it separately against its alert log.

The readiness script sends the admin credential only to the fixed local API address and does not follow redirects. Its optional broker probe performs read-only instrument/quote requests and reports sanitized error categories. It never submits a signal, places an order, or changes the paper ledger. Exit code 1 means checks are blocked or waiting; a closed market is an expected waiting state.

`SBSM_FEED_MODE=manual` enables authenticated `POST /paper/quotes` for controlled testing. It is explicitly synthetic data; do not use it for live-data paper performance measurement. Manual quotes are forbidden in Kite mode. Neither mode uses a TradingView reference price as an execution fill.

## TradingView integration

Keep the Pine file and its contract from `README.md`. Configure the alert for **alert() function calls only**. The webhook URL is:

```text
https://YOUR-HTTPS-HOST/webhooks/tradingview/YOUR-WEBHOOK-TOKEN
```

Read `SBSM_WEBHOOK_TOKEN` locally from `.env`. The server returns 202 only after committing the event. A duplicate returns the original sequence and `duplicate=true`. A conflicting payload with the same event ID is quarantined and returns 409. A temporary database error returns 503 instead of acknowledging an unsaved event. Schema errors return 422. Ingress accepts at most 16 KB per request and 120 new signals/minute.

The secret URL is a bearer credential, not proof of origin. Before an internet deployment, put the API behind HTTPS, redact webhook paths in reverse-proxy logs, enforce edge rate/request/connection limits, and configure TradingView-origin verification. Keep portfolio/control routes behind authentication. Access logs are disabled in the supplied local launcher to avoid logging the webhook token. The cloud receiver verifies the webhook credential and TradingView source IP through Render's documented edge-overwritten CF-Connecting-IP header. A forged-header probe was blocked in production. Confirm the first genuine TradingView delivery independently; it is not implied by a successful proxy test.

Old static examples are contract fixtures, not current trading instructions. Stale entries are durably skipped. Do not blindly replay them against your paper account. Use `scripts/demo.py` for a current, isolated walkthrough.

## Portfolio rules

- Initial pool: ₹5,00,000. Once initialized, the database owns it; changing the environment does not reset an existing account.
- Pool = initial capital + net realized P&L on sold shares. Open-position valuation never increases allocations. Entry fees are included in position cost basis and recognized proportionally as shares are sold.
- Each new entry gets 12% of the pool at its processing time, including a cost/slippage allowance. A ₹10 lakh pool means a ₹1.2 lakh budget.
- Available cash = cash minus pending-entry reserves minus unsettled sale proceeds. Cash already includes reserved cash; do not subtract reserves again when calculating equity.
- Entries are admitted by committed signal sequence. The budget is reserved in the same transaction as acceptance. Exits receive execution priority.
- If available cash is below the full budget, the signal is skipped permanently. No partial allocation, delayed replay, leverage, or short selling.
- Only one active position or pending entry per stock. Quantities are whole shares. An unaffordable share produces a skip and releases the reservation.
- There are no stop-loss, profit-target, daily-loss, or end-of-day liquidation rules. Positions remain overnight until a matching signal or authenticated manual close request.
- Starting an alert during an already-open Pine cycle creates no catch-up entry. A matching exit of a skipped/unknown cycle cannot open a short or close a different cycle. An unmatched exit while another cycle in that stock is open blocks new entries pending operator review.
- Pause affects **new admissions**; accepted pending entries stay active. Cancel them explicitly when wanted. Exits remain operational while paused.

## Execution and settlement assumptions

Orders are simulated protected-market entries and market exits. Entries wait at least the configured latency and require a quote observed after that deadline. Fills use ask for buys and bid for sells, apply adverse slippage, and round to the instrument tick. Entry prices above the configured protection band wait until their TTL expires. Exits have no price-based stop or expiry and are never rejected merely for stale signal age.

Only a configurable fraction of top-of-book quantity is available per snapshot (10% by default). Used depth is persisted across orders and worker restarts. The same order cannot fill twice against the same snapshot. Partial entry cancellation preserves its filled position. Exit intent cancels an unfinished entry before closing its actual filled quantity. Queued entry+exit pairs received during downtime cannot open a late position.

This is a top-of-book polling approximation, not an exchange matching engine: queue position, hidden liquidity, transient price paths, circuit dynamics, T1 holding sale restrictions, and exact broker costs/settlement are not fully reproduced. Charge defaults are **conservative configurable estimates**, not verified Zerodha contract-note tariffs: 15 bps per side plus ₹20 once per sell order, including partial fills. They are not itemized statutory charges. Tune against actual delivery charges before assessing performance. The simulator may underfill liquidity; it does not claim exact live execution.

Default settlement is deliberately conservative: all net sale proceeds are held until next trading-session open. Pool P&L updates on the sell fill, but held cash cannot fund a new entry. `immediate` settlement is available only as an explicit simulation assumption. This is not a claim that Zerodha offers identical fund availability.

The NSE schedule comes from `pandas-market-calendars`, including its curated holidays. The installed calendar documents coverage through 2026; the implementation fails closed outside that reviewed range. Review/update the calendar before 2027 and for exceptional exchange closures. `SBSM_CLOSED_DATES` can add exclusions without changing code. Special sessions rely on the calendar's published schedule. These calendar/cost/settlement assumptions are part of every performance interpretation.

## JSON endpoints

All `/api/*`, `/controls/*`, and `/paper/*` endpoints require `Authorization: Bearer ADMIN_TOKEN` or a valid dashboard browser session. Cookie-authenticated mutations additionally require CSRF protection.

| Endpoint | Purpose |
| --- | --- |
| `GET /api/portfolio` | Pool, cash, reserves, unsettled proceeds, P&L and open positions |
| `GET /api/summary` | Total signals, skipped decisions, active orders and closed trades |
| `GET /api/status` | Worker heartbeat, market session, configuration and recent audit |
| `GET /api/readiness` | Passive readiness checklist for live-data paper execution |
| `GET /api/notifications` | Telegram queue counts and sanitized delivery status |
| `POST /controls/notifications/test` | Queue a non-financial test to the configured chat |
| `POST /controls/notifications/{id}/retry` | Explicit retry of a failed message for its original destination |
| `GET /api/signals` | Durable receipt sequence, decision and outcome |
| `GET /api/signals/{sequence}/trace` | Full trade-cycle signals, orders, fills, ledger and position |
| `GET /api/skipped` | Separate skipped-signal list with allocation details/reasons |
| `GET /api/orders` | Pending, partial, filled, cancelled and expired orders |
| `GET /api/fills` | Individual fills with quantity, price and modeled fees |
| `GET /api/trades` | Closed paper trade cycles and net realized results |
| `GET /api/ledger` | Append-only balance changes with balance snapshots |
| `GET /api/conflicts` | Quarantined duplicate-ID payload conflicts |
| `GET /api/audit` | Operator actions and sanitized worker errors |
| `POST /controls/entries` | `{"paused": true}` or `false` |
| `POST /controls/orders/{id}/cancel` | Cancel remaining quantity of a pending paper entry |
| `POST /controls/positions/close` | `{"cycle_id":"..."}`; durable operator-requested exit |
| `POST /controls/reconciliation/acknowledge` | `{"note":"...at least 20 characters..."}` after reviewing mismatch |
| `POST /paper/quotes` | Inject a manual quote only in manual feed mode |

Collection endpoints use `limit` (max 500), `after` sequence pagination and optional `order=desc` (default remains ascending); signals/orders also accept `status`. Closed trades use `offset` and optional `order=desc`. **All monetary values in accounting APIs are integer paise**; divide by 100 to display rupees. Signal reference prices remain rupees, as in Pine. Fresh complete equity is `null` when any position lacks a fresh mark, rather than silently treating missing holdings as zero. Old marks may appear on individual positions with `quote_stale=true`.

## Code structure

```text
sbsm/
  api.py          FastAPI ingress, authentication, reports and controls
  config.py       Validated settings and approved universe
  database.py     Transactions, SQLite WAL, serialized account writes
  engine.py       Allocation, reservations, order/fill/P&L state machine
  market.py       NSE sessions and read-only Kite quote adapter
  readiness.py    Passive live-data paper-readiness checklist
  models.py       Persistent accounting and execution entities
  schemas.py      Pine payload and quote validation
  sessions.py     Signed browser sessions and CSRF tokens
  notifications.py  Transactional Telegram outbox and retry delivery
  notifier.py     Independent dispatcher and heartbeat transitions
  migrations.py   Additive notification schema migration
  service.py      API/worker/notifier supervision
  backup.py       Consistent private SQLite snapshots
  static/         Responsive dashboard HTML, CSS and JavaScript
  worker.py       Persistent-queue consumer and quote polling process
scripts/
  bootstrap.py    Private local configuration
  run_local.py    Local API + worker supervisor
  kite_login.py   Official manual-login token exchange helper
  demo.py         Disposable deterministic walkthrough
  check_readiness.py  Safe local diagnostics and optional read-only broker probe
tests/            Financial invariants, concurrency, restart and API tests
data/             Private database files (gitignored)
```

SQLite is intentional for this first local single-account release: no Redis or database service is required to start. The worker queue lives in SQL, never in memory. Writes serialize via `BEGIN IMMEDIATE`; API network calls and quote polling do not hold account locks. SQLAlchemy includes a PostgreSQL row-lock path, but PostgreSQL deployment/migrations have not been integration-tested here. Do not treat it as a verified production migration.

Back up the database with SQLite's online backup API (not a bare copy of the `.db` while WAL writes are active), and separately retain `.env` securely. Do not reset/delete a running paper ledger. The initial schema is created on startup; future schema changes need explicit migrations. Remote deployment, live broker orders and automatic trading-performance claims are not included in this milestone.

## Primary references

- [TradingView webhook behavior](https://www.tradingview.com/support/solutions/43000529348-how-to-configure-webhook-alerts/)
- [Kite quotes and instrument metadata](https://kite.trade/docs/connect/v3/market-quotes/)
- [Kite manual login/session flow](https://kite.trade/docs/connect/v3/user/)
- [NSE calendar library and update caveats](https://pandas-market-calendars.readthedocs.io/en/latest/)
- [SQLite immediate transactions](https://www.sqlite.org/lang_transaction.html)

### Dhan Data API

Dhan is the default quote source; Kite remains selectable. For Dhan equity paper fills, set
`SBSM_FEED_MODE=dhan`, `SBSM_DHAN_CLIENT_ID` and `SBSM_DHAN_ACCESS_TOKEN`
in the private server environment and restart the API and worker together.
System health shows the active source. Keep the credentials in the server's
secret configuration and renew the access token when it expires.

Dhan quotes use the NSE equity instrument master and two-sided market depth.
The reported last-trade time is a conservative freshness proxy. An old trade
can delay a simulated fill even when a recent depth snapshot is available.
Verify the connection during market hours before relying on it for fills.

### Pine v1.0.0 receipt compatibility

The original JSON helper used an unsupported Pine carriage-return escape, which
changed the literal r in atr/factor into a JSON carriage-return escape. After
JSON decoding, the stored field contains control character U+000D. The server accepts exactly
the approved configuration or its known legacy spelling. It never strips arbitrary
characters or accepts other parameter values. Original payloads, event IDs and
cycle IDs remain intact for duplicate detection and matching exits. The Pine source
helper is corrected for future alert snapshots; existing alerts need no recreation
for this server compatibility fix. Do not switch an active position's alert to a
new identity spelling without planning its cycle transition. Rejected receipts
remain visible in Signal inbox and System health.

### Shared Dhan quote requests

The supervised API and worker coordinate through private local market-cache files
under `SBSM_MARKET_CACHE_DIR` (default `data/market-cache`). The daily instrument
map and two-second broker response are reused across processes. A file lock
serializes broker calls with minimum 1.25-second spacing. Requests batch the
approved universe, and the Dhan worker records all 20 stocks each polling cycle.
429 and transient failures use a shared bounded cooldown. Authentication failures
are reported separately; changing credentials invalidates the cache. No token or
client ID is stored in cache contents. Quote timestamps remain the broker's last
trade time; the original fetch observation time is preserved too, so a cached
pre-entry snapshot cannot become eligible by being read after entry. A cache hit
never makes an old quote fresh or resets depth consumption.

Coordination is for one host/container, matching the current supervised service.
Multiple replicas or other applications using the same Dhan account need shared
account-wide coordination. The files are disposable and never replace the SQL
ledger. Network calls hold the quote-cache lock, never the account/ledger lock.
The dashboard preserves its provider, symbol and pending result, and retries
429/503 responses at most twice automatically. Expired orders are not replayed;
TTL, price protection, fees, liquidity and freshness rules remain unchanged.
Render Free cold starts and broker outages can still delay processing.

### Dhan startup warm-up

Before admitting saved alerts on worker startup or switching to Dhan, the worker
attempts one bounded read-only 20-stock quote request, including outside market
hours. This primes the shared daily instrument map and quote cache. System health
shows WARMING, READY, WAITING or FAILED via the existing readiness report. An
outcome notification is queued for Telegram independently of quote retrieval.
Closed-market or stale snapshots never produce a READY result. Normal market-hour
polling continues and promotes a pending/failed startup test to READY when fresh
quotes recover, with one recovery notification. Broker calls happen outside the
account lock. Warm-up creates no signal, reservation, order or fill. It neither
renews credentials nor prevents Render Free from sleeping. Persisted receipts and
existing order deadlines are unchanged when a startup test fails.


### Render liveness and dependency readiness

Render's instance health-check path and the local supervisor use `/health`.
This async route checks the HTTP process without using SQL, the worker or a broker.
The supervisor still restarts when a child process exits or three consecutive
HTTP liveness checks fail. Failures log their HTTP status or safe error category.

`/health/ready` remains the database/worker readiness check and returns 503 when
its worker heartbeat is stale. Cron warming and operational monitoring should
continue to use readiness; a 200 liveness response does not mean trading is ready.
A temporary Neon/broker outage must not cause a dependency-driven restart loop.
The Vercel receiver's durable receipts remain the alert entry point. Render Free
can still sleep, restart or fail; this change is not an uptime or delivery guarantee.

Latest-quote lookups in readiness, valuation and paper fills apply SQL LIMIT 1
with the existing provider/selection filters and timestamp ordering. Returning
one quote must not transfer the full stored quote history to a free instance.
This changes query cost, not which snapshot or trading rules are used.

### Continuous-session waiting for entries and exits

New BUY and matching SELL signals received after a stock's continuous session
closes are retained for the next reviewed trading session. BUY admission still
reserves 12% of the realized fund pool FIFO; unavailable funds still cause a
permanent skip. Waiting orders use the existing active PENDING/PARTIALLY_FILLED
states with reason WAITING_NEXT_SESSION, a scheduled eligibility time and a
visible next-session time. Dashboard and Telegram distinguish waiting/resumption.
SELL orders keep priority, have no entry expiry, and a matching exit cancels any
unfilled BUY remainder before any further entry execution.

Entry expiry counts 60 seconds of continuous trading from the durable receipt's
next execution opportunity. A signal received during a closed session gets its
full window at the next open. A window started just before the close pauses and
resumes with only its remaining seconds. Restart/recovery never resets deadlines;
late old alerts, previously expired/skipped entries and elapsed windows are not
replayed. Freshness at receipt is still required. No historical production entry
is recovered by this deployment. On a next-session price gap, the original
reference price and existing price-protection cap still apply.

Auction/pre-open timestamps and pre-eligibility cache snapshots cannot fill.
Closing auction execution is not modeled. Broker outages do not extend a window
once continuous trading resumes. No quotes or fills are invented.

The default CAS eligibility snapshot is scoped to the approved 20 stocks and was
reviewed against NSE CAS records dated 20-Nov-2026: all except APARINDS,
HINDCOPPER and M&MFIN. SBSM_CAS_SYMBOLS can update this reviewed list without
making exchange requests under a financial lock. Membership changes need review;
this is not an automatic daily security-master integration.
For regular NSE sessions from 03-Aug-2026 through 06-Dec-2026, these CAS stocks
end continuous trading at 15:15 IST; non-CAS stocks at 15:30. From 07-Dec-2026,
continuous trading ends at 15:30 for both under the published CAS 2.0 rules.
Special-session dates/hours must be present correctly in the underlying calendar;
the regular 15:15 override is never applied to an evening/special schedule.
The existing reviewed calendar coverage still ends in 2026 and fails closed beyond it.

Sources:
- https://nsearchives.nseindia.com/web/pressrelease/2026-08/PR_cc_03082026_20260803232411.pdf
- https://nsearchives.nseindia.com/web/mediaattachment/2026-11/FAQs_for_CM_and_FO_FOR_CAS_2.0_20261109152618.pdf
- https://www.nseindia.in/historical-data/cas

Free Render must be woken before the next open for timely processing. Add weekday
09:05–09:16 IST every-minute GET /ping checks alongside the existing candle-close
windows; a warm-up is best effort, never an always-on guarantee. /ping belongs to
Vercel and wakes the Render worker; merely keeping a static dashboard open does not.


## Automatic Dhan web-token renewal

Dhan API keys do not replace access tokens. Enable `SBSM_DHAN_AUTO_RENEW=true`
and set `SBSM_BROKER_TOKEN_KEY` to a securely generated Fernet key in Render's
secret environment. Seed with an active token generated from Dhan Web, using
`SBSM_DHAN_CLIENT_ID` and `SBSM_DHAN_ACCESS_TOKEN`. No PIN, password, OTP or TOTP
seed is stored. `/v2/profile` verifies account identity and expiry. Renewal uses
Dhan's official `GET /v2/RenewToken` and its `dhanClientId` header. A live
23 November 2026 response used `token`, `createTime` and `expiryTime`; the parser
supports this observed shape as well as the documented `accessToken` form.
Both require matching-account profile verification before quote use.

The worker checks once a minute while running and renews when at most eight
hours remain. A separate free cron-job.org job wakes `/ping` every six hours,
every day including weekends (00:05, 06:05, 12:05, 18:05 IST; cron timezone UTC,
`35 0,6,12,18 * * *`). Existing market/session wake-ups remain unchanged.
The worker must run before expiry; an expired or revoked token requires one
manual reconnect. Free hosting, network and broker outages can still interrupt
renewal. Dhan permits renewal only for active web-generated tokens.

Tokens are Fernet-encrypted in the additive `broker_credentials` SQL table.
API and worker reload the shared token, so replacements need no redeploy.
Only nonsecret expiry, generation and renewal status appear in System health.
Keep the encryption key stable and privately backed up: losing it requires a
fresh token and a controlled credential-store reset. Never expose the table
through generic dashboard rows or grant the restricted webhook receiver access.
No financial table, fund allocation, fill rule or exit rule is changed.

A committed compare-and-swap lease prevents concurrent renewal requests.
Network calls hold no account or token-row lock. Save the full successful broker response encrypted in the private
`notification_state` recovery record before parsing it. Save the replacement
before profile verification; transient profile errors retry without re-renewing.
A timeout, invalid response or abandoned renewal may mean the old token was
invalidated. Do not blindly retry it: record NEEDS_RECONNECT and enqueue one
safe Telegram warning. Rate-limit responses back off five minutes.

To reconnect, generate a fresh Dhan Web token, update the Render seed token and
redeploy. The manager verifies a changed seed before replacing its stored token;
an unchanged seed never overwrites a rotated token. Do not simply disable renewal
and restart with the old seed: it may have been invalidated. To roll back, first
set a fresh active seed or securely transfer the current stored token to Render.
The nightly Codex reminders should be removed only after a real renewal and
shared-token verification succeed. Trading fills still require a fresh usable
market quote; successful token renewal alone does not establish fill readiness.

## ICICI Breeze market data (paper execution only)

Breeze is an additional provider; Dhan and Kite remain available. TradingView
signal validation, FIFO allocation, paper accounting, session waits and matching
exits are unchanged. This adapter exposes no order or portfolio mutation API.
It does not launch either of the separate historical one-share Dhan test scripts.

In Render → SBSM service → Environment add three secret variables:

```
SBSM_BREEZE_API_KEY=<AppKey from the Breeze app>
SBSM_BREEZE_API_SECRET=<secret key from the same app>
SBSM_BREEZE_SESSION_TOKEN=<fresh API session token from the Breeze login>
```

Use the authenticated ICICIdirect Breeze portal to create/select your app and
complete its login/session-token flow. Do not use your account password, OTP or
TOTP seed as any of these fields. Do not paste secrets in chat or enter them in
frontend settings. Keep Kite/Dhan credentials if you want those options.
Save/redeploy once for initial configuration. Keep `SBSM_BROKER_TOKEN_KEY`
(the existing Fernet encryption key) stable across deployments. For local runs
put these variables in ignored `.env`; example files contain empty placeholders.
The app key goes to ICICI's login page; the secret and stored session never appear
in dashboard API responses.

For daily login, set your Breeze app's registered Redirect URL once to
`https://sbsm-trading.vercel.app/auth/breeze/callback`. Open SBSM → System health
→ Market data → Connect Breeze, then complete ICICIdirect login yourself.
The callback verifies your account, encrypts the returned API session in Neon,
and redirects back to System health with a clean URL. API and worker read the
same session; the worker replaces its stream and cache on its next iteration.
No Render environment update/redeploy is needed after successful daily login.
This does not select a different provider, place live orders or modify positions.

Breeze still requires daily interactive login; this is not unattended renewal.
The Dhan renewal manager cannot renew Breeze sessions. Sessions are treated as
expired at the next IST midnight; broker rejection can require login sooner.
On first connection, enter your ICICIdirect user ID in the dashboard; alternatively
an existing valid Render session can establish that pin. The user ID is accepted
only through the authenticated, CSRF-protected start request, never from the
callback. A successful login must match that ID. A typo can be corrected before
the first successful login; an already verified account cannot be silently changed.
Thereafter the pinned account survives expired sessions
and restarts. A saved session takes precedence over the old Render seed; expiry,
wrong app or decryption failure never silently restores that seed. Do not set
`SBSM_FEED_MODE=breeze` expecting it to override an existing saved provider:
the SQL FeedPreference wins. Choose Breeze in the dashboard after configuration.

Then open System health → Market data, select ICICI Breeze and press Set active
provider. The worker starts one read-only Socket.IO stream for all 20 stocks.
After a few seconds use Test quote for ICICIBANK or another approved symbol.
The active-feed label, stream health, freshness and two-sided quote are separate
checks; CONFIGURED only confirms nonempty credential fields. Outside market
hours a connection may succeed with no fresh quote, so verify fills during a
continuous NSE session without inventing a signal. Existing positions and pending
orders use the newly selected provider once its fresh quotes pass engine checks.

Implementation: CustomerDetails GET uses the AppKey and browser session to obtain
socket user/session credentials, as in ICICI's official SDK. The secret is stored
privately for the standard three-field app configuration; no signed trading REST
request is made. Session rejections expose a safe AUTH_REQUIRED status. A
background worker retries authentication/setup failures at most every five
minutes, reconnects a disconnected stream after backoff, and resubscribes all
symbols. No rapid REST quote polling or automatic cross-provider fallback occurs.

The NSE security master maps ExchangeCode to SBSM symbols and ShortName, token
and rupee tick size. All 20 mappings must be unique and complete. The level-one
NSE equity packet supplies bid/ask, sizes, LTP and the last-trade epoch. Invalid,
zero-sized, crossed, stale or future-dated quotes are rejected. Observation time
is the original packet receive time, not dashboard refresh time. Market cache
files contain disposable quotes and safe status only; credentials form a cache
fingerprint, never file contents. Cache and writer lease are host-local: API and
worker must share a filesystem, as in the existing Render supervised service.

Disconnects clear usable quotes; stale worker heartbeat also invalidates the
cache. Credential rotation changes the cache identity. Only the worker starts
a socket; dashboard quote tests read the shared snapshots. Keep this architecture
when moving to a VPS; multiple independent replicas need a distributed feed
service/cache instead. A single provider selection does not transfer real broker
holdings, funds or orders. No live order implementation is part of this change.

References (verified 11 December 2026):
- https://api.icicidirect.com/breezeapi/documents/index.html
- https://github.com/Idirect-Tech/Breeze-Python-SDK
- https://www.icicidirect.com/futures-and-options/api/breeze/article/what-is-a-session-key-and-how-to-generate-it-for-using-breezeapi

Daily-login security: authenticated/CSRF-protected start creates a ten-minute,
one-use hashed challenge, sent only in an HttpOnly, Secure SameSite=None callback cookie in production
(local HTTP uses Lax). This supports Breeze cross-site form POSTs; the dashboard
admin session remains SameSite=Strict. Both URL query and form-encoded POST
returns support API_Session and apisession. Multiple tokens, including conflicting
query/form or alias values, are rejected before broker verification.
Breeze does not document OAuth state echoing, so no such behavior is assumed.
Returned sessions must match the account specified by the administrator at
login start or verified from the existing administrator-configured seed. Wrong accounts, expired/replayed callbacks and
callbacks superseded by a newer login are rejected. Secrets are encrypted using
the existing server key; login/credential tables are excluded from generic APIs
and unavailable to the restricted webhook receiver. Broker HTTP never holds the
financial account lock. Uvicorn access logs remain disabled; do not enable raw
callback URL logging (Breeze returns API_Session in its redirect query). Callback
responses use no-store/no-referrer and immediately remove the token from the URL.
Only safe success/failure codes go back to the dashboard. Schema migration
0004_breeze_login is additive; deploy forward, as older builds reject that revision.

Verification limits: live authentication and a stream connection were verified
on 11 December 2026 before this login-button change; fresh market-hour quotes
and a genuine browser login callback must still be checked separately. Tests
cover encrypted persistence, callback security, session replacement and unchanged
paper accounting, including disposable Postgres schemas. Do not claim a completed
browser login or paper fill until those checks actually run.

Connect Breeze rollout check (11 December 2026): Render release
`dep-dcdib2gu01pc73ah6iu0` and Vercel alias `sbsm-trading.vercel.app` expose
the login flow and account-link field. Production readiness returns paper mode,
Breeze selected, a healthy worker and login available. The old Breeze session is
AUTH_REQUIRED; the user must complete Connect Breeze before fresh data resumes.
Unauthenticated starts return 401; unsolicited callbacks redirect to the clean
failure page. The webhook receiver role has no table privileges on either
Breeze private table. No production login session or trading signal was fabricated.
The registered callback was updated by the user. Genuine user login remains the
last interactive verification. Validation: 209 Python tests, 12 JS tests and two
disposable-Postgres login/persistence/concurrent-claim tests passed.

Breeze callback compatibility correction (11 December 2026): the first browser
attempt created a login challenge but stored no session. The original receiver
only supported GET with API_Session. The corrected receiver supports that format,
apisession URL returns, and form-encoded POST returns with either field. Conflicting
or duplicate sessions across both sources are rejected. Only the short-lived
callback cookie uses Secure SameSite=None; the admin cookie remains Strict and
verified-account pinning, one-use expiry and encryption stay in place. Callback
HTTP/SQL runs off the ASGI event loop. The dashboard distinguishes an actually
saved session from a Connect prompt. All 218 Python tests and 13 JavaScript tests
passed. Render dep-dcdigg6k1f9s738mmqv0 and the Vercel production alias are live;
an unbound form callback was confirmed rejected with a clean failure redirect.
A genuine fresh login is needed before claiming token persistence or quote access.
