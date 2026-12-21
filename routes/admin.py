import csv
import io
from datetime import datetime, timedelta
from decimal import Decimal

from flask import Blueprint, Response, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import func, or_

from extensions import db
from models import (ZERO, CartItem, Coupon, DailySpecial, DeliveryZone, Expense, FavouriteMealItem, FoodCategory,
                    FoodItem, InventoryItem, MealPackage, MealPackageItem, Order, PortionOption, RecipeIngredient,
                    Review, StockMovement, Subscription, SubscriptionPlan, User)
from services import analytics, inventory, ordering, subscriptions as subs
from utils import (ValidationError, checkbox, clean_pincode, clean_str, fmt_inr, parse_date, parse_decimal,
                   parse_int, parse_money, role_required, save_image, slugify, today_ist)

bp = Blueprint("admin", __name__, url_prefix="/admin")
admin_only = role_required("admin")


@bp.before_request
@admin_only
def _guard():
    """Every /admin route requires the admin role."""
    return None


def _back(default):
    return redirect(request.referrer or default)


def _period(args):
    today = today_ist()
    preset = args.get("period", "month")
    if preset == "today":
        return today, today, preset
    if preset == "week":
        return today - timedelta(days=today.weekday()), today, preset
    if preset == "last30":
        return today - timedelta(days=29), today, preset
    if preset == "last90":
        return today - timedelta(days=89), today, preset
    if preset == "custom":
        try:
            s = parse_date(args.get("start"), "Start")
            e = parse_date(args.get("end"), "End")
            if e < s:
                s, e = e, s
            if (e - s).days > 731:
                raise ValidationError("Range too long")
            return s, e, preset
        except ValidationError:
            pass
    return today.replace(day=1), today, "month"


# =========================================================================== dashboard
@bp.route("/")
@bp.route("/dashboard")
def dashboard():
    stats = analytics.dashboard_stats()
    recent = Order.query.order_by(Order.created_at.desc()).limit(8).all()
    return render_template("admin/dashboard.html", stats=stats, recent=recent, low_stock=inventory.low_stock_items())


# =========================================================================== food items
@bp.route("/food")
def food_list():
    q = FoodItem.query.join(FoodCategory)
    term = (request.args.get("q") or "").strip()
    if term:
        q = q.filter(func.lower(FoodItem.name).contains(term.lower(), autoescape=True))
    cat = request.args.get("category", type=int)
    if cat:
        q = q.filter(FoodItem.category_id == cat)
    items = q.order_by(FoodCategory.sort_order, FoodItem.sort_order, FoodItem.name).all()
    return render_template("admin/food_list.html", items=items,
                           categories=FoodCategory.query.order_by(FoodCategory.sort_order).all(),
                           term=term, cat=cat)


def _apply_food_form(item, form, files):
    item.name = clean_str(form.get("name"), "Name", max_len=100, min_len=2)
    cat = db.session.get(FoodCategory, parse_int(form.get("category_id"), "Category", min_value=1))
    if cat is None:
        raise ValidationError("Choose a valid category.")
    item.category = cat
    item.description = clean_str(form.get("description"), "Description", required=False, max_len=500)
    item.price = parse_money(form.get("price"), "Price", min_value=Decimal("0"), max_value=Decimal("5000"))
    item.portion_size = clean_str(form.get("portion_size"), "Portion size", required=False, max_len=60)
    item.is_veg = checkbox(form, "is_veg")
    item.is_available = checkbox(form, "is_available")
    item.available_from = parse_date(form.get("available_from"), "Available from", required=False)
    item.available_until = parse_date(form.get("available_until"), "Available until", required=False)
    if item.available_from and item.available_until and item.available_until < item.available_from:
        raise ValidationError("'Available until' must be after 'Available from'.")
    item.prep_time_minutes = parse_int(form.get("prep_time_minutes"), "Preparation time", 0, 240)
    item.packaging_cost = parse_money(form.get("packaging_cost") or "0", "Packaging cost")
    item.prep_cost = parse_money(form.get("prep_cost") or "0", "Preparation cost")
    item.has_portions = checkbox(form, "has_portions")
    item.sort_order = parse_int(form.get("sort_order"), "Sort order", 0, 999, required=False, default=0)

    # portions: Regular always mirrors the base price
    wanted = {"Regular": (item.price, Decimal("1"), True)}
    if item.has_portions:
        for name, default_factor in (("Small", "0.7"), ("Large", "1.5")):
            price = parse_money(form.get(f"{name.lower()}_price"), f"{name} price", required=True)
            factor = parse_decimal(form.get(f"{name.lower()}_factor") or default_factor, f"{name} quantity factor",
                                   min_value=Decimal("0.1"), allow_zero=False)
            wanted[name] = (price, factor, True)
        small, regular, large = wanted["Small"], wanted["Regular"], wanted["Large"]
        if not small[0] <= regular[0] <= large[0]:
            raise ValidationError("Portion prices must go up with size: Small ≤ Regular ≤ Large.")
        if not small[1] < 1 < large[1]:
            raise ValidationError("Quantity factors must be below 1 for Small and above 1 for Large "
                                  "(they scale ingredient usage and cost).")
    existing = {p.name: p for p in item.portions}
    for i, name in enumerate(PortionOption.NAMES):
        if name in wanted:
            price, factor, active = wanted[name]
            if name in existing:
                existing[name].price, existing[name].quantity_factor, existing[name].is_active = price, factor, True
            else:
                item.portions.append(PortionOption(name=name, price=price, quantity_factor=factor, sort_order=i))
        elif name in existing:
            existing[name].is_active = False

    # recipe rows
    inv_ids = form.getlist("recipe_item")
    qtys = form.getlist("recipe_qty")
    new_recipe = {}
    for inv_id, qty in zip(inv_ids, qtys):
        if not inv_id or not qty:
            continue
        inv_item = db.session.get(InventoryItem, parse_int(inv_id, "Ingredient", min_value=1))
        if inv_item is None:
            raise ValidationError("Unknown ingredient in recipe.")
        new_recipe[inv_item.id] = parse_decimal(qty, f"Quantity of {inv_item.name}", allow_zero=False)
    for ri in list(item.recipe):
        if ri.inventory_item_id not in new_recipe:
            item.recipe.remove(ri)
        else:
            ri.quantity = new_recipe.pop(ri.inventory_item_id)
    for inv_id, qty in new_recipe.items():
        item.recipe.append(RecipeIngredient(inventory_item_id=inv_id, quantity=qty))

    img = save_image(files.get("image"), "food")
    if img:
        item.image = img


