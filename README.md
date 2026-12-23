# KemyPay for Odoo

**Get paid in crypto by customers anywhere in the world, and by mobile money where that is how they pay.**

`payment_kemypay` is the official [KemyPay](https://kemypay.com) payment provider for **Odoo 17 and 18**. Your
customers pay on the KemyPay hosted page (crypto first, then mobile money) from the website checkout, the customer
portal or an invoice link, and Odoo confirms the order only when a **signed KemyPay webhook** says the money arrived.

<p align="center"><img src="https://raw.githubusercontent.com/Kemypay/kemypay-odoo/main/docs/screenshots/hosted-page-choice.png" alt="KemyPay hosted page: the customer chooses crypto or mobile money" width="720"></p>
<p align="center"><sub>One payment, two ways to pay: crypto from anywhere, or mobile money. Hosted by KemyPay, in 38 languages.</sub></p>

---

## Contents

- [What you can collect](#what-you-can-collect)
- [Install](#install)
- [Quick start](#quick-start)
- [The example](#the-example)
- [Webhooks](#webhooks)
- [Errors](#errors)
- [Test mode](#test-mode)
- [Going live](#going-live)
- [Run the tests](#run-the-tests)
- [Links](#links)

## What you can collect

**Crypto, from customers anywhere in the world.** USDT, USDC, BTC, ETH, SOL, TRX, TON, BNB, POL, LTC and DOGE on
Bitcoin, Tron, Ethereum, Base, Solana, Polygon, BNB Chain, Arbitrum, Optimism, TON, Litecoin and Dogecoin. Crypto is
offered for amounts of at least 1 USD, in currencies with a daily exchange rate.

**Mobile money, where that is how your customers pay.** 12 countries, 24 operators: Benin (MTN, Moov), Cameroon
(MTN, Orange), Congo-Brazzaville (MTN, Airtel), Côte d'Ivoire (MTN, Orange), DR Congo (Vodacom M-Pesa, Airtel,
Orange), Gabon (Airtel, Moov), Kenya (M-Pesa), Rwanda (MTN, Airtel), Senegal (Orange, Free), Sierra Leone (Orange),
Uganda (MTN, Airtel), Zambia (MTN, Airtel, Zamtel). The live list: `GET /v1/mobile-money/countries`.

The hosted page shows every method available for the amount and the currency of the order.

## Install

```bash
cp -r payment_kemypay /path/to/your/addons/ && odoo -d your_database -i payment_kemypay --stop-after-init
```

Or: copy `payment_kemypay` into your addons path, update the apps list, and install **Payment Provider: KemyPay**.
It depends only on Odoo's `payment` module and on the Python standard library.

## Quick start

1. **Invoicing / Website → Configuration → Payment Providers → KemyPay.**
2. Paste your **secret key** (`sk_test_…`) from KemyPay → Developers → API keys.
3. In KemyPay → Developers → Webhooks, add `https://<your Odoo>/payment/kemypay/webhook` with the events
   `payment_session.*`; paste its **signing secret** in Odoo.
4. Set the provider to **Test mode** and publish it. Pay an order: you land on the KemyPay hosted page.

That is all the configuration. Under the hood, for each payment the module does this (`kemypay_api.py`):

```python
session = provider._kemypay_client().create_session({
    'amount': format_amount(tx.amount, tx.currency_id.decimal_places),  # "49.00": always a string
    'currency': tx.currency_id.name,                                     # "USD"
    'reference': to_reference(tx.reference),                             # idempotent: no double session
    'return_url': base_url + '/payment/kemypay/return?ref=' + tx.reference,
})
# → the customer is redirected to session['url']; the webhook confirms the payment
```

## The example

`examples/simulate_payment.py` runs a whole payment with the real client of the module and a local stand-in for the
KemyPay API: no Odoo, no network, no key.

```bash
python3 examples/simulate_payment.py
```

```
1. Odoo creates the payment session for S00042-1
   amount sent: '49.00' (a string, never a float)
2. Redirect form: GET https://kemypay.com/pay/session/3e78f707-… {'t': 'demo', 'lang': 'en'}
3. Customer pays 49 USDT; KemyPay sends payment_session.completed
4. Signature verified, session read again → transaction done
   (a forged delivery is refused: WEBHOOK_SIGNATURE_INVALID)
```

<p align="center"><img src="https://raw.githubusercontent.com/Kemypay/kemypay-odoo/main/docs/screenshots/flow.png" alt="Sequence: customer, Odoo with payment_kemypay, KemyPay" width="900"></p>

What the customer sees after clicking **Pay** in Odoo:

| Crypto (worldwide) | Mobile money |
|---|---|
| <img src="https://raw.githubusercontent.com/Kemypay/kemypay-odoo/main/docs/screenshots/hosted-page-crypto.png" alt="Crypto payment on the KemyPay hosted page: amount, network, QR code and address" width="440"> | <img src="https://raw.githubusercontent.com/Kemypay/kemypay-odoo/main/docs/screenshots/hosted-page-mobile-money.png" alt="Mobile money payment on the KemyPay hosted page: country, operator and number" width="440"> |

The hosted page speaks the language of the customer (`lang` is taken from the Odoo partner). Back on Odoo, the
customer sees `/payment/status`, which turns to "paid" as soon as the webhook arrives.

## Webhooks

`POST /payment/kemypay/webhook` (public, no CSRF, as Odoo payment webhooks are):

1. finds the transaction of the session (`provider_reference`); a session this database did not create is ignored;
2. verifies `X-KemyPay-Signature` (`t=…,v1=…`, HMAC-SHA256 over `"<t>.<raw body>"`, constant-time comparison,
   5 minute window) with the signing secret of the provider — a bad or old signature gets `403`;
3. **reads the session again** from the API with the secret key, and only then updates the transaction:

| Session | Payment | Odoo transaction |
|---|---|---|
| `completed` | mobile money, or crypto `paid` / `paid_over`, same amount and currency | **done** (order confirmed) |
| `completed` | crypto `wrong_amount` (under-paid) or `paid_late`, or amount differs | **pending** with a message: review it in KemyPay |
| `expired`, `cancelled` | — | **cancelled** |

A delivery received twice changes nothing the second time (Odoo states only move forward). If KemyPay cannot be read,
the webhook answers `500` and KemyPay delivers it again later. The return URL never confirms a payment.

Test your endpoint without paying: `POST /v1/webhooks/{code}/test-event` with `{"event": "payment_session.completed"}`.

## Errors

The client raises typed errors, all subclasses of `KemyPayError` with `code`, `message`, `details`, `status` and
`request_id` — never your key:

| Class | When |
|---|---|
| `AuthenticationError` | missing or refused key, or a publishable key (`pk_…`) |
| `PermissionError_` | business not verified for live payments, IP not allowed |
| `InvalidRequestError` | a field is wrong (`details` says which), or a float amount refused before sending |
| `ConflictError` | same `reference` with different parameters (`IDEMPOTENCY_CONFLICT`) |
| `RateLimitError`, `ApiError`, `ConnectionError_` | 429, 5xx, network error or timeout |
| `SignatureVerificationError` | a webhook that cannot be trusted |

GET calls are retried with growing waits (network error, timeout, 429, 5xx), each attempt with a new `X-Request-ID`;
a POST is **never** retried automatically. If a session cannot be created, the customer sees a clear message in Odoo
and can try again.

## Test mode

Use your `sk_test_…` key with the provider in **Test mode**: no real money moves, and the hosted page shows a test
mode banner.

- **Crypto** runs on public test networks (Tron Nile, Base Sepolia, Solana Devnet…) with free test coins.
- **Mobile money** is simulated: the last 3 digits of the phone number choose the outcome — `789` paid, `129` pending
  about 60 seconds then paid, `049` failed (insufficient balance). For Cameroon: `670000789`.

Live keys are refused in test mode, and test keys once the provider is enabled. Full list of test numbers:
[Test your integration](https://docs.kemypay.com/guides/checkout/testing).

## Going live

- [ ] Your business is verified by KemyPay (live sessions need it; test mode works right away).
- [ ] Live secret key (`sk_live_…`) and the signing secret of a **live** webhook endpoint.
- [ ] Provider state **Enabled**, published on the website, available for your currencies.
- [ ] One test order paid in crypto and one in mobile money, with a real small amount.
- [ ] Someone checks the transactions left **pending for review** (under-paid or late crypto).

## Run the tests

Without Odoo (client, webhooks, amounts, module structure, example):

```bash
python3 -m unittest discover -s tests -t .
```

With a real Odoo 17 or 18 (`payment_kemypay/tests`, Odoo test style, KemyPay API mocked):

```bash
ODOO_VERSION=17.0 docker compose -f docker/docker-compose.test.yml run --rm odoo
docker compose -f docker/docker-compose.test.yml down -v
```

Or on your own Odoo: `odoo -d test_db -i payment_kemypay --test-tags /payment_kemypay --stop-after-init`.

## Links

- Documentation: [docs.kemypay.com](https://docs.kemypay.com) — [Accept a payment](https://docs.kemypay.com/guides/checkout/accept-a-payment)
- KemyPay: [kemypay.com](https://kemypay.com)
- Support: [hi@kemypay.com](mailto:hi@kemypay.com)
- Changelog: [CHANGELOG.md](CHANGELOG.md) — License: MIT, © 2026 Kemite Group, LLC
