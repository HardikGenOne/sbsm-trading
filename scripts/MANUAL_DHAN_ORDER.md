# One-time user-run ADANIENT order test

This script is separate from the FastAPI receiver, worker and paper ledger.
It is not started by deployment and never responds to TradingView signals.
The paper account continues independently; paper exits cannot sell this share.
The user explicitly requested implementing a real order test for signal #23.
The tool author must not run the script's live submission mode on the user's behalf.

Order: BUY exactly 1 ADANIENT share, NSE EQ, CNC delivery, LIMIT, DAY validity.
Choose the limit price yourself. A limit order may not fill. No live exit is
scheduled. View or manage the real holding in Dhan after the test.

Prerequisites:
- Valid Dhan token and client ID, plus account permissions and available funds.
- Dhan requires a whitelisted static IP for order placement. A laptop's changing
  IP or a free Render service's outbound address may not meet this requirement.
  Working quotes do not establish order placement eligibility. This script does
  not change IP settings, permissions, broker credentials or hosting.
- Run from the project root with its Python environment. Use `--sbsm-cloud` to
  read the current encrypted shared token via the ignored `.env.render` config.
  No token renewal or database initialization/writes are performed. Alternatively
  omit that flag and set DHAN_CLIENT_ID / DHAN_ACCESS_TOKEN privately in the local
  environment. Never put tokens in chat, command-line arguments, or Git.

Preview (no order POST):

```sh
.venv/bin/python scripts/manual_dhan_adanient.py --sbsm-cloud --limit YOUR_PRICE
```

Replace YOUR_PRICE with your chosen numeric limit, aligned with the displayed
tick size. Do not copy a stale example price. Preview resolves NSE instrument
metadata but does not obtain a current quote or validate cash/buying power.

When ready, run the same command yourself with `--submit` appended. The script
requires 1 December 2026 between 09:15 and 15:15 IST, verifies the profile account,
and asks you to type the displayed exact order confirmation. It does not wait
for the open or create a scheduled job. A profile check is not an exchange-session
or funds check; Dhan may reject the request.

The local attempt record `work/manual-orders/adanient-signal23.json` is created
exclusively and flushed BEFORE one POST. Re-running, including after a timeout,
will not submit a second order. No retries, polling orders or automated exits are
implemented. The fixed correlation ID is a lookup label, not a claim of broker
idempotency. Do not delete the attempt record to retry; first inspect Dhan for
an accepted/pending/filled order. Broker records remain authoritative. Copying
this checkout or deleting its state defeats the local duplicate guard.

Read-only status lookup:

```sh
.venv/bin/python scripts/manual_dhan_adanient.py --sbsm-cloud --status
```

HTTP success / an order ID is acknowledgement, not proof of a fill. An ambiguous
network response or failed status lookup is not proof of no order. The script
never logs raw broker error bodies, tokens or headers. Check the Dhan app for
rejection reasons, fills and any pending order; no automatic retry is appropriate.

Official payload reference:
https://docs.dhanhq.co/markdown/api/v2/orders/place-order.md

Tests use `httpx.MockTransport` only. No actual order submission was executed
as part of development.

## Quote-driven paper-fill follower (user-run only)

`follow_adanient_once.py` implements the requested quote-driven one-share test.
It is separate from all service entry points and has NOT been started, armed,
scheduled or deployed. You must first arrange Dhan-whitelisted static egress
for the machine where you choose to run it.

Preview runner:

```sh
.venv/bin/python scripts/follow_adanient_once.py --max-price YOUR_MAXIMUM
```

To arm it yourself, add `--submit` and type the displayed confirmation. The
maximum is a ceiling, not the chosen order price. The runner waits for the first
BUY fill of **ADANIENT signal #23 only**, reads a fresh two-sided Dhan quote and
uses its best ask as the one-share CNC DAY limit price, provided it is below
that ceiling. It does not buy other stocks, follow future ADANIENT signals,
change funds/reservations, or submit live sells. The terminal/process and network
must remain running; Ctrl-C stops waiting. No persistent scheduler is installed.

The test expires at 15:15 IST on 1 December 2026. A paper fill older than 60 seconds,
an already-exited cycle, stale/crossed/missing depth, an expensive quote or a broker
error stops the runner without silently resubmitting. A terminal paper entry is
not replayed. Quote fetch failures are not retried by this runner. The same local
attempt file as the manual script prevents those two paths from sending separate
orders. This is one local guard, not global broker idempotency across copies.

Paper filling is the trigger; the actual broker order follows it and cannot
retroactively obtain the exact paper fill or 09:15 opening price. A quote-driven
limit might remain pending if the ask moves. DAY validity leaves an unfilled
order pending with Dhan until filled/cancelled/expired; the runner does not cancel
it when the paper cycle exits. Inspect/manage that order and any real share in
Dhan. A paper exit never sells the live share. Only an acknowledged broker order
and subsequent broker trade record establish actual execution.

This runner reads the cloud paper ledger and shared credentials, but never writes
to either. Its only trading write is the user-armed, once-only order POST. It does
not turn the existing SBSM paper worker into a live worker. IP whitelisting and
static egress remain prerequisites; adding the code does not provision them.
