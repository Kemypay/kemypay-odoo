"""A KemyPay payment as payment_kemypay runs it, on your machine: no Odoo, no network, no real key.

    python3 examples/simulate_payment.py

It uses the real client of the module (payment_kemypay/kemypay_api.py) against a local stand-in for the KemyPay API:

1. Odoo creates a payment session for transaction S00042-1 (49.00 USD, amount sent as a string);
2. the redirect form sends the customer to the KemyPay hosted page (crypto first, then mobile money);
3. the customer pays 49 USDT; KemyPay sends payment_session.completed, signed;
4. the module verifies the signature, reads the session again, and decides: the transaction is done.
"""
import json
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests._load import load_api  # noqa: E402  (loads the module file without Odoo)

api = load_api()
SECRET_KEY = 'sk_test_fake_acme_shop'
WEBHOOK_SECRET = 'whsec_fake_acme_shop'
SESSIONS = {}


def fake_kemypay(method, url, headers, body, timeout):
    """Local stand-in for https://api.kemypay.com/v1 (only what this example needs)."""
    assert headers['Authorization'] == 'Bearer ' + SECRET_KEY
    path = url.split('/v1', 1)[1]
    if method == 'POST' and path == '/payment-sessions':
        params = json.loads(body)
        sid = str(uuid.uuid4())
        SESSIONS[sid] = dict(params, id=sid, object='payment_session', status='open', payment=None, mode='test',
                             url='https://kemypay.com/pay/session/%s?t=demo' % sid)
        return 201, {}, json.dumps({'success': True, 'data': SESSIONS[sid]}).encode()
    sid = path.rsplit('/', 1)[1]
    return 200, {}, json.dumps({'success': True, 'data': SESSIONS[sid]}).encode()


def main():
    client = api.KemyPayClient(SECRET_KEY, transport=fake_kemypay)
    odoo_reference, odoo_amount, decimals = 'S00042-1', 49.0, 2

    print('1. Odoo creates the payment session for %s' % odoo_reference)
    amount = api.format_amount(odoo_amount, decimals)
    session = client.create_session({
        'amount': amount, 'currency': 'USD', 'reference': api.to_reference(odoo_reference),
        'description': odoo_reference, 'metadata': {'odoo_reference': odoo_reference},
        'return_url': 'https://acme-shop.example/payment/kemypay/return?ref=%s' % odoo_reference,
    })
    print('   amount sent: %r (a string, never a float)' % amount)

    action, inputs = api.split_url(api.with_language(session['url'], 'en_US'))
    print('2. Redirect form: GET %s %s' % (action, inputs))

    print('3. Customer pays 49 USDT; KemyPay sends payment_session.completed')
    SESSIONS[session['id']].update(status='completed', url=None,
                                   payment={'method': 'crypto', 'crypto_status': 'paid', 'mobile_money_payment': None})
    payload = json.dumps({'id': 'evt_ps_%s_completed' % session['id'], 'type': 'payment_session.completed',
                          'data': SESSIONS[session['id']], 'mode': 'test'}).encode()
    header = api.generate_test_header(payload, WEBHOOK_SECRET)

    event = api.construct_event(payload, header, WEBHOOK_SECRET)
    fresh = client.retrieve_session(event['data']['id'])
    outcome = api.decide(fresh, amount, 'USD')
    print('4. Signature verified, session read again → transaction %s' % outcome)

    try:
        api.construct_event(payload, header, 'whsec_fake_attacker')
    except api.SignatureVerificationError as error:
        print('   (a forged delivery is refused: %s)' % error.code)
    return 0 if outcome == 'done' else 1


if __name__ == '__main__':
    sys.exit(main())
