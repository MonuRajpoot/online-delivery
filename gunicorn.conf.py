"""Gunicorn settings for Render (or any Linux host)."""
import os

bind = f"0.0.0.0:{os.environ.get('PORT', '10000')}"
workers = int(os.environ.get("WEB_CONCURRENCY", "2"))  # Render free instance: 512 MB RAM
threads = 2
timeout = 60
accesslog = "-"
errorlog = "-"


def on_starting(server):
    """Create tables, load the catalogue and staff accounts once, before any worker starts."""
    from app import create_app
    from bootstrap import bootstrap

    app = create_app()
    with app.app_context():
        for message in bootstrap():
            server.log.info("bootstrap: %s", message)
