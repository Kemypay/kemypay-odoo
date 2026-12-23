"""Loads payment_kemypay/kemypay_api.py without importing Odoo (the package __init__ imports odoo)."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODULE = ROOT / 'payment_kemypay'


def load_api():
    spec = importlib.util.spec_from_file_location('kemypay_api', MODULE / 'kemypay_api.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
