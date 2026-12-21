"""Regression tests for the business-logic audit: subscriptions, refunds, revenue recognition,
inventory returns, popularity, package rules, budget suggestions and admin price validation."""
from datetime import timedelta
from decimal import Decimal

import pytest

from extensions import db
from models import (FoodItem, InventoryItem, MealPackage, Order, Subscription, SubscriptionMeal, SubscriptionPlan,
                    User)
from services import analytics, budget, inventory, ordering
from services import subscriptions as subs
from tests.conftest import checkout_form, item_by_slug
from tests.test_subscriptions import _create
from utils import ValidationError, today_ist


def _admin():
    return User.query.filter_by(role="admin").first()


def _counts(sub):
    out = {}
    for m in sub.meals:
        out[m.status] = out.get(m.status, 0) + 1
    return out


# --------------------------------------------------------------------------- pause / resume
def test_pause_includes_todays_unsent_meal(app, customer):
    sub = _create(customer)
    first = sub.meals[0]
    first.meal_date = today_ist()  # a meal due today that the kitchen hasn't received yet
    db.session.commit()
    subs.pause(sub)
    db.session.commit()
    assert first.status == "paused"  # previously stayed "scheduled" and was silently lost
    subs.resume(sub)  # same day: it can still be cooked today
    db.session.commit()
    assert first.status == "scheduled"
    assert sub.remaining_meals == sub.total_meals


def test_repeated_pause_resume_does_not_create_extra_meals(app, customer):
    sub = _create(customer)
    subs.pause(sub)
    db.session.commit()
    first = sub.meals[0]
    first.meal_date = today_ist() - timedelta(days=1)  # its date passed while paused
    db.session.commit()
    assert subs.resume(sub) == 1
    db.session.commit()
    assert first.status == "skipped"  # recorded as carried forward, no longer "paused"
    assert sub.remaining_meals == sub.total_meals
    # pausing and resuming again must not count the old meal a second time
    subs.pause(sub)
    db.session.commit()
    assert sub.remaining_meals == sub.total_meals
    assert subs.resume(sub) == 0
    db.session.commit()
    assert sub.remaining_meals == sub.total_meals


# --------------------------------------------------------------------------- cancellation & refunds
def test_cancel_refunds_exactly_the_cancelled_meals(app, customer):
    sub = _create(customer, payment_method="wallet") if customer.wallet_balance >= 600 else _create(customer)
    sub.payment_status = "paid"
    sub.meals[0].status = "delivered"
    sub.meals[1].status = "delivered"
    sub.meals[2].meal_date = today_ist()  # today's meal, not yet sent to the kitchen
    db.session.commit()
    wallet_before = customer.wallet_balance
    refund = subs.cancel_subscription(sub, customer)
    db.session.commit()
    assert sub.status == "cancelled"
    assert _counts(sub).get("scheduled", 0) == 0  # nothing left dangling as "scheduled"
    assert refund == sub.price_paid - subs.share_of_price(sub, 2)
    assert customer.wallet_balance == wallet_before + refund


def test_cancelling_unpaid_cash_plan_keeps_served_meals_payable(app, customer):
    sub = _create(customer)  # COD, payment pending
    sub.meals[0].status = "delivered"
    db.session.commit()
    subs.cancel_subscription(sub, customer)
    db.session.commit()
    assert sub.payment_status == "pending"
    pay = next(p for p in sub.payments if p.status == "pending")
    assert pay.amount == subs.share_of_price(sub, 1)
    # nothing served -> nothing owed
    sub2 = _create(customer, start_date=(today_ist() + timedelta(days=10)).isoformat())
    subs.cancel_subscription(sub2, customer)
    db.session.commit()
    assert sub2.payment_status == "void"


def test_staff_cancelled_subscription_meal_is_replaced(app, customer):
    sub = _create(customer)
    subs.generate_orders_for_date(sub.start_date, None)
    db.session.commit()
    meal = next(m for m in sub.meals if m.order_id)
    order = db.session.get(Order, meal.order_id)
    old_end = sub.end_date
    ordering.cancel_order(order, _admin(), "Kitchen closed early")
    db.session.commit()
    assert meal.status == "cancelled"
    assert sub.end_date > old_end
    assert sub.remaining_meals == sub.total_meals  # the prepaid meal was carried forward, not lost


def test_renew_only_once(app, customer):
    sub = _create(customer)
    subs.renew(sub, customer)
    db.session.commit()
    with pytest.raises(ValidationError):
        subs.renew(sub, customer)


# --------------------------------------------------------------------------- package rules
def test_subscription_cannot_upgrade_to_dearer_package(app, customer):
    plan = SubscriptionPlan.query.filter_by(duration_days=7).first()
    premium = MealPackage.query.filter_by(name="Premium Meal").one()
    assert premium.price > plan.default_package.price
    assert premium not in subs.allowed_packages(plan)
    with pytest.raises(ValidationError):
        _create(customer, package_id=str(premium.id))
    sub = _create(customer)
    meal = sub.meals[-1]
    with pytest.raises(ValidationError):
        subs.update_meal(sub, meal, premium.id, "")
    cheaper = min(subs.allowed_packages(plan), key=lambda p: p.price)
    subs.update_meal(sub, meal, cheaper.id, "less oil")
    assert meal.package_id == cheaper.id


