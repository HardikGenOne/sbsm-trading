import base64
import csv
from datetime import datetime
from decimal import Decimal
import io
import json
import threading
import time
import zipfile

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select, func

from sbsm.breeze import BreezeQuotes, parse_master, parse_tick, identity
from sbsm.config import SYMBOLS
from sbsm.market import feed_configured, quote_feed
from sbsm.models import Fill, Ledger
from conftest import make_signal


def configure(engine):
    for key,value in [('breeze_api_key','private-key'),('breeze_api_secret','private-secret'),('breeze_session_token','private-session')]:
        setattr(engine.settings,key,SecretStr(value))
    return engine.settings


def master_zip():
    text=io.StringIO();writer=csv.writer(text)
    writer.writerow(['Token',' "ShortName"',' "ExchangeCode"',' "Series"',' "ticksize"'])
    for i,symbol in enumerate(SYMBOLS):
        writer.writerow([str(i+1),'ICIBAN' if symbol=='ICICIBANK' else 'code'+str(i),symbol.replace('BAJAJ_AUTO','BAJAJ-AUTO'),'EQ','0.05'])
    target=io.BytesIO()
    with zipfile.ZipFile(target,'w') as z:z.writestr('NSEScripMaster.txt',text.getvalue())
    return target.getvalue()


def packet(now, symbol='4.1!14', **changes):
    p=[0]*21;p[0]=symbol;p[2]=1000;p[6]=999.95;p[7]=100;p[8]=1000;p[9]=100;p[19]=now//1000
    for key,value in changes.items():p[int(key)]=value
    return p


def test_all_stock_mapping_and_broker_short_codes():
    result=parse_master(master_zip())
    assert set(result)==set(SYMBOLS)
    assert result['ICICIBANK']['stock_code']=='ICIBAN'
    assert result['BAJAJ_AUTO']['tick']=='0.05'
    assert parse_tick(packet(1793598301000),result,1793598301000).symbol=='ICICIBANK'


@pytest.mark.parametrize('change',[{'19':0},{'19':9999999999},{'6':1001},{'7':0},{'9':0},{'2':'NaN'},{'7':1.5},{'0':'4.2!14'}])
def test_unusable_ticks_are_not_quotes(change):
    now=1793598301000
    assert parse_tick(packet(now,**change),parse_master(master_zip()),now) is None


def test_shared_cache_preserves_observation_and_disconnect_invalidates(system):
    engine,clock,_=system;settings=configure(engine)
    writer=BreezeQuotes(settings,clock);reader=BreezeQuotes(settings,clock)
    writer.instruments=parse_master(master_zip());writer.status='CONNECTED'
    writer.on_tick(packet(clock()));writer._publish()
    q,=reader.fetch(['ICICIBANK']);assert q.ask==Decimal(1000) and reader.observed_ms==clock()
    clock.advance(2000);q,=reader.fetch(['ICICIBANK']);assert reader.observed_ms==clock()-2000
    clock.advance(9000);assert reader.fetch(['ICICIBANK'])==[]
    writer.on_tick(packet(clock()));writer._publish();assert reader.fetch(['ICICIBANK'])
    writer.disconnected();assert reader.fetch(['ICICIBANK'])==[]
    saved=writer.cache_path.read_text()
    assert all(secret not in saved for secret in ('private-key','private-secret','private-session'))
    writer.close();reader.close()


def test_rotation_separates_cache_and_missing_credentials_fail_configuration(system):
    engine,clock,_=system
    assert not feed_configured(engine.settings,'breeze')
    configure(engine);assert feed_configured(engine.settings,'breeze')
    original=identity(engine.settings)
    engine.settings.breeze_session_token=SecretStr('rotated')
    assert identity(engine.settings)!=original
    assert isinstance(quote_feed(engine.settings,'breeze'),BreezeQuotes)


def test_stream_auth_subscribe_and_only_read_endpoints(system):
    engine,clock,_=system;settings=configure(engine)
    seen=[];joined=[];ready=threading.Event()
    def respond(request):
        seen.append((request.method,request.url.path))
        assert request.method=='GET'
        if request.url.path.endswith('.zip'):return httpx.Response(200,content=master_zip())
        assert request.url.path.endswith('/customerdetails')
        body=json.loads(request.content);assert body['AppKey']=='private-key'
        return httpx.Response(200,json={'Status':200,'Success':{'session_token':base64.b64encode(b'user:session').decode()}})
    class Socket:
        connected=False
        def __init__(self):self.callbacks={}
        def on(self,event,callback):self.callbacks[event]=callback
        def connect(self,url,**kwargs):
            assert kwargs['auth']=={'user':'user','token':'session'}
            self.connected=True
        def emit(self,event,values):
            assert event=='join';joined.extend(values)
            self.callbacks['stock'](packet(clock()))
            ready.set()
        def disconnect(self):self.connected=False
    stream=BreezeQuotes(settings,clock,client_factory=lambda:httpx.Client(transport=httpx.MockTransport(respond)),socket_factory=Socket)
    stream.start()
    assert ready.wait(3)
    stream._publish();assert stream.fetch(['ICICIBANK'])
    stream.close();assert len(joined)==20 and seen[1][1].endswith('/customerdetails')
    assert stream.fetch(['ICICIBANK'])==[]


