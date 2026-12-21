"""Dynamic Tiffin Centre - run locally with:  python app.py"""
import os
import secrets
import sys

from flask import Flask, jsonify, render_template, request
from flask_login import current_user
from flask_wtf.csrf import CSRFError

BASE_DIR = os.path.abspath(os.path.dirname(__file__))


def _ensure_env_file():
    """First-run convenience: create .env with a random SECRET_KEY if missing."""
    env_path = os.path.join(BASE_DIR, ".env")
    if os.path.exists(env_path) or os.environ.get("APP_ENV", "").strip().lower() == "production":
        return  # hosts like Render provide real environment variables; never write a dev .env there
    example = os.path.join(BASE_DIR, ".env.example")
    content = open(example, encoding="utf-8").read() if os.path.exists(example) else "APP_ENV=development\n"
    content = content.replace("SECRET_KEY=change-me", f"SECRET_KEY={secrets.token_hex(32)}")
    with open(env_path, "w", encoding="utf-8") as f:
        f.write(content)
    print(" * Created .env with a freshly generated SECRET_KEY")


def create_app(config_object=None):
    if config_object is None:
        _ensure_env_file()
        from config import Config
        config_object = Config

    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(config_object)
    os.makedirs(app.instance_path, exist_ok=True)
    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

    if not app.config.get("SECRET_KEY") or app.config["SECRET_KEY"] == "change-me":
        if app.config.get("APP_ENV") == "production":
            raise RuntimeError("SECRET_KEY must be set in production.")
        app.config["SECRET_KEY"] = secrets.token_hex(32)
        print(" * WARNING: SECRET_KEY not set - using a temporary random key (sessions reset on restart).")
    if app.config.get("APP_ENV") == "production":
        app.config["SESSION_COOKIE_SECURE"] = True
        app.config["REMEMBER_COOKIE_SECURE"] = True
        app.config["PREFERRED_URL_SCHEME"] = "https"
        # Behind the host's HTTPS proxy (Render): trust exactly one hop of X-Forwarded-* headers
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    from extensions import csrf, db, login_manager, migrate
    db.init_app(app)
    migrate.init_app(app, db, render_as_batch=True)
    login_manager.init_app(app)
    csrf.init_app(app)

    import models  # noqa: F401  (register models)
    from models import User

    @login_manager.user_loader
    def load_user(user_id):
        try:
            return db.session.get(User, int(user_id))
        except (TypeError, ValueError):
            return None

    from routes.admin import bp as admin_bp
    from routes.api import bp as api_bp
    from routes.auth import bp as auth_bp
    from routes.customer import bp as customer_bp
    from routes.kitchen import bp as kitchen_bp
    from routes.payments import bp as payments_bp
    app.register_blueprint(auth_bp)
    app.register_blueprint(customer_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(kitchen_bp)
    app.register_blueprint(api_bp)
    app.register_blueprint(payments_bp)

    _register_template_helpers(app)
    _register_error_handlers(app)
    _register_security_headers(app)
    _register_cli(app)

    if app.config.get("AUTO_SEED") and app.config.get("APP_ENV") == "development":
        with app.app_context():
            db.create_all()
            from seed import seed_if_empty
            seed_if_empty()
    return app


def _register_template_helpers(app):
    from models import DailySpecial, Order
    from utils import SLOT_LABELS, fmt_inr, now_ist, today_ist

    app.jinja_env.filters["inr"] = fmt_inr
    app.jinja_env.filters["slot"] = lambda s: SLOT_LABELS.get(s, s or "")

    @app.template_filter("dt")
    def _dt(value, fmt="%d %b %Y, %I:%M %p"):
        return value.strftime(fmt) if value else "—"

    @app.context_processor
    def inject_globals():
        cart_count, unread = 0, 0
        if current_user.is_authenticated:
            from services.notifications import unread_count
            unread = unread_count(current_user)
            if current_user.role == "customer":
                from models import Cart
                cart = Cart.query.filter_by(user_id=current_user.id).first()
                cart_count = cart.item_count if cart else 0
        return {
            "business_name": app.config["BUSINESS_NAME"], "tagline": app.config["BUSINESS_TAGLINE"],
            "cart_count": cart_count, "unread_count": unread, "payment_mode": app.config["PAYMENT_MODE"],
            "app_env": app.config.get("APP_ENV"), "today": today_ist(), "now": now_ist(),
            "status_labels": Order.STATUS_LABELS, "day_names": DailySpecial.DAYS,
        }


def _register_error_handlers(app):
    from extensions import db

    def wants_json():
        return request.path.startswith("/api/") or request.is_json or \
            request.accept_mimetypes.best == "application/json"

    def render_error(code, title, message):
        if wants_json():
            return jsonify(ok=False, error=message), code
        return render_template("error.html", code=code, title=title, message=message), code

    @app.errorhandler(CSRFError)
    def csrf_error(e):
        return render_error(400, "Session expired", "Your form session expired. Please go back, refresh and try again.")

    @app.errorhandler(403)
    def forbidden(e):
        return render_error(403, "Access denied", "You don't have permission to view this page.")

    @app.errorhandler(404)
    def not_found(e):
        return render_error(404, "Page not found", "We couldn't find what you were looking for.")

    @app.errorhandler(413)
    def too_large(e):
        return render_error(413, "File too large", "Uploads must be smaller than 2 MB.")

    @app.errorhandler(500)
    def server_error(e):
        db.session.rollback()
        return render_error(500, "Something went wrong", "An unexpected error occurred. Please try again.")


def _register_security_headers(app):
    @app.after_request
    def headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        return resp


def _register_cli(app):
    @app.cli.command("seed")
    def seed_cmd():
        """Drop all tables, recreate and load sample data."""
        from seed import reset_and_seed
        reset_and_seed()
        print("Database reset and seeded.")

    @app.cli.command("init-db")
    def init_db_cmd():
        """Create tables (without sample data)."""
        from extensions import db
        db.create_all()
        print("Tables created.")


if __name__ == "__main__":
    app = create_app()
    port = int(os.environ.get("PORT", "5050"))
    debug = app.config.get("APP_ENV") == "development"
    print(f" * Dynamic Tiffin Centre running on http://127.0.0.1:{port}")
    app.run(host="127.0.0.1", port=port, debug=debug)
