from collections import defaultdict
from datetime import datetime, timedelta

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user

from extensions import db
from models import DailySpecial, FoodCategory, FoodItem, Order, SubscriptionMeal
from services import ordering, subscriptions
from utils import ValidationError, now_ist, role_required, today_ist

bp = Blueprint("kitchen", __name__, url_prefix="/kitchen")
staff = role_required("kitchen", "admin")

ACTION_LABELS = {"accepted": "Accept", "preparing": "Start Preparing", "ready": "Mark Ready",
                 "out_for_delivery": "Send for Delivery", "delivered": "Mark Picked Up / Delivered"}


def kitchen_orders_query():
    """Orders the kitchen should see: open, not awaiting payment, scheduled up to tomorrow."""
    return (Order.query.filter(Order.status.in_(("placed", "accepted", "preparing", "ready", "out_for_delivery")),
                               Order.payment_status.notin_(("awaiting_payment", "failed")),
                               Order.scheduled_date <= today_ist() + timedelta(days=1))
            .order_by(Order.scheduled_date, Order.created_at))


def order_card(o):
    nxt = [s for s in ordering.allowed_next(o, current_user.role) if s != "cancelled"]
    if o.fulfilment_type == "delivery" and o.status == "ready":
        nxt = ["out_for_delivery"]
    now = now_ist()
    req = o.required_by
    return {
        "id": o.id, "number": o.order_number, "customer": o.customer_name, "phone": o.phone,
        "status": o.status, "status_label": o.status_label, "fulfilment": o.fulfilment_type,
        "is_subscription": o.is_subscription, "notes": o.notes or "",
        "slot": o.slot_label, "scheduled_date": o.scheduled_date.strftime("%a %d %b"),
        "is_today": o.scheduled_date == today_ist(),
        "created": o.created_at.strftime("%I:%M %p"), "required_by": req.strftime("%I:%M %p"),
        "minutes_left": int((req - now).total_seconds() // 60),
        "items": [{"name": i.name, "qty": i.quantity, "portion": i.portion_name,
                   "components": [f"{c['quantity']} × {c['name']}" for c in i.component_list]} for i in o.items],
        "address": ", ".join(p for p in [o.address_line, o.landmark, o.pincode] if p) if o.fulfilment_type ==
        "delivery" else "Takeaway",
        "rider": o.delivery_assignment.rider_name if o.delivery_assignment else None,
        "actions": [{"status": s, "label": ACTION_LABELS.get(s, s)} for s in nxt],
    }


def kitchen_stats():
    today = today_ist()
    start = datetime.combine(today, datetime.min.time())
    todays = Order.query.filter(Order.scheduled_date == today, Order.payment_status.notin_(("awaiting_payment",
                                                                                           "failed"))).all()
    return {
        "today_total": len([o for o in todays if o.status != "cancelled"]),
        "new": sum(1 for o in todays if o.status == "placed"),
        "in_progress": sum(1 for o in todays if o.status in ("accepted", "preparing")),
        "ready": sum(1 for o in todays if o.status in ("ready", "out_for_delivery")),
        "completed": sum(1 for o in todays if o.status == "delivered"),
        "subscription_pending": SubscriptionMeal.query.filter_by(meal_date=today, status="scheduled",
                                                                 order_id=None).count(),
        "updated": now_ist().strftime("%I:%M:%S %p"),
    }


def prep_list():
    """Aggregate today's not-yet-ready food quantities (packages expanded into components)."""
    agg = defaultdict(int)
    portioned = {fi.id: fi.has_portions for fi in FoodItem.query.all()}
    for o in kitchen_orders_query().filter(Order.status.in_(("placed", "accepted", "preparing")),
                                           Order.scheduled_date == today_ist()).all():
        for i in o.items:
            if i.kind == "package":
                for c in i.component_list:
                    # package components are Regular portions; label them like stand-alone items so rows merge
                    label = "Regular" if portioned.get(c.get("food_item_id")) else "—"
                    agg[(c["name"], label)] += c["quantity"] * i.quantity
            else:
                agg[(i.name, i.portion_name or "—")] += i.quantity
    return sorted(([n, p, q] for (n, p), q in agg.items()), key=lambda r: -r[2])


@bp.route("/")
@bp.route("/dashboard")
@staff
def dashboard():
    return render_template("kitchen/dashboard.html", stats=kitchen_stats(), prep=prep_list())


@bp.route("/orders")
@staff
def orders():
    """JSON feed polled by the kitchen board every few seconds (HTML view at /kitchen/dashboard)."""
    cards = [order_card(o) for o in kitchen_orders_query().all()]
    return jsonify(ok=True, orders=cards, stats=kitchen_stats(), prep=prep_list())


@bp.route("/orders/<int:order_id>/status", methods=["POST"])
@staff
def update_status(order_id):
    order = db.session.get(Order, order_id)
    if order is None:
        abort(404)
    data = request.get_json(silent=True) or request.form
    new_status = data.get("status")
    try:
        if new_status == "cancelled":
            raise ValidationError("Only an admin can cancel orders.")
        ordering.change_status(order, new_status, current_user, data.get("note"))
        db.session.commit()
        if request.is_json:
            return jsonify(ok=True, order=order_card(order), message=f"{order.order_number}: {order.status_label}")
        flash(f"{order.order_number}: {order.status_label}", "success")
    except ValidationError as e:
        db.session.rollback()
        if request.is_json:
            return jsonify(ok=False, error=str(e)), 400
        flash(str(e), "danger")
    return redirect(request.referrer or url_for("kitchen.dashboard"))


@bp.route("/availability", methods=["GET", "POST"])
@staff
def availability():
    if request.method == "POST":
        kind = request.form.get("kind", "item")
        obj_id = request.form.get("id", type=int)
        obj = db.session.get(DailySpecial if kind == "special" else FoodItem, obj_id)
        if obj is None:
            abort(404)
        obj.is_available = not obj.is_available
        db.session.commit()
        state = "available" if obj.is_available else "marked unavailable"
        if request.is_json or request.headers.get("X-Requested-With") == "fetch":
            return jsonify(ok=True, available=obj.is_available, message=f"{obj.name} {state}.")
        flash(f"{obj.name} {state}.", "success")
        return redirect(url_for("kitchen.availability"))
    categories = FoodCategory.query.order_by(FoodCategory.sort_order).all()
    specials = DailySpecial.query.order_by(DailySpecial.special_date, DailySpecial.day_of_week).all()
    return render_template("kitchen/availability.html", categories=categories, specials=specials)


@bp.route("/delivery-queue")
@staff
def delivery_queue():
    orders = (Order.query.filter(Order.status.in_(("ready", "out_for_delivery")))
              .order_by(Order.scheduled_date, Order.ready_at).all())
    done = (Order.query.filter(Order.status == "delivered", Order.delivered_at >=
                               datetime.combine(today_ist(), datetime.min.time()))
            .order_by(Order.delivered_at.desc()).limit(20).all())
    return render_template("kitchen/delivery_queue.html", orders=orders, done=done,
                           next_for=lambda o: ordering.allowed_next(o, current_user.role), labels=ACTION_LABELS)


@bp.route("/delivery-queue/<int:order_id>/assign", methods=["POST"])
@staff
def assign(order_id):
    order = db.session.get(Order, order_id)
    if order is None:
        abort(404)
    try:
        ordering.assign_rider(order, request.form.get("rider_name"), request.form.get("rider_phone"), current_user)
        db.session.commit()
        flash(f"Rider assigned to {order.order_number}.", "success")
    except ValidationError as e:
        db.session.rollback()
        flash(str(e), "danger")
    return redirect(request.referrer or url_for("kitchen.delivery_queue"))


@bp.route("/subscription-meals/generate", methods=["POST"])
@staff
def generate_subscription_orders():
    day = today_ist() + timedelta(days=1) if request.form.get("day") == "tomorrow" else today_ist()
    try:
        n = subscriptions.generate_orders_for_date(day, current_user)
        db.session.commit()
        flash(f"{n} subscription order(s) generated for {day:%d %b}." if n else
              f"No new subscription meals to generate for {day:%d %b} (already generated or none scheduled).",
              "success" if n else "info")
    except ValidationError as e:
        db.session.rollback()
        flash(str(e), "danger")
    return redirect(request.referrer or url_for("kitchen.dashboard"))
