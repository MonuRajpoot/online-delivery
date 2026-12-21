"""Production start-up: create tables, load the menu catalogue once, and create staff accounts.

Runs once in the gunicorn master process before workers start (see gunicorn.conf.py), so workers never race
each other. Safe to run on every deploy: it only adds what is missing and never resets a password.

Environment variables
---------------------
ADMIN_EMAIL / ADMIN_PASSWORD        first admin account (required for a usable deployment)
KITCHEN_EMAIL / KITCHEN_PASSWORD    optional kitchen-staff account
ADMIN_NAME / KITCHEN_NAME           optional display names
Passwords need 10+ characters with a letter and a number. The local demo passwords are refused.

No sample customers, orders, expenses or demo accounts are created in production.
"""
import os
from decimal import Decimal

from extensions import db
from models import FoodCategory, InventoryItem, User

WEAK = {"admin@123", "kitchen@123", "customer@123", "sample@123"}


def _strong(pw):
    return (len(pw) >= 10 and any(c.isdigit() for c in pw) and any(c.isalpha() for c in pw)
            and pw.lower() not in WEAK)


def _ensure_staff(role, email_var, password_var, name_var, default_name):
    email = (os.environ.get(email_var) or "").strip().lower()
    password = os.environ.get(password_var) or ""
    if not email:
        return f"{role}: {email_var} not set - skipped"
    existing = User.query.filter(db.func.lower(User.email) == email).first()
    if existing:
        if existing.role != role:
            return f"{role}: {email} already exists with role '{existing.role}' - left unchanged"
        return f"{role}: {email} already exists"
    if not _strong(password):
        return f"{role}: {password_var} missing or too weak (10+ chars, letters and numbers) - account NOT created"
    u = User(name=(os.environ.get(name_var) or default_name).strip()[:120], email=email, role=role, is_demo=False)
    u.set_password(password)
    db.session.add(u)
    return f"{role}: created {email}"


def bootstrap():
    from seed import seed_catalogue
    from services import inventory

    db.create_all()
    messages = []
    if FoodCategory.query.first() is None:
        seed_catalogue(include_samples=False)
        # Opening stock so the kitchen can start; admins adjust it from Inventory with real counts.
        for it in InventoryItem.query.all():
            target = Decimal(str(getattr(it, "_final", 0) or 0))
            if target > 0:
                inventory.record_movement(it, target, "opening", unit_cost=it.purchase_price,
                                          total_cost=(target * it.purchase_price).quantize(Decimal("0.01")),
                                          note="Opening stock (starting estimate - update with a real count)")
        messages.append("catalogue: menu, packages, specials, plans, zones, ingredients and coupons loaded")
    messages.append(_ensure_staff("admin", "ADMIN_EMAIL", "ADMIN_PASSWORD", "ADMIN_NAME", "Administrator"))
    messages.append(_ensure_staff("kitchen", "KITCHEN_EMAIL", "KITCHEN_PASSWORD", "KITCHEN_NAME", "Kitchen Staff"))
    db.session.commit()
    if not User.query.filter_by(role="admin").first():
        messages.append("WARNING: no admin account exists - set ADMIN_EMAIL and ADMIN_PASSWORD and redeploy")
    return messages


if __name__ == "__main__":
    from app import create_app
    app = create_app()
    with app.app_context():
        for m in bootstrap():
            print(" * bootstrap:", m)
