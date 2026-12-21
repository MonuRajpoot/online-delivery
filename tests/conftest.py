"""Shared fixtures. Each test gets its own copy of a database seeded once per test session."""
import os
import shutil
import sys
from datetime import timedelta

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app import create_app  # noqa: E402
from config import TestConfig  # noqa: E402
from extensions import db  # noqa: E402


def _config(db_path, upload_dir):
    class C(TestConfig):
        SQLALCHEMY_DATABASE_URI = "sqlite:///" + db_path.replace("\\", "/")
        UPLOAD_FOLDER = upload_dir
        APP_ENV = "testing"
        PAYMENT_MODE = "demo"
    return C


@pytest.fixture(scope="session")
def seeded_db(tmp_path_factory):
    base = tmp_path_factory.mktemp("seed")
    path = str(base / "seed.db")
    app = create_app(_config(path, str(base / "uploads")))
    with app.app_context():
        db.create_all()
        from seed import seed_all
        seed_all()
        db.session.remove()
        db.engine.dispose()
    return path


@pytest.fixture
def app(seeded_db, tmp_path):
    path = str(tmp_path / "test.db")
    shutil.copy(seeded_db, path)
    app = create_app(_config(path, str(tmp_path / "uploads")))

    @app.before_request
    def _fresh_user():
        # The test keeps one app context open, which Flask reuses for every client request; drop the
        # user Flask-Login cached in `g` so each request authenticates from its own session cookie.
        from flask import g
        g.pop("_login_user", None)

    with app.test_request_context():  # services build notification links with url_for
        yield app
        db.session.remove()
        db.engine.dispose()


@pytest.fixture
def client(app):
    return app.test_client()


def login(client, email, password):
    return client.post("/login", data={"email": email, "password": password}, follow_redirects=False)


@pytest.fixture
def customer_client(app):
    c = app.test_client()
    r = login(c, "customer@tiffin.local", "Customer@123")
    assert r.status_code == 302
    return c


@pytest.fixture
def admin_client(app):
    c = app.test_client()
    assert login(c, "admin@tiffin.local", "Admin@123").status_code == 302
    return c


@pytest.fixture
def kitchen_client(app):
    c = app.test_client()
    assert login(c, "kitchen@tiffin.local", "Kitchen@123").status_code == 302
    return c


@pytest.fixture
def customer(app):
    from models import User
    return User.query.filter_by(email="customer@tiffin.local").one()


@pytest.fixture
def other_customer(app):
    from models import User
    return User.query.filter(User.role == "customer", User.email != "customer@tiffin.local").first()


def tomorrow():
    from utils import today_ist
    return today_ist() + timedelta(days=1)


def item_by_slug(slug):
    from models import FoodItem
    return FoodItem.query.filter_by(slug=slug).one()


def checkout_form(customer, **overrides):
    """A valid takeaway checkout for tomorrow lunch (independent of the current clock)."""
    data = {
        "fulfilment_type": "takeaway", "customer_name": customer.name, "phone": customer.phone or "9876543210",
        "scheduled_date": tomorrow().isoformat(), "time_slot": "13:00-14:00", "payment_method": "cod",
    }
    data.update(overrides)
    return data
