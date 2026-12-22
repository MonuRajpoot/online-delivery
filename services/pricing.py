"""Server-side pricing. The browser never decides a price, discount or total.

A *line* is a dict describing something a customer wants:
    {"kind": "item",    "food_item_id": 3, "portion": "Regular", "quantity": 2}
    {"kind": "package", "package_id": 1, "quantity": 1}
    {"kind": "special", "special_id": 4, "quantity": 1}
"""
import json
from decimal import ROUND_HALF_UP, Decimal

from extensions import db
from models import (ZERO, Coupon, CouponRedemption, DailySpecial, DeliveryZone, FoodItem, MealPackage, Order,
                    Subscription)
from utils import ValidationError, parse_int, to_money, today_ist

MAX_LINE_QTY = 50
TWO = Decimal("0.01")


def _int_id(value, field):
    return parse_int(value, field, min_value=1)


def normalize_line(raw):
    if not isinstance(raw, dict):
        raise ValidationError("Invalid cart line.")
    kind = raw.get("kind") or "item"
    if kind not in ("item", "package", "special"):
        raise ValidationError("Invalid item type.")
    qty = parse_int(raw.get("quantity", 1), "Quantity", min_value=1, max_value=MAX_LINE_QTY)
    line = {"kind": kind, "quantity": qty, "food_item_id": None, "portion": None,
            "package_id": None, "special_id": None}
    if kind == "item":
        line["food_item_id"] = _int_id(raw.get("food_item_id"), "Food item")
        portion = (raw.get("portion") or "Regular").strip().title()
        if portion not in ("Small", "Regular", "Large"):
            raise ValidationError("Invalid portion size.")
        line["portion"] = portion
    elif kind == "package":
        line["package_id"] = _int_id(raw.get("package_id"), "Meal package")
    else:
        line["special_id"] = _int_id(raw.get("special_id"), "Daily special")
    return line


def price_line(raw, day=None):
    """Return a fully priced line (current DB prices) or raise ValidationError."""
    day = day or today_ist()
    line = normalize_line(raw)
    qty = line["quantity"]
    if line["kind"] == "item":
        item = db.session.get(FoodItem, line["food_item_id"])
        if item is None:
            raise ValidationError("One of the selected items no longer exists.")
        if not item.is_orderable(day):
            raise ValidationError(f"{item.name} is currently unavailable.")
        portion = item.get_portion(line["portion"])
        if portion is None:
            raise ValidationError(f"{line['portion']} portion is not offered for {item.name}.")
        unit = portion.price
        priced = {
            "name": item.name, "portion": portion.name, "unit_price": unit, "is_veg": item.is_veg,
            "category_name": item.category.name, "prep_time": item.prep_time_minutes,
            "quantity_factor": portion.quantity_factor, "unit_cost": item.variable_cost_for(portion.quantity_factor),
            "image": item.image, "components": None, "show_portion": item.has_portions,
        }
    elif line["kind"] == "package":
        pkg = db.session.get(MealPackage, line["package_id"])
        if pkg is None:
            raise ValidationError("That meal package no longer exists.")
        if not pkg.is_orderable(day):
            raise ValidationError(f"{pkg.name} is currently unavailable.")
        unit = pkg.price
        comps = [{"food_item_id": i.food_item_id, "name": i.food_item.name, "quantity": i.quantity}
                 for i in pkg.items]
        priced = {
            "name": pkg.name, "portion": None, "unit_price": unit, "is_veg": all(i.food_item.is_veg for i in pkg.items),
            "category_name": "Meal Packages", "prep_time": max(i.food_item.prep_time_minutes for i in pkg.items),
            "quantity_factor": Decimal("1"), "unit_cost": pkg.variable_cost, "image": pkg.image,
            "components": comps, "show_portion": False,
        }
    else:
        sp = db.session.get(DailySpecial, line["special_id"])
        if sp is None:
            raise ValidationError("That special no longer exists.")
        if not sp.is_served_on(day):
            raise ValidationError(f"{sp.name} is not served on {day.strftime('%A, %d %b')}.")
        unit = sp.price
        priced = {
            "name": sp.name, "portion": None, "unit_price": unit, "is_veg": sp.is_veg,
            "category_name": "Daily Specials", "prep_time": sp.prep_time_minutes,
            "quantity_factor": Decimal("1"), "unit_cost": sp.variable_cost, "image": sp.image,
            "components": None, "show_portion": False,
        }
    line.update(priced)
    line["line_total"] = (unit * qty).quantize(TWO)
    return line


def price_lines(raw_lines, day=None, strict=True):
    """Price many lines. strict=True raises on the first problem; otherwise errors are collected."""
    priced, errors = [], []
    for raw in raw_lines or []:
        try:
            p = price_line(raw, day)
            if isinstance(raw, dict) and raw.get("cart_item_id"):
                p["cart_item_id"] = raw["cart_item_id"]
            priced.append(p)
        except ValidationError as e:
            if strict:
                raise
            errors.append({"cart_item_id": raw.get("cart_item_id") if isinstance(raw, dict) else None,
                           "error": str(e)})
    return priced, errors


# --------------------------------------------------------------------------- coupons
def compute_discount(coupon, amount):
    amount = to_money(amount)
    if coupon.discount_type == "percent":
        d = (amount * coupon.value / Decimal("100")).quantize(TWO, rounding=ROUND_HALF_UP)
        if coupon.max_discount is not None:
            d = min(d, coupon.max_discount)
    else:
        d = coupon.value
    return min(d, amount).quantize(TWO)


