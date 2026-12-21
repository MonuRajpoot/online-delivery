import os
from datetime import timedelta

from dotenv import load_dotenv

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))


def _database_url():
    """DATABASE_URL from the host, normalised for SQLAlchemy + psycopg 3 (Render/Heroku give postgres://)."""
    url = (os.environ.get("DATABASE_URL") or "").strip()
    if not url:
        return "sqlite:///" + os.path.join(BASE_DIR, "instance", "tiffin.db")
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


class Config:
    APP_ENV = os.environ.get("APP_ENV", "development").strip().lower()
    SECRET_KEY = os.environ.get("SECRET_KEY") or None

    SQLALCHEMY_DATABASE_URI = _database_url()
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True, "pool_recycle": 280}  # survive idle DB disconnects
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # Session / cookie hardening
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.environ.get("SESSION_COOKIE_SECURE", "0") == "1"
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = "Lax"
    REMEMBER_COOKIE_DURATION = timedelta(days=7)
    PERMANENT_SESSION_LIFETIME = timedelta(hours=12)

    WTF_CSRF_TIME_LIMIT = None
    MAX_CONTENT_LENGTH = 2 * 1024 * 1024  # 2 MB uploads
    UPLOAD_FOLDER = os.path.join(BASE_DIR, "static", "uploads")

    PAYMENT_MODE = os.environ.get("PAYMENT_MODE", "demo").strip().lower()
    AUTO_SEED = os.environ.get("AUTO_SEED", "1") == "1"

    BUSINESS_NAME = "Dynamic Tiffin Centre"
    BUSINESS_TAGLINE = "Your Food. Your Choice. Your Budget."
    BUSINESS_CITY = "Gurugram, Haryana"
    BUSINESS_PHONE = "+91 98XXX XXXXX (demo)"
    OPEN_HOUR = 10   # orders accepted from 10:00
    CLOSE_HOUR = 22  # until 22:00
    MAX_ADVANCE_DAYS = 7


class TestConfig(Config):
    TESTING = True
    APP_ENV = "testing"
    SECRET_KEY = "test-secret"
    WTF_CSRF_ENABLED = False
    AUTO_SEED = False
    PAYMENT_MODE = "demo"
