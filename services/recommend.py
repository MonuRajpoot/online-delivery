"""Personalised recommendations, "your usuals", reorder previews and checkout nudges.

Everything here is computed from real data - the customer's own order history, what other customers ordered
together, today's menu and live prices. Nothing is hardcoded and every suggestion is re-priced on the server;
adding a suggestion to the cart goes through the normal validated cart API.
"""
import json
from collections import Counter, defaultdict
from decimal import Decimal
from statistics import median

from extensions import db
from models import Coupon, DailySpecial, FoodItem, Order, OrderItem
from services import pricing
from utils import ValidationError, now_ist, today_ist

HISTORY_ORDERS = 40        # how many of the customer's recent orders shape their profile
POPULARITY_ORDERS = 400    # how many recent orders (all customers) feed "frequently ordered together"
HALF_LIFE_DAYS = 30        # an order from a month ago counts half as much as one from today
CORE = ("dal", "sabzi", "roti", "rice")


# =========================================================================== helpers
def _orders_for_history(user, limit=HISTORY_ORDERS):
    return (Order.query.filter(Order.user_id == user.id, Order.status != "cancelled",
                               Order.is_subscription.is_(False))
            .order_by(Order.created_at.desc()).limit(limit).all())


def _item_json(item_id, portion="Regular", qty=1):
    return json.dumps([{"kind": "item", "food_item_id": item_id, "portion": portion, "quantity": qty}])


def _rec_item(item, reason, icon, portion="Regular", day=None):
    p = item.get_portion(portion) if item.has_portions else None
    if p is None:
        portion, price = "Regular", item.price
    else:
        price = p.price
    return {"kind": "item", "id": item.id, "name": item.name, "image": item.image, "is_veg": item.is_veg,
            "category": item.category.name, "portion": portion if item.has_portions else None, "price": price,
            "reason": reason, "icon": icon, "lines": _item_json(item.id, portion)}


def _rec_special(sp, reason, icon="fa-star"):
    return {"kind": "special", "id": sp.id, "name": sp.name, "image": sp.image, "is_veg": sp.is_veg,
            "category": "Today's special", "portion": None, "price": sp.price, "reason": reason, "icon": icon,
            "lines": json.dumps([{"kind": "special", "special_id": sp.id, "quantity": 1}])}


# =========================================================================== customer profile
class Profile:
    """What a customer tends to order, weighted towards recent orders."""

    def __init__(self, user):
        self.user = user
        self.orders = _orders_for_history(user) if user is not None else []
        self.item_score = defaultdict(float)     # food_item_id -> recency-weighted count
        self.item_count = Counter()              # food_item_id -> number of orders containing it
        self.portion = defaultdict(Counter)      # food_item_id -> Counter(portion)
        self.subtotals = []
        self.veg_only = True
        now = now_ist()
        for o in self.orders:
            age = max((now - o.created_at).days, 0)
            w = 0.5 ** (age / HALF_LIFE_DAYS)
            self.subtotals.append(o.subtotal)
            seen = set()
            for oi in o.items:
                if not oi.is_veg:
                    self.veg_only = False
                ids = []
                if oi.kind == "item" and oi.food_item_id:
                    ids = [oi.food_item_id]
                    self.portion[oi.food_item_id][oi.portion_name or "Regular"] += oi.quantity
                elif oi.kind == "package":
                    ids = [c.get("food_item_id") for c in oi.component_list if c.get("food_item_id")]
                for fid in ids:
                    self.item_score[fid] += w
                    if fid not in seen:
                        self.item_count[fid] += 1
                        seen.add(fid)

    @property
    def has_history(self):
        return bool(self.orders)

    def usual_portion(self, item_id):
        c = self.portion.get(item_id)
        return c.most_common(1)[0][0] if c else "Regular"

    def typical_budget(self):
        """Median food spend of recent orders, rounded to the nearest ₹10 (needs 2+ orders)."""
        if len(self.subtotals) < 2:
            return None
        m = Decimal(median(self.subtotals[:10]))
        return int((m / 10).quantize(Decimal("1")) * 10) or None


def co_occurrence(anchor_ids, limit_orders=POPULARITY_ORDERS):
    """How often each other food item appeared in the same order as any of anchor_ids (all customers)."""
    anchor_ids = set(anchor_ids)
    if not anchor_ids:
        return Counter()
    recent = (db.session.query(Order.id).filter(Order.status != "cancelled", Order.is_subscription.is_(False))
              .order_by(Order.created_at.desc()).limit(limit_orders).subquery())
    rows = (db.session.query(OrderItem.order_id, OrderItem.food_item_id)
            .filter(OrderItem.order_id.in_(db.select(recent.c.id)), OrderItem.food_item_id.isnot(None)).all())
    baskets = defaultdict(set)
    for oid, fid in rows:
        baskets[oid].add(fid)
    counts = Counter()
    for items in baskets.values():
        if items & anchor_ids:
            for fid in items - anchor_ids:
                counts[fid] += 1
    return counts


def _orderable_items(day):
    items = FoodItem.query.filter_by(is_available=True).all()
    return {i.id: i for i in items if i.is_orderable(day) and i.category.is_active}


