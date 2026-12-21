"""Payment handling.

Only two kinds of payment exist in this prototype:

* **Cash on Delivery / at pickup** - marked *paid* when staff mark the order delivered.
* **Demo mode** (PAYMENT_MODE=demo) - UPI / online payments are SIMULATED. A
  demo payment page lets you simulate the gateway's success/failure callback.
  The result is stored as ``demo_paid`` (never ``paid``) with ``is_demo=True``
  and the UI always says "Simulated - no money was charged".

Wallet credits are an internal demo ledger and are recorded as ``paid``.

To integrate a real gateway (e.g. Razorpay) implement ``RazorpayProvider``
below and switch PAYMENT_MODE - see README "Payment gateway integration".
Customers can never set a payment status themselves: status changes only
happen here (demo simulation / webhook) or by staff marking cash collected.
"""
import secrets

from flask import current_app

from extensions import db
from models import Payment
from utils import ValidationError, now_ist

DEMO_METHODS = ("upi_demo", "online_demo")


def payment_mode():
    return current_app.config.get("PAYMENT_MODE", "demo")


def demo_enabled():
    return payment_mode() == "demo"


def new_reference(prefix="DEMO"):
    return f"{prefix}-{now_ist():%Y%m%d}-{secrets.token_hex(4).upper()}"


def simulate_demo_payment(payment, outcome):
    """Simulate the gateway callback for a demo payment. Returns the payment."""
    if not demo_enabled():
        raise ValidationError("Demo payments are disabled on this server.")
    if not payment.is_demo:
        raise ValidationError("This is not a demo payment.")
    if payment.status != "awaiting_payment":
        raise ValidationError("This payment has already been processed.")
    if outcome not in ("success", "failure"):
        raise ValidationError("Invalid outcome.")
    if outcome == "success":
        payment.status = "demo_paid"
        payment.reference = new_reference()
        payment.note = "SIMULATED payment - no money was charged."
    else:
        payment.status = "failed"
        payment.note = "Simulated failure."
    payment.updated_at = now_ist()
    return payment


class RazorpayProvider:  # pragma: no cover - placeholder for real integration
    """Not configured. See README for the steps to implement:

    1. pip install razorpay; set RAZORPAY_KEY_ID / RAZORPAY_KEY_SECRET.
    2. create_order(): client.order.create(amount=paise, currency="INR", receipt=order_number)
    3. Render Razorpay Checkout with the returned order id.
    4. On callback, verify the signature with utility.verify_payment_signature()
       and a server-side webhook (RAZORPAY_WEBHOOK_SECRET) before marking paid.
    """

    def __init__(self):
        raise ValidationError("Real payment gateway is not configured. Use PAYMENT_MODE=demo.")