def test_expired_session_exposes_safe_auth_state_without_broker_details(system):
    engine,clock,_=system;configure(engine)
    def respond(request):
        if request.url.path.endswith('.zip'):return httpx.Response(200,content=master_zip())
        return httpx.Response(200,json={'Status':500,'Success':None,'Error':'private-session'})
    stream=BreezeQuotes(engine.settings,clock,client_factory=lambda:httpx.Client(transport=httpx.MockTransport(respond)))
    stream.start()
    deadline=time.monotonic()+2
    while stream.status!='AUTH_REQUIRED' and time.monotonic()<deadline:time.sleep(.01)
    assert stream.status=='AUTH_REQUIRED'
    assert stream.fetch(['ICICIBANK'])==[]
    assert 'private-session' not in stream.cache_path.read_text()
    stream.close()


def test_breeze_quotes_fill_only_when_active_and_match_existing_paper_rules(system):
    engine,clock,_=system;settings=configure(engine)
    engine.ingest(make_signal(engine));engine.step()
    stream=BreezeQuotes(settings,clock);stream.status='CONNECTED';stream.instruments=parse_master(master_zip())
    stream.on_tick(packet(clock()));stream._publish();quote,=stream.fetch(['ICICIBANK'])
    engine.quote(quote,'breeze',observed_ms=stream.observed_ms);engine.step()
    assert not engine.portfolio()['positions']  # manual selected, Breeze can't fill.
    engine.select_feed('breeze');clock.advance(1000)
    stream.on_tick(packet(clock()));stream._publish();quote,=stream.fetch(['ICICIBANK'])
    with engine.db.read() as s:selection=engine.active_feed(s)
    engine.quote(quote,'breeze',selection=selection,observed_ms=stream.observed_ms);engine.step()
    assert len(engine.portfolio()['positions'])==1
    with engine.db.read() as s:assert s.scalar(select(func.count()).select_from(Fill))==1
    assert engine.portfolio()['reserved_paise']==0
    stream.close()


def test_dashboard_can_select_breeze_and_quote_without_a_second_socket(system,monkeypatch):
    from fastapi.testclient import TestClient
    from sbsm.api import create_app
    from sbsm.readiness import report
    engine,clock,calendar=system;configure(engine)
    stream=BreezeQuotes(engine.settings,clock);stream.status='CONNECTED';stream.instruments=parse_master(master_zip())
    stream.on_tick(packet(clock()));stream._publish()
    auth={'Authorization':'Bearer '+'a'*40}
    def reader(settings,provider):
        assert provider=='breeze'
        return BreezeQuotes(settings,clock)
    monkeypatch.setattr('sbsm.api.quote_feed',reader)
    with TestClient(create_app(engine.settings,engine.db,calendar,clock)) as c:
        assert c.post('/controls/market-data',json={'provider':'breeze'},headers=auth).status_code==200
        response=c.get('/api/market-data/quote?provider=breeze&symbol=ICICIBANK',headers=auth)
        assert response.status_code==200 and response.json()['fresh']
        assert 'private-' not in response.text
        assert set(report(engine)['providers'])=={'kite','dhan','breeze'}
    stream.close()


def test_safe_breeze_failure_notification_is_deduplicated_and_does_not_touch_cash(system,monkeypatch):
    from sbsm.breeze import record_health
    from sbsm.models import Notification
    engine,clock,_=system;configure(engine)
    engine.settings.telegram_enabled=True
    engine.settings.telegram_bot_token=SecretStr('123:'+30*'z')
    engine.settings.telegram_chat_id=SecretStr('456')
    before=engine.portfolio()
    monkeypatch.setattr('sbsm.breeze.stream_health',lambda settings:{'status':'AUTH_REQUIRED','message':'Update the Breeze session token in Render.'})
    record_health(engine);record_health(engine)
    with engine.db.read() as s:
        rows=list(s.scalars(select(Notification)))
        assert len(rows)==1 and 'private-' not in rows[0].body
    after=engine.portfolio()
    for name in ('cash_paise','reserved_paise','realized_paise'):
        assert after.get(name)==before.get(name)


def test_incomplete_security_master_is_rejected():
    text='Token,ShortName,ExchangeCode,Series,ticksize\n1,ICIBAN,ICICIBANK,EQ,0.05\n'
    target=io.BytesIO()
    with zipfile.ZipFile(target,'w') as z:z.writestr('NSEScripMaster.txt',text)
    with pytest.raises(ValueError,match='complete'):parse_master(target.getvalue())
