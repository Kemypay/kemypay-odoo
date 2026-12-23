# Part of the official KemyPay integration for Odoo. MIT License, Copyright (c) 2026 Kemite Group, LLC.
"""Small KemyPay client used by the Odoo payment provider.

This file has no Odoo import on purpose: it is tested on its own (``python -m unittest`` from the repository root),
and the Odoo models only call it. Standard library only.

Contract (same as every official KemyPay SDK):

* the secret key (``sk_test_`` / ``sk_live_``) only; a publishable key (``pk_``) is refused;
* ``User-Agent: KemyPay-SDK/odoo/<version>``, ``X-KemyPay-Client`` and a new ``X-Request-ID`` for every attempt;
* amounts are decimal strings, never floats;
* GET calls are retried with growing waits on network errors, timeouts, 429 and 5xx; POST calls are never retried;
* errors are typed (code, message, details, HTTP status, request id) and never contain the key;
* webhooks: ``X-KemyPay-Signature: t=<unix>,v1=<hex>``, HMAC-SHA256 over ``"<t>.<raw body>"``, constant-time
  comparison, 300 seconds tolerance.
"""

import hashlib
import hmac
import json
import random
import re
import socket
import time
import uuid
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from urllib import error as urlerror
from urllib import request as urlrequest
from urllib.parse import quote, urlencode, urlsplit, urlunsplit, parse_qsl

VERSION = '0.1.0'
DEFAULT_BASE_URL = 'https://api.kemypay.com/v1'
USER_AGENT = 'KemyPay-SDK/odoo/%s' % VERSION
CLIENT_HEADER = 'kemypay-odoo/%s' % VERSION
DEFAULT_TIMEOUT = 30
DEFAULT_MAX_RETRIES = 2
SIGNATURE_HEADER = 'X-KemyPay-Signature'
DEFAULT_TOLERANCE = 300

_SECRET_KEY = re.compile(r'^sk_(live|test)_[A-Za-z0-9_-]+$')
_REFERENCE_CHARS = re.compile(r'[^A-Za-z0-9._:-]')
_RETRY_BASE_DELAY = 0.5
_RETRY_MAX_DELAY = 20.0

# Crypto results where the full amount arrived. Anything else is left to the merchant to review.
CRYPTO_FULLY_PAID = ('paid', 'paid_over')


# ── Errors ─────────────────────────────────────────────────────────────────────────────────────────────────────────