# =========================================================================== "picked for you"
def for_you(user, day=None, limit=8, profile=None):
    """Personal picks: things you order a lot, things that go with them, today's special, then favourites
    of other customers. At most two picks per category so the list stays varied."""
    day = day or today_ist()
    profile = profile or Profile(user)
    items = _orderable_items(day)
    if profile.has_history and profile.veg_only:
        items = {k: v for k, v in items.items() if v.is_veg}
    picks, used, per_cat = [], set(), Counter()

    def take(item, reason, icon, portion="Regular"):
        if item.id in used or per_cat[item.category_id] >= 2 or len(picks) >= limit:
            return
        used.add(item.id)
        per_cat[item.category_id] += 1
        picks.append(_rec_item(item, reason, icon, portion, day))

    # 1. Your regulars
    for fid, _ in sorted(profile.item_score.items(), key=lambda kv: -kv[1])[:4]:
        if fid in items:
            n = profile.item_count[fid]
            take(items[fid], f"Your regular · {n}×" if n > 1 else "Ordered recently",
                 "fa-rotate-right", profile.usual_portion(fid))
    # 2. Pairs well with your regulars
    top = [fid for fid, _ in sorted(profile.item_score.items(), key=lambda kv: -kv[1])[:3]]
    if top:
        names = {fid: (items[fid].name if fid in items else None) for fid in top}
        for fid, _ in co_occurrence(top).most_common(12):
            if fid in items and fid not in profile.item_count:
                anchor = next((names[a] for a in top if names[a]), None)
                take(items[fid], f"Goes with {anchor}" if anchor else "Often ordered together",
                     "fa-link")
            if len(picks) >= limit - 2:
                break
    specials = [sp for sp in DailySpecial.for_date(day) if sp.is_available and
                (not (profile.has_history and profile.veg_only) or sp.is_veg)]
    # 3. Customer favourites (real order counts)
    for item in sorted(items.values(), key=lambda i: -i.times_ordered):
        if len(picks) >= limit - (1 if specials else 0):
            break
        take(item, "Customer favourite" if item.times_ordered else "Freshly added", "fa-fire")
    # 4. Today's special always gets a slot when there is one
    if specials and len(picks) < limit:
        picks.insert(min(1, len(picks)), _rec_special(specials[0], "Today's special"))
    return picks[:limit]


# =========================================================================== "complete your meal"
def _cart_categories(lines):
    cats, item_ids, has_special = set(), set(), False
    for l in lines:
        if l["kind"] == "item":
            item = db.session.get(FoodItem, l["food_item_id"])
            if item:
                cats.add(item.category.slug)
                item_ids.add(item.id)
        elif l["kind"] == "package":
            for c in l.get("components") or []:
                item = db.session.get(FoodItem, c["food_item_id"])
                if item:
                    cats.add(item.category.slug)
                    item_ids.add(item.id)
        elif l["kind"] == "special":
            has_special = True
    return cats, item_ids, has_special


def complete_meal(user, priced_lines, day=None, limit=4, profile=None):
    """Suggestions for a cart: fill missing parts of a tiffin first (dal, sabzi, roti/rice), then add-ons
    that other customers order with what is already in the cart."""
    if not priced_lines:
        return []
    day = day or today_ist()
    profile = profile or Profile(user)
    items = _orderable_items(day)
    if profile.has_history and profile.veg_only:
        items = {k: v for k, v in items.items() if v.is_veg}
    cats, in_cart, has_special = _cart_categories(priced_lines)
    together = co_occurrence(in_cart) if in_cart else Counter()
    by_cat = defaultdict(list)
    for i in items.values():
        if i.id not in in_cart:
            by_cat[i.category.slug].append(i)

    def best(slug):
        cands = by_cat.get(slug) or []
        cands.sort(key=lambda i: (-profile.item_score.get(i.id, 0), -together[i.id], -i.times_ordered, i.price))
        return cands[0] if cands else None

    picks = []
    if not has_special:
        missing = []
        if cats & {"dal", "sabzi", "roti", "rice"}:
            if "dal" not in cats:
                missing.append(("dal", "No dal yet"))
            if "sabzi" not in cats:
                missing.append(("sabzi", "No sabzi yet"))
            if not cats & {"roti", "rice"}:
                missing.append(("roti", "Add rotis or rice"))
        for slug, reason in missing:
            item = best(slug)
            if item:
                if profile.item_count.get(item.id, 0) >= 2:
                    reason += " · your usual"
                picks.append(_rec_item(item, reason, "fa-puzzle-piece", profile.usual_portion(item.id), day))
    chosen = {p["id"] for p in picks}
    for fid, n in together.most_common(15):
        if len(picks) >= limit:
            break
        item = items.get(fid)
        if item is None or fid in chosen or fid in in_cart or item.category.slug in CORE and item.category.slug in cats:
            continue
        picks.append(_rec_item(item, f"Ordered with this {n}×" if n > 1 else "Often ordered together",
                               "fa-link", profile.usual_portion(fid), day))
        chosen.add(fid)
    if len(picks) < limit:  # light add-ons (raita, salad, chaas) as a final fallback
        for slug in ("extras", "beverages"):
            for item in sorted(by_cat.get(slug, []), key=lambda i: -i.times_ordered):
                if len(picks) >= limit:
                    break
                if item.id not in chosen:
                    picks.append(_rec_item(item, "Popular add-on", "fa-plus", day=day))
                    chosen.add(item.id)
                    break
    return picks[:limit]