@bp.route("/food/new", methods=["GET", "POST"])
@bp.route("/food/<int:item_id>/edit", methods=["GET", "POST"])
def food_form(item_id=None):
    item = db.session.get(FoodItem, item_id) if item_id else None
    if item_id and item is None:
        abort(404)
    if request.method == "POST":
        is_new = item is None
        target = item or FoodItem()
        try:
            with db.session.no_autoflush:
                _apply_food_form(target, request.form, request.files)
                if is_new:
                    base = slugify(target.name)
                    slug, n = base, 2
                    while FoodItem.query.filter(FoodItem.slug == slug).first():
                        slug, n = f"{base}-{n}", n + 1
                    target.slug = slug
            if is_new:
                db.session.add(target)
            db.session.commit()
            flash(f"{target.name} saved.", "success")
            for p in target.active_portions:
                cost = target.variable_cost_for(p.quantity_factor)
                if p.price < cost:
                    flash(f"Warning: {target.name} ({p.name}) sells at {fmt_inr(p.price)} but costs about "
                          f"{fmt_inr(cost)} to make.", "warning")
            return redirect(url_for("admin.food_list"))
        except ValidationError as e:
            db.session.rollback()
            flash(str(e), "danger")
            item = db.session.get(FoodItem, item_id) if item_id else None
    return render_template("admin/food_form.html", item=item,
                           categories=FoodCategory.query.order_by(FoodCategory.sort_order).all(),
                           ingredients=InventoryItem.query.order_by(InventoryItem.name).all(), form=request.form)


@bp.route("/food/<int:item_id>/toggle", methods=["POST"])
def food_toggle(item_id):
    item = db.session.get(FoodItem, item_id) or abort(404)
    item.is_available = not item.is_available
    db.session.commit()
    flash(f"{item.name} is now {'available' if item.is_available else 'unavailable'}.", "success")
    return _back(url_for("admin.food_list"))


@bp.route("/food/<int:item_id>/delete", methods=["POST"])
def food_delete(item_id):
    item = db.session.get(FoodItem, item_id) or abort(404)
    pkgs = MealPackageItem.query.filter_by(food_item_id=item.id).count()
    if pkgs:
        flash(f"{item.name} is part of {pkgs} meal package(s). Remove it from those packages first, or mark it "
              "unavailable instead.", "danger")
        return _back(url_for("admin.food_list"))
    CartItem.query.filter_by(food_item_id=item.id).delete()
    FavouriteMealItem.query.filter_by(food_item_id=item.id).delete()
    name = item.name
    db.session.delete(item)  # order history keeps its name/price snapshots
    db.session.commit()
    flash(f"{name} deleted. Past orders keep their saved details.", "success")
    return redirect(url_for("admin.food_list"))


# =========================================================================== categories
@bp.route("/categories", methods=["GET", "POST"])
def categories():
    if request.method == "POST":
        f = request.form
        try:
            cat_id = f.get("id", type=int)
            cat = db.session.get(FoodCategory, cat_id) if cat_id else FoodCategory()
            if cat is None:
                abort(404)
            cat.name = clean_str(f.get("name"), "Name", max_len=60, min_len=2)
            if not cat_id:
                cat.slug = slugify(cat.name)
                if FoodCategory.query.filter_by(slug=cat.slug).first():
                    raise ValidationError("A category with that name already exists.")
                db.session.add(cat)
            cat.description = clean_str(f.get("description"), "Description", required=False, max_len=255)
            cat.icon = clean_str(f.get("icon") or "fa-utensils", "Icon", max_len=40)
            cat.sort_order = parse_int(f.get("sort_order"), "Sort order", 0, 999, required=False, default=0)
            cat.is_active = checkbox(f, "is_active")
            cat.show_in_builder = checkbox(f, "show_in_builder")
            db.session.commit()
            flash("Category saved.", "success")
        except ValidationError as e:
            db.session.rollback()
            flash(str(e), "danger")
        except Exception:
            db.session.rollback()
            flash("Could not save category (duplicate name?).", "danger")
        return redirect(url_for("admin.categories"))
    cats = FoodCategory.query.order_by(FoodCategory.sort_order).all()
    return render_template("admin/categories.html", categories=cats)


