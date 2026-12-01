"""User-run, one-time ADANIENT BUY test. Never imported by the paper worker.

Preview: python scripts/manual_dhan_adanient.py --limit YOUR_PRICE
Submit yourself: add --submit; review and type the exact confirmation.
Read-only status: python scripts/manual_dhan_adanient.py --status
"""
import argparse
import csv
from datetime import datetime, time
from decimal import Decimal, InvalidOperation
import io
import json
import os
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

import httpx

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "work/manual-orders/adanient-signal23.json"
REFERENCE = "sbsm-manual-adanient-s23"
IST = ZoneInfo("Asia/Kolkata")


class ManualError(Exception):
    pass


def credentials(cloud):
    if cloud:
        sys.path.insert(0, str(ROOT))
        from dotenv import dotenv_values
        from sbsm.config import Settings
        from sbsm.database import Database
        from sbsm.dhan_auth import effective_settings
        values = dotenv_values(ROOT / ".env.render")
        os.environ.update({k:v for k,v in values.items() if v is not None})
        settings = Settings(_env_file=None)
        db = Database(settings.database_url)
        try:
            current = effective_settings(settings, db)
            client_id = current.dhan_client_id.get_secret_value()
            token = current.dhan_access_token.get_secret_value()
        finally:
            db.engine.dispose()
    else:
        client_id = os.environ.get('DHAN_CLIENT_ID', '')
        token = os.environ.get('DHAN_ACCESS_TOKEN', '')
    if not token or not client_id:
        raise ManualError('Configure credentials privately, or use --sbsm-cloud for the existing shared token')
    return client_id, token


def resolve_instrument(client):
    response = client.get('/v2/instrument/NSE_EQ', follow_redirects=True)
    response.raise_for_status()
    matches = [row for row in csv.DictReader(io.StringIO(response.text))
               if row.get('EXCH_ID') == 'NSE' and row.get('INSTRUMENT') == 'EQUITY'
               and row.get('SERIES') == 'EQ' and row.get('UNDERLYING_SYMBOL') == 'ADANIENT']
    if len(matches) != 1:
        raise ManualError('ADANIENT NSE EQ instrument lookup is ambiguous or missing')
    row = matches[0]
    tick = Decimal(row['TICK_SIZE'])/100  # Dhan instrument master tick is paise.
    if not row['SECURITY_ID'].isdigit() or tick <= 0:
        raise ManualError('Invalid instrument metadata')
    return row['SECURITY_ID'], tick


def payload(client_id, security_id, price, tick):
    if not price.is_finite() or price <= 0 or price % tick != 0:
        raise ManualError(f'Limit price must be positive and a multiple of tick {tick}')
    return {'dhanClientId': client_id, 'correlationId': REFERENCE,
            'transactionType': 'BUY', 'exchangeSegment': 'NSE_EQ', 'productType': 'CNC',
            'orderType': 'LIMIT', 'validity': 'DAY', 'securityId': security_id,
            'quantity': 1, 'disclosedQuantity': 0, 'price': float(price),
            'triggerPrice': 0, 'afterMarketOrder': False}


def submit_once(client, order, state_path=STATE):
    """Only called by user-confirmed CLI. Commit intent before a single POST.

    An ambiguous outcome consumes the local attempt. Correlation ID is for
    lookup, not assumed to provide broker idempotency. Never auto-retry POST.
    """
    state_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(state_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise ManualError('This test already has an attempt record. Use --status and inspect Dhan; no second order sent') from None
    record = {'reference': REFERENCE, 'symbol': 'ADANIENT', 'quantity': 1,
              'limit_price': order['price'], 'state': 'SUBMISSION_STARTED',
              'created_ist': datetime.now(IST).isoformat()}
    with os.fdopen(descriptor, 'w') as file:
        json.dump(record, file); file.flush(); os.fsync(file.fileno())
    # No transparent transport retries. Never log request headers or raw errors.
    try:
        response = client.post('/v2/orders', json=order)
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError('Invalid response')
        record['http_status'] = response.status_code
        if response.is_success and isinstance(data.get('orderId'), str) and data['orderId']:
            record.update(state='ACKNOWLEDGED', order_id=data['orderId'], broker_status=str(data.get('orderStatus','UNKNOWN'))[:40])
        else:
            record['state'] = 'NOT_ACKNOWLEDGED_CHECK_BROKER'
    except (httpx.HTTPError, ValueError):
        record['state'] = 'UNKNOWN_CHECK_BROKER_DO_NOT_RETRY'
    with state_path.open('w') as file:
        json.dump(record, file, indent=2);file.flush();os.fsync(file.fileno())
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--limit', type=Decimal, help='Maximum price per share chosen by you')
    parser.add_argument('--submit', action='store_true', help='User-run live submission after typed confirmation')
    parser.add_argument('--status', action='store_true', help='Read-only broker lookup for this correlation ID')
    parser.add_argument('--sbsm-cloud', action='store_true', help='Read existing shared token privately; never renew it')
    args = parser.parse_args()
    if args.status and args.submit:
        parser.error('--status cannot submit')
    if not args.status and args.limit is None:
        parser.error('--limit is required for preview or submission')
    client_id, token = credentials(args.sbsm_cloud)
    with httpx.Client(base_url='https://api.dhan.co', headers={'access-token':token},
                      timeout=10, follow_redirects=False) as client:
        if args.status:
            response = client.get('/v2/orders/external/'+REFERENCE)
            print('Lookup HTTP:', response.status_code)
            if response.is_success:
                data = response.json()
                if isinstance(data, dict):
                    print(json.dumps({k:data.get(k) for k in ('orderId','orderStatus','tradingSymbol','quantity','filledQty','averageTradedPrice')},indent=2))
            print('An unsuccessful lookup does not prove no order exists. Check the Dhan app. No retry submitted.')
            return
        security_id, tick = resolve_instrument(client)
        order = payload(client_id, security_id, args.limit, tick)
        print(json.dumps({k:v for k,v in order.items() if k!='dhanClientId'},indent=2))
        print('BUY 1 ADANIENT, delivery CNC, DAY limit order. No automatic live exit. Paper signals/ledger untouched.')
        if not args.submit:
            print('PREVIEW ONLY. No order sent. To submit yourself, rerun with --submit.')
            return
        now = datetime.now(IST)
        if now.date().isoformat() != '2026-12-01' or not time(9,15) <= now.time() < time(15,15):
            raise ManualError('This one-time test is restricted to 1 December 2026, 09:15–15:15 IST; it does not wait or schedule')
        profile = client.get('/v2/profile');profile.raise_for_status()
        if str(profile.json().get('dhanClientId')) != client_id:
            raise ManualError('Token/account mismatch')
        phrase = f'BUY 1 ADANIENT LIMIT {args.limit}'
        if input('Review current price and account in Dhan. Type '+phrase+' to submit: ').strip() != phrase:
            print('Cancelled. No order sent.');return
        print(json.dumps(submit_once(client, order),indent=2))
        print('Acknowledgement is not a fill. Check --status and Dhan. Do not delete the attempt file or retry an uncertain submission.')


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(str(error) if isinstance(error, ManualError) else f'Could not complete ({type(error).__name__}); credentials and raw broker errors hidden', file=sys.stderr)
        raise SystemExit(1)
