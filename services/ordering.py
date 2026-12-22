"""Cart, checkout, order lifecycle, wallet, favourites and reorder."""
from decimal import Decimal

from flask import current_app, url_for

from extensions import db
from models import (ZERO, Address, Cart, CartItem, Coupon, CouponRedemption, DailySpecial, DeliveryAssignment,
                    FavouriteMeal, FavouriteMealItem, FoodItem, MealPackage, Order, OrderItem, OrderStatusLog,
                    Payment, SubscriptionMeal, WalletTransaction)
from services import inventory, pricing
from services.notifications import notify, notify_role
from services.payments import DEMO_METHODS, demo_enabled
from utils import (SLOT_LABELS, ValidationError, clean_phone, clean_pincode, clean_str, now_ist, parse_date,
                   parse_int, today_ist, validate_slot)

TWO = Decimal("0.01")


# =========================================================================== cart
def get_cart(user, create=True):
    cart = Cart.query.filter_by(user_id=user.id).first()
    if cart is None and create:
        cart = Cart(user_id=user.id, fulfilment_type="delivery")
        db.session.add(cart)
        db.session.flush()
    return cart


def cart_lines(cart):
    return [ci.as_line() for ci in cart.items] if cart else []


def _same_line(ci, line):
    return (ci.kind == line["kind"] and ci.food_item_id == line["food_item_id"]
            and (ci.portion_name or None) == (line["portion"] or None)
            and ci.package_id == line["package_id"] and ci.special_id == line["special_id"])


def update_cart_meta(cart, meta):
    if not meta:
        return
    if "fulfilment_type" in meta and meta["fulfilment_type"]:
        if meta["fulfilment_type"] not in ("delivery", "takeaway"):
            raise ValidationError("Choose delivery or takeaway.")
        cart.fulfilment_type = meta["fulfilment_type"]
    if "notes" in meta and meta["notes"] is not None:
        notes = str(meta["notes"]).strip()
        if len(notes) > 500:
            raise ValidationError("Notes must be at most 500 characters.")
        cart.notes = notes or None
    if meta.get("time_slot"):
        if meta["time_slot"] not in SLOT_LABELS:
            raise ValidationError("Invalid time slot.")
        cart.time_slot = meta["time_slot"]
    if meta.get("scheduled_date"):
        d = parse_date(meta["scheduled_date"], "Date")
        if d < today_ist():
            raise ValidationError("Date cannot be in the past.")
        cart.scheduled_date = d


def add_lines_to_cart(user, raw_lines, meta=None):
    if not raw_lines:
        raise ValidationError("Select at least one item.")
    if len(raw_lines) > 40:
        raise ValidationError("Too many items in one request.")
    cart = get_cart(user)
    update_cart_meta(cart, meta)
    day = cart.scheduled_date if cart.scheduled_date and cart.scheduled_date >= today_ist() else today_ist()
    added = 0
    for raw in raw_lines:
        line = pricing.price_line(raw, day)  # validates availability, portion, quantity
        existing = next((ci for ci in cart.items if _same_line(ci, line)), None)
        if existing:
            new_qty = existing.quantity + line["quantity"]
            if new_qty > pricing.MAX_LINE_QTY:
                raise ValidationError(f"You can add at most {pricing.MAX_LINE_QTY} of {line['name']}.")
            existing.quantity = new_qty
        else:
            cart.items.append(CartItem(kind=line["kind"], food_item_id=line["food_item_id"],
                                       portion_name=line["portion"], package_id=line["package_id"],
                                       special_id=line["special_id"], quantity=line["quantity"]))
        added += line["quantity"]
    db.session.flush()
    return cart, added


def update_cart_item(user, cart_item_id, quantity):
    cart = get_cart(user)
    ci = next((c for c in cart.items if c.id == cart_item_id), None)
    if ci is None:
        raise ValidationError("Cart item not found.")
    qty = parse_int(quantity, "Quantity", min_value=0, max_value=pricing.MAX_LINE_QTY)
    if qty == 0:
        cart.items.remove(ci)
    else:
        ci.quantity = qty
    db.session.flush()
    return cart


def clear_cart(cart):
    cart.items.clear()
    cart.coupon_code = None
    cart.notes = None


def cart_quote(user, pincode=None, strict=False):
    """Price the cart. Delivery is priced for the customer's default address when no pincode is given,
    so the cart shows the real charge instead of an estimate."""
    cart = get_cart(user)
    if pincode is None and cart.fulfilment_type == "delivery":
        addr = user.default_address
        pincode = addr.pincode if addr else None
    day = cart.scheduled_date if cart.scheduled_date and cart.scheduled_date >= today_ist() else today_ist()
    return cart, pricing.quote(user, cart_lines(cart), cart.fulfilment_type, pincode, cart.coupon_code, day,
                               strict=strict)


