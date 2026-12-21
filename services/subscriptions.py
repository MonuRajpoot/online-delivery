"""Subscription lifecycle.

Rules
-----
* A plan has ``duration_days`` and ``meals_per_day`` (1 = lunch OR dinner, 2 = both).
  total meals = duration_days x meals_per_day.
* One ``SubscriptionMeal`` row per (subscription, date, meal type) - enforced by
  a unique constraint and by checking existing rows before inserting, so meals
  can never be generated twice.
* Skipping a future meal carries it forward: a replacement meal is appended
  after the current last meal and ``end_date`` extends. Total meals never change.
* Pausing marks every scheduled meal from today on that has no kitchen order yet as
  paused (a meal already sent to the kitchen is still delivered). Resuming restores
  paused meals dated today or later; paused meals whose date passed are marked
  "skipped" (carried forward) and the same number of replacements is appended.
* Remaining meals = scheduled meals dated today or later (+ every paused meal while paused).
* Each day staff (kitchen/admin) generate that day's orders from scheduled meals.
  Generation is idempotent: a meal with an order is never generated again.
* If staff cancel a subscription meal's order, a replacement meal is appended.
* Meal choices are limited to packages priced at or below the plan's default package,
  so a customer can't swap every prepaid meal for a dearer package at the plan price.
* Cancelling refunds (as wallet credits) exactly the meals that are cancelled; a cash
  subscription that was never collected stays payable for the meals already served.
* No automatic recurring charge happens; renewal creates a new subscription.
"""
import json
from datetime import timedelta
from decimal import Decimal

from flask import url_for

from extensions import db
from models import (ZERO, Address, CouponRedemption, MealPackage, Order, OrderItem, OrderStatusLog, Payment,
                    Subscription, SubscriptionMeal, SubscriptionPlan)
from services import pricing
from services.notifications import notify, notify_role
from services.ordering import wallet_txn
from services.payments import DEMO_METHODS, demo_enabled
from utils import DINNER_SLOTS, LUNCH_SLOTS, ValidationError, now_ist, today_ist

LUNCH_KEYS = [s for s, _ in LUNCH_SLOTS]
DINNER_KEYS = [s for s, _ in DINNER_SLOTS]


def meal_types(sub_or_type):
    t = sub_or_type if isinstance(sub_or_type, str) else sub_or_type.meal_type
    return ["lunch", "dinner"] if t == "both" else [t]


def generate_meals(sub, days=None):
    """Create the meal rows for a subscription. Idempotent. Returns number created."""
    days = days or sub.plan.duration_days
    existing = {(m.meal_date, m.meal_type) for m in sub.meals}
    created = 0
    for i in range(days):
        d = sub.start_date + timedelta(days=i)
        for t in meal_types(sub):
            if (d, t) in existing:
                continue
            sub.meals.append(SubscriptionMeal(meal_date=d, meal_type=t, status="scheduled",
                                              package_id=sub.default_package_id))
            existing.add((d, t))
            created += 1
    return created


def append_meals(sub, meal_type, count=1):
    """Append replacement meals after the last existing meal of that type (extends end_date)."""
    existing = {(m.meal_date, m.meal_type) for m in sub.meals}
    dates = [m.meal_date for m in sub.meals if m.meal_type == meal_type]
    d = (max(dates) if dates else sub.end_date) + timedelta(days=1)
    d = max(d, today_ist() + timedelta(days=1))
    for _ in range(count):
        while (d, meal_type) in existing:
            d += timedelta(days=1)
        sub.meals.append(SubscriptionMeal(meal_date=d, meal_type=meal_type, status="scheduled",
                                          package_id=sub.default_package_id))
        existing.add((d, meal_type))
        if d > sub.end_date:
            sub.end_date = d
        d += timedelta(days=1)


