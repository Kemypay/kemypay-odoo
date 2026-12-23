# Part of the official KemyPay integration for Odoo. MIT License, Copyright (c) 2026 Kemite Group, LLC.

import json
import logging

from werkzeug.exceptions import Forbidden

from odoo import http
from odoo.exceptions import ValidationError
from odoo.http import request

from odoo.addons.payment_kemypay import const
from odoo.addons.payment_kemypay.kemypay_api import KemyPayError, SIGNATURE_HEADER, construct_event

_logger = logging.getLogger(__name__)


class KemyPayController(http.Controller):

    @http.route(const.RETURN_ROUTE, type='http', auth='public', methods=['GET'])
    def kemypay_return(self, ref=None, **kwargs):
        """ The customer comes back from the hosted page. Nothing is confirmed here (only the webhook does it):
        the transaction waits as pending, and /payment/status shows its state as soon as the webhook arrives. """
        if ref:
            tx = request.env['payment.transaction'].sudo().search(
                [('reference', '=', ref), ('provider_code', '=', 'kemypay')], limit=1
            )
            if tx and tx.state == 'draft':
                tx._set_pending()
        return request.redirect('/payment/status')

    @http.route(const.WEBHOOK_ROUTE, type='http', auth='public', methods=['POST'], csrf=False)
    def kemypay_webhook(self):
        """ KemyPay webhook (payment_session.*): signature verified with the secret of the provider of the
        transaction, then the session is read again with the secret key before the transaction is updated. """
        raw = request.httprequest.get_data()
        try:
            unverified = json.loads(raw.decode('utf-8'))
        except ValueError:
            raise Forbidden()
        event_type = unverified.get('type') if isinstance(unverified, dict) else None
        session_id = ((unverified.get('data') or {}).get('id')) if isinstance(unverified, dict) else None
        if event_type not in const.SESSION_EVENTS or not session_id:
            return request.make_json_response({'received': True, 'ignored': True})

        tx = request.env['payment.transaction'].sudo().search(
            [('provider_reference', '=', session_id), ('provider_code', '=', 'kemypay')], limit=1
        )
        if not tx:
            # Not a session created by this Odoo database (another shop on the same KemyPay account).
            return request.make_json_response({'received': True, 'ignored': True})

        try:
            event = construct_event(
                raw, request.httprequest.headers.get(SIGNATURE_HEADER), tx.provider_id.sudo().kemypay_webhook_secret
            )
        except KemyPayError as error:
            _logger.warning("KemyPay: webhook refused (%s)", error.code)
            raise Forbidden()

        try:
            session = tx.provider_id._kemypay_client().retrieve_session(session_id)
            _logger.info("KemyPay: %s for %s, session status %s", event['type'], tx.reference, session.get('status'))
            request.env['payment.transaction'].sudo()._handle_notification_data('kemypay', session)
        except KemyPayError as error:
            # KemyPay will deliver the event again: answer 500 so it does.
            _logger.warning("KemyPay: session %s not read (%s)", session_id, error.code)
            return request.make_json_response({'error': 'retry'}, status=500)
        except ValidationError:
            _logger.exception("KemyPay: unable to handle the notification data; skipping to acknowledge")
        return request.make_json_response({'received': True})
