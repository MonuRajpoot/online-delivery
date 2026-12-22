"""Personalised suggestions, reorder, saved combos and checkout helpers."""
from collections import Counter
from datetime import datetime
from decimal import Decimal

from tests.conftest import checkout_form, item_by_slug, login, tomorrow
from extensions import db
from models import Cart, FavouriteMeal, Order, User
from services import ordering, pricing, recommend as rec
from utils import available_slots, today_ist


def _add(client, *lines):
    r = client.post("/api/cart/add", json={"lines": list(lines)})
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def _item(slug, qty=1, portion="Regular"):
    return {"kind": "item", "food_item_id": item_by_slug(slug).id, "portion": portion, "quantity": qty}


def _place(client, customer, *lines):
    _add(client, *lines)
    r = client.post("/checkout", data=checkout_form(customer))
    assert r.status_code == 302
    return Order.query.filter_by(user_id=customer.id).order_by(Order.id.desc()).first()


def _fresh_customer(app):
    u = User(name="New Person", email="new.person@example.com", role="customer")
    u.set_password("NewPerson123")
    db.session.add(u)
    db.session.commit()
    return u


# --------------------------------------------------------------------------- picks
def test_for_you_uses_history_only_orderable_and_varied(app, customer):
    profile = rec.Profile(customer)
    assert profile.has_history
    picks = rec.for_you(customer, profile=profile)
    assert 1 <= len(picks) <= 8
    assert all(p["reason"] for p in picks)
    items = [p for p in picks if p["kind"] == "item"]
    cats = Counter(p["category"] for p in items)
    assert max(cats.values()) <= 2
    top = max(profile.item_score, key=profile.item_score.get)
    if item_by_slug_id(top).is_orderable(today_ist()):
        assert top in [p["id"] for p in items]
    # the suggested price is today's server price
    for p in items:
        assert Decimal(pricing.price_line({"kind": "item", "food_item_id": p["id"], "portion": p["portion"] or "Regular",
                                           "quantity": 1})["unit_price"]) == p["price"]


def item_by_slug_id(fid):
    from models import FoodItem
    return db.session.get(FoodItem, fid)


def test_unavailable_items_are_never_recommended(app, customer):
    profile = rec.Profile(customer)
    top = max(profile.item_score, key=profile.item_score.get)
    item_by_slug_id(top).is_available = False
    db.session.commit()
    assert top not in [p["id"] for p in rec.for_you(customer) if p["kind"] == "item"]


def test_new_customer_gets_popular_fallback(app):
    u = _fresh_customer(app)
    profile = rec.Profile(u)
    assert not profile.has_history and profile.typical_budget() is None
    picks = rec.for_you(u, profile=profile)
    assert picks and all(p["reason"] for p in picks)
    assert rec.usual_meals(u, profile=profile) == []


def test_home_page_is_personal_only_for_logged_in_customers(client, customer_client):
    anon = client.get("/").get_data(as_text=True)
    assert "Picked for you" not in anon and "Order again" not in anon
    html = customer_client.get("/").get_data(as_text=True)
    assert "Picked for you" in html


# --------------------------------------------------------------------------- complete your meal
def test_complete_meal_fills_missing_parts(app, customer):
    lines = pricing.price_lines([_item("dal-tadka")])[0]
    picks = rec.complete_meal(customer, lines)
    cats = {item_by_slug_id(p["id"]).category.slug for p in picks if p["kind"] == "item"}
    assert "sabzi" in cats and cats & {"roti", "rice"}
    assert item_by_slug("dal-tadka").id not in [p["id"] for p in picks]
    assert len(picks) <= 4


def test_complete_meal_empty_cart(app, customer):
    assert rec.complete_meal(customer, []) == []


def test_cart_page_shows_suggestions_and_save_combo(customer_client):
    _add(customer_client, _item("dal-tadka"))
    html = customer_client.get("/cart").get_data(as_text=True)
    assert "Complete your meal" in html and "data-cart-suggest" in html and "Save as a combo" in html


# --------------------------------------------------------------------------- reorder
def test_reorder_preview_flags_price_changes_and_unavailable(app, customer_client, customer):
    order = _place(customer_client, customer, _item("dal-tadka", 2), _item("plain-roti", 4))
    dal = item_by_slug("dal-tadka")
    dal.get_portion("Regular").price = dal.get_portion("Regular").price + 5
    if dal.get_portion("Regular").price != dal.price:
        dal.price = dal.get_portion("Regular").price
    item_by_slug("plain-roti").is_available = False
    db.session.commit()
    pv = rec.reorder_preview(order)
    status = {r["name"]: r["status"] for r in pv["rows"]}
    assert status["Dal Tadka"] == "up" and status["Plain Roti"] == "unavailable"
    assert pv["available"] == 1 and pv["changed"] == 1
    page = customer_client.get(f"/orders/{order.id}/reorder")
    assert page.status_code == 200 and "Price went up" in page.get_data(as_text=True)


