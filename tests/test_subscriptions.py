"""Subscriptions: creation, pause/resume, skip and duplicate-meal prevention."""
from datetime import timedelta

import pytest

from extensions import db
from models import Address, Order, Subscription, SubscriptionMeal, SubscriptionPlan
from services import subscriptions as subs
from utils import ValidationError, today_ist


def _create(customer, plan_name="7-Day Lunch Plan", **form):
    plan = SubscriptionPlan.query.filter(SubscriptionPlan.duration_days == 7).first() \
        if plan_name == "7-Day Lunch Plan" else SubscriptionPlan.query.filter_by(name=plan_name).one()
    addr = Address.query.filter_by(user_id=customer.id).first()
    data = {"start_date": (today_ist() + timedelta(days=1)).isoformat(), "meal_type": "lunch",
            "address_id": str(addr.id), "lunch_slot": "12:00-13:00", "dinner_slot": "19:00-20:00",
            "payment_method": "cod"}
    data.update(form)
    sub, _ = subs.create_subscription(customer, plan.id, data)
    db.session.commit()
    return sub


def test_create_generates_exact_meals(app, customer):
    sub = _create(customer)
    assert len(sub.meals) == sub.total_meals == sub.plan.duration_days * sub.plan.meals_per_day
    assert sub.remaining_meals == sub.total_meals
    assert sub.end_date == sub.start_date + timedelta(days=sub.plan.duration_days - 1)
    assert subs.generate_meals(sub) == 0  # idempotent: no duplicates


def test_both_meals_plan(app, customer):
    plan = SubscriptionPlan.query.filter_by(meals_per_day=2).first()
    sub = _create(customer, plan.name)
    assert sub.meal_type == "both"
    assert len(sub.meals) == plan.duration_days * 2


def test_cannot_start_today_or_use_other_address(app, customer, other_customer):
    with pytest.raises(ValidationError):
        _create(customer, start_date=today_ist().isoformat())
    other = Address.query.filter_by(user_id=other_customer.id).first()
    with pytest.raises(ValidationError):
        _create(customer, address_id=str(other.id))


def test_pause_and_resume(app, customer):
    sub = _create(customer)
    n = subs.pause(sub)
    db.session.commit()
    assert sub.status == "paused" and n == sub.total_meals
    assert sub.remaining_meals == sub.total_meals  # paused meals are kept, not lost
    with pytest.raises(ValidationError):
        subs.pause(sub)
    subs.resume(sub)
    db.session.commit()
    assert sub.status == "active"
    assert all(m.status == "scheduled" for m in sub.meals)
    assert sub.remaining_meals == sub.total_meals


def test_skip_moves_meal_to_end(app, customer):
    sub = _create(customer)
    first = sub.meals[0]
    old_end = sub.end_date
    subs.skip_meal(sub, first)
    db.session.commit()
    assert first.status == "skipped"
    assert sub.end_date == old_end + timedelta(days=1)
    assert sub.remaining_meals == sub.total_meals  # count preserved
    keys = [(m.meal_date, m.meal_type) for m in sub.meals]
    assert len(keys) == len(set(keys))
    subs.unskip_meal(sub, first)
    db.session.commit()
    assert first.status == "scheduled" and sub.end_date == old_end


def test_cannot_skip_today_or_past(app, customer):
    sub = Subscription.query.filter_by(user_id=customer.id, status="active").first()
    today_meal = next((m for m in sub.meals if m.meal_date <= today_ist() and m.status == "scheduled"), None)
    if today_meal:
        with pytest.raises(ValidationError):
            subs.skip_meal(sub, today_meal)


def test_order_generation_is_idempotent(app, customer):
    sub = _create(customer)
    day = sub.start_date  # tomorrow
    n1 = subs.generate_orders_for_date(day, None)
    db.session.commit()
    n2 = subs.generate_orders_for_date(day, None)
    db.session.commit()
    assert n1 >= 1 and n2 == 0
    meal = next(m for m in sub.meals if m.meal_date == day)
    assert meal.status == "ordered" and meal.order_id
    o = db.session.get(Order, meal.order_id)
    assert o.is_subscription and o.total == 0 and o.payment_status == "not_required"
    with pytest.raises(ValidationError):
        subs.generate_orders_for_date(today_ist() + timedelta(days=5), None)


def test_duplicate_meal_rows_blocked_by_database(app, customer):
    sub = _create(customer)
    m = sub.meals[0]
    db.session.add(SubscriptionMeal(subscription_id=sub.id, meal_date=m.meal_date, meal_type=m.meal_type))
    with pytest.raises(Exception):
        db.session.commit()
    db.session.rollback()


def test_customer_routes_pause_resume_and_ownership(customer_client, customer, other_customer):
    sub = _create(customer)
    r = customer_client.post(f"/subscriptions/{sub.id}/pause")
    assert r.status_code == 302
    db.session.expire_all()
    assert db.session.get(Subscription, sub.id).status == "paused"
    customer_client.post(f"/subscriptions/{sub.id}/resume")
    db.session.expire_all()
    assert db.session.get(Subscription, sub.id).status == "active"
    theirs = Subscription.query.filter_by(user_id=other_customer.id).first()
    if theirs:
        assert customer_client.get(f"/subscriptions/{theirs.id}").status_code == 404
        assert customer_client.post(f"/subscriptions/{theirs.id}/pause").status_code == 404
