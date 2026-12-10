"""Daily login security, encrypted persistence and unchanged paper accounting."""
from urllib.parse import parse_qs, urlparse

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pydantic import SecretStr
import httpx
import pytest
from sqlalchemy import func, select

from sbsm import breeze_auth as auth
from sbsm.api import create_app
from sbsm.breeze import identity
from sbsm.models import BreezeCredential, BreezeLogin, Ledger, Order, Position


def configure(engine):
    engine.settings.breeze_api_key = SecretStr('key /?&')
    engine.settings.breeze_api_secret = SecretStr('secret')
    engine.settings.breeze_session_token = SecretStr('old-seed')
    engine.settings.broker_token_key = SecretStr(Fernet.generate_key().decode())


def verify(settings, token):
    if token == 'bad':
        raise ValueError('Broker unavailable')
    return auth.digest('OTHER' if token == 'wrong-account' else 'EXPECTED')


def test_daily_login_encrypted_shared_restart_safe_no_accounting_changes(system, monkeypatch):
    engine, clock, _ = system
    configure(engine); monkeypatch.setattr(auth, 'verify_session', verify)
    before = engine.portfolio()
    nonce, login_url = auth.begin(engine.settings, engine.db, clock())
    assert parse_qs(urlparse(login_url).query)['api_key'] == ['key /?&']
    clock.advance()
    auth.complete(engine.settings, engine.db, nonce, 'new-session', clock())
    runtime = auth.effective_settings(engine.settings, engine.db, clock())
    assert runtime.breeze_session_token.get_secret_value() == 'new-session'
    assert identity(runtime) != identity(engine.settings)
    assert auth.effective_settings(engine.settings.model_copy(), engine.db, clock()).breeze_session_token.get_secret_value() == 'new-session'
    with engine.db.read() as s:
        row = s.get(BreezeCredential, 1)
        assert 'new-session' not in row.encrypted_token
        assert Fernet(engine.settings.broker_token_key.get_secret_value()).decrypt(row.encrypted_token.encode()) == b'new-session'
        assert s.scalar(select(func.count()).select_from(Ledger)) == 1
        assert s.scalar(select(func.count()).select_from(Order)) == 0
        assert s.scalar(select(func.count()).select_from(Position)) == 0
    assert engine.portfolio() == before
    with pytest.raises(ValueError):
        auth.complete(engine.settings, engine.db, nonce, 'new-session', clock())
    clock.value = auth.session_expiry(clock()) + 1
    assert auth.effective_settings(engine.settings, engine.db, clock()).breeze_session_token.get_secret_value() == ''
    # Expired Render seed is not queried again once the account is pinned.
    monkeypatch.setattr(auth, 'verify_session', lambda *_: pytest.fail('stale seed used'))
    nonce, _ = auth.begin(engine.settings, engine.db, clock())
    assert nonce


@pytest.mark.parametrize('kind', ['missing', 'forged', 'expired', 'wrong-account', 'bad'])
def test_failed_callbacks_cannot_replace_credentials(system, monkeypatch, kind):
    engine, clock, _ = system; configure(engine)
    monkeypatch.setattr(auth, 'verify_session', verify)
    nonce, _ = auth.begin(engine.settings, engine.db, clock())
    if kind == 'expired': clock.advance(auth.LIFETIME_MS)
    given_nonce = None if kind == 'missing' else 'forged' if kind == 'forged' else nonce
    with pytest.raises(ValueError):
        auth.complete(engine.settings, engine.db, given_nonce, kind, clock())
    assert auth.effective_settings(engine.settings, engine.db, clock()).breeze_session_token.get_secret_value() == 'old-seed'