def test_reorder_replace_mode_and_new_prices(app, customer_client, customer):
    order = _place(customer_client, customer, _item("dal-tadka", 2))
    _add(customer_client, _item("raita"))
    reg = item_by_slug("dal-tadka").get_portion("Regular")
    reg.price = reg.price + 3
    db.session.commit()
    r = customer_client.post(f"/orders/{order.id}/reorder", data={"mode": "replace"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/cart")
    cart = Cart.query.filter_by(user_id=customer.id).one()
    assert [ci.food_item.slug for ci in cart.items] == ["dal-tadka"]
    assert cart.fulfilment_type == order.fulfilment_type
    _, q = ordering.cart_quote(customer)
    assert q["subtotal"] == reg.price * 2  # always today's price, never the old one


def test_reorder_and_checkout_shortcut(customer_client, customer):
    order = _place(customer_client, customer, _item("aloo-sabzi"))
    r = customer_client.post(f"/orders/{order.id}/reorder", data={"next": "checkout"})
    assert r.headers["Location"].endswith("/checkout")


def test_cannot_preview_or_reorder_someone_elses_order(app, customer_client, other_customer):
    order = Order.query.filter_by(user_id=other_customer.id).first()
    assert customer_client.get(f"/orders/{order.id}/reorder").status_code == 404
    assert customer_client.post(f"/orders/{order.id}/reorder").status_code == 404


def test_usual_meals_groups_repeat_orders(app, customer_client, customer):
    for _ in range(2):
        _place(customer_client, customer, _item("dal-fry"), _item("jeera-rice"))
    usuals = rec.usual_meals(customer, limit=20)
    assert usuals == sorted(usuals, key=lambda u: -u["times"])  # most repeated first
    mine = next(u for u in usuals if "Dal Fry" in u["summary"])
    assert mine["times"] == 2 and "Jeera Rice" in mine["summary"]


# --------------------------------------------------------------------------- saved combos
def test_save_cart_as_combo_and_rename(app, customer_client, customer):
    _add(customer_client, _item("dal-tadka"), _item("plain-roti", 3))
    customer_client.post("/api/cart/meta", json={"notes": "less oil"})
    r = customer_client.post("/cart/save-combo", data={"name": "Office lunch"})
    assert r.status_code == 302
    fav = FavouriteMeal.query.filter_by(user_id=customer.id, name="Office lunch").one()
    assert len(fav.items) == 2 and fav.notes == "less oil"
    # duplicate names are refused
    customer_client.post("/cart/save-combo", data={"name": "Office lunch"})
    assert FavouriteMeal.query.filter_by(user_id=customer.id, name="Office lunch").count() == 1
    customer_client.post(f"/favorites/{fav.id}/rename", data={"name": "Desk lunch"})
    db.session.refresh(fav)
    assert fav.name == "Desk lunch"


def test_cannot_rename_someone_elses_favourite(app, client, customer, other_customer):
    fav = ordering.save_favourite(customer, "Mine", [_item("dal-tadka")])
    db.session.commit()
    c = app.test_client()
    other_customer.set_password("Other12345")
    db.session.commit()
    assert login(c, other_customer.email, "Other12345").status_code == 302
    assert c.post(f"/favorites/{fav.id}/rename", data={"name": "Hacked"}).status_code == 404


# --------------------------------------------------------------------------- checkout helpers
def test_available_slots_match_validation(app):
    late = datetime.combine(today_ist(), datetime.min.time()).replace(hour=13, minute=45)
    slots = dict((k, ok) for k, _, ok in available_slots(today_ist(), late))
    assert slots["12:00-13:00"] is False and slots["13:00-14:00"] is False and slots["14:00-15:00"] is False
    assert slots["19:00-20:00"] is True and slots["ASAP"] is True
    later = dict((k, ok) for k, _, ok in available_slots(tomorrow(), late))
    assert later.pop("ASAP") is False and all(later.values())


def test_checkout_quote_returns_slots_and_free_delivery_gap(customer_client):
    _add(customer_client, _item("plain-roti"))
    d = customer_client.post("/api/checkout/quote", json={"fulfilment_type": "delivery", "pincode": "122001",
                                                          "scheduled_date": tomorrow().isoformat()}).get_json()
    assert d["ok"] and len(d["slots"]) == 7
    q = d["quote"]
    if Decimal(q["delivery_charge"]) > 0:
        assert Decimal(q["free_delivery_gap"]) > 0
    page = customer_client.get("/checkout").get_data(as_text=True)
    assert "Place order ·" in page


def test_free_delivery_gap_disappears_once_reached(app, customer):
    from models import DeliveryZone
    z = DeliveryZone.query.filter_by(is_active=True).first()
    pin = z.pincode_list[0]
    small = pricing.quote(customer, [_item("plain-roti")], "delivery", pin)
    if z.free_delivery_above is not None and z.delivery_charge > 0:
        assert small["free_delivery_gap"] == z.free_delivery_above - small["subtotal"]
    big = pricing.quote(customer, [_item("paneer-sabzi", 10)], "delivery", pin)
    assert big["free_delivery_gap"] is None
    assert pricing.quote(customer, [_item("plain-roti")], "takeaway")["free_delivery_gap"] is None


def test_coupon_hint_uses_real_validation(app, customer):
    hint = rec.coupon_hint(customer, Decimal("500"))
    if hint["best"]:
        c, amount = hint["best"]
        assert pricing.validate_coupon(c.code, customer, Decimal("500"))[1] == amount
    hint_small = rec.coupon_hint(customer, Decimal("1"))
    if hint_small["near"]:
        c, gap = hint_small["near"]
        assert gap == c.min_order_value - 1
