# Part of the official KemyPay integration for Odoo. MIT License, Copyright (c) 2026 Kemite Group, LLC.
"""Odoo tests (need a real Odoo 17 or 18 with this module): see README → "Run the Odoo tests"."""

import json
from unittest.mock import patch

from odoo.exceptions import ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from odoo.addons.payment.tests.http_common import PaymentHttpCommon
from odoo.addons.payment_kemypay import const
from odoo.addons.payment_kemypay.kemypay_api import KemyPayClient, generate_test_header, to_reference
from odoo.addons.payment_kemypay.tests.common import SESSION_ID, WEBHOOK_SECRET, KemyPayCommon

CLIENT = 'odoo.addons.payment_kemypay.kemypay_api.KemyPayClient'


@tagged('post_install', '-at_install')
class TestKemyPay(KemyPayCommon, PaymentHttpCommon):

    def _webhook(self, tx, event_type, session):
        payload = json.dumps({'id': 'evt_ps_%s_%s' % (SESSION_ID, event_type.split('.')[1]), 'type': event_type,
                              'data': session, 'mode': 'test'})
        url = self._build_url(const.WEBHOOK_ROUTE)
        with patch.object(KemyPayClient, 'retrieve_session', return_value=session):
            return self.url_open(url, data=payload, headers={
                'Content-Type': 'application/json', 'X-KemyPay-Signature': generate_test_header(payload, WEBHOOK_SECRET),
            })

    def test_redirect_form_opens_the_hosted_page_with_a_string_amount(self):
        tx = self._create_transaction(flow='redirect')
        with patch.object(KemyPayClient, 'create_session', return_value=self._session()) as create:
            processing_values = tx._get_processing_values()
        params = create.call_args.args[0]
        self.assertEqual(params['amount'], '49.00')
        self.assertIsInstance(params['amount'], str)
        self.assertEqual(params['currency'], 'USD')
        self.assertEqual(params['reference'], to_reference(tx.reference))  # Odoo 18 references contain spaces
        self.assertNotIn('methods', params)  # crypto and mobile money by default
        self.assertEqual(tx.provider_reference, SESSION_ID)
        form = self._extract_values_from_html_form(processing_values['redirect_form_html'])
        self.assertEqual(form['action'], 'https://kemypay.com/pay/session/%s' % SESSION_ID)
        self.assertEqual(form['inputs']['t'], 'fake')

    def test_paid_by_crypto_sets_done(self):
        tx = self._create_transaction(flow='redirect', provider_reference=SESSION_ID)
        session = self._session('completed', {'method': 'crypto', 'crypto_status': 'paid', 'mobile_money_payment': None})
        self.assertEqual(self._webhook(tx, 'payment_session.completed', session).status_code, 200)
        self.assertEqual(tx.state, 'done')

    def test_paid_by_mobile_money_sets_done(self):
        tx = self._create_transaction(flow='redirect', provider_reference=SESSION_ID)
        session = self._session('completed', {'method': 'mobile_money', 'crypto_status': None, 'mobile_money_payment': 'mm_1'})
        self._webhook(tx, 'payment_session.completed', session)
        self.assertEqual(tx.state, 'done')

    def test_underpaid_crypto_stays_pending_for_review(self):
        tx = self._create_transaction(flow='redirect', provider_reference=SESSION_ID)
        session = self._session('completed', {'method': 'crypto', 'crypto_status': 'wrong_amount', 'mobile_money_payment': None})
        self._webhook(tx, 'payment_session.completed', session)
        self.assertEqual(tx.state, 'pending')
        self.assertIn('review', tx.state_message)

    def test_wrong_amount_is_never_done(self):
        tx = self._create_transaction(flow='redirect', provider_reference=SESSION_ID)
        session = self._session('completed', {'method': 'mobile_money', 'crypto_status': None}, amount='1.00')
        self._webhook(tx, 'payment_session.completed', session)
        self.assertNotEqual(tx.state, 'done')

    def test_expired_session_cancels(self):
        tx = self._create_transaction(flow='redirect', provider_reference=SESSION_ID)
        self._webhook(tx, 'payment_session.expired', self._session('expired'))
        self.assertEqual(tx.state, 'cancel')

    @mute_logger('odoo.addons.payment_kemypay.controllers.main')
    def test_bad_signature_is_refused(self):
        tx = self._create_transaction(flow='redirect', provider_reference=SESSION_ID)
        payload = json.dumps({'id': 'evt_1', 'type': 'payment_session.completed', 'data': self._session('completed')})
        response = self.url_open(self._build_url(const.WEBHOOK_ROUTE), data=payload, headers={
            'Content-Type': 'application/json', 'X-KemyPay-Signature': generate_test_header(payload, 'whsec_fake_attacker'),
        })
        self.assertEqual(response.status_code, 403)
        self.assertEqual(tx.state, 'draft')

    def test_return_route_never_confirms(self):
        tx = self._create_transaction(flow='redirect', provider_reference=SESSION_ID)
        self._make_http_get_request(self._build_url(const.RETURN_ROUTE), params={'ref': tx.reference})
        self.assertEqual(tx.state, 'pending')

    def test_publishable_key_is_refused(self):
        with self.assertRaises(ValidationError):
            self.kemypay.kemypay_secret_key = 'pk_test_fake_1'
