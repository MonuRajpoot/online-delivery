from urllib.parse import urlparse

from flask import Blueprint, current_app, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user

from extensions import db
from models import User
from utils import ValidationError, clean_email, clean_phone, clean_str

bp = Blueprint("auth", __name__)


def home_for(user):
    if user.role == "admin":
        return url_for("admin.dashboard")
    if user.role == "kitchen":
        return url_for("kitchen.dashboard")
    return url_for("customer.index")


def _safe_next(target):
    if not target:
        return None
    parsed = urlparse(target)
    if parsed.scheme or parsed.netloc or not target.startswith("/") or target.startswith("//"):
        return None
    return target


@bp.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        return redirect(home_for(current_user))
    form = request.form
    if request.method == "POST":
        try:
            name = clean_str(form.get("name"), "Name", max_len=120, min_len=2)
            email = clean_email(form.get("email"))
            phone = clean_phone(form.get("phone"))
            password = form.get("password") or ""
            if len(password) < 8 or not any(c.isdigit() for c in password) or not any(c.isalpha() for c in password):
                raise ValidationError("Password must be at least 8 characters and include a letter and a number.")
            if password != form.get("confirm_password"):
                raise ValidationError("Passwords do not match.")
            if User.query.filter_by(email=email).first():
                raise ValidationError("An account with this email already exists. Please log in.")
            user = User(name=name, email=email, phone=phone, role="customer")  # role is never user-supplied
            user.set_password(password)
            db.session.add(user)
            db.session.commit()
            session.clear()
            login_user(user)
            flash(f"Welcome, {user.first_name}! Use WELCOME50 for ₹50 off your first order.", "success")
            return redirect(url_for("customer.build_tiffin"))
        except ValidationError as e:
            db.session.rollback()
            flash(str(e), "danger")
    return render_template("auth/register.html", form=form)


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(home_for(current_user))
    form = request.form
    if request.method == "POST":
        email = (form.get("email") or "").strip().lower()
        password = form.get("password") or ""
        user = User.query.filter_by(email=email).first()
        if user and user.is_demo and current_app.config.get("APP_ENV") == "production":
            flash("Demo accounts are disabled in production.", "danger")
        elif user and user.check_password(password):
            if not user.active:
                flash("This account has been deactivated. Please contact support.", "danger")
            else:
                session.clear()  # prevent session fixation
                login_user(user, remember=form.get("remember") == "on")
                flash(f"Welcome back, {user.first_name}!", "success")
                nxt = _safe_next(request.args.get("next"))
                return redirect(nxt or home_for(user))
        else:
            flash("Invalid email or password.", "danger")
    return render_template("auth/login.html", form=form, show_demo=current_app.config.get("APP_ENV") != "production")


@bp.route("/logout", methods=["POST"])
@login_required
def logout():
    logout_user()
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("customer.index"))
