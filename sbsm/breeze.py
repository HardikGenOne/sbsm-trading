"""Read-only Breeze NSE equity stream and shared snapshot reader.

Wire fields follow ICICI's official Breeze-Python-SDK. Only the paper worker
starts a socket; API diagnostics read its cache. No trading endpoints exist.
"""
import base64
import csv
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
import io
import json
import os
import threading
import time
import zipfile
import fcntl

import httpx
from pydantic import ValidationError

from .config import SYMBOLS
from .quote_cache import locked_snapshot
from .schemas import QuoteInput

MASTER_URL = 'https://directlink.icicidirect.com/MotherAppMaster/SecurityMaster.zip'
STREAM_URL = 'https://livestream.icicidirect.com'
AUTH_URL = 'https://api.icicidirect.com/breezeapi/api/v1/customerdetails'


def identity(settings):
    return sha256(json.dumps([getattr(settings, name).get_secret_value() for name in
                  ('breeze_api_key', 'breeze_api_secret', 'breeze_session_token')]).encode()).hexdigest()


def parse_master(content):
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        with archive.open('NSEScripMaster.txt') as raw:
            reader = csv.DictReader(io.TextIOWrapper(raw, encoding='utf-8-sig'))
            result = {}
            for source in reader:
                row = {k.strip().strip('"'): v.strip().strip('"') for k, v in source.items() if k and isinstance(v, str)}
                symbol = row.get('ExchangeCode', '').replace('BAJAJ-AUTO', 'BAJAJ_AUTO')
                if symbol not in SYMBOLS or row.get('Series') != 'EQ':
                    continue
                tick = Decimal(row['ticksize'])  # Breeze master expresses rupees.
                token = row['Token']
                if symbol in result or not token.isdigit() or not tick.is_finite() or tick < Decimal('.01'):
                    raise ValueError('Invalid Breeze equity metadata')
                result[symbol] = {'token': token, 'tick': str(tick), 'stock_code': row['ShortName']}
    if set(result) != set(SYMBOLS):
        raise ValueError('Breeze master does not cover the complete SBSM universe')
    return result


def parse_tick(packet, instruments, received_ms):
    # NSE level-one equity snapshot contains bid/ask quantities and last-trade
    # epoch in field 19. Do not stamp old LTP as fresh when packets arrive.
    if not isinstance(packet, list) or len(packet) != 21 or not isinstance(packet[0], str):
        return None
    mapping = {'4.1!'+value['token']: (symbol, value) for symbol, value in instruments.items()}
    if packet[0] not in mapping:
        return None
    symbol, meta = mapping[packet[0]]
    try:
        seconds = float(packet[19])
        asof = int(seconds*1000)
        def quantity(value):
            numeric = Decimal(str(value))
            if not numeric.is_finite() or numeric < 1 or numeric != int(numeric):
                raise ValueError('Invalid depth quantity')
            return int(numeric)
        if not 0 <= received_ms-asof <= 10_000:
            return None
        quote = QuoteInput(symbol=symbol, asof_ms=asof, bid=str(packet[6]), ask=str(packet[8]),
                           bid_quantity=quantity(packet[7]), ask_quantity=quantity(packet[9]),
                           last_price=str(packet[2]), tick_size=meta['tick'])
        return quote
    except (ValueError, TypeError, ArithmeticError, ValidationError):
        return None


def stream_health(settings):
    feed = BreezeQuotes(settings)
    try:
        with locked_snapshot(feed.cache_path) as state:
            now = int(time.time()*1000)
            fresh_writer = 0 <= now-state.get('heartbeat_ms', 0) < 15_000
            status = state.get('status', 'WAITING') if fresh_writer else 'WAITING'
            return {'status': status, 'message': {
                'CONNECTED': 'Breeze stream connected. Fresh two-sided quotes are checked separately.',
                'CONNECTING': 'Connecting Breeze session and subscribing to 20 NSE stocks.',
                'AUTH_REQUIRED': 'Breeze session rejected. Use Connect Breeze in System health and log in again.',
                'RECONNECTING': 'Breeze stream disconnected. Reconnecting; stale quotes cannot fill paper orders.',
                'ERROR': 'Breeze connection or instrument setup failed. Check credentials and market-data availability.',
                'WAITING': 'Select Breeze as the active provider to start its worker stream; verify the worker is running.',
            }.get(status, 'Waiting for Breeze stream.'), 'last_tick_ms': state.get('last_tick_ms'),
                    'mapped_symbols': state.get('mapped_symbols', 0)}
    finally:
        feed.close()