class KemyPayError(Exception):
    """Any error of the KemyPay API or of this client."""

    def __init__(self, message, code='API_ERROR', status=0, details=None, request_id=None, retry_after=None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status
        self.details = details or {}
        self.request_id = request_id
        self.retry_after = retry_after

    def __str__(self):
        suffix = ' (request %s)' % self.request_id if self.request_id else ''
        return '[%s] %s%s' % (self.code, self.message, suffix)


class AuthenticationError(KemyPayError):
    """Missing, malformed or refused key (401), or a publishable key given to the server client."""


class PermissionError_(KemyPayError):
    """The key may not do this (403): business not verified, IP not allowed…"""


class NotFoundError(KemyPayError):
    """404."""


class ConflictError(KemyPayError):
    """409: idempotency conflict, session already closed."""


class InvalidRequestError(KemyPayError):
    """422 (or 400): a field is missing or wrong; ``details`` says which."""


class RateLimitError(KemyPayError):
    """429."""


class ApiError(KemyPayError):
    """5xx or an answer that is not a KemyPay answer."""


class ConnectionError_(KemyPayError):
    """Network error or timeout: no answer from KemyPay."""


class SignatureVerificationError(KemyPayError):
    """A webhook delivery that cannot be trusted: answer 400 and ignore it."""


_BY_STATUS = {400: InvalidRequestError, 401: AuthenticationError, 403: PermissionError_, 404: NotFoundError,
              409: ConflictError, 422: InvalidRequestError, 429: RateLimitError}


# ── Amounts and references ────────────────────────────────────────────────────────────────────────────────────────

def format_amount(amount, decimals):
    """Odoo amount (float in the database) → KemyPay decimal string with the decimals of the currency.

    ``format_amount(49.0, 2) == '49.00'``, ``format_amount(5000, 0) == '5000'``. The float is read through ``repr``
    and rounded half-up once, so ``0.1 + 0.2`` gives ``'0.30'``, never ``'0.30000000000000004'``.
    """
    if isinstance(amount, bool) or amount is None:
        raise InvalidRequestError('The amount is missing.', 'INVALID_ARGUMENT')
    try:
        value = Decimal(str(amount))
    except (InvalidOperation, ValueError):
        raise InvalidRequestError('The amount is not a number.', 'INVALID_ARGUMENT')
    if value <= 0:
        raise InvalidRequestError('The amount must be positive.', 'INVALID_ARGUMENT')
    decimals = int(decimals)
    quantum = Decimal(1) if decimals == 0 else Decimal(1).scaleb(-decimals)
    return str(value.quantize(quantum, rounding=ROUND_HALF_UP))


def same_amount(a, b):
    """``'49.00'`` and ``'49'`` are the same amount."""
    try:
        return Decimal(str(a)) == Decimal(str(b))
    except (InvalidOperation, ValueError):
        return False


def to_reference(odoo_reference):
    """Odoo transaction reference → KemyPay ``reference`` (1–100 of ``A-Z a-z 0-9 . _ : -``).

    ``S00042-1`` stays ``odoo-S00042-1``; ``INV/2026/0007-1`` becomes ``odoo-INV-2026-0007-1-<hash>`` (the hash keeps
    two references that differ only by a replaced character apart).
    """
    raw = str(odoo_reference or '').strip()
    if not raw:
        raise InvalidRequestError('The transaction has no reference.', 'INVALID_ARGUMENT')
    clean = _REFERENCE_CHARS.sub('-', raw)
    if clean != raw:
        clean = '%s-%s' % (clean, hashlib.sha256(raw.encode('utf-8')).hexdigest()[:8])
    reference = 'odoo-' + clean
    if len(reference) > 100:
        reference = reference[:87] + '-' + hashlib.sha256(raw.encode('utf-8')).hexdigest()[:12]
    return reference


def with_language(url, lang):
    """Adds ``lang=xx`` to the hosted page URL (the page speaks 38 languages)."""
    if not url or not lang:
        return url
    code = str(lang).split('_')[0].lower()
    if not re.match(r'^[a-z]{2}$', code):
        return url
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != 'lang'] + [('lang', code)]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def split_url(url):
    """``https://h/p?t=1`` → (``https://h/p``, ``{'t': '1'}``): a GET form drops the query string of its action."""
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, '', '')), dict(parse_qsl(parts.query, keep_blank_values=True))


def decide(session, expected_amount, expected_currency):
    """What a session means for the Odoo transaction: ``'done'``, ``'review'``, ``'cancel'`` or ``'pending'``.

    ``done`` only when the session is completed for the expected amount and currency, by mobile money or by a crypto
    payment where the full amount arrived. Under-paid or late crypto payments (``wrong_amount``, ``paid_late``) are
    ``review``: the money is on the merchant's KemyPay balance, the merchant decides.
    """
    status = (session or {}).get('status')
    if status == 'completed':
        if not same_amount(session.get('amount'), expected_amount) or session.get('currency') != expected_currency:
            return 'review'
        payment = session.get('payment') or {}
        if payment.get('method') == 'mobile_money':
            return 'done'
        if payment.get('method') == 'crypto' and payment.get('crypto_status') in CRYPTO_FULLY_PAID:
            return 'done'
        return 'review'
    if status in ('expired', 'cancelled'):
        return 'cancel'
    return 'pending'


# ── Webhooks ──────────────────────────────────────────────────────────────────────────────────────────────────────

def compute_signature(timestamp, payload, secret):
    if isinstance(payload, str):
        payload = payload.encode('utf-8')
    return hmac.new(secret.encode('utf-8'), str(int(timestamp)).encode('ascii') + b'.' + payload, hashlib.sha256).hexdigest()


def generate_test_header(payload, secret, timestamp=None):
    """A valid signature header, for your own tests only."""
    timestamp = int(time.time()) if timestamp is None else int(timestamp)
    return 't=%d,v1=%s' % (timestamp, compute_signature(timestamp, payload, secret))


def _parse_header(header):
    timestamp, signatures = None, []
    for item in str(header or '').split(','):
        key, sep, value = item.strip().partition('=')
        if not sep:
            continue
        if key == 't' and re.match(r'^\d{1,12}$', value):
            timestamp = int(value)
        elif key == 'v1' and re.match(r'^[0-9a-fA-F]{64}$', value):
            signatures.append(value.lower())
    return timestamp, signatures


