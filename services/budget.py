"""Budget-based meal recommender.

Enumerates realistic tiffin combinations from the *currently available* menu
(live portion prices) and returns a diverse handful that never exceed the
budget. A valid meal needs a carb (roti/paratha or rice) and a curry (dal or
sabzi). Regular portions are preferred; if fewer than the requested number of
Regular-portion meals fit, Small dal/sabzi/rice portions are also tried so a
tight budget still gets a real meal instead of "nothing fits".

The budget covers the food total. Delivery charges and coupons are applied
at checkout (takeaway has no delivery charge).
"""
from decimal import Decimal
from itertools import product

from models import FoodCategory, FoodItem
from utils import ValidationError, to_money, today_ist

MIN_BUDGET = Decimal("10")
MAX_BUDGET = Decimal("2000")


def _available(slug, day, portions=("Regular",)):
    """[(item, price, portion_name)] for orderable items of a category, one entry per allowed portion."""
    cat = FoodCategory.query.filter_by(slug=slug, is_active=True).first()
    if not cat:
        return []
    out = []
    for item in cat.items:
        if item.is_orderable(day):
            for name in portions:
                p = item.get_portion(name)
                if p:
                    out.append((item, p.price, p.name))
    return out


def _combo_lines(combo):
    lines = []
    for item, price, qty, portion in combo:
        lines.append({
            "food_item_id": item.id, "name": item.name, "portion": portion, "quantity": qty,
            "unit_price": str(price), "line_total": str(price * qty), "image": item.image,
            "category": item.category.slug, "is_veg": item.is_veg,
        })
    return lines


def _enumerate(day, budget=None, small=False):
    """Yield (parts, total, slots); parts are (item, unit_price, qty, portion). ``small`` adds Small portions
    of dal/sabzi/rice (rotis and extras have a single size)."""
    sizes = ("Regular", "Small") if small else ("Regular",)
    rotis = _available("roti", day)
    dals = _available("dal", day, sizes)
    sabzis = _available("sabzi", day, sizes)
    rices = _available("rice", day, sizes)
    extras = [x for x in _available("extras", day) if "roti" not in x[0].slug]

    roti_opts = [None]
    for item, price, portion in rotis:
        qtys = range(1, 4) if "paratha" in item.slug else range(2, 7)
        roti_opts += [(item, price, q, portion) for q in qtys]
    dal_opts = [None] + [(i, p, 1, n) for i, p, n in dals]
    sabzi_opts = [None] + [(i, p, 1, n) for i, p, n in sabzis]
    rice_opts = [None] + [(i, p, 1, n) for i, p, n in rices]
    extra_opts = [None] + [(i, p, 1, n) for i, p, n in extras]

    for r, d, s, rc, ex in product(roti_opts, dal_opts, sabzi_opts, rice_opts, extra_opts):
        if not (r or rc) or not (d or s):
            continue
        parts = [x for x in (r, d, s, rc, ex) if x]
        if small and all(x[3] != "Small" for x in parts):
            continue  # all-Regular combos were already considered in the first pass
        total = sum((p * q for _, p, q, _n in parts), Decimal("0"))
        if budget is not None and total > budget:
            continue
        yield parts, total, (r, d, s, rc, ex)


def _score(parts, total, budget, slots):
    r, d, s, rc, ex = slots
    util = float(total / budget)
    score = util * 60
    if d and s:
        score += 12
    if ex:
        score += 4
    if r and rc:
        score += 3
    if r:
        score += min(r[2], 5) * 1.5
    return score


def _title(slots, idx):
    """Short descriptive name, e.g. 'Complete Thali · Aloo Gobi' (the curry makes each card distinct)."""
    r, d, s, rc, ex = slots
    if r and d and s and rc:
        kind = "Complete Thali"
    elif ex and "salad" in ex[0].slug and not rc:
        kind = "Light & Healthy"
    elif r and r[2] >= 5:
        kind = "Extra Filling"
    elif rc and not r:
        kind = "Rice Bowl"
    else:
        kind = ["Best Match", "Balanced Pick", "Value Combo", "Smart Saver"][idx % 4]
    # Cards are de-duplicated on the (dal, sabzi) pair, so naming both keeps every title distinct.
    star = " & ".join(x[0].name for x in (d, s) if x)
    return f"{kind} · {star}" if star else kind


def suggest_meals(budget, limit=4, day=None):
    day = day or today_ist()
    try:
        budget = to_money(budget)
    except Exception:
        raise ValidationError("Enter a valid budget amount.")
    if budget < MIN_BUDGET:
        raise ValidationError(f"Budget must be at least ₹{MIN_BUDGET}.")
    if budget > MAX_BUDGET:
        raise ValidationError(f"Budget must be at most ₹{MAX_BUDGET} per tiffin.")

    picked, seen_curry, seen_sets = [], set(), set()
    for small in (False, True):  # Regular portions first; Small only to fill remaining slots
        if len(picked) >= limit:
            break
        candidates = [(_score(parts, total, budget, slots), parts, total, slots)
                      for parts, total, slots in _enumerate(day, budget, small=small)]
        candidates.sort(key=lambda c: (-c[0], c[2]))
        for score, parts, total, slots in candidates:
            key = frozenset((i.id, q, n) for i, _, q, n in parts)
            curry = (slots[1][0].id if slots[1] else None, slots[2][0].id if slots[2] else None)
            if key in seen_sets or curry in seen_curry:
                continue
            seen_sets.add(key)
            seen_curry.add(curry)
            picked.append((parts, total, slots))
            if len(picked) >= limit:
                break

    suggestions = []
    for idx, (parts, total, slots) in enumerate(picked):
        if total > budget:  # invariant: never recommend above budget (explicit check, not an assert)
            continue
        suggestions.append({
            "title": _title(slots, idx), "items": _combo_lines(parts), "total": str(total),
            "remaining": str(budget - total),
            "utilisation": int(total * 100 / budget),
        })

    result = {"budget": str(budget), "suggestions": suggestions, "alternative": None}
    if not suggestions:
        cheapest = None
        for small in (False, True):
            for parts, total, slots in _enumerate(day, small=small):
                if cheapest is None or total < cheapest[1]:
                    cheapest = (parts, total)
        affordable = []
        for slug in ("roti", "dal", "sabzi", "rice", "extras"):
            for item, price, portion in _available(slug, day, ("Regular", "Small")):
                if price <= budget:
                    label = item.name if portion == "Regular" else f"{item.name} (Small)"
                    affordable.append({"food_item_id": item.id, "name": label, "unit_price": str(price)})
        result["alternative"] = {
            "min_budget": str(cheapest[1]) if cheapest else None,
            "items": _combo_lines(cheapest[0]) if cheapest else [],
            "affordable_items": affordable[:6],
            "message": (f"No complete meal fits ₹{budget:.0f}. The most affordable complete tiffin today costs "
                        f"₹{cheapest[1]:.0f}." if cheapest else "No complete meals are available right now."),
        }
    return result
