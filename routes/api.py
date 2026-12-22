"""JSON endpoints used by the frontend (fetch). All prices are computed server-side."""
from flask import Blueprint, jsonify, request
from flask_login import current_user

from extensions import db
from models import Order
from services import analytics, budget, ordering, pricing
from services.menu import search_menu
from services.notifications import unread_count
from utils import ValidationError, role_required, today_ist

bp = Blueprint("api", __name__, url_prefix="/api")


def _err(msg, code=400):
    return jsonify(ok=False, error=str(msg)), code


def _json():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ValidationError("Invalid request body.")
    return data


@bp.route("/menu")
def menu():
    today = today_ist()
    return jsonify(ok=True, items=[i.to_dict(today) for i in search_menu(request.args)])


@bp.route("/quote", methods=["POST"])
def quote():
    """Price a set of lines (used by the tiffin builder live summary)."""
    try:
        data = _json()
        lines = data.get("lines") or []
        if not isinstance(lines, list) or len(lines) > 40:
            raise ValidationError("Invalid lines.")
        user = current_user if current_user.is_authenticated else None
        q = pricing.quote(user, lines, data.get("fulfilment_type") or "delivery", None, None, strict=False)
        return jsonify(ok=True, quote=pricing.quote_to_json(q))
    except ValidationError as e:
        return _err(e)


@bp.route("/budget-suggestions")
def budget_suggestions():
    try:
        return jsonify(ok=True, **budget.suggest_meals(request.args.get("budget", "")))
    except ValidationError as e:
        return _err(e)


# --------------------------------------------------------------------------- cart
def _cart_payload():
    cart, q = ordering.cart_quote(current_user)
    return {"ok": True, "cart_count": cart.item_count, "quote": pricing.quote_to_json(q),
            "fulfilment_type": cart.fulfilment_type, "coupon_code": cart.coupon_code}


@bp.route("/cart", methods=["GET"])
@role_required("customer")
def cart_summary():
    payload = _cart_payload()
    db.session.commit()
    return jsonify(payload)


@bp.route("/cart/add", methods=["POST"])
@role_required("customer")
def cart_add():
    try:
        data = _json()
        lines = data.get("lines")
        if not isinstance(lines, list):
            raise ValidationError("Invalid lines.")
        meta = {k: data.get(k) for k in ("fulfilment_type", "notes", "time_slot", "scheduled_date") if k in data}
        cart, added = ordering.add_lines_to_cart(current_user, lines, meta)
        db.session.commit()
        payload = _cart_payload()
        payload["message"] = f"Added {added} item(s) to your cart."
        return jsonify(payload)
    except ValidationError as e:
        db.session.rollback()
        return _err(e)


@bp.route("/cart/items/<int:item_id>", methods=["PATCH", "DELETE"])
@role_required("customer")
def cart_item(item_id):
    try:
        qty = 0 if request.method == "DELETE" else _json().get("quantity")
        ordering.update_cart_item(current_user, item_id, qty)
        db.session.commit()
        return jsonify(_cart_payload())
    except ValidationError as e:
        db.session.rollback()
        return _err(e)


@bp.route("/cart/meta", methods=["POST"])
@role_required("customer")
def cart_meta():
    try:
        cart = ordering.get_cart(current_user)
        ordering.update_cart_meta(cart, _json())
        db.session.commit()
        return jsonify(_cart_payload())
    except ValidationError as e:
        db.session.rollback()
        return _err(e)


@bp.route("/cart/coupon", methods=["POST", "DELETE"])
@role_required("customer")
def cart_coupon():
    cart = ordering.get_cart(current_user)
    if request.method == "DELETE":
        cart.coupon_code = None
        db.session.commit()
        return jsonify(_cart_payload())
    try:
        code = (_json().get("code") or "").strip().upper()
        _, q = ordering.cart_quote(current_user)
        coupon, discount = pricing.validate_coupon(code, current_user, q["subtotal"], "orders")
        cart.coupon_code = coupon.code
        db.session.commit()
        payload = _cart_payload()
        payload["message"] = f"Coupon {coupon.code} applied: you save ₹{discount}."
        return jsonify(payload)
    except ValidationError as e:
        db.session.rollback()
        return _err(e)


@bp.route("/checkout/quote", methods=["POST"])
@role_required("customer")
def checkout_quote():
    """Live price breakdown on the checkout page for a given pincode / fulfilment / date."""
    try:
        data = _json()
        cart = ordering.get_cart(current_user)
        if data.get("fulfilment_type") in ("delivery", "takeaway"):
            cart.fulfilment_type = data["fulfilment_type"]
        from utils import parse_date
        day = parse_date(data.get("scheduled_date"), "Date", required=False) or today_ist()
        pincode = (data.get("pincode") or "").strip() or None
        addr_id = data.get("address_id")
        if addr_id and addr_id != "new":
            from models import Address
            a = db.session.get(Address, int(addr_id))
            if a and a.user_id == current_user.id:
                pincode = a.pincode
        q = pricing.quote(current_user, ordering.cart_lines(cart), cart.fulfilment_type, pincode,
                          data.get("coupon_code") or cart.coupon_code, day, strict=False)
        from utils import available_slots
        slots = [{"key": k, "label": label, "ok": ok} for k, label, ok in available_slots(day)]
        db.session.commit()
        return jsonify(ok=True, quote=pricing.quote_to_json(q), slots=slots)
    except (ValidationError, ValueError) as e:
        db.session.rollback()
        return _err(e)


# --------------------------------------------------------------------------- favourites
@bp.route("/favorites", methods=["POST"])
@role_required("customer")
def save_favourite():
    try:
        data = _json()
        fav = ordering.save_favourite(current_user, data.get("name"), data.get("lines") or [], data.get("notes"))
        db.session.commit()
        return jsonify(ok=True, id=fav.id, message=f"Saved “{fav.name}” to your favourites.")
    except ValidationError as e:
        db.session.rollback()
        return _err(e)


# --------------------------------------------------------------------------- tracking / notifications
@bp.route("/orders/<int:order_id>/status")
@role_required("customer", "admin", "kitchen")
def order_status(order_id):
    order = db.session.get(Order, order_id)
    if order is None or (current_user.role == "customer" and order.user_id != current_user.id):
        return _err("Order not found.", 404)
    return jsonify(ok=True, status=order.status, status_label=order.status_label,
                   payment_status=order.payment_status, payment_status_label=order.payment_status_label,
                   steps=[{"key": s["key"], "label": s["label"], "done": s["done"], "current": s["current"],
                           "time": s["time"].strftime("%I:%M %p") if s["time"] else None}
                          for s in order.tracking_steps()],
                   cancelled=order.status == "cancelled", cancel_reason=order.cancel_reason)


@bp.route("/notifications/count")
@role_required("customer", "admin", "kitchen")
def notifications_count():
    return jsonify(ok=True, count=unread_count(current_user))


@bp.route("/admin/analytics")
@role_required("admin")
def admin_analytics():
    return jsonify(ok=True, charts=analytics.chart_payload())
