"""Business analytics - every number here is computed from stored data.

Definitions (also shown in the admin UI)
-----------------------------------------
* **Order revenue** = ``Order.total`` (after discount, incl. delivery charge) of orders that are not
  cancelled and not stuck awaiting/failed payment. Subscription-generated orders have total 0.
* **Subscription revenue (earned)** = the plan price spread evenly over its meals and recognised when each
  meal is sent to the kitchen (the same day its food cost is recorded). Cancelled plans keep the revenue for
  meals already served; the rest was refunded.
* **Subscription sales (booked)** = ``Subscription.price_paid`` on the purchase date - shown for reference;
  the not-yet-served part is **unearned revenue** (a liability: meals still owed).
* **Revenue** = order revenue + subscription revenue earned.
* **Variable cost** = sum of the cost snapshot stored on each order line (ingredients from recipes at
  purchase price + packaging + prep estimate) for revenue-counting orders, including subscription meals.
* **Gross margin** = Revenue - Variable cost.
* **Operating profit** = Gross margin - operating expenses (rent, salary, utilities, marketing ...).
* **Cash flow** = real cash in (cash collected on COD orders/subscriptions) - cash out (expenses paid + stock
  purchases). Simulated demo payments and wallet credits are NOT cash and are listed separately.
"""
from collections import OrderedDict, defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import and_, func, or_

from extensions import db
from models import (ZERO, Expense, FoodItem, InventoryItem, Order, OrderItem, Payment, StockMovement, Subscription,
                    SubscriptionMeal, User)
from utils import today_ist

UNPAID = ("awaiting_payment", "failed", "void")
OPEN_STATUSES = ("placed", "accepted", "preparing", "ready", "out_for_delivery")


def revenue_orders():
    return Order.query.filter(Order.status != "cancelled", Order.payment_status.notin_(UNPAID))


def sales_subscriptions():
    """Subscriptions sold and paid/payable (cancelled ones included - their refund is handled separately)."""
    return Subscription.query.filter(Subscription.payment_status.notin_(UNPAID))


def _dt_range(start, end):
    return datetime.combine(start, datetime.min.time()), datetime.combine(end + timedelta(days=1),
                                                                          datetime.min.time())


SERVED_MEAL = ("ordered", "delivered")


def _share(price, total_meals, k):
    return (price * k / total_meals).quantize(Decimal("0.01")) if total_meals else ZERO


def subscription_earned_events():
    """[(date, amount, sub_id)] - one event per subscription meal sent to the kitchen.

    The k-th meal earns share(k) - share(k-1), so a plan's meal shares add up to its price exactly.
    """
    # Dated by the meal's kitchen order (same day its food cost is booked); meals marked served without an
    # order (e.g. recorded manually) use the meal date.
    rows = (db.session.query(Subscription.id, Subscription.price_paid, Subscription.total_meals,
                             SubscriptionMeal.meal_date, Order.created_at)
            .join(SubscriptionMeal, SubscriptionMeal.subscription_id == Subscription.id)
            .outerjoin(Order, Order.id == SubscriptionMeal.order_id)
            .filter(Subscription.payment_status.notin_(UNPAID), SubscriptionMeal.status.in_(SERVED_MEAL))
            .all())
    rows.sort(key=lambda r: (r[0], r[4].date() if r[4] else r[3], r[4] or datetime.min))
    out, served = [], defaultdict(int)
    for sid, price, n, meal_date, created in rows:
        served[sid] += 1
        k = min(served[sid], n)
        out.append((created.date() if created else meal_date, _share(price, n, k) - _share(price, n, k - 1), sid))
    return out


def subscription_earned(sub):
    """Revenue earned so far on one subscription."""
    return sum((a for _, a, sid in subscription_earned_events() if sid == sub.id), ZERO)


def unearned_subscription_revenue():
    """Prepaid value of meals still owed on live subscriptions (a liability, not income yet)."""
    earned = defaultdict(lambda: ZERO)
    for _, a, sid in subscription_earned_events():
        earned[sid] += a
    return sum((max(sb.price_paid - earned[sb.id], ZERO) for sb in Subscription.query.filter(
        Subscription.status.in_(("active", "paused")), Subscription.payment_status.notin_(UNPAID)).all()), ZERO)