# =========================================================================== wallet
def wallet_txn(user, amount, txn_type, description, order=None):
    amount = Decimal(amount).quantize(TWO)
    new_balance = (user.wallet_balance + amount).quantize(TWO)
    if new_balance < 0:
        raise ValidationError("Insufficient wallet balance.")
    user.wallet_balance = new_balance
    t = WalletTransaction(user_id=user.id, amount=amount, balance_after=new_balance, txn_type=txn_type,
                          description=description, order_id=order.id if order else None)
    db.session.add(t)
    return t


# =========================================================================== checkout
def _log(order, status, actor=None, note=None):
    order.status_logs.append(OrderStatusLog(status=status, note=note,
                                            changed_by_id=actor.id if actor is not None else None))


def place_order(user, form):
    """Create an order from the user's cart. Everything is re-validated and re-priced here."""
    cart = get_cart(user)
    if not cart.items:
        raise ValidationError("Your cart is empty.")

    fulfilment = form.get("fulfilment_type") or cart.fulfilment_type or "delivery"
    if fulfilment not in ("delivery", "takeaway"):
        raise ValidationError("Choose delivery or takeaway.")
    name = clean_str(form.get("customer_name"), "Name", max_len=120, min_len=2)
    phone = clean_phone(form.get("phone"))
    day = parse_date(form.get("scheduled_date"), "Delivery date")
    slot = validate_slot(day, form.get("time_slot"))
    notes = clean_str(form.get("notes"), "Notes", required=False, max_len=500)

    address_line = landmark = pincode = None
    if fulfilment == "delivery":
        addr_id = form.get("address_id")
        if addr_id and addr_id != "new":
            addr = db.session.get(Address, parse_int(addr_id, "Address", min_value=1))
            if addr is None or addr.user_id != user.id:  # ownership check
                raise ValidationError("Invalid delivery address.")
            address_line, landmark, pincode = addr.line1, addr.landmark, addr.pincode
        else:
            address_line = clean_str(form.get("address_line"), "Delivery address", max_len=255, min_len=5)
            landmark = clean_str(form.get("landmark"), "Landmark", required=False, max_len=120)
            pincode = clean_pincode(form.get("pincode"))
            if form.get("save_address") in ("on", "1", "true"):
                db.session.add(Address(user_id=user.id, label=clean_str(form.get("address_label") or "Home",
                                                                        "Label", max_len=40),
                                       recipient_name=name, phone=phone, line1=address_line, landmark=landmark,
                                       pincode=pincode, is_default=not user.addresses))

    method = form.get("payment_method") or "cod"
    if method not in ("cod", "upi_demo", "online_demo", "wallet"):
        raise ValidationError("Choose a valid payment method.")
    if method in DEMO_METHODS and not demo_enabled():
        raise ValidationError("Online payments are not configured on this server. Please use cash.")

    coupon_code = (form.get("coupon_code") or cart.coupon_code or "").strip().upper() or None
    q = pricing.quote(user, cart_lines(cart), fulfilment, pincode, coupon_code, day, strict=True)
    if not q["lines"]:
        raise ValidationError("Your cart is empty.")
    total = q["total"]
    if method == "wallet" and user.wallet_balance < total:
        raise ValidationError(f"Wallet balance (₹{user.wallet_balance}) is not enough for ₹{total}.")

    order = Order(user_id=user.id, status="placed", fulfilment_type=fulfilment, customer_name=name, phone=phone,
                  address_line=address_line, landmark=landmark, pincode=pincode,
                  zone_id=q["zone"].id if q["zone"] else None, scheduled_date=day, time_slot=slot,
                  notes=notes or cart.notes, subtotal=q["subtotal"], discount=q["discount"],
                  delivery_charge=q["delivery_charge"], total=total,
                  coupon_id=q["coupon"].id if q["coupon"] else None,
                  coupon_code=q["coupon"].code if q["coupon"] else None, payment_method=method)
    for l in q["lines"]:
        order.items.append(OrderItem(
            kind=l["kind"], food_item_id=l["food_item_id"], package_id=l["package_id"], special_id=l["special_id"],
            name=l["name"], category_name=l["category_name"], portion_name=l["portion"] if l["show_portion"] else
            None, quantity_factor=l["quantity_factor"], is_veg=l["is_veg"], unit_price=l["unit_price"],
            quantity=l["quantity"], line_total=l["line_total"], unit_cost=l["unit_cost"], prep_time=l["prep_time"],
            components=pricing.components_json(l)))
        _bump_popularity(l)
    db.session.add(order)
    db.session.flush()
    order.order_number = f"DT{order.created_at:%y%m%d}-{order.id:04d}"

    if q["coupon"]:
        q["coupon"].used_count += 1
        db.session.add(CouponRedemption(coupon_id=q["coupon"].id, user_id=user.id, order_id=order.id,
                                        amount=q["discount"]))

    payment = Payment(order_id=order.id, method=method, amount=total, provider="none")
    if total == 0:
        payment.status, order.payment_status = "paid", "paid"
    elif method == "cod":
        payment.status, order.payment_status = "pending", "pending"
    elif method == "wallet":
        wallet_txn(user, -total, "debit", f"Payment for order {order.order_number}", order)
        payment.status, order.payment_status, payment.provider = "paid", "paid", "wallet"
    else:
        payment.status, order.payment_status = "awaiting_payment", "awaiting_payment"
        payment.is_demo, payment.provider = True, "demo"
    db.session.add(payment)

    _log(order, "placed", user, "Order placed by customer")
    notify(user.id, "Order placed", f"Your order {order.order_number} has been placed.",
           url_for("customer.order_detail", order_id=order.id))
    if order.payment_status != "awaiting_payment":
        notify_role("kitchen", "New order", f"{order.order_number} · {order.item_count} items · {order.slot_label}",
                    url_for("kitchen.dashboard"))
    clear_cart(cart)
    db.session.commit()
    return order, payment