@bp.route("/categories/<int:cat_id>/delete", methods=["POST"])
def category_delete(cat_id):
    cat = db.session.get(FoodCategory, cat_id) or abort(404)
    if cat.items:
        flash("Only empty categories can be deleted. Move or delete its items first.", "danger")
    else:
        db.session.delete(cat)
        db.session.commit()
        flash("Category deleted.", "success")
    return redirect(url_for("admin.categories"))


# =========================================================================== packages
@bp.route("/packages")
def packages():
    return render_template("admin/packages.html",
                           packages=MealPackage.query.order_by(MealPackage.sort_order).all())


@bp.route("/packages/new", methods=["GET", "POST"])
@bp.route("/packages/<int:pkg_id>/edit", methods=["GET", "POST"])
def package_form(pkg_id=None):
    pkg = db.session.get(MealPackage, pkg_id) if pkg_id else None
    if pkg_id and pkg is None:
        abort(404)
    if request.method == "POST":
        f = request.form
        target = pkg or MealPackage()
        try:
            target.name = clean_str(f.get("name"), "Name", max_len=80, min_len=2)
            if pkg is None:
                target.slug = slugify(target.name)
                if MealPackage.query.filter_by(slug=target.slug).first():
                    raise ValidationError("A package with that name already exists.")
            target.tagline = clean_str(f.get("tagline"), "Tagline", required=False, max_len=120)
            target.description = clean_str(f.get("description"), "Description", required=False, max_len=500)
            target.price = parse_money(f.get("price"), "Price", max_value=Decimal("10000"))
            target.is_customizable = checkbox(f, "is_customizable")
            target.is_active = checkbox(f, "is_active")
            target.sort_order = parse_int(f.get("sort_order"), "Sort order", 0, 999, required=False, default=0)
            rows = {}
            for fid, qty in zip(f.getlist("item_id"), f.getlist("item_qty")):
                if not fid or not qty:
                    continue
                fi = db.session.get(FoodItem, parse_int(fid, "Item", min_value=1))
                if fi is None:
                    raise ValidationError("Unknown food item.")
                rows[fi.id] = rows.get(fi.id, 0) + parse_int(qty, f"Quantity of {fi.name}", 1, 20)
            if not rows:
                raise ValidationError("A package needs at least one item.")
            for pi in list(target.items):
                if pi.food_item_id not in rows:
                    target.items.remove(pi)
                else:
                    pi.quantity = rows.pop(pi.food_item_id)
            for fid, qty in rows.items():
                target.items.append(MealPackageItem(food_item_id=fid, quantity=qty))
            img = save_image(request.files.get("image"), "packages")
            if img:
                target.image = img
            if pkg is None:
                db.session.add(target)
            db.session.commit()
            flash(f"{target.name} saved.", "success")
            if target.price > target.component_value:
                flash(f"Warning: {target.name} costs {fmt_inr(target.price - target.component_value)} more than "
                      f"buying its items separately ({fmt_inr(target.component_value)}).", "warning")
            if target.price < target.variable_cost:
                flash(f"Warning: {target.name} sells below its food cost of {fmt_inr(target.variable_cost)}.",
                      "warning")
            return redirect(url_for("admin.packages"))
        except ValidationError as e:
            db.session.rollback()
            flash(str(e), "danger")
        except Exception:
            db.session.rollback()
            flash("Could not save package (duplicate name?).", "danger")
        pkg = db.session.get(MealPackage, pkg_id) if pkg_id else None
    return render_template("admin/package_form.html", pkg=pkg,
                           food_items=FoodItem.query.order_by(FoodItem.name).all())


# =========================================================================== daily specials
@bp.route("/specials")
def specials():
    rows = DailySpecial.query.order_by(DailySpecial.special_date.is_(None).desc(), DailySpecial.day_of_week,
                                       DailySpecial.special_date).all()
    return render_template("admin/specials.html", specials=rows)