def revenue_events(start=None, end=None):
    """[(date, amount, kind)] of order revenue and subscription revenue earned."""
    oq = db.session.query(Order.created_at, Order.total).filter(
        Order.status != "cancelled", Order.payment_status.notin_(UNPAID), Order.is_subscription.is_(False))
    if start and end:
        s, e = _dt_range(start, end)
        oq = oq.filter(Order.created_at >= s, Order.created_at < e)
    events = [(c.date(), t, "order") for c, t in oq.all()]
    events += [(d, a, "subscription") for d, a, _ in subscription_earned_events()
               if not (start and end) or start <= d <= end]
    return events


def subscription_sales(start, end):
    """Subscription prices booked (sold) in the period - cash/receivable view, not revenue."""
    s, e = _dt_range(start, end)
    return sum((sb.price_paid for sb in sales_subscriptions().filter(
        Subscription.created_at >= s, Subscription.created_at < e).all()), ZERO)


def dashboard_stats():
    today = today_ist()
    events = revenue_events()
    total_revenue = sum((a for _, a, _ in events), ZERO)
    today_revenue = sum((a for d, a, _ in events if d == today), ZERO)
    order_events = [a for _, a, k in events if k == "order"]
    s, e = _dt_range(today, today)
    stats = {
        "total_revenue": total_revenue,
        "today_revenue": today_revenue,
        "order_revenue": sum(order_events, ZERO),
        "subscription_revenue": sum((a for _, a, k in events if k == "subscription"), ZERO),
        "unearned_revenue": unearned_subscription_revenue(),
        "total_orders": Order.query.count(),
        "today_orders": Order.query.filter(Order.created_at >= s, Order.created_at < e).count(),
        "pending_orders": Order.query.filter(Order.status.in_(OPEN_STATUSES)).count(),
        "completed_orders": Order.query.filter_by(status="delivered").count(),
        "cancelled_orders": Order.query.filter_by(status="cancelled").count(),
        "total_customers": User.query.filter_by(role="customer").count(),
        "active_subscriptions": Subscription.query.filter_by(status="active").count(),
        "avg_order_value": (sum(order_events, ZERO) / len(order_events)).quantize(Decimal("0.01"))
        if order_events else ZERO,
        "awaiting_payment": Order.query.filter(Order.status == "placed",
                                               Order.payment_status == "awaiting_payment").count(),
    }
    stats["popular_items"] = popular_items(5)
    return stats


def daily_revenue(days=14):
    today = today_ist()
    start = today - timedelta(days=days - 1)
    buckets = OrderedDict(((start + timedelta(days=i)), ZERO) for i in range(days))
    for d, a, _ in revenue_events(start, today):
        if d in buckets:
            buckets[d] += a
    return [d.strftime("%d %b") for d in buckets], [float(v) for v in buckets.values()]


def weekly_revenue(weeks=12):
    today = today_ist()
    this_monday = today - timedelta(days=today.weekday())
    start = this_monday - timedelta(weeks=weeks - 1)
    buckets = OrderedDict(((start + timedelta(weeks=i)), ZERO) for i in range(weeks))
    for d, a, _ in revenue_events(start, today):
        monday = d - timedelta(days=d.weekday())
        if monday in buckets:
            buckets[monday] += a
    return [f"Wk {d:%d %b}" for d in buckets], [float(v) for v in buckets.values()]


def _month_starts(months):
    today = today_ist()
    y, m = today.year, today.month
    out = []
    for _ in range(months):
        out.insert(0, date(y, m, 1))
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return out


def monthly_revenue(months=12):
    starts = _month_starts(months)
    buckets = OrderedDict((s, ZERO) for s in starts)
    for d, a, _ in revenue_events(starts[0], today_ist()):
        key = date(d.year, d.month, 1)
        if key in buckets:
            buckets[key] += a
    return [d.strftime("%b %Y") for d in buckets], [float(v) for v in buckets.values()]


def orders_by_status():
    rows = dict(db.session.query(Order.status, func.count(Order.id)).group_by(Order.status).all())
    labels = [Order.STATUS_LABELS[s] for s in Order.STATUSES]
    return labels, [rows.get(s, 0) for s in Order.STATUSES]


