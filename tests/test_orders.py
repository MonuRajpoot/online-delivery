"""Checkout, order lifecycle, payments and inventory consumption."""
from decimal import Decimal

from extensions import db
from models import InventoryItem, Order, Payment
from tests.conftest import checkout_form, item_by_slug


def _add(client, *lines, **meta):
    r = client.post("/api/cart/add", json={"lines": list(lines), **meta})
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def _place(client, customer, **form):
    r = client.post("/checkout", data=checkout_form(customer, **form))
    assert r.status_code == 302, r.data[:2000]
    return Order.query.filter_by(user_id=customer.id).order_by(Order.id.desc()).first()


def test_checkout_uses_server_prices_and_ignores_tampering(customer_client, customer):
    dal = item_by_slug("dal-tadka")
    roti = item_by_slug("plain-roti")
    _add(customer_client, {"kind": "item", "food_item_id": dal.id, "quantity": 2},
         {"kind": "item", "food_item_id": roti.id, "quantity": 4})
    order = _place(customer_client, customer, total="1", subtotal="1", payment_status="paid",
                   discount="999", delivery_charge="0")
    assert order.subtotal == dal.price * 2 + roti.price * 4
    assert order.total == order.subtotal and order.discount == 0
    assert order.payment_status == "pending"  # COD - never "paid" from the browser
    assert order.status == "placed"
    snap = {i.name: i for i in order.items}
    assert snap["Dal Tadka"].unit_price == dal.price
    # prices change later - the order snapshot must not
    dal.price = Decimal("99")
    db.session.commit()
    db.session.expire_all()
    snap = {i.name: i for i in db.session.get(Order, order.id).items}
    assert snap["Dal Tadka"].unit_price == Decimal("25") and snap["Dal Tadka"].unit_price != dal.price


def test_delivery_checkout_with_new_address_and_coupon(customer_client, customer):
    _add(customer_client, {"kind": "item", "food_item_id": item_by_slug("dal-makhani").id, "quantity": 5})
    order = _place(customer_client, customer, fulfilment_type="delivery", address_id="new",
                   address_line="Flat 12, Sector 14", pincode="122001", coupon_code="TIFFIN10")
    assert order.fulfilment_type == "delivery" and order.zone is not None
    assert order.discount > 0 and order.coupon_code == "TIFFIN10"
    assert order.total == order.subtotal - order.discount + order.delivery_charge


def test_undeliverable_pincode_is_rejected(customer_client, customer):
    _add(customer_client, {"kind": "item", "food_item_id": item_by_slug("dal-makhani").id, "quantity": 1})
    r = customer_client.post("/checkout", data=checkout_form(
        customer, fulfilment_type="delivery", address_id="new", address_line="Somewhere far", pincode="110001"))
    assert r.status_code == 200 and b"deliver to pincode" in r.data


def test_demo_payment_is_labelled_and_never_marked_paid(customer_client, customer):
    _add(customer_client, {"kind": "item", "food_item_id": item_by_slug("dal-fry").id, "quantity": 1})
    order = _place(customer_client, customer, payment_method="upi_demo")
    assert order.payment_status == "awaiting_payment"
    p = Payment.query.filter_by(order_id=order.id).one()
    r = customer_client.get(f"/pay/{p.id}")
    assert r.status_code == 200 and b"demo" in r.data.lower()
    # a failed simulation keeps the order unpaid
    customer_client.post(f"/pay/{p.id}/simulate", data={"outcome": "failure"})
    db.session.expire_all()
    assert db.session.get(Order, order.id).payment_status == "failed"
    r = customer_client.post(f"/orders/{order.id}/retry-payment", data={"payment_method": "upi_demo"})
    p = Payment.query.filter_by(order_id=order.id).order_by(Payment.id.desc()).first()
    customer_client.post(f"/pay/{p.id}/simulate", data={"outcome": "success"})
    db.session.expire_all()
    order = db.session.get(Order, order.id)
    assert order.payment_status == "demo_paid"  # labelled demo, never "paid"
    p = db.session.get(Payment, p.id)
    assert p.is_demo and p.status == "demo_paid"