def test_old_tab_does_not_overwrite_newer_login_or_changed_keys(system, monkeypatch):
    engine, clock, _ = system; configure(engine)
    monkeypatch.setattr(auth, 'verify_session', verify)
    old, _ = auth.begin(engine.settings, engine.db, clock())
    clock.advance(); fresh, _ = auth.begin(engine.settings, engine.db, clock())
    clock.advance(); auth.complete(engine.settings, engine.db, fresh, 'new-session', clock())
    with pytest.raises(ValueError): auth.complete(engine.settings, engine.db, old, 'older-session', clock())
    engine.settings.breeze_api_key = SecretStr('changed-key')
    assert auth.effective_settings(engine.settings, engine.db, clock()).breeze_session_token.get_secret_value() == ''
    with pytest.raises(ValueError): auth.complete(engine.settings, engine.db, old, 'older-session', clock())


def test_login_start_requires_admin_and_csrf_callback_is_clean_and_once(system, monkeypatch):
    engine, clock, calendar = system; configure(engine)
    monkeypatch.setattr(auth, 'verify_session', verify)
    app = create_app(engine.settings, engine.db, calendar, clock)
    with TestClient(app) as c:
        assert c.post('/auth/breeze/start').status_code == 401
        session = c.post('/auth/session', headers={'Authorization': 'Bearer ' + 'a'*40}).json()
        assert c.post('/auth/breeze/start').status_code == 403
        started = c.post('/auth/breeze/start', headers={'Origin':'http://testserver', 'X-CSRF-Token':session['csrf_token']})
        assert started.status_code == 200
        cookie = started.headers['set-cookie']
        assert 'HttpOnly' in cookie and 'SameSite=lax' in cookie and 'Max-Age=600' in cookie
        assert 'Path=/auth/breeze/callback' in cookie
        response = c.get('/auth/breeze/callback', params={'API_Session':'new-session'}, follow_redirects=False)
        assert response.status_code == 303 and response.headers['location'] == '/?breeze=connected#system'
        assert response.headers['cache-control'] == 'no-store'
        assert response.headers['referrer-policy'] == 'no-referrer'
        assert 'new-session' not in response.text + str(response.headers)
        assert c.get('/auth/breeze/callback?API_Session=new-session', follow_redirects=False).headers['location'].startswith('/?breeze=failed&breeze_reason=')
        assert c.get('/api/breeze_credentials').status_code == 404
        assert c.get('/api/breeze_logins').status_code == 404


def test_invalid_duplicate_callback_and_rate_limit(system, monkeypatch):
    engine, clock, calendar = system; configure(engine)
    monkeypatch.setattr(auth, 'verify_session', verify)
    app = create_app(engine.settings, engine.db, calendar, clock)
    with TestClient(app) as c:
        headers = {'Authorization':'Bearer '+'a'*40}
        for _ in range(5): assert c.post('/auth/breeze/start', headers=headers).status_code == 200
        assert c.post('/auth/breeze/start', headers=headers).status_code == 409
        assert 'failed' in c.get('/auth/breeze/callback?API_Session=a&API_Session=b', follow_redirects=False).headers['location']
        clock.advance(auth.LIFETIME_MS)
        assert c.post('/auth/breeze/start', headers=headers).status_code == 200


def test_customer_details_only_safe_read_request_and_sanitized_errors(system, monkeypatch):
    engine, _, _ = system; configure(engine)
    real_client = httpx.Client
    def respond(request):
        assert request.method == 'GET' and str(request.url) == auth.AUTH_URL
        return httpx.Response(200, json={'Status':200,'Success':{'idirect_userid':'EXPECTED', 'session_token':'internal-secret'}})
    monkeypatch.setattr(auth.httpx, 'Client', lambda **kw: real_client(transport=httpx.MockTransport(respond), **kw))
    assert auth.verify_session(engine.settings, 'candidate') == auth.digest('EXPECTED')
    with pytest.raises(ValueError, match='invalid session'): auth.verify_session(engine.settings, 'contains\nnewline')


def test_encryption_failure_does_not_fall_back_or_store_plaintext(system, monkeypatch):
    engine, clock, _ = system; configure(engine)
    monkeypatch.setattr(auth, 'verify_session', verify)
    auth.begin(engine.settings, engine.db, clock())
    engine.settings.broker_token_key = SecretStr(Fernet.generate_key().decode())
    assert auth.effective_settings(engine.settings, engine.db, clock()).breeze_session_token.get_secret_value() == ''