def popular_items(limit=8):
    rows = (db.session.query(OrderItem.name, func.sum(OrderItem.quantity).label("qty"),
                             func.sum(OrderItem.line_total).label("sales"))
            .join(Order).filter(Order.status != "cancelled", Order.payment_status.notin_(UNPAID))
            .group_by(OrderItem.name).order_by(func.sum(OrderItem.quantity).desc()).limit(limit).all())
    return [{"name": n, "quantity": int(q or 0), "sales": s or ZERO} for n, q, s in rows]


def customer_growth(months=6):
    starts = _month_starts(months)
    before = User.query.filter(User.role == "customer",
                               User.created_at < datetime.combine(starts[0], datetime.min.time())).count()
    new = OrderedDict((s, 0) for s in starts)
    for (created,) in db.session.query(User.created_at).filter(
            User.role == "customer", User.created_at >= datetime.combine(starts[0], datetime.min.time())).all():
        key = date(created.year, created.month, 1)
        if key in new:
            new[key] += 1
    cumulative, running = [], before
    for v in new.values():
        running += v
        cumulative.append(running)
    return [d.strftime("%b %Y") for d in new], list(new.values()), cumulative


def revenue_by_category():
    """Gross line sales (before order-level discount) per menu category snapshot."""
    rows = (db.session.query(OrderItem.category_name, func.sum(OrderItem.line_total))
            .join(Order).filter(Order.status != "cancelled", Order.payment_status.notin_(UNPAID),
                                Order.is_subscription.is_(False))
            .group_by(OrderItem.category_name).all())
    rows = sorted(rows, key=lambda r: -(r[1] or 0))
    return [r[0] or "Other" for r in rows], [float(r[1] or 0) for r in rows]


def chart_payload():
    d_l, d_v = daily_revenue(14)
    w_l, w_v = weekly_revenue(12)
    m_l, m_v = monthly_revenue(12)
    s_l, s_v = orders_by_status()
    pop = popular_items(8)
    g_l, g_new, g_cum = customer_growth(6)
    c_l, c_v = revenue_by_category()
    return {
        "daily": {"labels": d_l, "values": d_v},
        "weekly": {"labels": w_l, "values": w_v},
        "monthly": {"labels": m_l, "values": m_v},
        "status": {"labels": s_l, "values": s_v},
        "popular": {"labels": [p["name"] for p in pop], "values": [p["quantity"] for p in pop]},
        "growth": {"labels": g_l, "new": g_new, "cumulative": g_cum},
        "category": {"labels": c_l, "values": c_v},
    }


# --------------------------------------------------------------------------- finance
def finance_summary(start, end):
    s, e = _dt_range(start, end)
    events = revenue_events(start, end)
    order_rev = sum((a for _, a, k in events if k == "order"), ZERO)
    sub_rev = sum((a for _, a, k in events if k == "subscription"), ZERO)
    revenue = order_rev + sub_rev

    var_cost = ZERO
    disc = ZERO
    for o in revenue_orders().filter(Order.created_at >= s, Order.created_at < e).all():
        disc += o.discount
        for oi in o.items:
            var_cost += oi.unit_cost * oi.quantity
    gross_margin = revenue - var_cost

    exp_rows = (db.session.query(Expense.category, func.sum(Expense.amount))
                .filter(Expense.expense_date >= start, Expense.expense_date <= end)
                .group_by(Expense.category).all())
    expenses = {c: (a or ZERO) for c, a in exp_rows}
    total_exp = sum(expenses.values(), ZERO)
    operating_profit = gross_margin - total_exp

    cash_in = sum((p.amount for p in Payment.query.filter(
        Payment.method == "cod", Payment.status == "paid", Payment.updated_at >= s, Payment.updated_at < e).all()),
        ZERO)
    demo_in = sum((p.amount for p in Payment.query.filter(
        Payment.is_demo.is_(True), Payment.status.in_(("demo_paid", "refunded")), Payment.updated_at >= s,
        Payment.updated_at < e).all()), ZERO)
    wallet_in = sum((p.amount for p in Payment.query.filter(
        Payment.method == "wallet", Payment.status.in_(("paid", "refunded")), Payment.created_at >= s,
        Payment.created_at < e).all()), ZERO)
    purchases = sum((m.total_cost or ZERO for m in StockMovement.query.filter(
        StockMovement.movement_type == "purchase", StockMovement.created_at >= s,
        StockMovement.created_at < e).all()), ZERO)
    consumed = sum(((m.total_cost or ZERO) * (1 if m.movement_type == "consumption" else -1)
                    for m in StockMovement.query.filter(
                        or_(StockMovement.movement_type == "consumption",
                            and_(StockMovement.movement_type == "return", StockMovement.order_id.isnot(None))),
                        StockMovement.created_at >= s, StockMovement.created_at < e).all()), ZERO)
    cash_out = total_exp + purchases

    return {
        "start": start, "end": end, "order_revenue": order_rev, "subscription_revenue": sub_rev,
        "subscription_sales": subscription_sales(start, end), "unearned_revenue": unearned_subscription_revenue(),
        "revenue": revenue, "discounts": disc, "variable_cost": var_cost.quantize(Decimal("0.01")),
        "gross_margin": gross_margin.quantize(Decimal("0.01")),
        "gross_margin_pct": (gross_margin / revenue * 100).quantize(Decimal("0.1")) if revenue else Decimal("0"),
        "expenses": expenses, "total_expenses": total_exp, "operating_profit": operating_profit.quantize(
            Decimal("0.01")),
        "cash_in": cash_in, "demo_payments": demo_in, "wallet_payments": wallet_in, "stock_purchases": purchases,
        "cash_out": cash_out, "net_cash_flow": cash_in - cash_out, "stock_consumed_value": consumed,
    }


