"""Demo payment gateway (PAYMENT_MODE=demo). Nothing here moves real money."""
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user

from extensions import db
from models import Payment
from services import ordering, subscriptions
from services.payments import demo_enabled, simulate_demo_payment
from utils import ValidationError, role_required

bp = Blueprint("payments", __name__, url_prefix="/pay")


def _own_payment(payment_id):
    p = db.session.get(Payment, payment_id)
    if p is None:
        abort(404)
    owner = p.order.user_id if p.order else (p.subscription.user_id if p.subscription else None)
    if owner != current_user.id:
        abort(404)
    return p


@bp.route("/<int:payment_id>")
@role_required("customer")
def demo_payment(payment_id):
    p = _own_payment(payment_id)
    if not demo_enabled():
        abort(404)
    return render_template("payment_demo.html", payment=p)


@bp.route("/<int:payment_id>/simulate", methods=["POST"])
@role_required("customer")
def simulate(payment_id):
    p = _own_payment(payment_id)
    try:
        simulate_demo_payment(p, request.form.get("outcome"))
        if p.order:
            ordering.on_payment_result(p.order, p)
        else:
            subscriptions.on_payment_result(p.subscription, p)
        db.session.commit()
    except ValidationError as e:
        db.session.rollback()
        flash(str(e), "danger")
        return redirect(url_for("payments.demo_payment", payment_id=p.id))
    if p.status == "demo_paid":
        flash("Demo payment simulated successfully. No real money was charged.", "success")
    else:
        flash("Simulated payment failure. You can retry or switch to cash.", "warning")
    if p.order:
        return redirect(url_for("customer.order_detail", order_id=p.order_id))
    return redirect(url_for("customer.subscription_detail", sub_id=p.subscription_id))
