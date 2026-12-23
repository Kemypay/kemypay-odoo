# Part of the official KemyPay integration for Odoo. MIT License, Copyright (c) 2026 Kemite Group, LLC.

from odoo.addons.payment.tests.common import PaymentCommon

SESSION_ID = '6f1c0c3e-8f0a-4a57-9a0e-1f4c3b2a9d10'
WEBHOOK_SECRET = 'whsec_fake_odoo_0123456789'


class KemyPayCommon(PaymentCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.kemypay = cls._prepare_provider('kemypay', update_values={
            'kemypay_secret_key': 'sk_test_fake_odoo_0123456789',
            'kemypay_webhook_secret': WEBHOOK_SECRET,
        })
        cls.provider = cls.kemypay
        cls.currency = cls.currency_usd
        cls.amount = 49.0

    def _session(self, status='open', payment=None, amount='49.00', currency='USD'):
        return {
            'id': SESSION_ID, 'object': 'payment_session', 'status': status, 'amount': amount, 'currency': currency,
            'reference': 'odoo-' + self.reference, 'metadata': {'odoo_reference': self.reference},
            'url': 'https://kemypay.com/pay/session/%s?t=fake' % SESSION_ID if status == 'open' else None,
            'payment': payment, 'mode': 'test',
        }