def validate_coupon(code, user, amount, context="orders", day=None):
    """Validate every coupon rule on the server. Returns (coupon, discount)."""
    day = day or today_ist()
    code = (code or "").strip().upper()
    if not code:
        raise ValidationError("Enter a coupon code.")
    coupon = Coupon.query.filter_by(code=code).first()
    if coupon is None or not coupon.is_active:
        raise ValidationError("This coupon code is not valid.")
    if coupon.applies_to not in ("all", context):
        target = "subscriptions" if coupon.applies_to == "subscriptions" else "regular orders"
        raise ValidationError(f"This coupon can only be used on {target}.")
    if coupon.valid_from and day < coupon.valid_from:
        raise ValidationError("This coupon is not active yet.")
    if coupon.expires_at and day > coupon.expires_at:
        raise ValidationError("This coupon has expired.")
    if coupon.max_uses is not None and coupon.used_count >= coupon.max_uses:
        raise ValidationError("This coupon has reached its usage limit.")
    if user is not None:
        used = CouponRedemption.query.filter_by(coupon_id=coupon.id, user_id=user.id).count()
        if coupon.per_user_limit and used >= coupon.per_user_limit:
            raise ValidationError("You have already used this coupon.")
        if coupon.new_customers_only:
            prior = Order.query.filter(Order.user_id == user.id, Order.status != "cancelled",
                                       Order.is_subscription.is_(False)).count()
            prior_subs = Subscription.query.filter(Subscription.user_id == user.id,
                                                   Subscription.status != "cancelled").count()
            if prior or prior_subs:
                raise ValidationError("This coupon is only for your first order.")
    amount = to_money(amount)
    if amount < coupon.min_order_value:
        raise ValidationError(f"Add items worth ₹{coupon.min_order_value - amount:.0f} more to use this coupon "
                              f"(minimum ₹{coupon.min_order_value:.0f}).")
    return coupon, compute_discount(coupon, amount)


# --------------------------------------------------------------------------- delivery
def delivery_quote(fulfilment, pincode, amount):
    """Return (zone, charge). Raises if delivery isn't available to the pincode."""
    if fulfilment == "takeaway":
        return None, ZERO
    if not pincode:
        return None, None  # unknown until address entered
    zone = DeliveryZone.for_pincode(pincode)
    if zone is None:
        raise ValidationError(f"Sorry, we don't deliver to pincode {pincode} yet. Try takeaway!")
    charge = zone.delivery_charge
    if zone.free_delivery_above is not None and amount >= zone.free_delivery_above:
        charge = ZERO
    return zone, charge


def quote(user, raw_lines, fulfilment="delivery", pincode=None, coupon_code=None, day=None, strict=False):
    """Full price breakdown, computed only from database prices."""
    day = day or today_ist()
    lines, errors = price_lines(raw_lines, day, strict=strict)
    subtotal = sum((l["line_total"] for l in lines), ZERO)
    discount, coupon, coupon_error = ZERO, None, None
    if coupon_code:
        try:
            coupon, discount = validate_coupon(coupon_code, user, subtotal, "orders", day)
        except ValidationError as e:
            if strict:
                raise
            coupon_error = str(e)
    after_discount = subtotal - discount
    delivery_error = None
    try:
        zone, charge = delivery_quote(fulfilment, pincode, after_discount)
    except ValidationError as e:
        if strict:
            raise
        zone, charge, delivery_error = None, None, str(e)
    fee_zone = zone
    if charge is None and fulfilment == "delivery":
        # Show the most common charge as an estimate until a pincode is known
        z = DeliveryZone.query.filter_by(is_active=True).order_by(DeliveryZone.delivery_charge).first()
        est = z.delivery_charge if z else ZERO
        if z and z.free_delivery_above is not None and after_discount >= z.free_delivery_above:
            est = ZERO
        charge_display, charge_is_estimate, fee_zone = est, True, z
    else:
        charge_display, charge_is_estimate = (charge or ZERO), False
    # How much more food would make delivery free (shown as a nudge, never applied automatically)
    free_gap = None
    if (fulfilment == "delivery" and not delivery_error and fee_zone is not None and charge_display > 0
            and fee_zone.free_delivery_above is not None and after_discount < fee_zone.free_delivery_above):
        free_gap = (fee_zone.free_delivery_above - after_discount).quantize(TWO)
    total = (after_discount + charge_display).quantize(TWO)
    return {
        "lines": lines, "errors": errors, "subtotal": subtotal.quantize(TWO), "discount": discount,
        "coupon": coupon, "coupon_error": coupon_error, "delivery_charge": charge_display,
        "delivery_is_estimate": charge_is_estimate, "delivery_error": delivery_error, "zone": zone,
        "total": total, "item_count": sum(l["quantity"] for l in lines), "free_delivery_gap": free_gap,
    }


def quote_to_json(q):
    def line_json(l):
        return {k: (str(v) if isinstance(v, Decimal) else v) for k, v in l.items()}
    return {
        "lines": [line_json(l) for l in q["lines"]], "errors": q["errors"], "subtotal": str(q["subtotal"]),
        "discount": str(q["discount"]), "coupon": q["coupon"].code if q["coupon"] else None,
        "coupon_label": q["coupon"].label if q["coupon"] else None, "coupon_error": q["coupon_error"],
        "delivery_charge": str(q["delivery_charge"]), "delivery_is_estimate": q["delivery_is_estimate"],
        "delivery_error": q["delivery_error"], "total": str(q["total"]), "item_count": q["item_count"],
        "free_delivery_gap": str(q["free_delivery_gap"]) if q.get("free_delivery_gap") is not None else None,
        "zone_name": q["zone"].name if q.get("zone") else None,
    }


def components_json(line):
    return json.dumps(line["components"]) if line.get("components") else None