def test_slow_bootstrap_does_not_restore_seed_after_another_login(system, monkeypatch):
    engine, clock, _ = system; configure(engine)
    monkeypatch.setattr(auth, 'verify_session', verify)
    # First call saw no pin before its HTTP began; another request finishes
    # both bootstrap and login while that verification is still in flight.
    def slow_verify(settings, token):
        monkeypatch.setattr(auth, 'verify_session', verify)
        nonce, _ = auth.begin(settings, engine.db, clock())
        clock.advance()
        auth.complete(settings, engine.db, nonce, 'new-session', clock())
        return verify(settings, token)
    monkeypatch.setattr(auth, 'verify_session', slow_verify)
    auth.begin(engine.settings, engine.db, clock())
    assert auth.effective_settings(engine.settings, engine.db, clock()).breeze_session_token.get_secret_value() == 'new-session'


def test_first_link_from_authenticated_account_id_needs_no_valid_render_session(system, monkeypatch):
    engine, clock, calendar = system; configure(engine)
    engine.settings.breeze_session_token = SecretStr('expired')
    monkeypatch.setattr(auth, 'verify_session', lambda *_: pytest.fail('old seed must not be used'))
    app = create_app(engine.settings, engine.db, calendar, clock)
    with TestClient(app) as c:
        headers={'Authorization':'Bearer '+'a'*40}
        response=c.post('/auth/breeze/start',headers=headers,json={'account_id':'TYPO'})
        assert response.status_code == 200
        response=c.post('/auth/breeze/start',headers=headers,json={'account_id':'expected'})
        assert response.status_code == 200
        assert auth.effective_settings(engine.settings,engine.db,clock()).breeze_session_token.get_secret_value() == ''
        monkeypatch.setattr(auth, 'verify_session', verify)
        response=c.get('/auth/breeze/callback?API_Session=new-session',follow_redirects=False)
        assert 'connected' in response.headers['location']
        assert auth.health(engine.settings,engine.db,clock())['account_linked']
        # Specifying another ID after the link cannot replace the pinned account.
        nonce,_=auth.begin(engine.settings,engine.db,clock(),'OTHER')
        with pytest.raises(ValueError):auth.complete(engine.settings,engine.db,nonce,'wrong-account',clock())
        assert auth.effective_settings(engine.settings,engine.db,clock()).breeze_session_token.get_secret_value() == 'new-session'


def test_simultaneous_callbacks_commit_only_once(system, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    engine, clock, _=system;configure(engine)
    monkeypatch.setattr(auth,'verify_session',verify)
    nonce,_=auth.begin(engine.settings,engine.db,clock(),'EXPECTED')
    ready=Barrier(2)
    def simultaneous_verify(settings, token):
        ready.wait(timeout=5)
        return verify(settings,token)
    monkeypatch.setattr(auth,'verify_session',simultaneous_verify)
    def finish():
        try:
            auth.complete(engine.settings,engine.db,nonce,'new-session',clock())
            return 'saved'
        except ValueError:
            return 'rejected'
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(lambda _:finish(),range(2)))==['rejected','saved']


@pytest.mark.parametrize('method,field',[('GET','API_Session'),('GET','apisession'),('POST','API_Session'),('POST','apisession')])
def test_breeze_query_and_form_callback_formats(system, monkeypatch, method, field):
    engine,clock,calendar=system;configure(engine)
    engine.settings.session_cookie_secure=True
    monkeypatch.setattr(auth,'verify_session',verify)
    app=create_app(engine.settings,engine.db,calendar,clock)
    with TestClient(app,base_url='https://testserver') as c:
        started=c.post('/auth/breeze/start',headers={'Authorization':'Bearer '+'a'*40},json={'account_id':'EXPECTED'})
        assert started.status_code==200
        assert 'SameSite=none' in started.headers['set-cookie'] and 'Secure' in started.headers['set-cookie']
        if method=='GET':response=c.get('/auth/breeze/callback',params={field:'new-session'},follow_redirects=False)
        else:response=c.post('/auth/breeze/callback',data={field:'new-session'},follow_redirects=False)
        assert response.status_code==303 and 'breeze=connected' in response.headers['location']
        assert 'new-session' not in str(response.headers)+response.text
        assert auth.effective_settings(engine.settings,engine.db,clock()).breeze_session_token.get_secret_value()=='new-session'
        assert c.get('/auth/breeze/callback?apisession=new-session',follow_redirects=False).headers['location'].startswith('/?breeze=failed&breeze_reason=')


