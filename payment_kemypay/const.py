# Part of the official KemyPay integration for Odoo. MIT License, Copyright (c) 2026 Kemite Group, LLC.

# The payment method shown to customers: one KemyPay hosted page, crypto first, then mobile money.
DEFAULT_PAYMENT_METHOD_CODES = {'kemypay'}

# KemyPay session status → what it means for the Odoo transaction (see kemypay_api.decide).
SESSION_EVENTS = ('payment_session.completed', 'payment_session.expired', 'payment_session.cancelled')

RETURN_ROUTE = '/payment/kemypay/return'
WEBHOOK_ROUTE = '/payment/kemypay/webhook'
