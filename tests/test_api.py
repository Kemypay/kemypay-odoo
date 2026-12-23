"""Tests of the KemyPay client used by the Odoo module. No Odoo, no network, no real key:

    python3 -m unittest discover -s tests -t .
"""
import json
import socket
import unittest

from tests._load import load_api

api = load_api()
KEY = 'sk_test_fake_odoo_0123456789'
SECRET = 'whsec_fake_odoo_0123456789'


class FakeTransport:
    """Answers like the KemyPay API and records every request."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append({'method': method, 'url': url, 'headers': headers, 'body': json.loads(body) if body else None})
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        status, payload = answer
        return status, {'Content-Type': 'application/json'}, json.dumps(payload).encode()


def ok(data, status=200):
    return status, {'success': True, 'data': data, 'meta': {'request_id': 'req_api'}}


def err(status, code, message='x', details=None):
    return status, {'success': False, 'error': {'code': code, 'message': message, 'details': details or {}}, 'meta': {'request_id': 'req_api'}}


def client(transport, **kw):
    return api.KemyPayClient(KEY, transport=transport, sleep=lambda s: None, **kw)


class ClientTest(unittest.TestCase):

    def test_refuses_publishable_and_malformed_keys(self):
        with self.assertRaises(api.AuthenticationError) as ctx:
            api.KemyPayClient('pk_test_fake_1')
        self.assertEqual(ctx.exception.code, 'PUBLISHABLE_KEY_NOT_ALLOWED')
        with self.assertRaises(api.AuthenticationError):
            api.KemyPayClient('hello')
        self.assertNotIn(KEY, repr(api.KemyPayClient(KEY)))

    def test_create_session_sends_string_amount_and_contract_headers(self):
        t = FakeTransport(ok({'id': 's1', 'url': 'https://kemypay.com/pay/session/s1?t=a'}, 201))
        session = client(t).create_session({'amount': '49.00', 'currency': 'USD', 'reference': 'odoo-S1'})
        self.assertEqual(session['id'], 's1')
        call = t.calls[0]
        self.assertEqual(call['method'], 'POST')
        self.assertEqual(call['url'], 'https://api.kemypay.com/v1/payment-sessions')
        self.assertEqual(call['body']['amount'], '49.00')
        self.assertEqual(call['headers']['Authorization'], 'Bearer ' + KEY)
        self.assertRegex(call['headers']['User-Agent'], r'^KemyPay-SDK/odoo/\d+\.\d+\.\d+$')
        self.assertRegex(call['headers']['X-KemyPay-Client'], r'^kemypay-odoo/')
        self.assertRegex(call['headers']['X-Request-ID'], r'^req_[0-9a-f]{24}$')

    def test_refuses_float_amounts_before_sending(self):
        t = FakeTransport()
        for bad in (49.0, 49, '49,00', None):
            with self.assertRaises(api.InvalidRequestError):
                client(t).create_session({'amount': bad, 'currency': 'USD'})
        self.assertEqual(t.calls, [])

    def test_post_is_never_retried(self):
        t = FakeTransport(err(503, 'INTERNAL_ERROR'))
        with self.assertRaises(api.ApiError):
            client(t).create_session({'amount': '1.00', 'currency': 'USD'})
        self.assertEqual(len(t.calls), 1)

    def test_get_is_retried_on_network_error_429_and_5xx_with_a_new_request_id(self):
        t = FakeTransport(socket.timeout(), err(429, 'RATE_LIMIT_EXCEEDED'), err(502, 'INTERNAL_ERROR'), ok({'id': 's1'}))
        self.assertEqual(client(t, max_retries=3).retrieve_session('s1')['id'], 's1')
        self.assertEqual(len(t.calls), 4)
        self.assertEqual(len({c['headers']['X-Request-ID'] for c in t.calls}), 4)

    def test_get_is_not_retried_on_4xx(self):
        t = FakeTransport(err(404, 'RESOURCE_NOT_FOUND'))
        with self.assertRaises(api.NotFoundError):
            client(t).retrieve_session('s1')
        self.assertEqual(len(t.calls), 1)

    def test_typed_errors_carry_code_details_status_request_id_never_the_key(self):
        t = FakeTransport(err(422, 'VALIDATION_ERROR', 'bad ' + KEY, {'amount': 'too small'}))
        with self.assertRaises(api.InvalidRequestError) as ctx:
            client(t).create_session({'amount': '0.01', 'currency': 'USD'})
        e = ctx.exception
        self.assertEqual((e.code, e.status, e.request_id), ('VALIDATION_ERROR', 422, 'req_api'))
        self.assertEqual(e.details, {'amount': 'too small'})
        self.assertNotIn(KEY, str(e))
        for status, cls in ((401, api.AuthenticationError), (403, api.PermissionError_), (409, api.ConflictError), (429, api.RateLimitError)):
            with self.assertRaises(cls):
                client(FakeTransport(err(status, 'X')), max_retries=0).cancel_session('s1')

    def test_network_error_is_a_connection_error(self):
        with self.assertRaises(api.ConnectionError_) as ctx:
            client(FakeTransport(OSError('down')), max_retries=0).retrieve_session('s1')
        self.assertEqual(ctx.exception.code, 'NETWORK_ERROR')


class WebhookTest(unittest.TestCase):
    PAYLOAD = b'{"id":"evt_1","type":"payment_session.completed","data":{"id":"s1"}}'

    def test_valid_delivery(self):
        header = api.generate_test_header(self.PAYLOAD, SECRET, timestamp=1766400000)
        event = api.construct_event(self.PAYLOAD, header, SECRET, now=1766400100)
        self.assertEqual(event['type'], 'payment_session.completed')

    def test_same_algorithm_as_the_php_sdk(self):
        # HMAC-SHA256 over "<t>.<raw body>", hex.
        import hashlib
        import hmac
        expected = hmac.new(SECRET.encode(), b'1766400000.' + self.PAYLOAD, hashlib.sha256).hexdigest()
        self.assertEqual(api.compute_signature(1766400000, self.PAYLOAD, SECRET), expected)

    def test_refusals(self):
        good = api.generate_test_header(self.PAYLOAD, SECRET, timestamp=1766400000)
        cases = [
            (self.PAYLOAD, None, SECRET, 'WEBHOOK_SIGNATURE_MISSING'),
            (self.PAYLOAD, 't=1766400000', SECRET, 'WEBHOOK_SIGNATURE_MISSING'),
            (self.PAYLOAD, good, 'whsec_fake_other', 'WEBHOOK_SIGNATURE_INVALID'),
            (self.PAYLOAD + b' ', good, SECRET, 'WEBHOOK_SIGNATURE_INVALID'),
            (self.PAYLOAD, good, '', 'WEBHOOK_SECRET_MISSING'),
        ]
        for payload, header, secret, code in cases:
            with self.assertRaises(api.SignatureVerificationError) as ctx:
                api.construct_event(payload, header, secret, now=1766400000)
            self.assertEqual(ctx.exception.code, code)
        with self.assertRaises(api.SignatureVerificationError) as ctx:
            api.construct_event(self.PAYLOAD, good, SECRET, now=1766400000 + 301)
        self.assertEqual(ctx.exception.code, 'WEBHOOK_TIMESTAMP_OUTSIDE_TOLERANCE')

    def test_several_v1_during_a_secret_rotation(self):
        good = api.generate_test_header(self.PAYLOAD, SECRET, timestamp=1766400000)
        header = 't=1766400000,v1=%s,%s' % ('0' * 64, good.split(',')[1])
        api.verify_signature(self.PAYLOAD, header, SECRET, now=1766400000)


class HelpersTest(unittest.TestCase):

    def test_format_amount(self):
        self.assertEqual(api.format_amount(49.0, 2), '49.00')
        self.assertEqual(api.format_amount(0.1 + 0.2, 2), '0.30')
        self.assertEqual(api.format_amount(5000, 0), '5000')
        self.assertEqual(api.format_amount(1.2345, 3), '1.235')
        for bad in (0, -1, None, 'abc', True):
            with self.assertRaises(api.InvalidRequestError):
                api.format_amount(bad, 2)

    def test_reference(self):
        self.assertEqual(api.to_reference('S00042-1'), 'odoo-S00042-1')
        ref = api.to_reference('INV/2026/0007-1')
        self.assertRegex(ref, r'^odoo-INV-2026-0007-1-[0-9a-f]{8}$')
        self.assertNotEqual(ref, api.to_reference('INV-2026-0007-1'))
        self.assertLessEqual(len(api.to_reference('X' * 300)), 100)

    def test_url_helpers(self):
        url = api.with_language('https://kemypay.com/pay/session/s1?t=abc', 'fr_FR')
        self.assertEqual(url, 'https://kemypay.com/pay/session/s1?t=abc&lang=fr')
        self.assertEqual(api.split_url(url), ('https://kemypay.com/pay/session/s1', {'t': 'abc', 'lang': 'fr'}))

    def test_decide(self):
        crypto = lambda st: {'status': 'completed', 'amount': '49.00', 'currency': 'USD', 'payment': {'method': 'crypto', 'crypto_status': st}}
        self.assertEqual(api.decide(crypto('paid'), '49.00', 'USD'), 'done')
        self.assertEqual(api.decide(crypto('paid_over'), '49', 'USD'), 'done')
        self.assertEqual(api.decide(crypto('wrong_amount'), '49.00', 'USD'), 'review')
        self.assertEqual(api.decide(crypto('paid_late'), '49.00', 'USD'), 'review')
        self.assertEqual(api.decide(crypto('paid'), '50.00', 'USD'), 'review')
        self.assertEqual(api.decide(crypto('paid'), '49.00', 'EUR'), 'review')
        mm = {'status': 'completed', 'amount': '5000', 'currency': 'XAF', 'payment': {'method': 'mobile_money'}}
        self.assertEqual(api.decide(mm, '5000', 'XAF'), 'done')
        self.assertEqual(api.decide({'status': 'expired'}, '1', 'USD'), 'cancel')
        self.assertEqual(api.decide({'status': 'cancelled'}, '1', 'USD'), 'cancel')
        self.assertEqual(api.decide({'status': 'open'}, '1', 'USD'), 'pending')


if __name__ == '__main__':
    unittest.main()
