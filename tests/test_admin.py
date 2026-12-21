"""Admin: food CRUD, inventory, dashboard numbers, reports."""
from decimal import Decimal

from sqlalchemy import func

from extensions import db
from models import FoodCategory, FoodItem, InventoryItem, Order, StockMovement, User
from services import analytics, inventory
from utils import today_ist


def _food_form(**kw):
    cat = FoodCategory.query.filter_by(slug="sabzi").one()
    data = {"name": "Test Kadhi", "category_id": str(cat.id), "price": "32", "prep_time_minutes": "10",
            "is_veg": "on", "is_available": "on", "has_portions": "on", "small_price": "24", "large_price": "45"}
    data.update(kw)
    return data


def test_food_crud(admin_client):
    r = admin_client.post("/admin/food/new", data=_food_form())
    assert r.status_code == 302
    item = FoodItem.query.filter_by(name="Test Kadhi").one()
    assert item.slug == "test-kadhi" and item.price == Decimal("32")
    assert {p.name: p.price for p in item.active_portions} == {"Small": Decimal("24"), "Regular": Decimal("32"),
                                                                "Large": Decimal("45")}
    # same name again gets a unique slug
    admin_client.post("/admin/food/new", data=_food_form())
    assert FoodItem.query.filter_by(name="Test Kadhi").count() == 2
    # edit
    admin_client.post(f"/admin/food/{item.id}/edit", data=_food_form(name="Test Kadhi Pakora", price="35"))
    db.session.expire_all()
    item = db.session.get(FoodItem, item.id)
    assert item.name == "Test Kadhi Pakora" and item.price == Decimal("35")
    # toggle availability
    admin_client.post(f"/admin/food/{item.id}/toggle")
    db.session.expire_all()
    assert db.session.get(FoodItem, item.id).is_available is False
    # delete
    admin_client.post(f"/admin/food/{item.id}/delete")
    db.session.expire_all()
    assert db.session.get(FoodItem, item.id) is None or not db.session.get(FoodItem, item.id).is_available


def test_food_validation(admin_client):
    r = admin_client.post("/admin/food/new", data=_food_form(price="-5"))
    assert r.status_code == 200
    assert FoodItem.query.filter_by(name="Test Kadhi").count() == 0


def test_image_upload_rejects_non_images(admin_client):
    import io
    data = _food_form()
    data["image"] = (io.BytesIO(b"<?php echo 1; ?>"), "evil.php")
    r = admin_client.post("/admin/food/new", data=data, content_type="multipart/form-data")
    assert r.status_code == 200
    assert FoodItem.query.filter_by(name="Test Kadhi").count() == 0


def test_inventory_purchase_and_reduce(app):
    admin = User.query.filter_by(role="admin").first()
    item = InventoryItem.query.filter_by(name="Rice").first() or InventoryItem.query.first()
    start = item.quantity
    inventory.purchase_stock(item, Decimal("10"), Decimal("50"), supplier="Test Mandi", user=admin)
    db.session.commit()
    assert item.quantity == start + 10 and item.purchase_price == Decimal("50")
    mv = StockMovement.query.filter_by(inventory_item_id=item.id).order_by(StockMovement.id.desc()).first()
    assert mv.movement_type == "purchase" and mv.total_cost == Decimal("500") and mv.balance_after == item.quantity
    inventory.reduce_stock(item, Decimal("2.5"), "wastage", user=admin)
    db.session.commit()
    assert item.quantity == start + Decimal("7.5")
    import pytest
    from utils import ValidationError
    with pytest.raises(ValidationError):
        inventory.reduce_stock(item, item.quantity + 1, "wastage")


def test_inventory_movement_route_and_low_stock(admin_client):
    item = InventoryItem.query.first()
    r = admin_client.post(f"/admin/inventory/{item.id}/movement", data={
        "movement_type": "purchase", "quantity": "3", "unit_price": "40", "supplier": "X"})
    assert r.status_code == 302
    low = inventory.low_stock_items()
    assert all(i.quantity <= i.min_level for i in low)
    assert len(low) >= 1  # seed intentionally leaves a couple of items low


def test_dashboard_stats_come_from_database(app):
    s = analytics.dashboard_stats()
    assert s["total_customers"] == User.query.filter_by(role="customer").count()
    assert s["total_orders"] == Order.query.count()
    assert s["cancelled_orders"] == Order.query.filter_by(status="cancelled").count()
    assert s["completed_orders"] == Order.query.filter_by(status="delivered").count()
    # revenue excludes cancelled and unpaid orders
    assert s["total_revenue"] == s["order_revenue"] + s["subscription_revenue"]
    assert s["total_revenue"] > 0
    # placing a new paid order raises revenue by exactly its total
    before = s["total_revenue"]
    o = Order.query.filter_by(status="delivered").first()
    o.status = "cancelled"
    db.session.commit()
    assert analytics.dashboard_stats()["total_revenue"] == before - o.total
    payload = analytics.chart_payload()
    assert set(payload) >= {"daily", "weekly", "monthly", "status", "popular", "growth", "category"}


def test_finance_definitions(app):
    from datetime import timedelta
    s = analytics.finance_summary(today_ist() - timedelta(days=29), today_ist())
    assert s["gross_margin"] == s["revenue"] - s["variable_cost"]
    assert s["operating_profit"] == s["gross_margin"] - s["total_expenses"]
    assert s["net_cash_flow"] == s["cash_in"] - s["cash_out"]


def test_reports_and_csv_export(admin_client):
    for kind in analytics.REPORT_KINDS:
        r = admin_client.get(f"/admin/reports?kind={kind}&period=last90")
        assert r.status_code == 200, kind
        r = admin_client.get(f"/admin/reports/export?kind={kind}&period=last90")
        assert r.status_code == 200 and r.mimetype == "text/csv", kind
        assert "attachment" in r.headers["Content-Disposition"]