def _bump_popularity(line, sign=1):
    obj = None
    if line["kind"] == "item":
        obj = db.session.get(FoodItem, line["food_item_id"])
    elif line["kind"] == "package":
        obj = db.session.get(MealPackage, line["package_id"])
    elif line["kind"] == "special":
        obj = db.session.get(DailySpecial, line["special_id"])
    if obj is not None:
        obj.times_ordered = max((obj.times_ordered or 0) + sign * line["quantity"], 0)


def on_payment_result(order, payment):
    """Sync an order after a (demo) payment result."""
    if payment.status == "demo_paid":
        order.payment_status = "demo_paid"
        notify(order.user_id, "Payment simulated", f"Demo payment recorded for {order.order_number}. "
               "No real money was charged.", url_for("customer.order_detail", order_id=order.id))
        notify_role("kitchen", "New order", f"{order.order_number} · {order.item_count} items · {order.slot_label}",
                    url_for("kitchen.dashboard"))
    elif payment.status == "failed":
        order.payment_status = "failed"


def retry_payment(order, method):
    """Allow a customer to retry a failed demo payment or switch to cash."""
    if order.status != "placed" or order.payment_status not in ("failed", "awaiting_payment"):
        raise ValidationError("This order's payment can't be changed.")
    if method not in ("cod", "upi_demo", "online_demo"):
        raise ValidationError("Choose a valid payment method.")
    for p in order.payments:
        if p.status in ("awaiting_payment",):
            p.status = "void"
    payment = Payment(order_id=order.id, method=method, amount=order.total, provider="none")
    order.payment_method = method
    if method == "cod":
        payment.status = order.payment_status = "pending"
        notify_role("kitchen", "New order", f"{order.order_number} · {order.item_count} items · {order.slot_label}",
                    url_for("kitchen.dashboard"))
    else:
        if not demo_enabled():
            raise ValidationError("Online payments are not configured.")
        payment.status = order.payment_status = "awaiting_payment"
        payment.is_demo, payment.provider = True, "demo"
    db.session.add(payment)
    db.session.flush()
    return payment


# =========================================================================== status lifecycle
FLOW = {
    "placed": ["accepted"],
    "accepted": ["preparing"],
    "preparing": ["ready"],
    "out_for_delivery": ["delivered"],
}


def allowed_next(order, role):
    if order.status in ("delivered", "cancelled"):
        return []
    if order.status == "ready":
        nxt = ["out_for_delivery"] if order.fulfilment_type == "delivery" else ["delivered"]
        if role == "admin" and order.fulfilment_type == "delivery":
            nxt.append("delivered")
    else:
        nxt = list(FLOW.get(order.status, []))
    if role == "admin":
        nxt.append("cancelled")
    return nxt