@bp.route("/specials/new", methods=["GET", "POST"])
@bp.route("/specials/<int:sp_id>/edit", methods=["GET", "POST"])
def special_form(sp_id=None):
    sp = db.session.get(DailySpecial, sp_id) if sp_id else None
    if sp_id and sp is None:
        abort(404)
    if request.method == "POST":
        f = request.form
        target = sp or DailySpecial()
        try:
            target.name = clean_str(f.get("name"), "Name", max_len=100, min_len=2)
            target.description = clean_str(f.get("description"), "Description", required=False, max_len=500)
            target.price = parse_money(f.get("price"), "Price", max_value=Decimal("5000"))
            target.variable_cost = parse_money(f.get("variable_cost") or "0", "Estimated cost per plate")
            target.prep_time_minutes = parse_int(f.get("prep_time_minutes"), "Prep time", 0, 240)
            target.is_veg = checkbox(f, "is_veg")
            target.is_available = checkbox(f, "is_available")
            if f.get("schedule") == "date":
                d = parse_date(f.get("special_date"), "Date")
                if d < today_ist() and (sp is None or sp.special_date != d):
                    raise ValidationError("Scheduled date cannot be in the past.")
                target.special_date, target.day_of_week = d, None
            else:
                target.day_of_week = parse_int(f.get("day_of_week"), "Day of week", 0, 6)
                target.special_date = None
            img = save_image(request.files.get("image"), "specials")
            if img:
                target.image = img
            if sp is None:
                db.session.add(target)
            db.session.commit()
            flash(f"{target.name} saved.", "success")
            return redirect(url_for("admin.specials"))
        except ValidationError as e:
            db.session.rollback()
            flash(str(e), "danger")
            sp = db.session.get(DailySpecial, sp_id) if sp_id else None
    return render_template("admin/special_form.html", sp=sp)


@bp.route("/specials/<int:sp_id>/toggle", methods=["POST"])
def special_toggle(sp_id):
    sp = db.session.get(DailySpecial, sp_id) or abort(404)
    sp.is_available = not sp.is_available
    db.session.commit()
    flash(f"{sp.name} is now {'available' if sp.is_available else 'unavailable'}.", "success")
    return redirect(url_for("admin.specials"))


@bp.route("/specials/<int:sp_id>/delete", methods=["POST"])
def special_delete(sp_id):
    sp = db.session.get(DailySpecial, sp_id) or abort(404)
    CartItem.query.filter_by(special_id=sp.id).delete()
    db.session.delete(sp)
    db.session.commit()
    flash("Special deleted.", "success")
    return redirect(url_for("admin.specials"))


# =========================================================================== orders
@bp.route("/orders")
def orders():
    q = Order.query
    a = request.args
    term = (a.get("q") or "").strip()
    if term:
        t = f"%{term}%"
        q = q.filter(or_(Order.order_number.ilike(t), Order.customer_name.ilike(t), Order.phone.ilike(t)))
    if a.get("status"):
        q = q.filter(Order.status == a["status"])
    if a.get("payment"):
        q = q.filter(Order.payment_status == a["payment"])
    if a.get("type") == "subscription":
        q = q.filter(Order.is_subscription.is_(True))
    elif a.get("type") in ("delivery", "takeaway"):
        q = q.filter(Order.fulfilment_type == a["type"])
    try:
        if a.get("date_from"):
            q = q.filter(Order.created_at >= datetime.combine(parse_date(a["date_from"], "From"), datetime.min.time()))
        if a.get("date_to"):
            q = q.filter(Order.created_at < datetime.combine(parse_date(a["date_to"], "To") + timedelta(days=1),
                                                             datetime.min.time()))
    except ValidationError as e:
        flash(str(e), "warning")
    page = max(request.args.get("page", 1, type=int), 1)
    pagination = q.order_by(Order.created_at.desc()).paginate(page=page, per_page=25, error_out=False)
    return render_template("admin/orders.html", pagination=pagination, args=a, statuses=Order.STATUS_LABELS,
                           payment_statuses=Order.PAYMENT_STATUS_LABELS)


@bp.route("/orders/<int:order_id>")
def order_detail(order_id):
    order = db.session.get(Order, order_id) or abort(404)
    return render_template("admin/order_detail.html", order=order,
                           next_statuses=[s for s in ordering.allowed_next(order, "admin") if s != "cancelled"])


@bp.route("/orders/<int:order_id>/status", methods=["POST"])
def order_status(order_id):
    order = db.session.get(Order, order_id) or abort(404)
    try:
        ordering.change_status(order, request.form.get("status"), current_user, request.form.get("note") or None)
        db.session.commit()
        flash(f"{order.order_number} → {order.status_label}", "success")
    except ValidationError as e:
        db.session.rollback()
        flash(str(e), "danger")
    return redirect(url_for("admin.order_detail", order_id=order.id))


@bp.route("/orders/<int:order_id>/cancel", methods=["POST"])
def order_cancel(order_id):
    order = db.session.get(Order, order_id) or abort(404)
    try:
        ordering.cancel_order(order, current_user, request.form.get("reason"))
        db.session.commit()
        flash(f"{order.order_number} cancelled.", "success")
    except ValidationError as e:
        db.session.rollback()
        flash(str(e), "danger")
    return redirect(url_for("admin.order_detail", order_id=order.id))


@bp.route("/orders/<int:order_id>/assign", methods=["POST"])
def order_assign(order_id):
    order = db.session.get(Order, order_id) or abort(404)
    try:
        ordering.assign_rider(order, request.form.get("rider_name"), request.form.get("rider_phone"), current_user)
        db.session.commit()
        flash("Delivery person assigned.", "success")
    except ValidationError as e:
        db.session.rollback()
        flash(str(e), "danger")
    return redirect(url_for("admin.order_detail", order_id=order.id))


