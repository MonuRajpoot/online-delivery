import json
from datetime import timedelta

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from werkzeug.security import check_password_hash

from extensions import db
from models import (Address, Coupon, DailySpecial, DeliveryZone, FavouriteMeal, FoodCategory, FoodItem, MealPackage,
                    Notification, Order, Review, Subscription, SubscriptionMeal, SubscriptionPlan)
from services import ordering, subscriptions as subs
from services.menu import SORTS, search_menu
from services.notifications import for_user
from services.payments import demo_enabled
from utils import (DINNER_SLOTS, LUNCH_SLOTS, TIME_SLOTS, ValidationError, checkbox, clean_phone, clean_pincode,
                   clean_str, now_ist, parse_int, role_required, slot_start, today_ist)

bp = Blueprint("customer", __name__)
customer_only = role_required("customer")


# =========================================================================== public pages
@bp.route("/")
def index():
    today = today_ist()
    specials_today = DailySpecial.for_date(today)
    packages = MealPackage.query.filter_by(is_active=True).order_by(MealPackage.sort_order).all()
    popular = [i for i in FoodItem.query.order_by(FoodItem.times_ordered.desc()).limit(12).all()
               if i.is_orderable(today)][:8]
    categories = FoodCategory.query.filter_by(is_active=True).order_by(FoodCategory.sort_order).all()
    plans = SubscriptionPlan.query.filter_by(is_active=True).order_by(SubscriptionPlan.sort_order).all()
    reviews = Review.query.filter(Review.rating >= 4).order_by(Review.created_at.desc()).limit(3).all()
    return render_template("index.html", specials_today=specials_today, packages=packages, popular=popular,
                           categories=categories, plans=plans, reviews=reviews)


@bp.route("/menu")
def menu():
    items = search_menu(request.args)
    categories = FoodCategory.query.filter_by(is_active=True).order_by(FoodCategory.sort_order).all()
    packages = MealPackage.query.filter_by(is_active=True).order_by(MealPackage.sort_order).all()
    return render_template("menu.html", items=items, categories=categories, sorts=SORTS, args=request.args,
                           packages=packages)


@bp.route("/packages")
def packages():
    pkgs = MealPackage.query.filter_by(is_active=True).order_by(MealPackage.sort_order).all()
    return render_template("packages.html", packages=pkgs)


@bp.route("/specials")
def specials():
    today = today_ist()
    week = [(today + timedelta(days=i), DailySpecial.for_date(today + timedelta(days=i))) for i in range(7)]
    return render_template("specials.html", week=week)


@bp.route("/about")
def about():
    zones = DeliveryZone.query.filter_by(is_active=True).all()
    return render_template("about.html", zones=zones)


@bp.route("/build-tiffin")
def build_tiffin():
    today = today_ist()
    categories = (FoodCategory.query.filter_by(is_active=True, show_in_builder=True)
                  .order_by(FoodCategory.sort_order).all())
    builder_data = [{"slug": c.slug, "name": c.name, "icon": c.icon,
                     "items": [i.to_dict(today) for i in c.items]} for c in categories]
    prefill, prefill_name = [], None
    pkg_id = request.args.get("package", type=int)
    fav_id = request.args.get("favourite", type=int)
    if pkg_id:
        pkg = db.session.get(MealPackage, pkg_id)
        if pkg and pkg.is_active and pkg.is_customizable:
            prefill = [{"food_item_id": i.food_item_id, "portion": "Regular", "quantity": i.quantity}
                       for i in pkg.items]
            prefill_name = f"{pkg.name} (customised)"
    elif fav_id and current_user.is_authenticated:
        fav = db.session.get(FavouriteMeal, fav_id)
        if fav and fav.user_id == current_user.id:
            prefill = [{"food_item_id": i.food_item_id, "portion": i.portion_name, "quantity": i.quantity}
                       for i in fav.items]
            prefill_name = fav.name
    favourites = current_user.favourites if current_user.is_authenticated and current_user.is_customer else []
    return render_template("build_tiffin.html", builder_data=builder_data, prefill=prefill,
                           prefill_name=prefill_name, time_slots=TIME_SLOTS, favourites=favourites)


# =========================================================================== cart & checkout
@bp.route("/cart")
@customer_only
def cart():
    cart, q = ordering.cart_quote(current_user)
    db.session.commit()
    coupons = Coupon.query.filter_by(is_active=True).filter(Coupon.applies_to.in_(("orders", "all"))).all()
    coupons = [c for c in coupons if not c.expires_at or c.expires_at >= today_ist()]
    return render_template("cart.html", cart=cart, q=q, time_slots=TIME_SLOTS, coupons=coupons)