def verify_signature(payload, signature_header, secret, tolerance=DEFAULT_TOLERANCE, now=None):
    """Raises :class:`SignatureVerificationError` unless the delivery is signed with ``secret`` and recent."""
    if not secret or not str(secret).strip():
        raise SignatureVerificationError('No webhook signing secret configured.', 'WEBHOOK_SECRET_MISSING')
    if not isinstance(payload, (bytes, str)):
        raise SignatureVerificationError('Pass the raw body (bytes), never a parsed object.', 'WEBHOOK_PAYLOAD_INVALID')
    timestamp, signatures = _parse_header(signature_header)
    if timestamp is None or not signatures:
        raise SignatureVerificationError('Missing or malformed X-KemyPay-Signature header.', 'WEBHOOK_SIGNATURE_MISSING')
    now = int(time.time()) if now is None else int(now)
    if abs(now - timestamp) > tolerance:
        raise SignatureVerificationError('Delivery older or newer than %d seconds: refused.' % tolerance,
                                         'WEBHOOK_TIMESTAMP_OUTSIDE_TOLERANCE')
    expected = compute_signature(timestamp, payload, secret)
    valid = False
    for signature in signatures:
        if hmac.compare_digest(expected, signature):
            valid = True
    if not valid:
        raise SignatureVerificationError('Signature mismatch: check the signing secret of the endpoint.',
                                         'WEBHOOK_SIGNATURE_INVALID')


def construct_event(payload, signature_header, secret, tolerance=DEFAULT_TOLERANCE, now=None):
    """Verifies the delivery, then returns the event (a dict with ``id``, ``type``, ``data``)."""
    verify_signature(payload, signature_header, secret, tolerance, now)
    try:
        event = json.loads(payload.decode('utf-8') if isinstance(payload, bytes) else payload)
    except ValueError:
        raise SignatureVerificationError('The body is signed but is not valid JSON.', 'WEBHOOK_PAYLOAD_INVALID')
    if not isinstance(event, dict) or not isinstance(event.get('id'), str) or not isinstance(event.get('type'), str):
        raise SignatureVerificationError('The body is signed but is not a KemyPay event.', 'WEBHOOK_PAYLOAD_INVALID')
    return event


# ── HTTP client ───────────────────────────────────────────────────────────────────────────────────────────────────

def _urllib_transport(method, url, headers, body, timeout):
    """Default transport: returns (status, headers dict, body bytes); raises OSError on network errors."""
    req = urlrequest.Request(url, data=body, headers=headers, method=method)
    try:
        with urlrequest.urlopen(req, timeout=timeout) as response:  # noqa: S310 (https URL from the configuration)
            return response.status, dict(response.headers), response.read()
    except urlerror.HTTPError as exc:
        return exc.code, dict(exc.headers or {}), exc.read()


