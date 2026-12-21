from sqlalchemy import func, or_

from models import FoodCategory, FoodItem
from utils import ValidationError, parse_money, today_ist

SORTS = {"popular": "Most popular", "price_asc": "Price: low to high", "price_desc": "Price: high to low",
         "name": "Name (A-Z)"}


def search_menu(args):
    """Search / filter / sort menu items. ``args`` is a dict-like of query params."""
    q = FoodItem.query.join(FoodCategory).filter(FoodCategory.is_active.is_(True))
    term = (args.get("q") or "").strip()[:60]
    if term:
        t = term.lower()
        q = q.filter(or_(func.lower(FoodItem.name).contains(t, autoescape=True),
                         func.lower(FoodItem.description).contains(t, autoescape=True),
                         func.lower(FoodCategory.name).contains(t, autoescape=True)))
    cat = (args.get("category") or "").strip()
    if cat:
        q = q.filter(FoodCategory.slug == cat)
    diet = args.get("diet") or ""
    if diet == "veg":
        q = q.filter(FoodItem.is_veg.is_(True))
    elif diet == "nonveg":
        q = q.filter(FoodItem.is_veg.is_(False))
    for key, op in (("min_price", "ge"), ("max_price", "le")):
        try:
            v = parse_money(args.get(key), key, required=False)
        except ValidationError:
            v = None
        if v is not None:
            q = q.filter(FoodItem.price >= v) if op == "ge" else q.filter(FoodItem.price <= v)
    sort = args.get("sort") or "popular"
    if sort == "price_asc":
        q = q.order_by(FoodItem.price.asc(), FoodItem.name)
    elif sort == "price_desc":
        q = q.order_by(FoodItem.price.desc(), FoodItem.name)
    elif sort == "name":
        q = q.order_by(FoodItem.name)
    else:
        q = q.order_by(FoodItem.times_ordered.desc(), FoodItem.name)
    items = q.all()
    if args.get("available") in ("1", "on", "true"):
        today = today_ist()
        items = [i for i in items if i.is_orderable(today)]
    return items