def change_status(order, new_status, actor, note=None):
    role = actor.role
    if role not in ("admin", "kitchen"):
        raise ValidationError("You are not allowed to change order status.")
    if new_status not in Order.STATUSES:
        raise ValidationError("Unknown status.")
    if new_status == "cancelled":
        return cancel_order(order, actor, note or "Cancelled by staff")
    if new_status not in allowed_next(order, role):
        raise ValidationError(f"Cannot move order from '{order.status_label}' to "
                              f"'{Order.STATUS_LABELS[new_status]}'.")
    if order.payment_status in ("awaiting_payment", "failed"):
        raise ValidationError("This order is still awaiting payment.")

    now = now_ist()
    order.status = new_status
    if new_status == "accepted":
        order.accepted_at = now
        inventory.consume_for_order(order, actor)
    elif new_status == "preparing":
        order.preparing_at = now
    elif new_status == "ready":
        order.ready_at = now
    elif new_status == "out_for_delivery":
        order.out_for_delivery_at = now
        if order.delivery_assignment:
            order.delivery_assignment.status = "picked_up"
            order.delivery_assignment.picked_up_at = now
    elif new_status == "delivered":
        if not order.accepted_at:
            order.accepted_at = now
        order.delivered_at = now
        if order.payment_method == "cod" and order.payment_status == "pending":
            order.payment_status = "paid"
            for p in order.payments:
                if p.status == "pending":
                    p.status = "paid"
                    p.note = "Cash collected on delivery" if order.fulfilment_type == "delivery" else \
                        "Cash collected at pickup"
        if order.delivery_assignment:
            order.delivery_assignment.status = "delivered"
            order.delivery_assignment.delivered_at = now
        meal = SubscriptionMeal.query.filter_by(order_id=order.id).first()
        if meal:
            meal.status = "delivered"
    _log(order, new_status, actor, note)
    label = order.status_label
    notify(order.user_id, f"Order {label}", f"{order.order_number} is now: {label}.",
           url_for("customer.order_detail", order_id=order.id))
    db.session.flush()
    return order


def cancel_order(order, actor, reason):
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError("Please give a reason for cancelling.")
    if len(reason) > 255:
        raise ValidationError("Reason is too long.")
    if order.status in ("delivered", "cancelled"):
        raise ValidationError("This order can no longer be cancelled.")
    if actor.role == "customer":
        if order.user_id != actor.id:
            raise ValidationError("Order not found.")
        if not order.customer_can_cancel:
            raise ValidationError("The kitchen has already accepted this order, so it can't be cancelled online. "
                                  "Please call us.")
    elif actor.role != "admin":
        raise ValidationError("Only an admin can cancel orders.")

    inventory.restore_for_order(order, actor)
    if order.payment_status in ("paid", "demo_paid") and order.total > 0 and order.payment_method != "subscription":
        wallet_txn(order.user, order.total, "refund",
                   f"Refund for cancelled order {order.order_number}"
                   + (" (demo credits)" if order.payment_status == "demo_paid" else ""), order)
        order.payment_status = "refunded"
        for p in order.payments:
            if p.status in ("paid", "demo_paid"):
                p.status = "refunded"
    elif order.payment_status in ("pending", "awaiting_payment", "failed"):
        order.payment_status = "void"
        for p in order.payments:
            if p.status in ("pending", "awaiting_payment"):
                p.status = "void"
    if order.coupon_id:
        red = CouponRedemption.query.filter_by(order_id=order.id).first()
        if red:
            db.session.delete(red)
            coupon = db.session.get(Coupon, order.coupon_id)
            if coupon and coupon.used_count > 0:
                coupon.used_count -= 1
    meal = SubscriptionMeal.query.filter_by(order_id=order.id).first()
    if meal:
        meal.status = "cancelled"
        # The customer prepaid this meal: carry it forward instead of silently losing it.
        if meal.subscription and meal.subscription.status in ("active", "paused"):
            from services.subscriptions import append_meals  # local import: subscriptions imports ordering
            append_meals(meal.subscription, meal.meal_type, 1)
    if not order.is_subscription:  # popularity counts real orders only (subscription meals never bumped it)
        for oi in order.items:
            _bump_popularity({"kind": oi.kind, "food_item_id": oi.food_item_id, "package_id": oi.package_id,
                              "special_id": oi.special_id, "quantity": oi.quantity}, sign=-1)

    order.status = "cancelled"
    order.cancelled_at = now_ist()
    order.cancel_reason = reason
    order.cancelled_by = actor.role
    _log(order, "cancelled", actor, reason)
    notify(order.user_id, "Order cancelled", f"{order.order_number} was cancelled: {reason}",
           url_for("customer.order_detail", order_id=order.id))
    db.session.flush()
    return order


