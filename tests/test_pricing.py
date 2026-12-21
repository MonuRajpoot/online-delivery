"""Server-side pricing, cart calculations, portions and the budget builder."""
from decimal import Decimal

import pytest

from tests.conftest import item_by_slug
from utils import ValidationError


def test_portion_pricing(app):
    from services.pricing import price_line
    dal = item_by_slug("yellow-dal")
    prices = {p.name: p.price for p in dal.active_portions}
    assert set(prices) == {"Small", "Regular", "Large"}
    assert prices["Small"] < prices["Regular"] == dal.price < prices["Large"]
    line = price_line({"kind": "item", "food_item_id": dal.id, "portion": "Large", "quantity": 3})
    assert line["unit_price"] == prices["Large"]
    assert line["line_total"] == prices["Large"] * 3


def test_portion_not_offered_is_rejected(app):
    from services.pricing import price_line
    roti = item_by_slug("plain-roti")  # rotis are sold per piece, no portions
    with pytest.raises(ValidationError):
        price_line({"kind": "item", "food_item_id": roti.id, "portion": "Large", "quantity": 1})


@pytest.mark.parametrize("qty", [0, -1, -5, 51, "abc", 2.5])
def test_invalid_quantities_rejected(app, qty):
    from services.pricing import price_line
    with pytest.raises(ValidationError):
        price_line({"kind": "item", "food_item_id": item_by_slug("plain-roti").id, "quantity": qty})


def test_cart_api_rejects_negative_quantity(customer_client):
    r = customer_client.post("/api/cart/add", json={"lines": [
        {"kind": "item", "food_item_id": item_by_slug("plain-roti").id, "quantity": -3}]})
    assert r.status_code == 400 and r.get_json()["ok"] is False


def test_unavailable_item_cannot_be_ordered(customer_client, app):
    from extensions import db
    rice = item_by_slug("plain-rice")
    rice.is_available = False
    db.session.commit()
    r = customer_client.post("/api/cart/add", json={"lines": [{"kind": "item", "food_item_id": rice.id}]})
    assert r.status_code == 400 and "unavailable" in r.get_json()["error"]


def test_client_supplied_prices_are_ignored(customer_client):
    roti = item_by_slug("plain-roti")
    dal = item_by_slug("yellow-dal")
    r = customer_client.post("/api/cart/add", json={"lines": [
        {"kind": "item", "food_item_id": roti.id, "quantity": 4, "unit_price": "0.01", "price": 0},
        {"kind": "item", "food_item_id": dal.id, "portion": "Regular", "quantity": 1, "line_total": "1"},
    ], "fulfilment_type": "takeaway"})
    assert r.status_code == 200
    q = r.get_json()["quote"]
    expected = roti.price * 4 + dal.price
    assert Decimal(q["subtotal"]) == expected
    assert Decimal(q["total"]) == expected  # takeaway: no delivery charge


def test_cart_update_and_remove(customer_client):
    roti = item_by_slug("plain-roti")
    r = customer_client.post("/api/cart/add", json={"lines": [{"kind": "item", "food_item_id": roti.id,
                                                               "quantity": 2}]})
    from models import CartItem
    ci = CartItem.query.order_by(CartItem.id.desc()).first()
    r = customer_client.patch(f"/api/cart/items/{ci.id}", json={"quantity": 5})
    assert Decimal(r.get_json()["quote"]["subtotal"]) == roti.price * 5
    r = customer_client.patch(f"/api/cart/items/{ci.id}", json={"quantity": -1})
    assert r.status_code == 400
    r = customer_client.delete(f"/api/cart/items/{ci.id}")
    assert r.get_json()["cart_count"] == 0


def test_package_and_delivery_charges(app, customer):
    from models import MealPackage
    from services.pricing import quote
    pkg = MealPackage.query.filter_by(name="Mini Meal").one()
    q = quote(customer, [{"kind": "package", "package_id": pkg.id, "quantity": 1}], "delivery", "122001")
    assert q["subtotal"] == pkg.price
    assert q["delivery_charge"] == q["zone"].delivery_charge  # below free-delivery threshold
    q2 = quote(customer, [{"kind": "package", "package_id": pkg.id, "quantity": 5}], "delivery", "122001")
    assert q2["delivery_charge"] == 0  # above threshold
    with pytest.raises(ValidationError):
        quote(customer, [{"kind": "package", "package_id": pkg.id}], "delivery", "110001", strict=True)


@pytest.mark.parametrize("budget", [50, 70, 100, 150, 85])
def test_budget_suggestions_never_exceed_budget(app, budget):
    from services.budget import suggest_meals
    from services.pricing import price_lines
    res = suggest_meals(budget)
    assert res["suggestions"], budget
    for s in res["suggestions"]:
        priced, _ = price_lines(s["items"])
        total = sum(l["line_total"] for l in priced)
        assert total == Decimal(s["total"]) <= Decimal(budget)
        assert Decimal(s["remaining"]) == Decimal(budget) - total


def test_budget_too_low_offers_alternative(client):
    r = client.get("/api/budget-suggestions?budget=15")
    data = r.get_json()
    assert data["suggestions"] == []
    assert data["alternative"]["min_budget"] is not None
    assert Decimal(data["alternative"]["min_budget"]) > 15
    assert client.get("/api/budget-suggestions?budget=abc").status_code == 400
    assert client.get("/api/budget-suggestions?budget=5").status_code == 400
