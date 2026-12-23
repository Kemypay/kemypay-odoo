# Part of the official KemyPay integration for Odoo. MIT License, Copyright (c) 2026 Kemite Group, LLC.

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from odoo.addons.payment_kemypay import const
from odoo.addons.payment_kemypay.kemypay_api import KemyPayClient


class PaymentProvider(models.Model):
    _inherit = 'payment.provider'

    code = fields.Selection(
        selection_add=[('kemypay', "KemyPay")], ondelete={'kemypay': 'set default'}
    )
    kemypay_secret_key = fields.Char(
        string="KemyPay Secret Key",
        help="KemyPay → Developers → API keys. sk_test_… in test mode, sk_live_… once enabled.",
        required_if_provider='kemypay',
        groups='base.group_system',
    )
    kemypay_webhook_secret = fields.Char(
        string="KemyPay Webhook Signing Secret",
        help="Signing secret of the KemyPay webhook endpoint pointing to /payment/kemypay/webhook.",
        required_if_provider='kemypay',
        groups='base.group_system',
    )

    # === CONSTRAINT METHODS === #

    @api.constrains('kemypay_secret_key', 'state', 'code')
    def _check_kemypay_secret_key(self):
        for provider in self.filtered(lambda p: p.code == 'kemypay' and p.kemypay_secret_key):
            key = provider.kemypay_secret_key.strip()
            if key.startswith('pk_'):
                raise ValidationError(_(
                    "This is a publishable key (pk_…). Paste your KemyPay SECRET key (sk_test_… or sk_live_…)."
                ))
            if not (key.startswith('sk_test_') or key.startswith('sk_live_')):
                raise ValidationError(_("A KemyPay secret key starts with sk_test_ or sk_live_."))
            if provider.state == 'enabled' and key.startswith('sk_test_'):
                raise ValidationError(_("Use your live secret key (sk_live_…) to enable KemyPay."))
            if provider.state == 'test' and key.startswith('sk_live_'):
                raise ValidationError(_("Use your test secret key (sk_test_…) in test mode."))

    # === BUSINESS METHODS === #

    def _get_default_payment_method_codes(self):
        """ Override of `payment` to return the default payment method codes. """
        default_codes = super()._get_default_payment_method_codes()
        if self.code != 'kemypay':
            return default_codes
        return const.DEFAULT_PAYMENT_METHOD_CODES

    def _kemypay_client(self):
        """ The KemyPay client of this provider (secret key read with sudo, never logged). """
        self.ensure_one()
        return KemyPayClient(self.sudo().kemypay_secret_key)
