"""User-started one-shot follower of ADANIENT paper signal #23.

Preview by default; --submit requires a typed confirmation BEFORE waiting.
Never launched by the SBSM worker or by the code author.
"""
from datetime import datetime, time as daytime
from decimal import Decimal
import argparse
import json
from pathlib import Path
import sys
import time

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from scripts.manual_dhan_adanient import ManualError, payload, resolve_instrument, submit_once, STATE, IST


def paper_gate(db, now_ms):
    """Read-only. Only the first paper fill of exact signal 23 can trigger."""
    from sqlalchemy import select
    from sbsm.models import Event, Order, Fill, Position
    with db.read() as s:
        event = s.get(Event, 23)
        if not event or event.symbol != 'ADANIENT' or event.action != 'ENTER_LONG':
            raise ManualError('Expected ADANIENT ENTER_LONG signal #23 is missing or mismatched')
        order = s.scalar(select(Order).where(Order.signal_id == 23))
        if event.status in ('EXPIRED','REJECTED','SKIPPED') or (order and order.status in ('EXPIRED','CANCELLED','REJECTED')):
            raise ManualError('Paper entry is terminal; no live order permitted')
        if not order:
            return None
        fill = s.scalar(select(Fill).where(Fill.order_id == order.id, Fill.side == 'BUY').order_by(Fill.filled_ms, Fill.id).limit(1))
        if fill is None:
            return None
        if not 0 <= now_ms-fill.filled_ms <= 60_000:
            raise ManualError('Paper fill is older than 60 seconds; refusing to replay it')
        position = s.get(Position, order.cycle_id)
        exited = s.scalar(select(Event.id).where(Event.cycle_id == order.cycle_id, Event.action == 'EXIT_LONG').limit(1))
        if exited or not position or position.quantity <= 0:
            raise ManualError('Matching paper cycle has exited or has no open position')
        return {'paper_fill_id': fill.id, 'paper_fill_ms': fill.filled_ms,
                'paper_price': str(Decimal(fill.price)/100)}


def quoted_limit(body, security_id, tick, max_price, now):
    try:
        row=body['data']['NSE_EQ'][str(security_id)]
        stamp=datetime.strptime(row['last_trade_time'],'%d/%m/%Y %H:%M:%S').replace(tzinfo=IST)
        if not 0 <= (now-stamp).total_seconds() <= 10:
            raise ManualError('Dhan quote is stale or future-dated')
        buys=[Decimal(str(x['price'])) for x in row['depth']['buy'] if x['quantity']>=1 and x['price']>0]
        sells=[Decimal(str(x['price'])) for x in row['depth']['sell'] if x['quantity']>=1 and x['price']>0]
        bid,ask=max(buys),min(sells)
        if not bid.is_finite() or not ask.is_finite() or bid>ask or ask%tick!=0:
            raise ManualError('Invalid/crossed Dhan depth')
        if ask>max_price:
            raise ManualError('Live best ask exceeds your maximum price; no order sent')
        return ask, {'quote_time_ist':stamp.isoformat(), 'bid':str(bid),'ask':str(ask),'ltp':str(row['last_price'])}
    except (KeyError,TypeError,ValueError,ArithmeticError):
        raise ManualError('No usable fresh two-sided ADANIENT quote') from None


def main():
    from dotenv import dotenv_values
    import os
    from sbsm.config import Settings
    from sbsm.database import Database
    from sbsm.dhan_auth import effective_settings
    from sbsm.market import MarketCalendar
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--max-price',type=Decimal,required=True,help='Your maximum acceptable price for the one share')
    parser.add_argument('--submit',action='store_true',help='User-run live mode; confirmation required')
    args=parser.parse_args()
    if not args.max_price.is_finite() or args.max_price<=0:
        raise ManualError('Maximum price must be finite and positive')
    if STATE.exists():
        raise ManualError('An attempt already exists for this one-time test. Inspect Dhan; never delete it to retry')
    values=dotenv_values(ROOT/'.env.render')
    os.environ.update({k:v for k,v in values.items() if v is not None})
    settings=Settings(_env_file=None);db=Database(settings.database_url)
    calendar=MarketCalendar(settings.closed_dates,settings.cas_symbols)
    try:
        current=effective_settings(settings,db)
        client_id=current.dhan_client_id.get_secret_value()
        token=current.dhan_access_token.get_secret_value()
        if not client_id or not token:
            raise ManualError('No valid shared Dhan credential')
        with httpx.Client(base_url='https://api.dhan.co',timeout=5,headers={'access-token':token},follow_redirects=False) as client:
            security_id,tick=resolve_instrument(client)
            print('ONE-SHOT: signal #23 only; BUY 1 ADANIENT CNC at fresh best ask, bounded by',str(args.max_price))
            print('Uses the first paper fill as trigger. No live sell. Requires Dhan-whitelisted static egress IP.')
            if args.submit:
                phrase=f'FOLLOW SIGNAL 23 BUY 1 ADANIENT MAX {args.max_price}'
                if input('Type '+phrase+' to start this runner: ').strip()!=phrase:
                    print('Cancelled; nothing armed');return
            deadline=datetime(2026,12,1,15,15,tzinfo=IST)
            while True:
                now=datetime.now(IST)
                if now.date()!=deadline.date() or now>=deadline:
                    raise ManualError('One-time 1 December 2026 test window ended; no live order sent')
                gate=paper_gate(db,int(now.timestamp()*1000))
                if gate is None:
                    print('Waiting for paper fill of signal #23',flush=True)
                    time.sleep(3);continue
                if not calendar.is_continuous_open('ADANIENT',int(now.timestamp()*1000)):
                    raise ManualError('Outside ADANIENT continuous trading session')
                # Reload token after waiting, in case automatic renewal occurred.
                current=effective_settings(settings,db)
                token=current.dhan_access_token.get_secret_value()
                if not token:raise ManualError('Dhan credential unavailable')
                client.headers['access-token']=token
                start=time.monotonic()
                response=client.post('/v2/marketfeed/quote',headers={'client-id':client_id},json={'NSE_EQ':[int(security_id)]})
                response.raise_for_status()
                quote_now=datetime.now(IST)
                price,quote=quoted_limit(response.json(),security_id,tick,args.max_price,quote_now)
                if time.monotonic()-start>5 or not calendar.is_continuous_open('ADANIENT',int(quote_now.timestamp()*1000)):
                    raise ManualError('Quote request too slow or session closed')
                # Re-check cycle/fill immediately before submission; never replay
                # an expired paper fill or a cycle already exited during fetch.
                if paper_gate(db,int(quote_now.timestamp()*1000))!=gate:
                    raise ManualError('Paper trigger changed during quote lookup')
                order=payload(client_id,security_id,price,tick)
                print(json.dumps({'trigger':gate,'quote':quote,'order':{k:v for k,v in order.items() if k!='dhanClientId'}},indent=2))
                if not args.submit:
                    print('PREVIEW COMPLETE: no order POST. This runner was not armed for submission.');return
                print(json.dumps(submit_once(client,order),indent=2))
                print('Runner finished. Broker acknowledgement is not fill confirmation; check Dhan. No automatic live exit.');return
    finally:
        db.engine.dispose()


if __name__=='__main__':
    try:
        main()
    except KeyboardInterrupt:
        print('Stopped. If submission had begun, inspect Dhan before any further action.')
    except Exception as error:
        print(str(error) if isinstance(error,ManualError) else f'Runner stopped ({type(error).__name__}); private details hidden',file=sys.stderr)
        raise SystemExit(1)