# =========================================================================== customers
@bp.route("/customers")
def customers():
    term = (request.args.get("q") or "").strip()
    q = User.query.filter_by(role="customer")
    if term:
        t = f"%{term}%"
        q = q.filter(or_(User.name.ilike(t), User.email.ilike(t), User.phone.ilike(t)))
    rows = []
    for u in q.order_by(User.created_at.desc()).all():
        valid = [o for o in u.orders if o.status != "cancelled" and o.payment_status not in analytics.UNPAID]
        spent = sum((o.total for o in valid), ZERO) + sum(
            (s.price_paid for s in u.subscriptions if s.status != "cancelled" and s.payment_status
             not in analytics.UNPAID), ZERO)
        rows.append({"user": u, "orders": len(valid), "spent": spent,
                     "active_subs": sum(1 for s in u.subscriptions if s.status == "active"),
                     "last_order": u.orders[0].created_at if u.orders else None})
    return render_template("admin/customers.html", rows=rows, term=term)


@bp.route("/customers/<int:user_id>")
def customer_detail(user_id):
    u = db.session.get(User, user_id)
    if u is None or u.role != "customer":
        abort(404)
    valid = [o for o in u.orders if o.status != "cancelled" and o.payment_status not in analytics.UNPAID]
    spent = sum((o.total for o in valid), ZERO)
    return render_template("admin/customer_detail.html", u=u, spent=spent, order_count=len(valid))


@bp.route("/customers/<int:user_id>/toggle", methods=["POST"])
def customer_toggle(user_id):
    u = db.session.get(User, user_id)
    if u is None or u.role != "customer":
        abort(404)
    u.active = not u.active
    db.session.commit()
    flash(f"{u.name} {'activated' if u.active else 'deactivated'}.", "success")
    return redirect(url_for("admin.customer_detail", user_id=u.id))


@bp.route("/customers/<int:user_id>/wallet", methods=["POST"])
def customer_wallet(user_id):
    u = db.session.get(User, user_id)
    if u is None or u.role != "customer":
        abort(404)
    try:
        amount = parse_money(request.form.get("amount"), "Amount", min_value=Decimal("1"), max_value=Decimal("5000"))
        note = clean_str(request.form.get("note"), "Note", max_len=200, min_len=3)
        ordering.wallet_txn(u, amount, "credit", f"Admin credit: {note} (demo credits)")
        db.session.commit()
        flash(f"₹{amount} demo credits added to {u.name}'s wallet.", "success")
    except ValidationError as e:
        db.session.rollback()
        flash(str(e), "danger")
    return redirect(url_for("admin.customer_detail", user_id=u.id))


# =========================================================================== inventory
@bp.route("/inventory")
def inventory_list():
    items = InventoryItem.query.order_by(InventoryItem.name).all()
    recent = StockMovement.query.order_by(StockMovement.created_at.desc()).limit(15).all()
    total_value = sum((i.stock_value for i in items), ZERO)
    return render_template("admin/inventory.html", items=items, recent=recent, total_value=total_value,
                           low=[i for i in items if i.is_low])


@bp.route("/inventory/save", methods=["POST"])
def inventory_save():
    f = request.form
    try:
        item_id = f.get("id", type=int)
        item = db.session.get(InventoryItem, item_id) if item_id else InventoryItem(quantity=Decimal("0"))
        if item is None:
            abort(404)
        item.name = clean_str(f.get("name"), "Ingredient name", max_len=80, min_len=2)
        unit = f.get("unit")
        if unit not in InventoryItem.UNITS:
            raise ValidationError("Choose a valid unit.")
        item.unit = unit
        item.min_level = parse_decimal(f.get("min_level"), "Minimum stock level")
        item.purchase_price = parse_money(f.get("purchase_price"), "Purchase price")
        item.supplier = clean_str(f.get("supplier"), "Supplier", required=False, max_len=120)
        if not item_id:
            dup = InventoryItem.query.filter(func.lower(InventoryItem.name) == item.name.lower()).first()
            if dup:
                raise ValidationError("An ingredient with that name already exists.")
            db.session.add(item)
            db.session.flush()
            opening = parse_decimal(f.get("opening_qty") or "0", "Opening quantity")
            if opening > 0:
                inventory.purchase_stock(item, opening, item.purchase_price, item.supplier, "Opening stock",
                                         current_user)
        db.session.commit()
        flash(f"{item.name} saved.", "success")
    except ValidationError as e:
        db.session.rollback()
        flash(str(e), "danger")
    return redirect(url_for("admin.inventory_list"))


