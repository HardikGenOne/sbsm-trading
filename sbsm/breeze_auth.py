"""User-driven Breeze login. No passwords, OTP automation or order endpoints.

Breeze does not document OAuth state echoing. A short-lived HttpOnly browser
challenge plus a verified, pinned broker account binds each callback instead.
All HTTP happens before short SQL transactions, never under the account lock.
"""
from datetime import datetime, timedelta
from hashlib import sha256
import secrets
import time
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet, InvalidToken
import httpx
from pydantic import SecretStr
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .breeze import AUTH_URL
from .dhan_auth import effective_settings as dhan_settings
from .models import BreezeCredential, BreezeLogin

FLOW_COOKIE = 'sbsm_breeze_flow'
CALLBACK_PATH = '/auth/breeze/callback'
LIFETIME_MS = 10 * 60_000
SESSION_FIELDS = {'API_Session', 'apisession'}


class LoginError(ValueError):
    """Fixed safe code; never carry broker response text or callback values."""
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)



def callback_token(pairs):
    """Accept known Breeze returns; reject duplicates across query/form/aliases."""
    tokens = [value for key, value in pairs if key in SESSION_FIELDS]
    if len(tokens) != 1 or not tokens[0]:
        raise LoginError('INVALID_RETURN', 'Breeze callback did not contain exactly one session.')
    return tokens[0]


def flow_samesite(settings):
    # The broker may return a cross-site form POST. This short-lived, path-
    # scoped challenge must accompany it. The admin session stays Strict;
    # every callback still requires a matching verified broker account.
    return 'none' if settings.session_cookie_secure else 'lax'



def digest(value):
    return sha256(value.encode()).hexdigest()


def cipher(settings):
    try:
        return Fernet(settings.broker_token_key.get_secret_value().encode())
    except (ValueError, TypeError):
        raise LoginError('CONFIGURATION', 'Configure the server broker-token encryption key first.') from None


def app_identity(settings):
    return digest(settings.breeze_api_key.get_secret_value())


def session_expiry(now):
    # Broker sessions can expire at midnight even if created less than 24h ago.
    stamp = datetime.fromtimestamp(now / 1000, ZoneInfo('Asia/Kolkata'))
    return int((stamp + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0).timestamp() * 1000)


def verify_session(settings, token):
    if not isinstance(token, str) or not 1 <= len(token) <= 4096 or any(ord(c) < 33 or ord(c) > 126 for c in token):
        raise LoginError('INVALID_SESSION', 'Breeze returned an invalid session. Start Connect Breeze again.')
    try:
        # CustomerDetails verifies the returned browser session, read-only.
        with httpx.Client(timeout=10, follow_redirects=False) as client:
            response = client.request('GET', AUTH_URL, json={
                'AppKey': settings.breeze_api_key.get_secret_value(), 'SessionToken': token})
            response.raise_for_status()
            body = response.json()
    except (httpx.HTTPError, ValueError):
        raise LoginError('BROKER_UNAVAILABLE', 'Breeze session verification is temporarily unavailable.') from None
    if not isinstance(body, dict) or body.get('Status') != 200:
        raise LoginError('BROKER_REJECTED', 'Breeze could not verify this session. Please log in again.')
    success = body.get('Success')
    if not isinstance(success, dict) or not success.get('session_token'):
        raise LoginError('BROKER_RESPONSE_INVALID', 'Breeze did not return a usable session response.')
    user = success.get('idirect_userid')
    if not isinstance(user, str) or not user.strip():
        raise LoginError('BROKER_ACCOUNT_MISSING', 'Breeze did not return an account identifier.')
    return digest(user.strip().upper())


def effective_settings(settings, db, now=None):
    runtime = dhan_settings(settings, db)
    now = int(time.time() * 1000) if now is None else now
    with db.read() as session:
        row = session.get(BreezeCredential, 1)
        if row is None:
            return runtime  # Existing Render session remains a one-time bootstrap.
        token = ''
        if row.app_fingerprint == app_identity(settings) and row.expires_ms > now:
            try:
                token = cipher(settings).decrypt(row.encrypted_token.encode()).decode()
            except (ValueError, InvalidToken):
                pass  # Never fall back to the stale Render seed after a daily login.
    return runtime.model_copy(update={'breeze_session_token': SecretStr(token)})


def health(settings, db, now):
    with db.read() as session:
        row = session.get(BreezeCredential, 1)
        ready = bool(row and row.app_fingerprint == app_identity(settings) and row.expires_ms > now)
        return {'login_available': bool(settings.breeze_api_key.get_secret_value() and settings.breeze_api_secret.get_secret_value() and settings.broker_token_key.get_secret_value()),
                'account_linked': bool(row and row.encrypted_token), 'saved_session': ready, 'updated_ms': row.updated_ms if row else None,
                'expires_ms': row.expires_ms if row else None}