def record_health(engine, runtime_settings=None):
    """Persist safe stream transitions and enqueue alerts, never network I/O."""
    from .models import Audit, NotificationState
    from .notifications import enqueue
    value = stream_health(runtime_settings or engine.settings)
    status = value['status']
    # Suppress transient CONNECTING/RECONNECTING chatter. Stale quote checks
    # still block fills during those states; persistent failures are actionable.
    if status not in ('CONNECTED', 'AUTH_REQUIRED', 'ERROR'):
        return
    with engine.db.read() as session:
        previous = session.get(NotificationState, 'breeze_stream')
        if previous and previous.value.get('status') == status:
            return
    now = engine.clock()
    with engine.db.write() as (session, _):
        previous = session.get(NotificationState, 'breeze_stream')
        if previous and previous.value.get('status') == status:
            return
        session.merge(NotificationState(key='breeze_stream', value={'status': status, 'changed_ms': now}))
        audit = Audit(time_ms=now, action='BREEZE_STREAM', detail=status)
        session.add(audit); session.flush()
        enqueue(session, engine.settings, f'audit:{audit.id}', 'BREEZE ' + status,
                [value['message'], 'Paper execution only. No live order was placed.'], now)


class BreezeQuotes:
    def __init__(self, settings, clock=None, client_factory=None, socket_factory=None):
        self.settings = settings
        self.clock = clock or (lambda: int(time.time()*1000))
        self.cache_path = settings.market_cache_dir/('breeze-'+identity(settings)+'.json')
        self.client_factory = client_factory or (lambda: httpx.Client(timeout=12, follow_redirects=False))
        self.socket_factory = socket_factory
        self.stop = threading.Event()
        self.thread = None
        self.socket = None
        self.observed_ms = None
        self.mutex = threading.RLock()
        self.quotes = {}
        self.instruments = {}
        self.status = 'WAITING'
        self.last_tick_ms = None

    def _publish(self):
        with self.mutex:
            state = {'status': self.status, 'heartbeat_ms': self.clock(),
                     'last_tick_ms': self.last_tick_ms, 'mapped_symbols': len(self.instruments),
                     'quotes': dict(self.quotes) if self.status == 'CONNECTED' else {}}
        with locked_snapshot(self.cache_path) as target:
            target.clear(); target.update(state)

    def on_tick(self, packet):
        now = self.clock()
        with self.mutex:
            if self.status != 'CONNECTED':
                return
            quote = parse_tick(packet, self.instruments, now)
            if quote is not None:
                self.quotes[quote.symbol] = {'quote': quote.model_dump(mode='json'), 'observed_ms': now}
                self.last_tick_ms = now

    def disconnected(self, *args):
        with self.mutex:
            self.status = 'RECONNECTING'
            self.quotes.clear()
        self._publish()

    def start(self):
        if self.thread is None:
            self.thread = threading.Thread(target=self._run, name='breeze-quotes', daemon=True)
            self.thread.start()

    def _run(self):
        # Only one stream owner across supervised processes. Diagnostics never
        # call start(). OS releases the lock after a crash/redeploy.
        self.cache_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with open(self.cache_path.with_suffix('.stream.lock'), 'a') as lease:
            os.chmod(lease.name, 0o600)
            try:
                fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return
            while not self.stop.is_set():
                try:
                    with self.mutex:
                        self.status = 'CONNECTING'; self.quotes.clear()
                    self._publish()
                    with self.client_factory() as client:
                        response = client.get(MASTER_URL); response.raise_for_status()
                        self.instruments = parse_master(response.content)
                        # Official SDK's CustomerDetails bootstrap exchanges the
                        # browser session for user/socket-session credentials.
                        response = client.request('GET', AUTH_URL, json={
                            'AppKey': self.settings.breeze_api_key.get_secret_value(),
                            'SessionToken': self.settings.breeze_session_token.get_secret_value()})
                        response.raise_for_status()
                        body = response.json()
                        if body.get('Status') != 200 or not isinstance(body.get('Success'), dict):
                            raise PermissionError('Breeze session rejected')
                        encoded = body['Success']['session_token']
                        user, session = base64.b64decode(encoded, validate=True).decode().split(':', 1)
                        if not user or not session:
                            raise PermissionError('Breeze session unavailable')
                    if self.stop.is_set():
                        break
                    if self.socket_factory:
                        socket = self.socket_factory()
                    else:
                        import socketio
                        socket = socketio.Client(reconnection=False, logger=False, engineio_logger=False, request_timeout=8)
                    self.socket = socket
                    socket.on('stock', self.on_tick)
                    socket.on('disconnect', self.disconnected)
                    socket.connect(STREAM_URL, headers={'User-Agent': 'python-socketio[client]/socket'},
                                   auth={'user': user, 'token': session}, transports=['websocket'], wait_timeout=5)
                    # Set CONNECTED only for a connected transport. No stale
                    # cache reuse across connections or credential rotations.
                    if not socket.connected:
                        raise ConnectionError('Stream unavailable')
                    with self.mutex:
                        self.status = 'CONNECTED'
                    socket.emit('join', ['4.1!'+meta['token'] for meta in self.instruments.values()])
                    while not self.stop.wait(0.5):
                        if not socket.connected:
                            break
                        self._publish()
                    self.disconnected()
                except PermissionError:
                    with self.mutex:
                        self.status = 'AUTH_REQUIRED'; self.quotes.clear()
                except httpx.HTTPStatusError as exc:
                    with self.mutex:
                        self.status = 'AUTH_REQUIRED' if exc.response.status_code in (401, 403) else 'ERROR'
                        self.quotes.clear()
                except Exception:
                    # Never log raw session responses, socket auth or URLs.
                    with self.mutex:
                        self.status = 'ERROR'; self.quotes.clear()
                finally:
                    terminal_status = self.status
                    if self.socket is not None:
                        try:
                            self.socket.disconnect()
                        except Exception:
                            pass
                        self.socket = None
                    if terminal_status in ("AUTH_REQUIRED", "ERROR"):
                        self.status = terminal_status
                self._publish()
                # Keep health heartbeat current through backoff. No REST poll
                # loop: session failures retry at most once every five minutes.
                delay = 300 if self.status in ('AUTH_REQUIRED', 'ERROR') else 5
                for _ in range(delay):
                    if self.stop.wait(1):
                        break
                    self._publish()
            with self.mutex:
                self.status = 'WAITING'; self.quotes.clear()
            self._publish()

    def fetch(self, symbols):
        now = self.clock()
        result, observations = [], []
        with locked_snapshot(self.cache_path) as state:
            if state.get('status') != 'CONNECTED' or not 0 <= now-state.get('heartbeat_ms', 0) < 15_000:
                return []
            for symbol in symbols:
                saved = state.get('quotes', {}).get(symbol)
                if not saved or symbol not in SYMBOLS:
                    continue
                try:
                    quote = QuoteInput.model_validate(saved['quote'])
                    observed = saved['observed_ms']
                    if quote.symbol != symbol or not (0 <= now-quote.asof_ms <= self.settings.quote_max_age_seconds*1000
                                                     and 0 <= now-observed <= self.settings.quote_max_age_seconds*1000):
                        continue
                    result.append(quote); observations.append(observed)
                except (ValueError, KeyError, TypeError):
                    continue
        self.observed_ms = min(observations) if observations else None
        return result

    def close(self):
        self.stop.set()
        if self.socket is not None:
            try:
                self.socket.disconnect()
            except Exception:
                pass
        if self.thread is not None:
            self.thread.join(timeout=20)
