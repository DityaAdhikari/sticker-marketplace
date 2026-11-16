"""Account bookkeeping: registration and login tracking, the activity
log, blocking, and anonymising deleted accounts.

Passwords never leave the User row here: nothing in this module reads,
logs or returns password_hash, except to overwrite it on deletion.
"""

import re
import secrets
from datetime import datetime, timedelta

from werkzeug.security import generate_password_hash

import security

from models import (db, UserAccount, LoginEvent, AccountEvent, Wishlist, CartItem, Follow,
                    ProductReview, Design, SecurityEvent, AuthToken, EmailVerification)


# Nepal Standard Time is UTC+5:45 all year (no daylight saving)
NPT = timedelta(hours=5, minutes=45)

EVENT_LABELS = {
    "registered": "Registered",
    "password_changed": "Changed their password",
    "email_changed": "Changed their email",
    "blocked": "Account blocked",
    "reactivated": "Account reactivated",
    "deletion_requested": "Deletion requested",
    "deletion_cancelled": "Deletion request cancelled",
    "deleted": "Personal data deleted",
    "note_added": "Admin note added",
    "unlocked": "Login lockout cleared",
    "profile_edited": "Details edited",
    "reset_sent": "Password reset link sent",
    "email_marked_verified": "Email marked verified",
    "signed_out_everywhere": "Signed out of all devices",
    "staff_role": "Staff role changed",
    "staff_removed": "Staff access removed",
}


def state_for(user):
    """The user's UserAccount, created on first use."""
    if user.account_state is None:
        user.account_state = UserAccount()
    return user.account_state


def log_event(user, kind, detail=None, actor=None):
    db.session.add(AccountEvent(
        user_id=user.id,
        actor_id=actor.id if actor else None,
        kind=kind,
        detail=(detail or None) and detail[:500],
    ))


def is_blocked(user):
    return bool(user and user.account_state and user.account_state.blocked)


def device_label(user_agent):
    """'Chrome on Windows 10/11' from a User-Agent string."""
    if not user_agent:
        return "Unknown device"
    _, browser, system = security.parse_user_agent(user_agent)
    return f"{browser} on {system}"


def npt(when, with_time=True):
    """UTC datetime -> '06 Nov 2026, 02:14 PM' in Nepal time."""
    if not when:
        return ""
    local = when + NPT
    return local.strftime("%d %b %Y, %I:%M %p" if with_time else "%d %b %Y")


def anonymise(user, admin, refresh_rating):
    """Remove a customer's personal data but keep their orders, which the
    shop's records need. The account can't be logged into afterwards."""
    touched = {review.sticker for review in ProductReview.query.filter_by(user_id=user.id)}
    old_email = user.email

    Wishlist.query.filter_by(user_id=user.id).delete()
    CartItem.query.filter_by(user_id=user.id).delete()
    Follow.query.filter_by(user_id=user.id).delete()
    ProductReview.query.filter_by(user_id=user.id).delete()
    Design.query.filter_by(user_id=user.id).delete()
    db.session.flush()
    for sticker in touched:
        refresh_rating(sticker)

    user.name = "Deleted user"
    user.email = f"deleted-{user.id}@deleted.invalid"
    user.password_hash = generate_password_hash(secrets.token_hex(32))
    user.profile_image = None
    user.bio = None
    user.location = None

    state = state_for(user)
    now = datetime.utcnow()
    state.deleted_at = now
    state.blocked = True
    state.blocked_at = state.blocked_at or now
    state.blocked_reason = "Account deleted"
    state.last_login_ip = None
    # Login and security logs hold the email, IPs and devices: personal
    # data too. Attempts typed with their email are removed as well.
    LoginEvent.query.filter(db.or_(LoginEvent.user_id == user.id, LoginEvent.email == old_email.lower())).delete(
        synchronize_session=False)
    SecurityEvent.query.filter(db.or_(SecurityEvent.user_id == user.id, SecurityEvent.email == old_email.lower())).delete(
        synchronize_session=False)
    AuthToken.query.filter_by(user_id=user.id).delete()
    EmailVerification.query.filter_by(user_id=user.id).delete()
    log_event(user, "deleted", "Name, email, photo, wishlist, reviews and login and security logs removed; orders kept.", admin)
