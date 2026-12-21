from extensions import db
from models import Notification


def notify(user_id, title, message, link=None):
    db.session.add(Notification(user_id=user_id, title=title[:120], message=message[:500], link=link))


def notify_role(role, title, message, link=None):
    db.session.add(Notification(audience_role=role, title=title[:120], message=message[:500], link=link))


def unread_count(user):
    q = Notification.query.filter_by(is_read=False)
    if user.role == "customer":
        q = q.filter_by(user_id=user.id)
    else:
        q = q.filter((Notification.user_id == user.id) | (Notification.audience_role == user.role))
    return q.count()


def for_user(user, limit=30):
    q = Notification.query
    if user.role == "customer":
        q = q.filter_by(user_id=user.id)
    else:
        q = q.filter((Notification.user_id == user.id) | (Notification.audience_role == user.role))
    return q.order_by(Notification.created_at.desc()).limit(limit).all()
