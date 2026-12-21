"""Backend coupon validation."""
from datetime import timedelta
from decimal import Decimal

import pytest

from extensions import db
from models import Coupon, User
from services.pricing import validate_coupon
from utils import ValidationError, today_ist


def _new_user():
    u = User(name="Fresh Customer", email="fresh@example.com", phone="9811111111", role="customer")
    u.set_password("Fresh1234")
    db.session.add(u)
    db.session.commit()
    return u


def test_percentage_coupon(app, customer):
    c, d = validate_coupon("tiffin10", customer, Decimal("200"))
    assert c.code == "TIFFIN10"
    expected = min(Decimal("200") * c.value / 100, c.max_discount or Decimal("1e9"))
    assert d == expected.quantize(Decimal("0.01"))


def test_fixed_coupon_never_exceeds_amount(app):
    u = _new_user()
    c = Coupon.query.filter_by(code="WELCOME50").one()
    c.min_order_value = Decimal("0")
    db.session.commit()
    _, d = validate_coupon("WELCOME50", u, Decimal("30"))
    assert d == Decimal("30")


def test_minimum_order_value(app, customer):
    c = Coupon.query.filter_by(code="TIFFIN10").one()
    with pytest.raises(ValidationError, match="minimum"):
        validate_coupon("TIFFIN10", customer, c.min_order_value - Decimal("1"))


def test_expired_and_inactive(app, customer):
    with pytest.raises(ValidationError, match="expired"):
        validate_coupon("DIWALI25", customer, Decimal("500"))
    c = Coupon.query.filter_by(code="TIFFIN10").one()
    c.is_active = False
    db.session.commit()
    with pytest.raises(ValidationError, match="not valid"):
        validate_coupon("TIFFIN10", customer, Decimal("500"))
    with pytest.raises(ValidationError):
        validate_coupon("NOPE", customer, Decimal("500"))


def test_not_yet_valid(app, customer):
    c = Coupon.query.filter_by(code="TIFFIN10").one()
    c.valid_from = today_ist() + timedelta(days=3)
    db.session.commit()
    with pytest.raises(ValidationError, match="not active yet"):
        validate_coupon("TIFFIN10", customer, Decimal("500"))


def test_new_customer_only(app, customer):
    with pytest.raises(ValidationError, match="first order"):
        validate_coupon("WELCOME50", customer, Decimal("500"))  # demo customer has orders
    validate_coupon("WELCOME50", _new_user(), Decimal("500"))


def test_subscription_only_coupon(app, customer):
    with pytest.raises(ValidationError, match="subscriptions"):
        validate_coupon("SUB200", customer, Decimal("2000"), "orders")
    validate_coupon("SUB200", customer, Decimal("2000"), "subscriptions")


def test_max_uses(app, customer):
    c = Coupon.query.filter_by(code="TIFFIN10").one()
    c.max_uses = c.used_count
    db.session.commit()
    with pytest.raises(ValidationError, match="usage limit"):
        validate_coupon("TIFFIN10", customer, Decimal("500"))


def test_coupon_api_rejects_invalid_code(customer_client):
    from tests.conftest import item_by_slug
    customer_client.post("/api/cart/add", json={"lines": [{"kind": "item",
                                                           "food_item_id": item_by_slug("dal-makhani").id,
                                                           "quantity": 5}]})
    r = customer_client.post("/api/cart/coupon", json={"code": "DIWALI25"})
    assert r.status_code == 400
    r = customer_client.post("/api/cart/coupon", json={"code": "TIFFIN10"})
    assert r.status_code == 200 and Decimal(r.get_json()["quote"]["discount"]) > 0