def allowed_packages(plan):
    """Packages a subscriber may choose on this plan: active and not dearer than the plan's default meal."""
    pkgs = MealPackage.query.filter_by(is_active=True).order_by(MealPackage.sort_order, MealPackage.price).all()
    ceiling = plan.default_package.price if plan and plan.default_package else None
    return [p for p in pkgs if ceiling is None or p.price <= ceiling]


def _check_package(plan, package_id):
    try:
        pkg = db.session.get(MealPackage, int(package_id)) if package_id else None
    except (TypeError, ValueError):
        pkg = None
    if pkg is None or not pkg.is_active:
        raise ValidationError("Choose an available meal.")
    if pkg not in allowed_packages(plan):
        raise ValidationError(f"{pkg.name} isn't included in the {plan.name}. Choose a meal priced up to "
                              f"₹{plan.default_package.price:.0f}.")
    return pkg


def share_of_price(sub, meals):
    """Value of ``meals`` out of the subscription's total, rounded so the shares always add up exactly."""
    if not sub.total_meals:
        return ZERO
    return (sub.price_paid * meals / sub.total_meals).quantize(Decimal("0.01"))


def remaining_meals(sub):
    today = today_ist()
    n = sum(1 for m in sub.meals if m.status == "scheduled" and m.meal_date >= today)
    if sub.status == "paused":
        n += sum(1 for m in sub.meals if m.status == "paused")
    return n


def refresh_status(sub):
    if sub.status == "active" and sub.end_date < today_ist():
        if not any(m.status == "scheduled" and m.meal_date >= today_ist() for m in sub.meals):
            sub.status = "completed"
    return sub


def create_subscription(user, plan_id, form, renewed_from=None):
    plan = db.session.get(SubscriptionPlan, plan_id) if plan_id else None
    if plan is None or not plan.is_active:
        raise ValidationError("Please choose an available subscription plan.")

    from utils import parse_date, parse_int
    start = parse_date(form.get("start_date"), "Start date")
    tomorrow = today_ist() + timedelta(days=1)
    if start < tomorrow:
        raise ValidationError("Subscriptions start from tomorrow at the earliest.")
    if start > today_ist() + timedelta(days=30):
        raise ValidationError("Start date must be within the next 30 days.")

    if plan.meals_per_day == 2:
        meal_type = "both"
    else:
        meal_type = form.get("meal_type") or "lunch"
        if meal_type not in ("lunch", "dinner"):
            raise ValidationError("Choose lunch or dinner.")

    addr = db.session.get(Address, parse_int(form.get("address_id"), "Delivery address", min_value=1))
    if addr is None or addr.user_id != user.id:
        raise ValidationError("Please choose one of your saved addresses.")
    zone = pricing.DeliveryZone.for_pincode(addr.pincode)
    if zone is None:
        raise ValidationError(f"We don't deliver to pincode {addr.pincode} yet.")

    lunch_slot = dinner_slot = None
    if meal_type in ("lunch", "both"):
        lunch_slot = form.get("lunch_slot")
        if lunch_slot not in LUNCH_KEYS:
            raise ValidationError("Choose a lunch time slot.")
    if meal_type in ("dinner", "both"):
        dinner_slot = form.get("dinner_slot")
        if dinner_slot not in DINNER_KEYS:
            raise ValidationError("Choose a dinner time slot.")

    pkg_id = form.get("package_id") or plan.default_package_id
    if not pkg_id:
        raise ValidationError("Choose a default meal for your subscription.")
    pkg = _check_package(plan, pkg_id)

    method = form.get("payment_method") or "cod"
    if method not in ("cod", "upi_demo", "online_demo", "wallet"):
        raise ValidationError("Choose a valid payment method.")
    if method in DEMO_METHODS and not demo_enabled():
        raise ValidationError("Online payments are not configured.")

    price = plan.price
    coupon, discount = None, ZERO
    code = (form.get("coupon_code") or "").strip()
    if code:
        coupon, discount = pricing.validate_coupon(code, user, price, "subscriptions")
    payable = price - discount
    if method == "wallet" and user.wallet_balance < payable:
        raise ValidationError("Not enough wallet balance.")

    sub = Subscription(user_id=user.id, plan_id=plan.id, plan_name=plan.name, meal_type=meal_type,
                       start_date=start, end_date=start + timedelta(days=plan.duration_days - 1),
                       address_id=addr.id, delivery_address=addr.one_line, lunch_slot=lunch_slot,
                       dinner_slot=dinner_slot, default_package_id=pkg.id, status="active",
                       total_meals=plan.total_meals, price_paid=payable, discount=discount,
                       coupon_code=coupon.code if coupon else None, payment_method=method,
                       renewed_from_id=renewed_from.id if renewed_from else None)
    sub.plan = plan
    db.session.add(sub)
    db.session.flush()
    generate_meals(sub)

    pay = Payment(subscription_id=sub.id, method=method, amount=payable, provider="none")
    if payable == 0:
        pay.status = sub.payment_status = "paid"
    elif method == "cod":
        pay.status = sub.payment_status = "pending"
        pay.note = "Pay cash with your first delivery"
    elif method == "wallet":
        wallet_txn(user, -payable, "debit", f"Subscription #{sub.id} - {plan.name}")
        pay.status = sub.payment_status = "paid"
        pay.provider = "wallet"
    else:
        pay.status = sub.payment_status = "awaiting_payment"
        pay.is_demo, pay.provider = True, "demo"
    db.session.add(pay)
    if coupon:
        coupon.used_count += 1
        db.session.add(CouponRedemption(coupon_id=coupon.id, user_id=user.id, subscription_id=sub.id,
                                        amount=discount))
    notify(user.id, "Subscription created", f"{plan.name} starts on {start:%d %b %Y}.",
           url_for("customer.subscription_detail", sub_id=sub.id))
    db.session.flush()
    return sub, pay