@bp.route("/inventory/<int:item_id>/movement", methods=["POST"])
def inventory_movement(item_id):
    item = db.session.get(InventoryItem, item_id) or abort(404)
    f = request.form
    action = f.get("action")
    try:
        note = clean_str(f.get("note"), "Note", required=False, max_len=255)
        if action == "purchase":
            qty = parse_decimal(f.get("quantity"), "Quantity", allow_zero=False)
            price = parse_money(f.get("unit_price") or item.purchase_price, "Unit price")
            inventory.purchase_stock(item, qty, price, clean_str(f.get("supplier"), "Supplier", required=False,
                                                                 max_len=120), note, current_user)
            msg = f"Added {qty} {item.unit} of {item.name}."
        elif action in ("wastage", "adjustment", "consumption"):
            qty = parse_decimal(f.get("quantity"), "Quantity", allow_zero=False)
            inventory.reduce_stock(item, qty, action, note, current_user)
            msg = f"Reduced {item.name} by {qty} {item.unit}."
        elif action == "count":
            counted = parse_decimal(f.get("quantity"), "Counted quantity")
            inventory.set_counted_stock(item, counted, note, current_user)
            msg = f"{item.name} stock set to {counted} {item.unit}."
        else:
            raise ValidationError("Unknown stock action.")
        db.session.commit()
        flash(msg, "success")
    except ValidationError as e:
        db.session.rollback()
        flash(str(e), "danger")
    return _back(url_for("admin.inventory_list"))


@bp.route("/inventory/<int:item_id>")
def inventory_detail(item_id):
    item = db.session.get(InventoryItem, item_id) or abort(404)
    used_in = RecipeIngredient.query.filter_by(inventory_item_id=item.id).all()
    return render_template("admin/inventory_detail.html", item=item, movements=item.movements[:200], used_in=used_in)


@bp.route("/inventory/movements")
def inventory_movements():
    q = StockMovement.query
    if request.args.get("type"):
        q = q.filter_by(movement_type=request.args["type"])
    page = max(request.args.get("page", 1, type=int), 1)
    pagination = q.order_by(StockMovement.created_at.desc()).paginate(page=page, per_page=40, error_out=False)
    return render_template("admin/movements.html", pagination=pagination, types=StockMovement.TYPES,
                           current=request.args.get("type"))


# =========================================================================== costing & finance
@bp.route("/costing")
def costing():
    return render_template("admin/costing.html", rows=analytics.item_margins(),
                           packages=MealPackage.query.order_by(MealPackage.sort_order).all(),
                           specials=DailySpecial.query.all())


@bp.route("/finance")
def finance():
    start, end, preset = _period(request.args)
    summary = analytics.finance_summary(start, end)
    return render_template("admin/finance.html", s=summary, preset=preset, labels=Expense.LABELS)


@bp.route("/expenses", methods=["GET", "POST"])
def expenses():
    if request.method == "POST":
        f = request.form
        try:
            cat = f.get("category")
            if cat not in Expense.CATEGORIES:
                raise ValidationError("Choose a valid category.")
            mode = f.get("payment_mode") or "cash"
            if mode not in ("cash", "bank", "upi", "card"):
                raise ValidationError("Choose a valid payment mode.")
            d = parse_date(f.get("expense_date"), "Date")
            if d > today_ist():
                raise ValidationError("Expense date cannot be in the future.")
            db.session.add(Expense(category=cat, amount=parse_money(f.get("amount"), "Amount",
                                                                     min_value=Decimal("0.01")),
                                   expense_date=d, description=clean_str(f.get("description"), "Description",
                                                                         required=False, max_len=255),
                                   payment_mode=mode, created_by_id=current_user.id))
            db.session.commit()
            flash("Expense recorded.", "success")
        except ValidationError as e:
            db.session.rollback()
            flash(str(e), "danger")
        return redirect(url_for("admin.expenses", **request.args))
    start, end, preset = _period(request.args)
    rows = (Expense.query.filter(Expense.expense_date >= start, Expense.expense_date <= end)
            .order_by(Expense.expense_date.desc()).all())
    by_cat = {}
    for r in rows:
        by_cat[r.category_label] = by_cat.get(r.category_label, ZERO) + r.amount
    return render_template("admin/expenses.html", rows=rows, by_cat=by_cat, total=sum((r.amount for r in rows), ZERO),
                           preset=preset, start=start, end=end, categories=Expense.LABELS)


@bp.route("/expenses/<int:exp_id>/delete", methods=["POST"])
def expense_delete(exp_id):
    e = db.session.get(Expense, exp_id) or abort(404)
    db.session.delete(e)
    db.session.commit()
    flash("Expense deleted.", "success")
    return _back(url_for("admin.expenses"))


