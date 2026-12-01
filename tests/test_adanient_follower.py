from datetime import datetime
from decimal import Decimal
import pytest
from scripts.follow_adanient_once import quoted_limit, paper_gate
from scripts.manual_dhan_adanient import IST,ManualError


def snapshot(stamp='01/12/2026 09:15:01',ask=100.05):
    return {'data':{'NSE_EQ':{'123':{'last_trade_time':stamp,'last_price':100,'depth':{'buy':[{'price':100,'quantity':1}],'sell':[{'price':ask,'quantity':1}]}}}}}


def test_quote_limit_is_fresh_best_ask_not_ltp():
    now=datetime(2026,12,1,9,15,2,tzinfo=IST)
    price,_=quoted_limit(snapshot(),'123',Decimal('.05'),Decimal(101),now)
    assert price==Decimal('100.05')


@pytest.mark.parametrize('body,cap',[(snapshot('30/11/2026 15:14:59'),101),(snapshot(),100),(snapshot(ask=99),101),(snapshot('01/12/2026 09:15:59'),101)])
def test_stale_future_crossed_or_expensive_quote_never_usable(body,cap):
    with pytest.raises(ManualError):quoted_limit(body,'123',Decimal('.05'),Decimal(cap),datetime(2026,12,1,9,15,2,tzinfo=IST))


def test_wrong_signal_never_follows_other_stock(system):
    engine,clock,_=system
    with pytest.raises(ManualError,match='missing or mismatched'):paper_gate(engine.db,clock())


def test_exact_paper_fill_triggers_once_but_stale_or_exited_cycle_does_not(system):
    from conftest import enter
    from sbsm.models import Event,Order,Position
    from sqlalchemy import select
    engine,clock,_=system
    signal=enter(engine,clock,'ADANIENT')
    with engine.db.write() as (s,_):
        event=s.scalar(select(Event))
        order=s.scalar(select(Order))
        event.id=23;order.signal_id=23
    gate=paper_gate(engine.db,clock())
    assert gate['paper_fill_id'] and Decimal(gate['paper_price'])>0
    clock.advance(61000)
    with pytest.raises(ManualError,match='older'):paper_gate(engine.db,clock())
    clock.advance(-61000)
    with engine.db.write() as (s,_):
        position=s.get(Position,signal.trade_cycle_id);position.quantity=0
    with pytest.raises(ManualError,match='no open position'):paper_gate(engine.db,clock())