@pytest.mark.parametrize('query,data',[
    ('API_Session=a&apisession=b',None),
    ('apisession=a&apisession=b',None),
    ('apisession=a',{'API_Session':'b'}),
    ('',{'API_Session':''}),
])
def test_ambiguous_callback_formats_never_verify_or_store(system,monkeypatch,query,data):
    engine,clock,calendar=system;configure(engine)
    monkeypatch.setattr(auth,'verify_session',verify)
    app=create_app(engine.settings,engine.db,calendar,clock)
    with TestClient(app) as c:
        c.post('/auth/breeze/start',headers={'Authorization':'Bearer '+'a'*40},json={'account_id':'EXPECTED'})
        monkeypatch.setattr(auth,'verify_session',lambda *_:pytest.fail('ambiguous tokens reached broker'))
        path='/auth/breeze/callback?'+query
        r=c.post(path,data=data,follow_redirects=False) if data is not None else c.get(path,follow_redirects=False)
        assert 'breeze=failed' in r.headers['location']
        assert not auth.health(engine.settings,engine.db,clock())['saved_session']


def test_cross_site_form_without_challenge_cannot_install_session(system,monkeypatch):
    engine,clock,calendar=system;configure(engine)
    monkeypatch.setattr(auth,'verify_session',lambda *_:pytest.fail('unbound callback reached broker'))
    with TestClient(create_app(engine.settings,engine.db,calendar,clock)) as c:
        r=c.post('/auth/breeze/callback',data={'API_Session':'attacker'},follow_redirects=False)
        assert 'breeze=failed' in r.headers['location']
        assert not auth.health(engine.settings,engine.db,clock())['account_linked']


@pytest.mark.parametrize('token,code', [('wrong-account','ACCOUNT_MISMATCH'),('new-session','BROWSER_COOKIE_MISSING')])
def test_failure_diagnostics_are_safe_and_specific(system,monkeypatch,caplog,token,code):
    engine,clock,calendar=system;configure(engine)
    monkeypatch.setattr(auth,'verify_session',verify)
    with TestClient(create_app(engine.settings,engine.db,calendar,clock)) as c:
        if code=='ACCOUNT_MISMATCH':
            c.post('/auth/breeze/start',headers={'Authorization':'Bearer '+'a'*40},json={'account_id':'EXPECTED'})
        r=c.get('/auth/breeze/callback',params={'apisession':token},follow_redirects=False)
        assert 'breeze_reason='+code in r.headers['location']
        assert code in caplog.text
        assert token not in caplog.text+str(r.headers)+r.text
        assert 'key /?&' not in caplog.text


@pytest.mark.parametrize('body,code',[
 ({'Status':500,'Error':'PRIVATE_RAW_BROKER_ERROR'},'BROKER_REJECTED'),
 ({'Status':200,'Success':{}},'BROKER_RESPONSE_INVALID'),
 ({'Status':200,'Success':{'session_token':'PRIVATE_SESSION'}},'BROKER_ACCOUNT_MISSING')])
def test_verification_stage_codes_do_not_expose_broker_response(system,monkeypatch,body,code):
    engine,_,_=system;configure(engine)
    real=httpx.Client
    monkeypatch.setattr(auth.httpx,'Client',lambda **kw:real(transport=httpx.MockTransport(lambda r:httpx.Response(200,json=body)),**kw))
    with pytest.raises(auth.LoginError) as caught:auth.verify_session(engine.settings,'candidate')
    assert caught.value.code==code
    assert 'PRIVATE' not in str(caught.value)