# --------------------------------------------------------------------------- revenue recognition
def test_subscription_revenue_is_earned_per_meal_served(app, customer):
    before = analytics.dashboard_stats()
    sub = _create(customer)  # COD (payable) - sold but nothing served yet
    db.session.commit()
    after_sale = analytics.dashboard_stats()
    assert after_sale["total_revenue"] == before["total_revenue"]  # no revenue before any meal is served
    assert after_sale["unearned_revenue"] == before["unearned_revenue"] + sub.price_paid
    subs.generate_orders_for_date(sub.start_date, None)  # also generates other plans' meals for that day
    db.session.commit()
    assert analytics.subscription_earned(sub) == subs.share_of_price(sub, 1)
    after_meal = analytics.dashboard_stats()
    assert after_meal["total_revenue"] > after_sale["total_revenue"]
    assert after_meal["total_revenue"] == after_meal["order_revenue"] + after_meal["subscription_revenue"]
    # shares of every meal add up to the price exactly
    n = sub.total_meals
    assert sum(subs.share_of_price(sub, k) - subs.share_of_price(sub, k - 1) for k in range(1, n + 1)) \
        == sub.price_paid


# --------------------------------------------------------------------------- orders: inventory & popularity
def test_cancel_returns_what_was_deducted_even_after_recipe_change(customer_client, customer):
    dal = item_by_slug("dal-tadka")
    customer_client.post("/api/cart/add", json={"lines": [{"kind": "item", "food_item_id": dal.id, "quantity": 2}]})
    customer_client.post("/checkout", data=checkout_form(customer))
    order = Order.query.filter_by(user_id=customer.id).order_by(Order.id.desc()).first()
    ri = dal.recipe[0]
    inv_id = ri.inventory_item_id
    start = db.session.get(InventoryItem, inv_id).quantity
    ordering.change_status(order, "accepted", _admin())
    db.session.commit()
    used = start - db.session.get(InventoryItem, inv_id).quantity
    assert used > 0
    ri.quantity = ri.quantity * 3  # recipe edited after the order was accepted
    db.session.commit()
    ordering.cancel_order(order, _admin(), "Customer called to cancel")
    db.session.commit()
    assert db.session.get(InventoryItem, inv_id).quantity == start  # not start + 3x


def test_cancel_reverts_popularity(customer_client, customer):
    roti = item_by_slug("missi-roti")
    before = roti.times_ordered
    customer_client.post("/api/cart/add", json={"lines": [{"kind": "item", "food_item_id": roti.id, "quantity": 3}]})
    customer_client.post("/checkout", data=checkout_form(customer))
    order = Order.query.filter_by(user_id=customer.id).order_by(Order.id.desc()).first()
    db.session.expire_all()
    assert db.session.get(FoodItem, roti.id).times_ordered == before + 3
    ordering.cancel_order(order, customer, "Changed my mind")
    db.session.commit()
    assert db.session.get(FoodItem, roti.id).times_ordered == before


# --------------------------------------------------------------------------- budget
def test_tight_budget_uses_small_portions(app):
    r = budget.suggest_meals(25)
    assert r["suggestions"], r["alternative"]
    for s in r["suggestions"]:
        assert Decimal(s["total"]) <= 25
        assert any(i["portion"] == "Small" for i in s["items"])


def test_budget_titles_are_distinct_and_within_budget(app):
    for b in (50, 100, 150):
        r = budget.suggest_meals(b)
        titles = [s["title"] for s in r["suggestions"]]
        assert len(titles) == len(set(titles))
        assert all(Decimal(s["total"]) <= b for s in r["suggestions"])


# --------------------------------------------------------------------------- admin price validation
def test_portion_prices_must_increase_with_size(admin_client):
    from tests.test_admin import _food_form
    r = admin_client.post("/admin/food/new", data=_food_form(small_price="40"))  # Small dearer than Regular
    assert r.status_code == 200 and "Portion prices must go up with size".encode() in r.data
    assert FoodItem.query.filter_by(name="Test Kadhi").count() == 0
    r = admin_client.post("/admin/food/new", data=_food_form(large_factor="0.9"))
    assert r.status_code == 200
    assert FoodItem.query.filter_by(name="Test Kadhi").count() == 0


def test_plan_requires_default_package(admin_client):
    r = admin_client.post("/admin/subscriptions/plans", data={
        "name": "No Package Plan", "duration_days": "5", "meals_per_day": "1", "price": "300", "is_active": "on"})
    assert r.status_code == 302
    assert SubscriptionPlan.query.filter_by(name="No Package Plan").count() == 0