def item_margins():
    rows = []
    for fi in FoodItem.query.order_by(FoodItem.category_id, FoodItem.sort_order).all():
        rows.append({"item": fi, "ingredient_cost": fi.ingredient_cost, "packaging": fi.packaging_cost,
                     "prep": fi.prep_cost, "variable_cost": fi.variable_cost, "price": fi.price,
                     "margin": fi.gross_margin, "margin_pct": fi.margin_pct, "sold": fi.times_ordered})
    return rows


# --------------------------------------------------------------------------- reports (CSV-ready)
def report(kind, start, end):
    s, e = _dt_range(start, end)
    if kind == "sales":
        days = OrderedDict()
        d = start
        while d <= end:
            days[d] = {"orders": 0, "items": 0, "subtotal": ZERO, "discount": ZERO, "delivery": ZERO,
                       "order_revenue": ZERO, "subs": ZERO, "sub_earned": ZERO}
            d += timedelta(days=1)
        for o in revenue_orders().filter(Order.created_at >= s, Order.created_at < e,
                                         Order.is_subscription.is_(False)).all():
            b = days[o.created_at.date()]
            b["orders"] += 1
            b["items"] += o.item_count
            b["subtotal"] += o.subtotal
            b["discount"] += o.discount
            b["delivery"] += o.delivery_charge
            b["order_revenue"] += o.total
        for sub in sales_subscriptions().filter(Subscription.created_at >= s, Subscription.created_at < e).all():
            days[sub.created_at.date()]["subs"] += sub.price_paid
        for d, a, _ in subscription_earned_events():
            if d in days:
                days[d]["sub_earned"] += a
        headers = ["Date", "Orders", "Items", "Gross item sales", "Discounts", "Delivery charges", "Order revenue",
                   "Subscription sales booked", "Subscription revenue earned", "Total revenue"]
        rows = [[d.isoformat(), b["orders"], b["items"], b["subtotal"], b["discount"], b["delivery"],
                 b["order_revenue"], b["subs"], b["sub_earned"], b["order_revenue"] + b["sub_earned"]]
                for d, b in days.items()]
        return "Sales report", headers, rows
    if kind == "orders":
        headers = ["Order #", "Date", "Customer", "Phone", "Type", "Status", "Items", "Subtotal", "Discount",
                   "Delivery", "Total", "Payment method", "Payment status", "Coupon"]
        rows = [[o.order_number, o.created_at.strftime("%Y-%m-%d %H:%M"), o.customer_name, o.phone,
                 o.fulfilment_type, o.status_label, o.item_count, o.subtotal, o.discount, o.delivery_charge, o.total,
                 o.payment_method_label, o.payment_status_label, o.coupon_code or ""]
                for o in Order.query.filter(Order.created_at >= s, Order.created_at < e)
                .order_by(Order.created_at).all()]
        return "Order report", headers, rows
    if kind == "customers":
        headers = ["Name", "Email", "Phone", "Joined", "Orders", "Total spent", "Active subscriptions",
                   "Wallet balance"]
        rows = []
        earned = defaultdict(lambda: ZERO)
        for _, a, sid in subscription_earned_events():
            earned[sid] += a
        for u in User.query.filter_by(role="customer").order_by(User.created_at).all():
            orders = [o for o in u.orders if o.status != "cancelled" and o.payment_status not in UNPAID]
            # A cancelled plan only counts what was kept after the pro-rata refund (the meals served).
            spent = sum((o.total for o in orders), ZERO) + sum(
                ((sb.price_paid if sb.status != "cancelled" else earned[sb.id]) for sb in u.subscriptions
                 if sb.payment_status not in UNPAID), ZERO)
            rows.append([u.name, u.email, u.phone or "", u.created_at.strftime("%Y-%m-%d"), len(orders), spent,
                         sum(1 for sb in u.subscriptions if sb.status == "active"), u.wallet_balance])
        return "Customer report", headers, rows
    if kind == "inventory":
        headers = ["Ingredient", "Unit", "In stock", "Minimum level", "Status", "Purchase price/unit", "Stock value",
                   "Supplier", "Purchased in period", "Consumed in period", "Last updated"]
        rows = []
        for i in InventoryItem.query.order_by(InventoryItem.name).all():
            mv = StockMovement.query.filter(StockMovement.inventory_item_id == i.id, StockMovement.created_at >= s,
                                            StockMovement.created_at < e).all()
            bought = sum((m.change for m in mv if m.movement_type == "purchase"), Decimal("0"))
            used = -sum((m.change for m in mv if m.movement_type == "consumption"), Decimal("0"))
            rows.append([i.name, i.unit, i.quantity, i.min_level, "LOW" if i.is_low else "OK", i.purchase_price,
                         i.stock_value, i.supplier or "", bought, used, i.updated_at.strftime("%Y-%m-%d %H:%M")])
        return "Inventory report", headers, rows
    if kind == "subscriptions":
        headers = ["ID", "Customer", "Plan", "Meals", "Start", "End", "Status", "Total meals", "Remaining",
                   "Delivered/ordered", "Skipped", "Price paid", "Payment", "Created"]
        rows = [[sb.id, sb.user.name, sb.plan_name, sb.meal_type_label, sb.start_date.isoformat(),
                 sb.end_date.isoformat(), sb.status, sb.total_meals, sb.remaining_meals, sb.consumed_meals,
                 sb.skipped_meals, sb.price_paid, sb.payment_status, sb.created_at.strftime("%Y-%m-%d")]
                for sb in Subscription.query.filter(Subscription.created_at >= s, Subscription.created_at < e)
                .order_by(Subscription.created_at).all()]
        return "Subscription report", headers, rows
    if kind == "expenses":
        headers = ["Date", "Category", "Description", "Amount", "Payment mode"]
        rows = [[x.expense_date.isoformat(), x.category_label, x.description or "", x.amount, x.payment_mode]
                for x in Expense.query.filter(Expense.expense_date >= start, Expense.expense_date <= end)
                .order_by(Expense.expense_date).all()]
        return "Expense report", headers, rows
    if kind == "stock_movements":
        headers = ["Date", "Ingredient", "Type", "Change", "Unit", "Balance after", "Unit cost", "Total cost",
                   "Order", "Note"]
        rows = [[m.created_at.strftime("%Y-%m-%d %H:%M"), m.inventory_item.name, m.movement_type, m.change,
                 m.inventory_item.unit, m.balance_after, m.unit_cost if m.unit_cost is not None else "",
                 m.total_cost if m.total_cost is not None else "", m.order.order_number if m.order else "",
                 m.note or ""]
                for m in StockMovement.query.filter(StockMovement.created_at >= s, StockMovement.created_at < e)
                .order_by(StockMovement.created_at).all()]
        return "Stock movement report", headers, rows
    raise ValueError("Unknown report")


REPORT_KINDS = OrderedDict([
    ("sales", "Sales (daily)"), ("orders", "Orders"), ("customers", "Customers"), ("inventory", "Inventory"),
    ("stock_movements", "Stock movements"), ("subscriptions", "Subscriptions"), ("expenses", "Expenses"),
])