def test_full_lifecycle_kitchen_then_admin(customer_client, kitchen_client, admin_client, customer):
    dal = item_by_slug("yellow-dal")
    _add(customer_client, {"kind": "item", "food_item_id": dal.id, "portion": "Large", "quantity": 2})
    order = _place(customer_client, customer)
    recipe = {ri.inventory_item_id: ri.quantity for ri in dal.recipe}
    before = {i: db.session.get(InventoryItem, i).quantity for i in recipe}
    factor = dal.get_portion("Large").quantity_factor

    # kitchen sees it and moves it along
    feed = kitchen_client.get("/kitchen/orders").get_json()
    assert any(o["id"] == order.id for o in feed["orders"])
    for status in ("accepted", "preparing", "ready"):
        r = kitchen_client.post(f"/kitchen/orders/{order.id}/status", json={"status": status})
        assert r.status_code == 200, r.get_json()
    db.session.expire_all()
    # inventory consumed on accept: recipe qty x portion factor x quantity
    for inv_id, per in recipe.items():
        assert db.session.get(InventoryItem, inv_id).quantity == before[inv_id] - per * factor * 2
    # skipping a stage is not allowed
    r = kitchen_client.post(f"/kitchen/orders/{order.id}/status", json={"status": "placed"})
    assert r.status_code == 400
    # takeaway: ready -> delivered (picked up) by admin; COD becomes paid on delivery
    r = admin_client.post(f"/admin/orders/{order.id}/status", data={"status": "delivered"})
    assert r.status_code == 302
    db.session.expire_all()
    order = db.session.get(Order, order.id)
    assert order.status == "delivered" and order.payment_status == "paid"
    assert [l.status for l in order.status_logs][-1] == "delivered"
    status = customer_client.get(f"/api/orders/{order.id}/status").get_json()
    assert status["status"] == "delivered"


def test_cancel_restores_stock_and_customer_limits(customer_client, kitchen_client, admin_client, customer):
    dal = item_by_slug("yellow-dal")
    _add(customer_client, {"kind": "item", "food_item_id": dal.id, "quantity": 1})
    order = _place(customer_client, customer)
    inv_id = dal.recipe[0].inventory_item_id
    start = db.session.get(InventoryItem, inv_id).quantity
    kitchen_client.post(f"/kitchen/orders/{order.id}/status", json={"status": "accepted"})
    db.session.expire_all()
    assert db.session.get(InventoryItem, inv_id).quantity < start
    # customer can no longer cancel once accepted
    customer_client.post(f"/orders/{order.id}/cancel")
    db.session.expire_all()
    assert db.session.get(Order, order.id).status == "accepted"
    # admin can, with a reason; stock is restored
    admin_client.post(f"/admin/orders/{order.id}/cancel", data={"reason": "Ran out of gas"})
    db.session.expire_all()
    o = db.session.get(Order, order.id)
    assert o.status == "cancelled" and o.cancel_reason == "Ran out of gas"
    assert db.session.get(InventoryItem, inv_id).quantity == start
    assert o.payment_status == "void"


def test_customer_cancel_while_placed(customer_client, customer):
    _add(customer_client, {"kind": "item", "food_item_id": item_by_slug("dal-fry").id, "quantity": 1})
    order = _place(customer_client, customer)
    customer_client.post(f"/orders/{order.id}/cancel", data={"reason": "Changed my mind"})
    db.session.expire_all()
    assert db.session.get(Order, order.id).status == "cancelled"


def test_unpaid_demo_order_cannot_be_accepted(customer_client, kitchen_client, customer):
    _add(customer_client, {"kind": "item", "food_item_id": item_by_slug("dal-fry").id, "quantity": 1})
    order = _place(customer_client, customer, payment_method="online_demo")
    r = kitchen_client.post(f"/kitchen/orders/{order.id}/status", json={"status": "accepted"})
    assert r.status_code == 400
    db.session.expire_all()
    assert db.session.get(Order, order.id).status == "placed"


def test_reorder_uses_current_prices(customer_client, customer):
    roti = item_by_slug("butter-roti")
    _add(customer_client, {"kind": "item", "food_item_id": roti.id, "quantity": 3})
    order = _place(customer_client, customer)
    roti.price = roti.price + 2
    db.session.commit()
    customer_client.post(f"/orders/{order.id}/reorder")
    cart = customer_client.get("/api/cart").get_json()
    assert Decimal(cart["quote"]["subtotal"]) == roti.price * 3