def assign_rider(order, rider_name, rider_phone, actor):
    if order.fulfilment_type != "delivery":
        raise ValidationError("Takeaway orders don't need a rider.")
    if order.status in ("delivered", "cancelled"):
        raise ValidationError("This order is closed.")
    rider_name = clean_str(rider_name, "Rider name", max_len=80, min_len=2)
    rider_phone = clean_phone(rider_phone)
    if order.delivery_assignment:
        order.delivery_assignment.rider_name = rider_name
        order.delivery_assignment.rider_phone = rider_phone
    else:
        order.delivery_assignment = DeliveryAssignment(rider_name=rider_name, rider_phone=rider_phone,
                                                       assigned_by_id=actor.id)
    db.session.flush()
    return order.delivery_assignment


# =========================================================================== reorder / favourites
def lines_from_order(order):
    lines = []
    for oi in order.items:
        if oi.kind == "item" and oi.food_item_id:
            lines.append({"kind": "item", "food_item_id": oi.food_item_id, "portion": oi.portion_name or "Regular",
                          "quantity": oi.quantity, "_name": oi.name})
        elif oi.kind == "package" and oi.package_id and not order.is_subscription:
            lines.append({"kind": "package", "package_id": oi.package_id, "quantity": oi.quantity, "_name": oi.name})
        elif oi.kind == "special" and oi.special_id:
            lines.append({"kind": "special", "special_id": oi.special_id, "quantity": oi.quantity, "_name": oi.name})
    return lines


def add_available_to_cart(user, lines):
    """Add lines that are still orderable (at today's prices). Returns (added_names, skipped_messages)."""
    added, skipped = [], []
    for line in lines:
        try:
            add_lines_to_cart(user, [line])
            added.append(line.get("_name") or "item")
        except ValidationError as e:
            skipped.append(str(e))
    return added, skipped


def save_favourite(user, name, raw_lines, notes=None):
    name = clean_str(name, "Favourite name", max_len=80, min_len=2)
    if FavouriteMeal.query.filter_by(user_id=user.id, name=name).first():
        raise ValidationError("You already have a favourite with that name.")
    if not raw_lines:
        raise ValidationError("Select at least one item to save.")
    fav = FavouriteMeal(user_id=user.id, name=name, notes=(notes or "")[:255] or None)
    for raw in raw_lines:
        line = pricing.normalize_line(raw)
        if line["kind"] != "item":
            continue
        fi = db.session.get(FoodItem, line["food_item_id"])
        if fi is None:
            raise ValidationError("Unknown food item.")
        if fi.get_portion(line["portion"]) is None:
            raise ValidationError(f"Invalid portion for {fi.name}.")
        fav.items.append(FavouriteMealItem(food_item_id=fi.id, portion_name=line["portion"],
                                           quantity=line["quantity"]))
    if not fav.items:
        raise ValidationError("Select at least one menu item to save.")
    db.session.add(fav)
    db.session.flush()
    return fav


def reorder_into_cart(user, order, replace=False):
    """Put a past order back in the cart at today's prices. Returns (added_names, skipped_messages).

    replace=True empties the cart first. When the cart starts empty it also takes the old order's
    fulfilment type and kitchen notes, so a repeat order needs no re-entry."""
    from services.recommend import reorder_preview
    preview = reorder_preview(order)
    cart = get_cart(user)
    if replace:
        clear_cart(cart)
        db.session.flush()
    if not cart.items:
        cart.fulfilment_type = order.fulfilment_type
        cart.notes = order.notes
    added, skipped = add_available_to_cart(user, preview["lines"])
    skipped = [f"{r['name']}: {r['reason']}" for r in preview["rows"] if r["status"] == "unavailable"] + skipped
    return added, skipped


def cart_to_favourite(user, name):
    """Save the menu items currently in the cart as a named combo (packages/specials can't be customised)."""
    cart = get_cart(user)
    lines = [l for l in cart_lines(cart) if l["kind"] == "item"]
    if not lines:
        raise ValidationError("Only individual menu items can be saved as a combo - add some items first.")
    return save_favourite(user, name, lines, cart.notes)


def rename_favourite(user, fav, name):
    name = clean_str(name, "Favourite name", max_len=80, min_len=2)
    clash = FavouriteMeal.query.filter(FavouriteMeal.user_id == user.id, FavouriteMeal.name == name,
                                       FavouriteMeal.id != fav.id).first()
    if clash:
        raise ValidationError("You already have a favourite with that name.")
    fav.name = name
    return fav


def favourite_lines(fav):
    return [{"kind": "item", "food_item_id": i.food_item_id, "portion": i.portion_name, "quantity": i.quantity,
             "_name": i.food_item.name} for i in fav.items]
