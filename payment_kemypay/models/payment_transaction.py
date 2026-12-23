# Part of the official KemyPay integration for Odoo. MIT License, Copyright (c) 2026 Kemite Group, LLC.

import logging

from werkzeug import urls

from odoo import _, models
from odoo.exceptions import ValidationError

from odoo.addons.payment_kemypay import const
from odoo.addons.payment_kemypay.kemypay_api import (
    KemyPayError, decide, format_amount, split_url, to_reference, with_language,
)

_logger = logging.getLogger(__name__)


class PaymentTransaction(models.Model):
    _inherit = 'payment.transaction'

    def _get_specific_rendering_values(self, processing_values):
        """ Override of `payment` to create a KemyPay payment session and redirect to its hosted page.

        The hosted page offers crypto (from anywhere in the world) first, then mobile money. Nothing is confirmed
        here: the transaction is confirmed only by a verified KemyPay webhook (see controllers/main.py).
        """
        res = super()._get_specific_rendering_values(processing_values)
        if self.provider_code != 'kemypay':
            return res

        base_url = self.provider_id.get_base_url()
        return_url = urls.url_join(base_url, const.RETURN_ROUTE) + '?' + urls.url_encode({'ref': self.reference})
        params = {
            'amount': format_amount(self.amount, self.currency_id.decimal_places),
            'currency': self.currency_id.name,
            'reference': to_reference(self.reference),
            'description': self.reference[:200],
            'return_url': return_url,
            'cancel_url': return_url,
            'metadata': {'odoo_reference': self.reference[:255]},
        }
        if self.partner_email:
            params['customer_email'] = self.partner_email[:180]
        try:
            session = self.provider_id._kemypay_client().create_session(params)
        except KemyPayError as error:
            _logger.warning("KemyPay: session not created for %s (%s, request %s)", self.reference, error.code, error.request_id)
            raise ValidationError(_("KemyPay: the payment page could not be opened (%s). Please try again.", error.code))

        self.provider_reference = session['id']
        api_url, url_params = split_url(with_language(session['url'], self.partner_lang))
        return {'api_url': api_url, 'url_params': url_params}

    def _get_tx_from_notification_data(self, provider_code, notification_data):
        """ Override of `payment` to find the transaction of a KemyPay session. """
        tx = super()._get_tx_from_notification_data(provider_code, notification_data)
        if provider_code != 'kemypay' or len(tx) == 1:
            return tx

        session_id = notification_data.get('id')
        if not session_id:
            raise ValidationError("KemyPay: " + _("Received data with missing session id."))
        tx = self.search([('provider_reference', '=', session_id), ('provider_code', '=', 'kemypay')])
        if not tx:
            raise ValidationError("KemyPay: " + _("No transaction found matching session %s.", session_id))
        return tx

    def _process_notification_data(self, notification_data):
        """ Override of `payment` to update the transaction from the KemyPay session.

        `notification_data` is the session READ AGAIN from the KemyPay API with the secret key after the webhook
        signature was verified, never the webhook body alone.
        """
        super()._process_notification_data(notification_data)
        if self.provider_code != 'kemypay':
            return

        expected_amount = format_amount(self.amount, self.currency_id.decimal_places)
        outcome = decide(notification_data, expected_amount, self.currency_id.name)
        payment = notification_data.get('payment') or {}
        if outcome == 'done':
            self._set_done()
        elif outcome == 'review':
            message = _(
                "KemyPay received a payment that needs your review (%(method)s, %(status)s): it is on your KemyPay "
                "balance. Check it in your KemyPay space before delivering.",
                method=payment.get('method') or '-', status=payment.get('crypto_status') or 'amount differs',
            )
            if self.state == 'draft':
                self._set_pending(state_message=message)
            else:
                self.state_message = message
        elif outcome == 'cancel':
            if self.state in ('draft', 'pending'):
                self._set_canceled(state_message=_("The KemyPay payment page expired or was cancelled."))
        elif self.state == 'draft':
            self._set_pending()
