"""Every page renders for the roles allowed to see it (catches template errors)."""
from models import (DailySpecial, FoodItem, InventoryItem, MealPackage, Order, Subscription, SubscriptionPlan,
                    User)

PUBLIC = ["/", "/menu", "/menu?q=dal&sort=price_asc&diet=veg", "/packages", "/specials", "/about",
          "/build-tiffin", "/build-tiffin?budget=100", "/login", "/register", "/api/menu",
          "/api/budget-suggestions?budget=100"]


def _ok(client, url):
    r = client.get(url)
    assert r.status_code == 200, f"{url} -> {r.status_code}\n{r.data[:3000]!r}"
    return r


def test_public_pages(client):
    for url in PUBLIC:
        _ok(client, url)
    assert client.get("/no-such-page").status_code == 404


def test_customer_pages(customer_client, customer):
    _ok(customer_client, "/cart")  # empty-cart state
    item = FoodItem.query.filter_by(slug="dal-tadka").one()
    customer_client.post("/api/cart/add", json={"lines": [{"kind": "item", "food_item_id": item.id, "quantity": 2},
                                                          {"kind": "package", "package_id": MealPackage.query.first().id}]})
    for url in ["/", "/cart", "/checkout", "/orders", "/favorites", "/subscriptions", "/profile",
                "/profile?tab=addresses", "/profile?tab=wallet", "/profile?tab=offers", "/profile?tab=feedback",
                "/profile?tab=password", "/notifications", "/api/cart", "/build-tiffin"]:
        _ok(customer_client, url)
    fav = customer.favourites[0]
    _ok(customer_client, f"/build-tiffin?favourite={fav.id}")
    _ok(customer_client, f"/build-tiffin?package={MealPackage.query.first().id}")
    for o in Order.query.filter_by(user_id=customer.id).limit(10):
        _ok(customer_client, f"/orders/{o.id}")
        _ok(customer_client, f"/api/orders/{o.id}/status")
    for s in Subscription.query.filter_by(user_id=customer.id):
        _ok(customer_client, f"/subscriptions/{s.id}")
    for p in SubscriptionPlan.query:
        _ok(customer_client, f"/subscriptions/new/{p.id}")


def test_kitchen_pages(kitchen_client):
    for url in ["/kitchen/", "/kitchen/orders", "/kitchen/availability", "/kitchen/delivery-queue",
                "/notifications"]:
        _ok(kitchen_client, url)


def test_admin_pages(admin_client):
    urls = ["/admin/", "/admin/food", "/admin/food?q=dal", "/admin/food/new", "/admin/categories",
            "/admin/packages", "/admin/packages/new", "/admin/specials", "/admin/specials/new", "/admin/orders",
            "/admin/orders?status=placed&q=DT", "/admin/customers", "/admin/inventory",
            "/admin/inventory/movements", "/admin/costing", "/admin/finance", "/admin/finance?period=last90",
            "/admin/expenses", "/admin/coupons", "/admin/coupons?edit=1", "/admin/subscriptions",
            "/admin/subscriptions?status=paused", "/admin/zones", "/admin/reviews", "/admin/reports",
            "/api/admin/analytics", "/notifications",
            f"/admin/food/{FoodItem.query.first().id}/edit",
            f"/admin/packages/{MealPackage.query.first().id}/edit",
            f"/admin/specials/{DailySpecial.query.first().id}/edit",
            f"/admin/inventory/{InventoryItem.query.first().id}",
            f"/admin/customers/{User.query.filter_by(role='customer').first().id}"]
    for o in Order.query.order_by(Order.id.desc()).limit(15):
        urls.append(f"/admin/orders/{o.id}")
    for s in Subscription.query:
        urls.append(f"/admin/subscriptions/{s.id}")
    for url in urls:
        _ok(admin_client, url)
