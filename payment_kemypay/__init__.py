# Part of the official KemyPay integration for Odoo. MIT License, Copyright (c) 2026 Kemite Group, LLC.

from . import controllers
from . import models

from odoo.addons.payment import setup_provider, reset_payment_provider


def post_init_hook(env):
    setup_provider(env, 'kemypay')


def uninstall_hook(env):
    reset_payment_provider(env, 'kemypay')
