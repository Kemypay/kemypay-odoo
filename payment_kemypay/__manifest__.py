# Part of the official KemyPay integration for Odoo. MIT License, Copyright (c) 2026 Kemite Group, LLC.
{
    'name': "Payment Provider: KemyPay",
    'version': '0.1.0',  # Odoo adds the series: 17.0.0.1.0 on Odoo 17, 18.0.0.1.0 on Odoo 18
    'category': 'Accounting/Payment Providers',
    'sequence': 350,
    'summary': "Get paid in crypto by customers anywhere in the world, and by mobile money where that is how they pay.",
    'description': " ",  # Non-empty string to avoid loading the README file.
    'author': "KemyPay Team",
    'website': "https://kemypay.com",
    'support': "hi@kemypay.com",
    'license': 'Other OSI approved licence',  # MIT
    'depends': ['payment'],
    'data': [
        'views/payment_kemypay_templates.xml',
        'views/payment_provider_views.xml',

        'data/payment_method_data.xml',
        'data/payment_provider_data.xml',  # Depends on views/payment_kemypay_templates.xml
    ],
    'post_init_hook': 'post_init_hook',
    'uninstall_hook': 'uninstall_hook',
    'images': ['static/description/banner.png'],
    'installable': True,
}