# =========================================================================== coupons
@bp.route("/coupons", methods=["GET", "POST"])
def coupons():
    if request.method == "POST":
        f = request.form
        try:
            cid = f.get("id", type=int)
            c = db.session.get(Coupon, cid) if cid else Coupon()
            if c is None:
                abort(404)
            code = clean_str(f.get("code"), "Code", max_len=30, min_len=3).upper()
            if not code.replace("-", "").isalnum():
                raise ValidationError("Code may contain only letters, numbers and dashes.")
            dup = Coupon.query.filter(Coupon.code == code, Coupon.id != (cid or 0)).first()
            if dup:
                raise ValidationError("That coupon code already exists.")
            c.code = code
            c.description = clean_str(f.get("description"), "Description", required=False, max_len=255)
            c.discount_type = f.get("discount_type")
            if c.discount_type not in ("percent", "fixed"):
                raise ValidationError("Choose a discount type.")
            c.value = parse_money(f.get("value"), "Value", min_value=Decimal("0.01"))
            if c.discount_type == "percent" and c.value > 100:
                raise ValidationError("Percentage cannot exceed 100.")
            c.min_order_value = parse_money(f.get("min_order_value") or "0", "Minimum order value")
            c.max_discount = parse_money(f.get("max_discount"), "Maximum discount", required=False)
            c.valid_from = parse_date(f.get("valid_from"), "Valid from", required=False)
            c.expires_at = parse_date(f.get("expires_at"), "Expiry date", required=False)
            if c.valid_from and c.expires_at and c.expires_at < c.valid_from:
                raise ValidationError("Expiry must be after the start date.")
            c.max_uses = parse_int(f.get("max_uses"), "Maximum uses", 1, 1000000, required=False)
            c.per_user_limit = parse_int(f.get("per_user_limit") or "1", "Per-customer limit", 1, 1000)
            c.new_customers_only = checkbox(f, "new_customers_only")
            c.applies_to = f.get("applies_to") or "orders"
            if c.applies_to not in ("orders", "subscriptions", "all"):
                raise ValidationError("Invalid 'applies to'.")
            c.is_active = checkbox(f, "is_active")
            if not cid:
                db.session.add(c)
            db.session.commit()
            flash(f"Coupon {c.code} saved.", "success")
        except ValidationError as e:
            db.session.rollback()
            flash(str(e), "danger")
        return redirect(url_for("admin.coupons"))
    edit = db.session.get(Coupon, request.args.get("edit", type=int)) if request.args.get("edit") else None
    return render_template("admin/coupons.html", coupons=Coupon.query.order_by(Coupon.created_at.desc()).all(),
                           edit=edit)


@bp.route("/coupons/<int:cid>/toggle", methods=["POST"])
def coupon_toggle(cid):
    c = db.session.get(Coupon, cid) or abort(404)
    c.is_active = not c.is_active
    db.session.commit()
    flash(f"Coupon {c.code} {'activated' if c.is_active else 'deactivated'}.", "success")
    return redirect(url_for("admin.coupons"))


# =========================================================================== subscriptions
@bp.route("/subscriptions")
def subscriptions_list():
    q = Subscription.query
    status = request.args.get("status")
    if status:
        q = q.filter_by(status=status)
    rows = q.order_by(Subscription.created_at.desc()).all()
    for s in rows:
        subs.refresh_status(s)
    db.session.commit()
    plans = SubscriptionPlan.query.order_by(SubscriptionPlan.sort_order).all()
    today = today_ist()
    from models import SubscriptionMeal
    todays_meals = SubscriptionMeal.query.filter_by(meal_date=today).all()
    return render_template("admin/subscriptions.html", rows=rows, plans=plans, status=status,
                           packages=MealPackage.query.filter_by(is_active=True).all(), todays_meals=todays_meals)


@bp.route("/subscriptions/plans", methods=["POST"])
def plan_save():
    f = request.form
    try:
        pid = f.get("id", type=int)
        p = db.session.get(SubscriptionPlan, pid) if pid else SubscriptionPlan()
        if p is None:
            abort(404)
        p.name = clean_str(f.get("name"), "Plan name", max_len=80, min_len=3)
        p.description = clean_str(f.get("description"), "Description", required=False, max_len=500)
        p.duration_days = parse_int(f.get("duration_days"), "Duration (days)", 1, 366)
        p.meals_per_day = parse_int(f.get("meals_per_day"), "Meals per day", 1, 2)
        p.price = parse_money(f.get("price"), "Price", max_value=Decimal("100000"))
        pkg_id = f.get("default_package_id", type=int)
        pkg = db.session.get(MealPackage, pkg_id) if pkg_id else None
        if pkg is None:
            # The default package also caps which meals subscribers may pick, so it is required.
            raise ValidationError("Choose the plan's default meal package.")
        p.default_package = pkg
        p.is_active = checkbox(f, "is_active")
        p.sort_order = parse_int(f.get("sort_order"), "Sort order", 0, 999, required=False, default=0)
        if not pid:
            db.session.add(p)
        db.session.commit()
        flash(f"Plan '{p.name}' saved. Existing subscriptions keep the price they paid.", "success")
        if p.per_meal < pkg.variable_cost:
            flash(f"Warning: {p.name} earns {fmt_inr(p.per_meal)} per meal, below the "
                  f"{fmt_inr(pkg.variable_cost)} food cost of {pkg.name}. Every meal will lose money.", "warning")
    except ValidationError as e:
        db.session.rollback()
        flash(str(e), "danger")
    except Exception:
        db.session.rollback()
        flash("Could not save plan (duplicate name?).", "danger")
    return redirect(url_for("admin.subscriptions_list"))


@bp.route("/subscriptions/<int:sub_id>")
def subscription_detail(sub_id):
    sub = db.session.get(Subscription, sub_id) or abort(404)
    return render_template("admin/subscription_detail.html", sub=sub)