def pause(sub):
    if sub.status != "active":
        raise ValidationError("Only an active subscription can be paused.")
    today = today_ist()
    n = 0
    for m in sub.meals:
        # Today's meal is included unless the kitchen already has its order - otherwise it would stay
        # "scheduled" on a paused plan, never be cooked (generation skips paused plans) and never be replaced.
        if m.status == "scheduled" and m.meal_date >= today and m.order_id is None:
            m.status = "paused"
            n += 1
    sub.status = "paused"
    sub.paused_on = today
    return n


def resume(sub):
    if sub.status != "paused":
        raise ValidationError("This subscription is not paused.")
    today = today_ist()
    lost = {"lunch": 0, "dinner": 0}
    for m in sub.meals:
        if m.status == "paused":
            if m.meal_date >= today:
                m.status = "scheduled"
            else:
                # Date passed while paused: record it as carried forward. Leaving it "paused" would make a
                # later pause count it again (extra free replacement meals and an inflated refund).
                m.status = "skipped"
                lost[m.meal_type] += 1
    sub.status = "active"
    sub.paused_on = None
    for t, count in lost.items():
        if count:
            append_meals(sub, t, count)
    return sum(lost.values())


def skip_meal(sub, meal):
    if meal.subscription_id != sub.id:
        raise ValidationError("Meal not found.")
    if sub.status != "active":
        raise ValidationError("Resume the subscription before skipping meals.")
    if meal.status != "scheduled":
        raise ValidationError("Only scheduled meals can be skipped.")
    if meal.meal_date <= today_ist():
        raise ValidationError("Meals can be skipped up to the day before.")
    meal.status = "skipped"
    append_meals(sub, meal.meal_type, 1)