def _default_slot(day):
    now = now_ist()
    for key, _ in TIME_SLOTS:
        if key == "ASAP":
            if day == now.date() and 10 <= now.hour and (now.hour, now.minute) < (20, 30):
                return key
            continue
        start = slot_start(day, key)
        if start - now >= timedelta(minutes=30):
            return key
    return None


@bp.route("/checkout", methods=["GET", "POST"])
@customer_only
def checkout():
    cart = ordering.get_cart(current_user)
    if not cart.items:
        flash("Your cart is empty. Build a tiffin first!", "info")
        return redirect(url_for("customer.build_tiffin"))
    form = request.form
    if request.method == "POST":
        try:
            order, payment = ordering.place_order(current_user, form)
            if payment.is_demo and payment.status == "awaiting_payment":
                return redirect(url_for("payments.demo_payment", payment_id=payment.id))
            flash(f"Order {order.order_number} placed successfully!", "success")
            return redirect(url_for("customer.order_detail", order_id=order.id))
        except ValidationError as e:
            db.session.rollback()
            flash(str(e), "danger")
    day = cart.scheduled_date if cart.scheduled_date and cart.scheduled_date >= today_ist() else today_ist()
    default_slot = cart.time_slot or _default_slot(day)
    if default_slot is None:
        day = day + timedelta(days=1)
        default_slot = _default_slot(day)
    addr = current_user.default_address
    _, q = ordering.cart_quote(current_user, pincode=addr.pincode if addr and cart.fulfilment_type == "delivery"
                               else None)
    db.session.commit()
    return render_template("checkout.html", cart=cart, q=q, form=form, time_slots=TIME_SLOTS, default_day=day,
                           default_slot=default_slot, max_day=today_ist() + timedelta(days=7),
                           demo_enabled=demo_enabled(), zones=DeliveryZone.query.filter_by(is_active=True).all())


# =========================================================================== orders
def _own_order(order_id):
    order = db.session.get(Order, order_id)
    if order is None or order.user_id != current_user.id:  # ownership check
        abort(404)
    return order


@bp.route("/orders")
@customer_only
def orders():
    status = request.args.get("status")
    q = Order.query.filter_by(user_id=current_user.id)
    if status == "active":
        q = q.filter(Order.status.notin_(("delivered", "cancelled")))
    elif status in ("delivered", "cancelled"):
        q = q.filter_by(status=status)
    return render_template("orders.html", orders=q.order_by(Order.created_at.desc()).all(), status=status)


@bp.route("/orders/<int:order_id>")
@customer_only
def order_detail(order_id):
    order = _own_order(order_id)
    review = Review.query.filter_by(user_id=current_user.id, order_id=order.id).first()
    pending_payment = next((p for p in order.payments if p.status == "awaiting_payment"), None)
    return render_template("order_tracking.html", order=order, review=review, pending_payment=pending_payment,
                           demo_enabled=demo_enabled())


@bp.route("/orders/<int:order_id>/cancel", methods=["POST"])
@customer_only
def cancel_order(order_id):
    order = _own_order(order_id)
    try:
        ordering.cancel_order(order, current_user, request.form.get("reason") or "Cancelled by customer")
        db.session.commit()
        flash("Your order has been cancelled.", "success")
    except ValidationError as e:
        db.session.rollback()
        flash(str(e), "danger")
    return redirect(url_for("customer.order_detail", order_id=order.id))


@bp.route("/orders/<int:order_id>/retry-payment", methods=["POST"])
@customer_only
def retry_payment(order_id):
    order = _own_order(order_id)
    try:
        payment = ordering.retry_payment(order, request.form.get("payment_method"))
        db.session.commit()
        if payment.is_demo:
            return redirect(url_for("payments.demo_payment", payment_id=payment.id))
        flash("Payment method changed to cash. Your order has been sent to the kitchen.", "success")
    except ValidationError as e:
        db.session.rollback()
        flash(str(e), "danger")
    return redirect(url_for("customer.order_detail", order_id=order.id))


@bp.route("/orders/<int:order_id>/reorder", methods=["POST"])
@customer_only
def reorder(order_id):
    order = _own_order(order_id)
    added, skipped = ordering.add_available_to_cart(current_user, ordering.lines_from_order(order))
    db.session.commit()
    if added:
        flash(f"Added {len(added)} item(s) to your cart at today's prices.", "success")
    for msg in skipped:
        flash(f"Skipped: {msg}", "warning")
    return redirect(url_for("customer.cart"))