@bp.route("/subscriptions/<int:sub_id>/<action>", methods=["POST"])
def subscription_action(sub_id, action):
    sub = db.session.get(Subscription, sub_id) or abort(404)
    try:
        if action == "pause":
            subs.pause(sub)
        elif action == "resume":
            subs.resume(sub)
        elif action == "cancel":
            subs.cancel_subscription(sub, current_user)
        elif action == "mark-paid":
            if sub.payment_status != "pending":
                raise ValidationError("Only pending cash payments can be marked as collected.")
            sub.payment_status = "paid"
            for p in sub.payments:
                if p.status == "pending":
                    p.status = "paid"
                    p.note = "Cash collected (recorded by admin)"
        else:
            abort(404)
        db.session.commit()
        flash(f"Subscription #{sub.id}: {action.replace('-', ' ')} done.", "success")
    except ValidationError as e:
        db.session.rollback()
        flash(str(e), "danger")
    return _back(url_for("admin.subscriptions_list"))


@bp.route("/subscriptions/generate", methods=["POST"])
def subscription_generate():
    day = today_ist() + timedelta(days=1) if request.form.get("day") == "tomorrow" else today_ist()
    try:
        n = subs.generate_orders_for_date(day, current_user)
        db.session.commit()
        flash(f"{n} subscription order(s) generated for {day:%d %b}." if n else
              "Nothing new to generate - meals already have orders or none are scheduled.", "success" if n else "info")
    except ValidationError as e:
        db.session.rollback()
        flash(str(e), "danger")
    return redirect(url_for("admin.subscriptions_list"))


# =========================================================================== delivery zones
@bp.route("/zones", methods=["GET", "POST"])
def zones():
    if request.method == "POST":
        f = request.form
        try:
            zid = f.get("id", type=int)
            z = db.session.get(DeliveryZone, zid) if zid else DeliveryZone()
            if z is None:
                abort(404)
            z.name = clean_str(f.get("name"), "Zone name", max_len=80, min_len=2)
            pins = [clean_pincode(p.strip()) for p in (f.get("pincodes") or "").replace("\n", ",").split(",")
                    if p.strip()]
            if not pins:
                raise ValidationError("Enter at least one pincode.")
            for other in DeliveryZone.query.filter(DeliveryZone.id != (zid or 0)).all():
                clash = set(pins) & set(other.pincode_list)
                if clash:
                    raise ValidationError(f"Pincode {', '.join(sorted(clash))} already belongs to {other.name}.")
            z.pincodes = ",".join(dict.fromkeys(pins))
            z.delivery_charge = parse_money(f.get("delivery_charge"), "Delivery charge", max_value=Decimal("500"))
            z.free_delivery_above = parse_money(f.get("free_delivery_above"), "Free delivery above", required=False)
            z.estimated_minutes = parse_int(f.get("estimated_minutes"), "Estimated minutes", 5, 240)
            z.is_active = checkbox(f, "is_active")
            if not zid:
                db.session.add(z)
            db.session.commit()
            flash(f"Zone '{z.name}' saved.", "success")
        except ValidationError as e:
            db.session.rollback()
            flash(str(e), "danger")
        except Exception:
            db.session.rollback()
            flash("Could not save zone (duplicate name?).", "danger")
        return redirect(url_for("admin.zones"))
    from models import DeliveryAssignment
    active_deliveries = Order.query.filter(Order.status.in_(("ready", "out_for_delivery")),
                                           Order.fulfilment_type == "delivery").all()
    return render_template("admin/zones.html", zones=DeliveryZone.query.order_by(DeliveryZone.name).all(),
                           active_deliveries=active_deliveries)


# =========================================================================== reviews
@bp.route("/reviews", methods=["GET", "POST"])
def reviews():
    if request.method == "POST":
        r = db.session.get(Review, request.form.get("id", type=int)) or abort(404)
        try:
            r.admin_reply = clean_str(request.form.get("reply"), "Reply", max_len=1000, min_len=2)
            db.session.commit()
            flash("Reply saved.", "success")
        except ValidationError as e:
            db.session.rollback()
            flash(str(e), "danger")
        return redirect(url_for("admin.reviews"))
    rows = Review.query.order_by(Review.created_at.desc()).all()
    avg = (sum(r.rating for r in rows) / len(rows)) if rows else 0
    return render_template("admin/reviews.html", rows=rows, avg=avg)


# =========================================================================== reports
@bp.route("/reports")
def reports():
    start, end, preset = _period(request.args)
    kind = request.args.get("kind", "sales")
    if kind not in analytics.REPORT_KINDS:
        kind = "sales"
    title, headers, rows = analytics.report(kind, start, end)
    return render_template("admin/reports.html", kinds=analytics.REPORT_KINDS, kind=kind, title=title,
                           headers=headers, rows=rows[:500], total_rows=len(rows), preset=preset, start=start, end=end)


def _csv_cell(v):
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v  # neutralise spreadsheet formula injection
    return v


@bp.route("/reports/export")
def report_export():
    start, end, _ = _period(request.args)
    kind = request.args.get("kind", "sales")
    if kind not in analytics.REPORT_KINDS:
        abort(404)
    title, headers, rows = analytics.report(kind, start, end)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(headers)
    for r in rows:
        w.writerow([_csv_cell(v) for v in r])
    filename = f"{kind}_{start.isoformat()}_{end.isoformat()}.csv"
    return Response("\ufeff" + buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})
