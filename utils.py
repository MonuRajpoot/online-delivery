"""Shared helpers: time (IST), money parsing/formatting, validation, auth decorators, uploads."""
import os
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from functools import wraps

from flask import abort, current_app, jsonify, request
from flask_login import current_user
from werkzeug.utils import secure_filename

IST = timezone(timedelta(hours=5, minutes=30))  # India has no DST
TWO = Decimal("0.01")


class ValidationError(Exception):
    """Raised for any user-facing business-rule / input validation failure."""


# --------------------------------------------------------------------------- time
def now_ist():
    """Naive datetime in Indian Standard Time (all timestamps are stored in IST)."""
    return datetime.now(IST).replace(tzinfo=None)


def today_ist():
    return now_ist().date()


# --------------------------------------------------------------------------- money
def to_money(value):
    """Convert to a 2-dp Decimal. Never goes through float."""
    if isinstance(value, Decimal):
        d = value
    else:
        d = Decimal(str(value).strip())
    if not d.is_finite():
        raise InvalidOperation("not finite")
    return d.quantize(TWO, rounding=ROUND_HALF_UP)


def fmt_inr(value, decimals=None):
    """Format as Indian Rupees with Indian digit grouping: ₹1,23,456.50"""
    if value is None:
        value = 0
    d = to_money(value)
    negative = d < 0
    d = abs(d)
    whole, frac = f"{d:.2f}".split(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join(groups + [tail])
    show_frac = frac != "00" if decimals is None else decimals
    out = f"₹{whole}.{frac}" if show_frac else f"₹{whole}"
    return f"-{out}" if negative else out


# --------------------------------------------------------------------------- parsing
def clean_str(value, field, required=True, max_len=255, min_len=0):
    v = (value or "").strip()
    if required and not v:
        raise ValidationError(f"{field} is required.")
    if len(v) > max_len:
        raise ValidationError(f"{field} must be at most {max_len} characters.")
    if v and len(v) < min_len:
        raise ValidationError(f"{field} must be at least {min_len} characters.")
    return v


def parse_money(value, field, min_value=Decimal("0"), max_value=Decimal("1000000"), required=True):
    if value in (None, ""):
        if required:
            raise ValidationError(f"{field} is required.")
        return None
    try:
        d = to_money(value)
    except (InvalidOperation, ValueError, TypeError):
        raise ValidationError(f"{field} must be a valid amount.")
    if min_value is not None and d < min_value:
        raise ValidationError(f"{field} must be at least {min_value}.")
    if max_value is not None and d > max_value:
        raise ValidationError(f"{field} is too large.")
    return d


def parse_decimal(value, field, min_value=Decimal("0"), places="0.001", required=True, allow_zero=True):
    if value in (None, ""):
        if required:
            raise ValidationError(f"{field} is required.")
        return None
    try:
        d = Decimal(str(value).strip()).quantize(Decimal(places), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError, TypeError):
        raise ValidationError(f"{field} must be a number.")
    if not d.is_finite():
        raise ValidationError(f"{field} must be a number.")
    if min_value is not None and d < min_value:
        raise ValidationError(f"{field} must be at least {min_value}.")
    if not allow_zero and d == 0:
        raise ValidationError(f"{field} must be greater than zero.")
    return d


def parse_int(value, field, min_value=None, max_value=None, required=True, default=None):
    if value in (None, ""):
        if required:
            raise ValidationError(f"{field} is required.")
        return default
    try:
        if isinstance(value, bool):
            raise ValueError
        if isinstance(value, float) and not value.is_integer():
            raise ValueError
        i = int(str(value).strip())
    except (ValueError, TypeError):
        raise ValidationError(f"{field} must be a whole number.")
    if min_value is not None and i < min_value:
        raise ValidationError(f"{field} must be at least {min_value}.")
    if max_value is not None and i > max_value:
        raise ValidationError(f"{field} must be at most {max_value}.")
    return i


def parse_date(value, field, required=True):
    if not value:
        if required:
            raise ValidationError(f"{field} is required.")
        return None
    if isinstance(value, date):
        return value
    try:
        return datetime.strptime(str(value).strip(), "%Y-%m-%d").date()
    except ValueError:
        raise ValidationError(f"{field} must be a valid date (YYYY-MM-DD).")


PHONE_RE = re.compile(r"^[6-9]\d{9}$")
PINCODE_RE = re.compile(r"^[1-9]\d{5}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")


def clean_phone(value, required=True):
    v = re.sub(r"[\s\-]", "", value or "")
    if v.startswith("+91"):
        v = v[3:]
    if not v and not required:
        return ""
    if not PHONE_RE.match(v):
        raise ValidationError("Enter a valid 10-digit Indian mobile number.")
    return v


def clean_pincode(value):
    v = (value or "").strip()
    if not PINCODE_RE.match(v):
        raise ValidationError("Enter a valid 6-digit pincode.")
    return v


def clean_email(value):
    v = (value or "").strip().lower()
    if not EMAIL_RE.match(v) or len(v) > 160:
        raise ValidationError("Enter a valid email address.")
    return v


def slugify(text):
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return s or uuid.uuid4().hex[:8]


def checkbox(form, name):
    return form.get(name) in ("on", "1", "true", "yes", True)


# --------------------------------------------------------------------------- time slots
TIME_SLOTS = [
    ("ASAP", "As soon as possible (~45 min)"),
    ("12:00-13:00", "Lunch · 12:00 – 1:00 PM"),
    ("13:00-14:00", "Lunch · 1:00 – 2:00 PM"),
    ("14:00-15:00", "Lunch · 2:00 – 3:00 PM"),
    ("19:00-20:00", "Dinner · 7:00 – 8:00 PM"),
    ("20:00-21:00", "Dinner · 8:00 – 9:00 PM"),
    ("21:00-22:00", "Dinner · 9:00 – 10:00 PM"),
]
SLOT_LABELS = dict(TIME_SLOTS)
LUNCH_SLOTS = [s for s in TIME_SLOTS if s[0].startswith(("12", "13", "14"))]
DINNER_SLOTS = [s for s in TIME_SLOTS if s[0].startswith(("19", "20", "21"))]


def slot_start(day, slot):
    if not slot or slot == "ASAP":
        return None
    h, m = slot.split("-")[0].split(":")
    return datetime(day.year, day.month, day.day, int(h), int(m))


def validate_slot(day, slot, now=None):
    """Server-side delivery slot validation. Returns the slot string."""
    now = now or now_ist()
    if slot not in SLOT_LABELS:
        raise ValidationError("Please choose a valid time slot.")
    max_days = current_app.config.get("MAX_ADVANCE_DAYS", 7)
    if day < now.date():
        raise ValidationError("Delivery date cannot be in the past.")
    if day > now.date() + timedelta(days=max_days):
        raise ValidationError(f"Orders can be scheduled at most {max_days} days ahead.")
    if slot == "ASAP":
        if day != now.date():
            raise ValidationError("'As soon as possible' is only available for today.")
        open_h = current_app.config.get("OPEN_HOUR", 10)
        close_h = current_app.config.get("CLOSE_HOUR", 22)
        if not (open_h <= now.hour and (now.hour, now.minute) < (close_h - 1, 30)):
            raise ValidationError("We are closed right now. Please pick a later time slot.")
        return slot
    start = slot_start(day, slot)
    if start - now < timedelta(minutes=30):
        raise ValidationError("That time slot is too soon or has passed. Please choose a later slot.")
    return slot


def available_slots(day, now=None):
    """[(key, label, is_available)] for a date, using exactly the same rules as validate_slot."""
    out = []
    for key, label in TIME_SLOTS:
        try:
            validate_slot(day, key, now)
            out.append((key, label, True))
        except ValidationError:
            out.append((key, label, False))
    return out


# --------------------------------------------------------------------------- auth
def role_required(*roles):
    """Require login and one of the given roles. JSON requests get JSON errors."""
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            wants_json = request.path.startswith("/api/") or request.is_json
            if not current_user.is_authenticated:
                if wants_json:
                    return jsonify(ok=False, error="Please log in."), 401
                from extensions import login_manager
                return login_manager.unauthorized()
            if current_user.role not in roles:
                if wants_json:
                    return jsonify(ok=False, error="You are not allowed to do that."), 403
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorator


# --------------------------------------------------------------------------- uploads
ALLOWED_IMAGE_EXT = {"png", "jpg", "jpeg", "webp"}
_SIGNATURES = {
    "png": [b"\x89PNG\r\n\x1a\n"],
    "jpg": [b"\xff\xd8\xff"],
    "jpeg": [b"\xff\xd8\xff"],
    "webp": [b"RIFF"],
}


def save_image(file_storage, subfolder="food"):
    """Validate (extension + magic bytes + size) and store an uploaded image.

    Returns a path relative to /static, or None if no file was supplied.
    """
    if not file_storage or not file_storage.filename:
        return None
    filename = secure_filename(file_storage.filename)
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in ALLOWED_IMAGE_EXT:
        raise ValidationError("Image must be a PNG, JPG or WEBP file.")
    head = file_storage.stream.read(16)
    file_storage.stream.seek(0)
    if not any(head.startswith(sig) for sig in _SIGNATURES[ext]):
        raise ValidationError("The uploaded file is not a valid image.")
    if ext == "webp" and head[8:12] != b"WEBP":
        raise ValidationError("The uploaded file is not a valid WEBP image.")
    folder = os.path.join(current_app.config["UPLOAD_FOLDER"], subfolder)
    os.makedirs(folder, exist_ok=True)
    new_name = f"{uuid.uuid4().hex}.{ext}"
    file_storage.save(os.path.join(folder, new_name))
    return f"uploads/{subfolder}/{new_name}"