@bp.route("/orders/<int:order_id>/favourite", methods=["POST"])
@customer_only
def order_to_favourite(order_id):
    order = _own_order(order_id)
    lines = [l for l in ordering.lines_from_order(order) if l["kind"] == "item"]
    try:
        ordering.save_favourite(current_user, request.form.get("name"), lines)
        db.session.commit()
        flash("Saved to your favourite meals.", "success")
    except ValidationError as e:
        db.session.rollback()
        flash(str(e), "danger")
    return redirect(url_for("customer.order_detail", order_id=order.id))


@bp.route("/orders/<int:order_id>/review", methods=["POST"])
@customer_only
def review_order(order_id):
    order = _own_order(order_id)
    try:
        if order.status != "delivered":
            raise ValidationError("You can review an order after it is delivered.")
        if Review.query.filter_by(user_id=current_user.id, order_id=order.id).first():
            raise ValidationError("You have already reviewed this order.")
        rating = parse_int(request.form.get("rating"), "Rating", 1, 5)
        comment = clean_str(request.form.get("comment"), "Comment", required=False, max_len=1000)
        db.session.add(Review(user_id=current_user.id, order_id=order.id, rating=rating, comment=comment))
        db.session.commit()
        flash("Thanks for your feedback!", "success")
    except ValidationError as e:
        db.session.rollback()
        flash(str(e), "danger")
    return redirect(url_for("customer.order_detail", order_id=order.id))


@bp.route("/feedback", methods=["POST"])
@customer_only
def feedback():
    try:
        rating = parse_int(request.form.get("rating"), "Rating", 1, 5)
        comment = clean_str(request.form.get("comment"), "Feedback", max_len=1000, min_len=3)
        db.session.add(Review(user_id=current_user.id, rating=rating, comment=comment))
        db.session.commit()
        flash("Thank you! Your feedback has been recorded.", "success")
    except ValidationError as e:
        db.session.rollback()
        flash(str(e), "danger")
    return redirect(url_for("customer.profile", tab="feedback"))


# =========================================================================== favourites
@bp.route("/favorites")
@customer_only
def favorites():
    today = today_ist()
    favs = []
    for f in current_user.favourites:
        total, unavailable = 0, []
        for i in f.items:
            p = i.food_item.get_portion(i.portion_name)
            if not i.food_item.is_orderable(today) or p is None:
                unavailable.append(i.food_item.name)
            else:
                total += p.price * i.quantity
        favs.append({"fav": f, "total": total, "unavailable": unavailable})
    return render_template("favorites.html", favs=favs)


def _own_fav(fav_id):
    fav = db.session.get(FavouriteMeal, fav_id)
    if fav is None or fav.user_id != current_user.id:
        abort(404)
    return fav


@bp.route("/favorites/<int:fav_id>/order", methods=["POST"])
@customer_only
def order_favourite(fav_id):
    fav = _own_fav(fav_id)
    added, skipped = ordering.add_available_to_cart(current_user, ordering.favourite_lines(fav))
    if added:
        fav.times_ordered += 1
        if fav.notes:
            cart = ordering.get_cart(current_user)
            cart.notes = fav.notes
    db.session.commit()
    if added:
        flash(f"“{fav.name}” added to your cart at today's prices.", "success")
    for msg in skipped:
        flash(f"Skipped: {msg}", "warning")
    return redirect(url_for("customer.cart"))


@bp.route("/favorites/<int:fav_id>/delete", methods=["POST"])
@customer_only
def delete_favourite(fav_id):
    fav = _own_fav(fav_id)
    db.session.delete(fav)
    db.session.commit()
    flash("Favourite removed.", "info")
    return redirect(url_for("customer.favorites"))


# =========================================================================== subscriptions
@bp.route("/subscriptions")
def subscriptions():
    plans = SubscriptionPlan.query.filter_by(is_active=True).order_by(SubscriptionPlan.sort_order).all()
    mine = []
    if current_user.is_authenticated and current_user.is_customer:
        for s in current_user.subscriptions:
            subs.refresh_status(s)
        db.session.commit()
        mine = current_user.subscriptions
    return render_template("subscriptions.html", plans=plans, mine=mine)


