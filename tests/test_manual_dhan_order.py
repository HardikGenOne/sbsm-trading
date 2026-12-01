from decimal import Decimal
import httpx
import pytest
from scripts.manual_dhan_adanient import ManualError, payload, submit_once


def test_payload_hardcodes_one_buy_delivery_and_valid_tick():
    p=payload('fake-client','123',Decimal('2500.05'),Decimal('0.05'))
    assert p['quantity']==1 and p['transactionType']=='BUY' and p['productType']=='CNC'
    assert p['orderType']=='LIMIT' and p['afterMarketOrder'] is False
    for value in ('NaN','Infinity','-1','0','2500.03'):
        with pytest.raises(ManualError):payload('fake-client','123',Decimal(value),Decimal('0.05'))


@pytest.mark.parametrize('outcome',['success','timeout','rejected','invalid'])
def test_single_post_never_retries_even_after_restart(tmp_path,outcome):
    calls=[]
    def respond(request):
        calls.append(request)
        if outcome=='timeout':raise httpx.ReadTimeout('secret',request=request)
        if outcome=='rejected':return httpx.Response(400,json={'errorMessage':'secret'})
        if outcome=='invalid':return httpx.Response(200,text='secret')
        return httpx.Response(200,json={'orderId':'test-order','orderStatus':'PENDING'})
    path=tmp_path/'intent.json';p=payload('fake-client','123',Decimal(2500),Decimal('0.05'))
    with httpx.Client(base_url='https://api.dhan.co',transport=httpx.MockTransport(respond)) as c:
        result=submit_once(c,p,path)
        with pytest.raises(ManualError):submit_once(c,p,path)
    assert len(calls)==1
    assert 'secret' not in path.read_text() and 'fake-client' not in path.read_text()
    assert result['state']==('ACKNOWLEDGED' if outcome=='success' else 'NOT_ACKNOWLEDGED_CHECK_BROKER' if outcome=='rejected' else 'UNKNOWN_CHECK_BROKER_DO_NOT_RETRY')