def begin(settings, db, now, account_id=""):
    crypt = cipher(settings)
    if not settings.breeze_api_key.get_secret_value() or not settings.breeze_api_secret.get_secret_value():
        raise ValueError('Configure the Breeze API key and secret on the server first.')
    app = app_identity(settings)
    with db.read() as session:
        row = session.get(BreezeCredential, 1)
        pinned = row.account_fingerprint if row and row.encrypted_token and row.app_fingerprint == app else None
    if pinned is None:
        seed = settings.breeze_session_token.get_secret_value()
        # A first-time account ID comes only from the authenticated, CSRF-
        # protected dashboard POST, never from the broker callback/query string.
        if account_id:
            if not account_id.isascii() or not account_id.isalnum() or len(account_id) > 40:
                raise ValueError('Enter your ICICIdirect user ID, using letters and numbers only.')
            account, seed = digest(account_id.upper()), ''
        else:
            try:
                account = verify_session(settings, seed)
            except ValueError:
                raise ValueError('Enter your ICICIdirect user ID once, then Connect Breeze. Your current initial session could not be verified.') from None
        # Pin from an admin-supplied ID or verified configured session, never
        # an unsolicited callback. Key rotation must keep a verified account.
        try:
            with Session(db.engine) as session, session.begin():
                row = session.get(BreezeCredential, 1, with_for_update=True)
                if row and row.encrypted_token and row.account_fingerprint != account:
                    raise ValueError('Breeze account differs from the previously linked account.')
                if not row:
                    row = BreezeCredential(id=1)
                    session.add(row)
                if row.app_fingerprint != app or not row.encrypted_token:
                    row.app_fingerprint, row.account_fingerprint = app, account
                    row.encrypted_token = crypt.encrypt(seed.encode()).decode() if seed else ''
                    row.updated_ms, row.expires_ms = now, session_expiry(now) if seed else 0
        except IntegrityError:
            # Another authenticated login established the pin concurrently.
            pass
    nonce = secrets.token_urlsafe(32)
    with Session(db.engine) as session, session.begin():
        row = session.get(BreezeCredential, 1)
        if not row or row.app_fingerprint != app:
            raise ValueError('Breeze setup changed. Please reconnect.')
        session.execute(delete(BreezeLogin).where(BreezeLogin.expires_ms <= now))
        count = session.scalar(select(func.count()).select_from(BreezeLogin))
        if count >= 5:
            raise ValueError('Too many login attempts. Wait ten minutes before reconnecting.')
        session.add(BreezeLogin(challenge=digest(nonce), app_fingerprint=app,
                               account_fingerprint=row.account_fingerprint, started_ms=now,
                               expires_ms=now + LIFETIME_MS, used=False))
    return nonce, 'https://api.icicidirect.com/apiuser/login?' + urlencode({'api_key': settings.breeze_api_key.get_secret_value()})


def complete(settings, db, nonce, token, now):
    if not nonce or len(nonce) > 128:
        raise LoginError('BROWSER_COOKIE_MISSING', 'Start Connect Breeze from your signed-in SBSM dashboard.')
    challenge = digest(nonce)
    with db.read() as session:
        flow = session.get(BreezeLogin, challenge)
        if not flow or flow.used or flow.expires_ms <= now or flow.app_fingerprint != app_identity(settings):
            raise LoginError('LOGIN_EXPIRED', 'Login expired or already used. Start Connect Breeze again.')
        account, started = flow.account_fingerprint, flow.started_ms
    returned_account = verify_session(settings, token)
    if returned_account != account:
        raise LoginError('ACCOUNT_MISMATCH', 'Breeze returned a different ICICIdirect account. Use your linked account.')
    encrypted = cipher(settings).encrypt(token.encode()).decode()
    with Session(db.engine) as session, session.begin():
        claimed = session.execute(update(BreezeLogin).where(
            BreezeLogin.challenge == challenge, BreezeLogin.used.is_(False), BreezeLogin.expires_ms > now
        ).values(used=True))
        if claimed.rowcount != 1:
            raise LoginError('LOGIN_EXPIRED', 'Login already completed or expired. Start Connect Breeze again.')
        row = session.get(BreezeCredential, 1, with_for_update=True)
        if not row or row.app_fingerprint != app_identity(settings) or row.account_fingerprint != account or row.updated_ms > started:
            raise LoginError('LOGIN_SUPERSEDED', 'A newer login or configuration change superseded this attempt.')
        row.encrypted_token, row.updated_ms, row.expires_ms = encrypted, now, session_expiry(now)
    # The worker observes the encrypted shared row on its next iteration and
    # replaces the stream/cache identity. No fund, order or position writes.