@bp.route("/subscriptions/new/<int:plan_id>", methods=["GET", "POST"])
@customer_only
def new_subscription(plan_id):
    plan = db.session.get(SubscriptionPlan, plan_id)
    if plan is None or not plan.is_active:
        abort(404)
    form = request.form
    if request.method == "POST":
        try:
            sub, pay = subs.create_subscription(current_user, plan.id, form)
            db.session.commit()
            if pay.is_demo and pay.status == "awaiting_payment":
                return redirect(url_for("payments.demo_payment", payment_id=pay.id))
            flash(f"Your {plan.name} is confirmed!", "success")
            return redirect(url_for("customer.subscription_detail", sub_id=sub.id))
        except ValidationError as e:
            db.session.rollback()
            flash(str(e), "danger")
    packages = subs.allowed_packages(plan)
    return render_template("subscription_new.html", plan=plan, form=form, packages=packages,
                           lunch_slots=LUNCH_SLOTS, dinner_slots=DINNER_SLOTS,
                           min_start=today_ist() + timedelta(days=1), max_start=today_ist() + timedelta(days=30),
                           demo_enabled=demo_enabled())


def _own_sub(sub_id):
    sub = db.session.get(Subscription, sub_id)
    if sub is None or sub.user_id != current_user.id:
        abort(404)
    return sub


@bp.route("/subscriptions/<int:sub_id>")
@customer_only
def subscription_detail(sub_id):
    sub = _own_sub(sub_id)
    subs.refresh_status(sub)
    db.session.commit()
    # calendar grid: weeks starting Monday
    start = sub.start_date - timedelta(days=sub.start_date.weekday())
    end = sub.end_date + timedelta(days=6 - sub.end_date.weekday())
    by_date = {}
    for m in sub.meals:
        by_date.setdefault(m.meal_date, []).append(m)
    weeks, d = [], start
    while d <= end:
        weeks.append([(d + timedelta(days=i), by_date.get(d + timedelta(days=i), [])) for i in range(7)])
        d += timedelta(days=7)
    upcoming = [m for m in sub.meals if m.meal_date > today_ist() and m.status in ("scheduled", "skipped", "paused")]
    packages = subs.allowed_packages(sub.plan)
    pending = next((p for p in sub.payments if p.status == "awaiting_payment"), None)
    return render_template("subscription_detail.html", sub=sub, weeks=weeks, upcoming=upcoming[:21],
                           packages=packages, pending_payment=pending)


@bp.route("/subscriptions/<int:sub_id>/<action>", methods=["POST"])
@customer_only
def subscription_action(sub_id, action):
    sub = _own_sub(sub_id)
    try:
        if action == "pause":
            n = subs.pause(sub)
            msg = f"Subscription paused. {n} upcoming meals are on hold."
        elif action == "resume":
            n = subs.resume(sub)
            msg = "Subscription resumed." + (f" {n} missed meals were added to the end." if n else "")
        elif action == "cancel":
            refund = subs.cancel_subscription(sub, current_user)
            msg = "Subscription cancelled." + (f" ₹{refund} credited to your wallet." if refund else "")
        elif action == "retry-payment":
            pay = subs.retry_payment(sub, request.form.get("payment_method"))
            db.session.commit()
            if pay.is_demo:
                return redirect(url_for("payments.demo_payment", payment_id=pay.id))
            flash("Payment switched to cash on first delivery.", "success")
            return redirect(url_for("customer.subscription_detail", sub_id=sub.id))
        elif action == "renew":
            new_sub, pay = subs.renew(sub, current_user)
            db.session.commit()
            flash(f"Renewed! New plan starts {new_sub.start_date:%d %b %Y}. Pay cash with your first delivery.",
                  "success")
            return redirect(url_for("customer.subscription_detail", sub_id=new_sub.id))
        else:
            abort(404)
        db.session.commit()
        flash(msg, "success")
    except ValidationError as e:
        db.session.rollback()
        flash(str(e), "danger")
    return redirect(url_for("customer.subscription_detail", sub_id=sub.id))


@bp.route("/subscriptions/<int:sub_id>/meals/<int:meal_id>", methods=["POST"])
@customer_only
def subscription_meal(sub_id, meal_id):
    sub = _own_sub(sub_id)
    meal = db.session.get(SubscriptionMeal, meal_id)
    if meal is None or meal.subscription_id != sub.id:
        abort(404)
    action = request.form.get("action")
    try:
        if action == "skip":
            subs.skip_meal(sub, meal)
            msg = f"{meal.meal_type.title()} on {meal.meal_date:%d %b} skipped - a replacement meal was added at the end."
        elif action == "unskip":
            subs.unskip_meal(sub, meal)
            msg = "Meal restored."
        elif action == "update":
            subs.update_meal(sub, meal, request.form.get("package_id"), request.form.get("notes"))
            msg = f"Meal for {meal.meal_date:%d %b} updated."
        else:
            raise ValidationError("Unknown action.")
        db.session.commit()
        flash(msg, "success")
    except ValidationError as e:
        db.session.rollback()
        flash(str(e), "danger")
    return redirect(url_for("customer.subscription_detail", sub_id=sub.id) + "#upcoming")