def unskip_meal(sub, meal):
    """Undo a skip: restore the meal and drop the last appended future meal of that type."""
    if meal.subscription_id != sub.id or meal.status != "skipped" or meal.meal_date <= today_ist():
        raise ValidationError("This meal can't be restored.")
    if sub.status != "active":
        raise ValidationError("Resume the subscription first.")
    last = max((m for m in sub.meals if m.meal_type == meal.meal_type and m.status == "scheduled"),
               key=lambda m: m.meal_date, default=None)
    if last is None or last.meal_date <= meal.meal_date:
        raise ValidationError("This meal can't be restored.")
    meal.status = "scheduled"
    sub.meals.remove(last)
    db.session.delete(last)
    db.session.flush()
    sub.end_date = max(m.meal_date for m in sub.meals)


def update_meal(sub, meal, package_id, notes):
    if meal.subscription_id != sub.id:
        raise ValidationError("Meal not found.")
    if meal.status not in ("scheduled", "paused") or meal.meal_date <= today_ist():
        raise ValidationError("Only upcoming meals (from tomorrow) can be customised.")
    pkg = _check_package(sub.plan, package_id)
    meal.package_id = pkg.id
    meal.notes = (notes or "").strip()[:255] or None


def cancel_subscription(sub, actor):
    if sub.status not in ("active", "paused"):
        raise ValidationError("This subscription is already closed.")
    today = today_ist()
    # Cancel exactly the meals the customer will no longer get - every paused meal and every scheduled meal
    # from today on that has not gone to the kitchen - and refund exactly those. (Previously today's unsent
    # meal was refunded but left "scheduled".)
    cancelled = 0
    for m in sub.meals:
        if m.status == "paused" or (m.status == "scheduled" and m.meal_date >= today and m.order_id is None):
            m.status = "cancelled"
            cancelled += 1
    served = sum(1 for m in sub.meals if m.status in ("ordered", "delivered"))
    refund = ZERO
    if sub.payment_status in ("paid", "demo_paid") and sub.total_meals:
        # Refund = price - value of meals already served or still owed, so shares always sum to the price.
        refund = max(sub.price_paid - share_of_price(sub, sub.total_meals - cancelled), ZERO)
        if refund > 0:
            wallet_txn(sub.user, refund, "refund", f"Pro-rata refund for subscription #{sub.id} "
                       f"({cancelled} meals)" + (" (demo credits)" if sub.payment_status == "demo_paid" else ""))
    elif sub.payment_status == "pending" and served:
        # Cash plan, meals already eaten but cash not collected yet: the served meals stay payable.
        due = share_of_price(sub, served)
        for p in sub.payments:
            if p.status == "pending":
                p.amount = due
                p.note = f"Cash due for {served} meal(s) served before cancellation"
    elif sub.payment_status in ("pending", "awaiting_payment", "failed"):
        sub.payment_status = "void"
        for p in sub.payments:
            if p.status in ("pending", "awaiting_payment"):
                p.status = "void"
    sub.status = "cancelled"
    return refund


def renew(sub, user):
    if sub.user_id != user.id:
        raise ValidationError("Subscription not found.")
    if Subscription.query.filter(Subscription.renewed_from_id == sub.id, Subscription.status != "cancelled").first():
        raise ValidationError("This subscription has already been renewed.")
    start = max(sub.end_date + timedelta(days=1), today_ist() + timedelta(days=1))
    pkg_ok = sub.default_package and sub.plan and sub.default_package in allowed_packages(sub.plan)
    form = {"start_date": start.isoformat(), "meal_type": sub.meal_type if sub.meal_type != "both" else "lunch",
            "address_id": str(sub.address_id or ""), "lunch_slot": sub.lunch_slot, "dinner_slot": sub.dinner_slot,
            "package_id": str(sub.default_package_id) if pkg_ok else "", "payment_method": "cod"}
    return create_subscription(user, sub.plan_id, form, renewed_from=sub)