class KemyPayClient:
    """KemyPay payment sessions, server side.

    ``transport(method, url, headers, body, timeout) -> (status, headers, body)`` can be replaced (tests, proxy).
    """

    def __init__(self, secret_key, base_url=DEFAULT_BASE_URL, timeout=DEFAULT_TIMEOUT, max_retries=DEFAULT_MAX_RETRIES,
                 transport=None, sleep=time.sleep):
        key = (secret_key or '').strip()
        if not key:
            raise AuthenticationError('No KemyPay secret key configured.', 'INVALID_API_KEY')
        if key.startswith('pk_'):
            raise AuthenticationError('This is a publishable key (pk_…). The Odoo server needs your SECRET key (sk_…).',
                                      'PUBLISHABLE_KEY_NOT_ALLOWED')
        if not _SECRET_KEY.match(key):
            raise AuthenticationError('This is not a KemyPay secret key: it must start with sk_test_ or sk_live_.',
                                      'INVALID_API_KEY')
        self._key = key
        self.mode = 'live' if key.startswith('sk_live_') else 'test'
        self.base_url = base_url.rstrip('/')
        self.timeout = timeout
        self.max_retries = max(0, int(max_retries))
        self._transport = transport or _urllib_transport
        self._sleep = sleep

    def __repr__(self):
        return '<KemyPayClient mode=%s>' % self.mode  # never the key

    # Payment sessions
    def create_session(self, params):
        """``POST /payment-sessions``. ``params['amount']`` must be a decimal string. Never retried."""
        if not isinstance(params, dict):
            raise InvalidRequestError('params must be a dict.', 'INVALID_ARGUMENT')
        amount = params.get('amount')
        if isinstance(amount, (float, int)) or not isinstance(amount, str) or not re.match(r'^\d+(\.\d+)?$', amount):
            raise InvalidRequestError('amount must be a decimal string such as "49.00", never a number.',
                                      'INVALID_ARGUMENT', details={'amount': 'string required'})
        if not isinstance(params.get('currency'), str):
            raise InvalidRequestError('currency is required.', 'INVALID_ARGUMENT', details={'currency': 'required'})
        return self._request('POST', '/payment-sessions', body=params)

    def retrieve_session(self, session_id):
        return self._request('GET', '/payment-sessions/%s' % self._segment(session_id))

    def cancel_session(self, session_id):
        return self._request('POST', '/payment-sessions/%s/cancel' % self._segment(session_id))

    def list_sessions(self, status=None, page=None, limit=None):
        query = {k: v for k, v in (('status', status), ('page', page), ('limit', limit)) if v is not None}
        return self._request('GET', '/payment-sessions', query=query)

    @staticmethod
    def _segment(value):
        if not isinstance(value, str) or not value or len(value) > 100:
            raise InvalidRequestError('Invalid id.', 'INVALID_ARGUMENT')
        return quote(value, safe='')

    def _request(self, method, path, body=None, query=None):
        url = self.base_url + path + ('?' + urlencode(query) if query else '')
        data = json.dumps(body).encode('utf-8') if body is not None else None
        attempt = 0
        while True:
            try:
                return self._send(method, url, data)
            except KemyPayError as exc:
                if attempt >= self.max_retries or not self._retryable(exc, method):
                    raise
                self._sleep(self._delay(attempt, exc))
                attempt += 1

    @staticmethod
    def _retryable(exc, method):
        if method != 'GET':
            return False  # a POST that timed out may have been processed: never sent twice automatically
        return exc.status == 429 or exc.status >= 500 or exc.code in ('NETWORK_ERROR', 'TIMEOUT')

    @staticmethod
    def _delay(attempt, exc):
        if exc.retry_after is not None and exc.retry_after >= 0:
            return min(float(exc.retry_after), _RETRY_MAX_DELAY)
        base = _RETRY_BASE_DELAY * (2 ** attempt)
        return min(base + base * 0.25 * random.random(), _RETRY_MAX_DELAY)

    def _send(self, method, url, data):
        request_id = 'req_' + uuid.uuid4().hex[:24]
        headers = {
            'Authorization': 'Bearer ' + self._key,
            'Accept': 'application/json',
            'User-Agent': USER_AGENT,
            'X-KemyPay-Client': CLIENT_HEADER,
            'X-Request-ID': request_id,
        }
        if data is not None:
            headers['Content-Type'] = 'application/json'
        try:
            status, response_headers, raw = self._transport(method, url, headers, data, self.timeout)
        except socket.timeout:
            raise ConnectionError_('KemyPay did not answer in time.', 'TIMEOUT', request_id=request_id)
        except (OSError, urlerror.URLError) as exc:
            raise ConnectionError_('Could not reach KemyPay (%s).' % exc.__class__.__name__, 'NETWORK_ERROR',
                                   request_id=request_id)
        lower = {str(k).lower(): v for k, v in (response_headers or {}).items()}
        try:
            envelope = json.loads(raw.decode('utf-8')) if raw else {}
        except ValueError:
            envelope = None
        meta_id = ((envelope or {}).get('meta') or {}).get('request_id') if isinstance(envelope, dict) else None
        rid = meta_id or lower.get('x-request-id') or request_id
        if 200 <= status < 300 and isinstance(envelope, dict) and 'data' in envelope:
            return envelope['data']
        error = (envelope or {}).get('error') if isinstance(envelope, dict) else None
        error = error if isinstance(error, dict) else {}
        retry_after = None
        try:
            retry_after = float(lower['retry-after']) if 'retry-after' in lower else None
        except ValueError:
            retry_after = None
        cls = _BY_STATUS.get(status, ApiError if status >= 500 or status < 400 else KemyPayError)
        message = str(error.get('message') or 'KemyPay answered HTTP %d.' % status).replace(self._key, '[key]')
        raise cls(message, str(error.get('code') or ('INTERNAL_ERROR' if status >= 500 else 'API_ERROR')), status,
                  error.get('details') if isinstance(error.get('details'), dict) else {}, rid, retry_after)
