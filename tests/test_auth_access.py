"""Registration, login and role-based access control."""
from extensions import db
from tests.conftest import checkout_form, item_by_slug, login


def test_register_creates_customer_and_ignores_role_field(client):
    r = client.post("/register", data={
        "name": "Test User", "email": "new@example.com", "phone": "9876500000",
        "password": "Secret123", "confirm_password": "Secret123", "role": "admin",
    })
    assert r.status_code == 302
    from models import User
    u = User.query.filter_by(email="new@example.com").one()
    assert u.role == "customer"
    assert u.password_hash != "Secret123" and u.check_password("Secret123")


def test_register_rejects_weak_password_and_duplicate_email(client):
    r = client.post("/register", data={"name": "A B", "email": "x@example.com", "phone": "9876500000",
                                       "password": "short", "confirm_password": "short"})
    assert r.status_code == 200 and b"at least 8 characters" in r.data
    r = client.post("/register", data={"name": "A B", "email": "customer@tiffin.local", "phone": "9876500000",
                                       "password": "Secret123", "confirm_password": "Secret123"})
    assert b"already exists" in r.data


def test_login_logout(client):
    assert login(client, "customer@tiffin.local", "wrong-pass").status_code == 200
    r = login(client, "customer@tiffin.local", "Customer@123")
    assert r.status_code == 302
    assert client.get("/orders").status_code == 200
    client.post("/logout")
    assert client.get("/orders").status_code == 302  # back to login


def test_roles_redirect_to_their_dashboards(app):
    for email, pw, target in [("admin@tiffin.local", "Admin@123", "/admin"),
                              ("kitchen@tiffin.local", "Kitchen@123", "/kitchen")]:
        c = app.test_client()
        r = login(c, email, pw)
        assert target in r.headers["Location"]


def test_anonymous_cannot_reach_protected_pages(client):
    for url in ["/admin/", "/kitchen/", "/cart", "/checkout", "/profile"]:
        r = client.get(url)
        assert r.status_code == 302 and "/login" in r.headers["Location"], url
    assert client.get("/api/cart").status_code == 401


def test_customer_cannot_access_admin_or_kitchen(customer_client):
    for url in ["/admin/", "/admin/food", "/admin/orders", "/admin/reports/export?kind=sales", "/kitchen/",
                "/kitchen/orders"]:
        assert customer_client.get(url).status_code == 403, url
    assert customer_client.get("/api/admin/analytics").status_code == 403


def test_kitchen_cannot_do_admin_operations(kitchen_client, app):
    assert kitchen_client.get("/admin/").status_code == 403
    item = item_by_slug("plain-roti")
    assert kitchen_client.post(f"/admin/food/{item.id}/delete").status_code == 403
    assert kitchen_client.post("/admin/coupons", data={"code": "HACK", "discount_type": "fixed",
                                                       "value": "999"}).status_code == 403
    from models import Coupon
    assert Coupon.query.filter_by(code="HACK").first() is None
    assert kitchen_client.get("/kitchen/").status_code == 200


def test_kitchen_cannot_cancel_orders(kitchen_client, app):
    from models import Order
    o = Order.query.filter_by(status="placed").first()
    r = kitchen_client.post(f"/kitchen/orders/{o.id}/status", json={"status": "cancelled"})
    assert r.status_code == 400
    assert db.session.get(Order, o.id).status == "placed"


def test_customer_cannot_view_other_customers_orders(customer_client, customer, other_customer):
    from models import Order
    theirs = Order.query.filter_by(user_id=other_customer.id).first()
    assert theirs is not None
    assert customer_client.get(f"/orders/{theirs.id}").status_code == 404
    assert customer_client.get(f"/api/orders/{theirs.id}/status").status_code == 404
    assert customer_client.post(f"/orders/{theirs.id}/cancel").status_code == 404
    assert customer_client.post(f"/pay/{theirs.id}").status_code in (404, 405)


def test_customer_cannot_use_another_customers_address(customer_client, customer, other_customer):
    from models import Address
    customer_client.post("/api/cart/add", json={"lines": [
        {"kind": "item", "food_item_id": item_by_slug("plain-roti").id, "quantity": 2}]})
    addr = Address.query.filter_by(user_id=other_customer.id).first()
    assert addr is not None
    data = checkout_form(customer, fulfilment_type="delivery", address_id=str(addr.id))
    r = customer_client.post("/checkout", data=data)
    assert b"Invalid delivery address" in r.data
    from models import Order
    assert Order.query.filter_by(user_id=customer.id, address_line=addr.line1).count() == 0