# =========================================================================== profile & addresses
@bp.route("/profile", methods=["GET", "POST"])
@customer_only
def profile():
    if request.method == "POST":
        form = request.form
        try:
            if form.get("form") == "password":
                if not current_user.check_password(form.get("current_password") or ""):
                    raise ValidationError("Current password is incorrect.")
                pw = form.get("new_password") or ""
                if len(pw) < 8 or not any(c.isdigit() for c in pw) or not any(c.isalpha() for c in pw):
                    raise ValidationError("New password must be 8+ characters with a letter and a number.")
                if pw != form.get("confirm_password"):
                    raise ValidationError("Passwords do not match.")
                current_user.set_password(pw)
                flash("Password updated.", "success")
            else:
                current_user.name = clean_str(form.get("name"), "Name", max_len=120, min_len=2)
                current_user.phone = clean_phone(form.get("phone"))
                flash("Profile updated.", "success")
            db.session.commit()
        except ValidationError as e:
            db.session.rollback()
            flash(str(e), "danger")
        return redirect(url_for("customer.profile", tab=request.form.get("form", "info")))
    tab = request.args.get("tab", "info")
    today = today_ist()
    coupons = [c for c in Coupon.query.filter_by(is_active=True).all()
               if (not c.expires_at or c.expires_at >= today) and (c.max_uses is None or c.used_count < c.max_uses)]
    recent_orders = Order.query.filter_by(user_id=current_user.id).order_by(Order.created_at.desc()).limit(5).all()
    return render_template("profile.html", tab=tab, coupons=coupons, recent_orders=recent_orders,
                           active_subs=[s for s in current_user.subscriptions if s.status in ("active", "paused")],
                           zones=DeliveryZone.query.filter_by(is_active=True).all())


@bp.route("/addresses", methods=["POST"])
@customer_only
def add_address():
    f = request.form
    try:
        pincode = clean_pincode(f.get("pincode"))
        if DeliveryZone.for_pincode(pincode) is None:
            flash(f"Note: we don't deliver to {pincode} yet - you can still use takeaway.", "warning")
        addr = Address(user_id=current_user.id, label=clean_str(f.get("label") or "Home", "Label", max_len=40),
                       recipient_name=clean_str(f.get("recipient_name") or current_user.name, "Name", max_len=120),
                       phone=clean_phone(f.get("phone") or current_user.phone),
                       line1=clean_str(f.get("line1"), "Address", max_len=255, min_len=5),
                       landmark=clean_str(f.get("landmark"), "Landmark", required=False, max_len=120),
                       pincode=pincode, is_default=checkbox(f, "is_default") or not current_user.addresses)
        if addr.is_default:
            for a in current_user.addresses:
                a.is_default = False
        db.session.add(addr)
        db.session.commit()
        flash("Address saved.", "success")
    except ValidationError as e:
        db.session.rollback()
        flash(str(e), "danger")
    nxt = request.form.get("next")
    if nxt and nxt.startswith("/") and not nxt.startswith("//"):
        return redirect(nxt)
    return redirect(url_for("customer.profile", tab="addresses"))


def _own_address(addr_id):
    a = db.session.get(Address, addr_id)
    if a is None or a.user_id != current_user.id:
        abort(404)
    return a


@bp.route("/addresses/<int:addr_id>/default", methods=["POST"])
@customer_only
def default_address(addr_id):
    a = _own_address(addr_id)
    for other in current_user.addresses:
        other.is_default = other.id == a.id
    db.session.commit()
    flash("Default address updated.", "success")
    return redirect(url_for("customer.profile", tab="addresses"))


@bp.route("/addresses/<int:addr_id>/delete", methods=["POST"])
@customer_only
def delete_address(addr_id):
    a = _own_address(addr_id)
    if Subscription.query.filter(Subscription.address_id == a.id,
                                 Subscription.status.in_(("active", "paused"))).first():
        flash("This address is used by an active subscription.", "danger")
    else:
        was_default = a.is_default
        db.session.delete(a)
        db.session.flush()
        if was_default and current_user.addresses:
            current_user.addresses[0].is_default = True
        db.session.commit()
        flash("Address deleted.", "info")
    return redirect(url_for("customer.profile", tab="addresses"))


# =========================================================================== notifications
@bp.route("/notifications")
@login_required
def notifications():
    items = for_user(current_user, 50)
    html = render_template("notifications.html", items=items)
    for n in items:
        n.is_read = True
    db.session.commit()
    return html