# =========================================================================== reorder
def reorder_preview(order, day=None):
    """Compare every line of a past order with today's menu and prices."""
    day = day or today_ist()
    rows, lines = [], []
    then_total = now_total = Decimal("0")
    for oi in order.items:
        raw = None
        if oi.kind == "item" and oi.food_item_id:
            raw = {"kind": "item", "food_item_id": oi.food_item_id, "portion": oi.portion_name or "Regular",
                   "quantity": oi.quantity}
        elif oi.kind == "package" and oi.package_id and not order.is_subscription:
            raw = {"kind": "package", "package_id": oi.package_id, "quantity": oi.quantity}
        elif oi.kind == "special" and oi.special_id:
            raw = {"kind": "special", "special_id": oi.special_id, "quantity": oi.quantity}
        row = {"name": oi.name, "portion": oi.portion_name if oi.kind == "item" else None, "quantity": oi.quantity,
               "then": oi.unit_price, "now": None, "status": "unavailable", "reason": None}
        then_total += oi.line_total
        if raw is None:
            row["reason"] = ("Subscription meals are reordered from your plan." if order.is_subscription
                             else "This item is no longer on the menu.")
        else:
            try:
                priced = pricing.price_line(raw, day)
                row["now"] = priced["unit_price"]
                row["status"] = "same" if priced["unit_price"] == oi.unit_price else (
                    "up" if priced["unit_price"] > oi.unit_price else "down")
                now_total += priced["line_total"]
                raw["_name"] = oi.name
                lines.append(raw)
            except ValidationError as e:
                row["reason"] = str(e)
        rows.append(row)
    return {"rows": rows, "lines": lines, "then_total": then_total.quantize(Decimal("0.01")),
            "now_total": now_total.quantize(Decimal("0.01")),
            "available": sum(1 for r in rows if r["status"] != "unavailable"),
            "changed": sum(1 for r in rows if r["status"] in ("up", "down"))}


def _signature(order):
    sig = []
    for oi in order.items:
        key = oi.food_item_id if oi.kind == "item" else (oi.package_id if oi.kind == "package" else oi.special_id)
        if key:
            sig.append((oi.kind, key, oi.portion_name or "", oi.quantity))
    return tuple(sorted(sig))


def usual_meals(user, day=None, limit=3, profile=None):
    """The customer's repeat orders, newest first among the most repeated. Each is re-priced for today."""
    day = day or today_ist()
    profile = profile or Profile(user)
    groups = {}
    for o in profile.orders:  # newest first
        sig = _signature(o)
        if not sig:
            continue
        g = groups.setdefault(sig, {"order": o, "times": 0})
        g["times"] += 1
    ranked = sorted(groups.values(), key=lambda g: (-g["times"], -g["order"].created_at.timestamp()))
    out = []
    for g in ranked:
        prev = reorder_preview(g["order"], day)
        if not prev["available"]:
            continue
        out.append({"order": g["order"], "times": g["times"], "preview": prev,
                    "summary": ", ".join(f"{r['quantity']}× {r['name']}" for r in prev["rows"]
                                         if r["status"] != "unavailable")})
        if len(out) >= limit:
            break
    return out


def active_order(user):
    return (Order.query.filter(Order.user_id == user.id, Order.status.notin_(("delivered", "cancelled")))
            .order_by(Order.created_at.desc()).first())


# =========================================================================== coupons
def coupon_hint(user, subtotal, current_code=None, day=None):
    """The best coupon the customer can use right now, or the closest one they could unlock.

    Every rule is checked by pricing.validate_coupon - the same validation used at checkout.
    Returns {"best": (coupon, discount) | None, "near": (coupon, gap) | None}.
    """
    day = day or today_ist()
    subtotal = Decimal(subtotal)
    best = near = None
    current = None
    if current_code:
        try:
            current = pricing.validate_coupon(current_code, user, subtotal, "orders", day)[1]
        except ValidationError:
            current = None
    coupons = Coupon.query.filter(Coupon.is_active.is_(True), Coupon.applies_to.in_(("orders", "all"))).all()
    for c in coupons:
        floor = max(subtotal, c.min_order_value or Decimal("0"))
        try:
            _, discount = pricing.validate_coupon(c.code, user, floor, "orders", day)
        except ValidationError:
            continue
        if subtotal >= (c.min_order_value or 0):
            if discount > 0 and (best is None or discount > best[1]):
                best = (c, discount)
        else:
            gap = (c.min_order_value - subtotal).quantize(Decimal("0.01"))
            if near is None or gap < near[1]:
                near = (c, gap)
    if best and (current is not None and current >= best[1] or best[0].code == current_code):
        best = None  # what's applied is already the best deal
    if near and best and near[0].code == best[0].code:
        near = None
    return {"best": best, "near": near}