def retry_payment(sub, method):
    if sub.status not in ("active", "paused") or sub.payment_status not in ("failed", "awaiting_payment"):
        raise ValidationError("This subscription's payment can't be changed.")
    if method not in ("cod", "upi_demo", "online_demo"):
        raise ValidationError("Choose a valid payment method.")
    for p in sub.payments:
        if p.status == "awaiting_payment":
            p.status = "void"
    pay = Payment(subscription_id=sub.id, method=method, amount=sub.price_paid, provider="none")
    sub.payment_method = method
    if method == "cod":
        pay.status = sub.payment_status = "pending"
        pay.note = "Pay cash with your first delivery"
    else:
        if not demo_enabled():
            raise ValidationError("Online payments are not configured.")
        pay.status = sub.payment_status = "awaiting_payment"
        pay.is_demo, pay.provider = True, "demo"
    db.session.add(pay)
    db.session.flush()
    return pay


def on_payment_result(sub, payment):
    if payment.status == "demo_paid":
        sub.payment_status = "demo_paid"
    elif payment.status == "failed":
        sub.payment_status = "failed"


def generate_orders_for_date(day, actor):
    """Create kitchen orders for every scheduled subscription meal on ``day``. Idempotent."""
    if day < today_ist() or day > today_ist() + timedelta(days=1):
        raise ValidationError("Orders can be generated for today or tomorrow only.")
    meals = (SubscriptionMeal.query.join(Subscription)
             .filter(SubscriptionMeal.meal_date == day, SubscriptionMeal.status == "scheduled",
                     SubscriptionMeal.order_id.is_(None), Subscription.status == "active").all())
    created = 0
    for meal in meals:
        sub = meal.subscription
        if sub.payment_status in ("awaiting_payment", "failed", "void"):
            continue
        pkg = meal.package or sub.default_package
        if pkg is None:
            continue
        addr = sub.address
        slot = sub.lunch_slot if meal.meal_type == "lunch" else sub.dinner_slot
        order = Order(user_id=sub.user_id, status="placed", fulfilment_type="delivery",
                      customer_name=addr.recipient_name if addr else sub.user.name,
                      phone=(addr.phone if addr else sub.user.phone) or "0000000000",
                      address_line=addr.line1 if addr else sub.delivery_address,
                      landmark=addr.landmark if addr else None, pincode=addr.pincode if addr else None,
                      zone_id=(pricing.DeliveryZone.for_pincode(addr.pincode).id
                               if addr and pricing.DeliveryZone.for_pincode(addr.pincode) else None),
                      scheduled_date=day, time_slot=slot or "12:00-13:00",
                      notes=f"Subscription #{sub.id} · {meal.meal_type.title()}" + (f" · {meal.notes}"
                                                                                     if meal.notes else ""),
                      subtotal=ZERO, discount=ZERO, delivery_charge=ZERO, total=ZERO,
                      payment_method="subscription", payment_status="not_required", is_subscription=True)
        comps = [{"food_item_id": i.food_item_id, "name": i.food_item.name, "quantity": i.quantity}
                 for i in pkg.items]
        order.items.append(OrderItem(kind="package", package_id=pkg.id, name=f"{pkg.name} (subscription)",
                                     category_name="Subscriptions", is_veg=all(i.food_item.is_veg for i in pkg.items),
                                     unit_price=ZERO, quantity=1, line_total=ZERO, unit_cost=pkg.variable_cost,
                                     prep_time=max([i.food_item.prep_time_minutes for i in pkg.items] + [15]),
                                     components=json.dumps(comps)))
        order.status_logs.append(OrderStatusLog(status="placed", note="Generated from subscription",
                                                changed_by_id=actor.id if actor else None))
        db.session.add(order)
        db.session.flush()
        order.order_number = f"DS{order.created_at:%y%m%d}-{order.id:04d}"
        meal.order_id = order.id
        meal.status = "ordered"
        created += 1
    if created:
        notify_role("kitchen", "Subscription meals", f"{created} subscription meals added for {day:%d %b}.",
                    url_for("kitchen.dashboard"))
    db.session.flush()
    return created
