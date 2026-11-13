"""Login logging and account security.

Every login attempt is a new row in login_logs; other security events
(lockouts, password resets, new devices, email verification, logouts,
suspicious activity) go to security_events.

Privacy: full IP addresses and raw User-Agent strings are kept only for
IP_RETENTION_DAYS, then the IP is masked (e.g. 27.34.xxx.xxx) and the
User-Agent dropped. Logs older than LOG_RETENTION_DAYS are deleted. IPs
are never turned into locations: they say little about where someone is.
"""

import hashlib
import ipaddress
import os
import re
import secrets
import smtplib
from datetime import datetime, timedelta
from email.message import EmailMessage

from flask import current_app, session
from sqlalchemy import func

from models import db, User, LoginEvent, SecurityEvent, AuthToken, EmailVerification


def env_days(name, default):
    try:
        return max(1, int(os.environ.get(name, default)))
    except ValueError:
        return default


IP_RETENTION = timedelta(days=env_days("IP_RETENTION_DAYS", 30))
LOG_RETENTION = timedelta(days=env_days("LOG_RETENTION_DAYS", 365))

# Lock an email after this many wrong passwords within the window
LOCKOUT_THRESHOLD = 5
LOCKOUT_WINDOW = timedelta(minutes=15)
LOCKOUT_DURATION = timedelta(minutes=15)

# One IP failing on this many different emails looks like credential stuffing
STUFFING_THRESHOLD = 5

RESET_TTL = timedelta(hours=1)
VERIFY_TTL = timedelta(hours=24)
RESET_REQUESTS_PER_HOUR = 3

FAILED_RESULTS = ("wrong_password", "unknown_account")

EVENT_KINDS = {
    "lockout": "Account locked",
    "unlocked": "Unlocked by admin",
    "password_reset_requested": "Password reset requested",
    "password_reset_completed": "Password reset completed",
    "new_device": "New device login",
    "email_verification_sent": "Verification email sent",
    "email_verified": "Email verified",
    "logout": "Logged out",
    "suspicious": "Suspicious activity",
}

RESULT_LABELS = {
    "ok": "Successful",
    "wrong_password": "Failed: wrong password",
    "unknown_account": "Failed: no such account",
    "locked": "Refused: locked",
    "blocked": "Refused: blocked account",
}


# ---------------------------------------------------------------- Devices

def parse_user_agent(user_agent):
    """(device_type, browser, os) from a User-Agent string. Browsers report
    Windows 11 as 'Windows NT 10.0', so both show as 'Windows 10/11'."""
    ua = user_agent or ""
    if not ua:
        return "Unknown", "Unknown", "Unknown"

    if re.search(r"bot|crawler|spider|curl|python-requests|wget", ua, re.I):
        device = "Bot / script"
    elif re.search(r"iPad|Tablet", ua) or (re.search(r"Android", ua) and not re.search(r"Mobile", ua)):
        device = "Tablet"
    elif re.search(r"Mobile|iPhone|Android", ua):
        device = "Mobile"
    elif re.search(r"Windows|Macintosh|X11|Linux|CrOS", ua):
        device = "Desktop"
    else:
        device = "Unknown"

    browser = next((name for pattern, name in (
        (r"Edg/", "Edge"), (r"OPR/|Opera", "Opera"), (r"SamsungBrowser", "Samsung Internet"),
        (r"Firefox/|FxiOS", "Firefox"), (r"Chrome/|CriOS", "Chrome"), (r"Safari/", "Safari"),
    ) if re.search(pattern, ua)), "Unknown")

    windows = re.search(r"Windows NT (\d+\.\d+)", ua)
    android = re.search(r"Android (\d+)", ua)
    ios = re.search(r"(?:iPhone|CPU) OS (\d+)", ua)
    if windows:
        system = {"10.0": "Windows 10/11", "6.3": "Windows 8.1", "6.2": "Windows 8", "6.1": "Windows 7"}.get(
            windows.group(1), "Windows")
    elif android:
        system = f"Android {android.group(1)}"
    elif ios:
        system = f"iOS {ios.group(1)}"
    elif "CrOS" in ua:
        system = "ChromeOS"
    elif "Mac OS X" in ua or "Macintosh" in ua:
        system = "macOS"
    elif "Linux" in ua:
        system = "Linux"
    else:
        system = "Unknown"

    return device, browser, system


# ---------------------------------------------------------------- IP addresses

def client_ip(request):
    # The direct peer only: X-Forwarded-For can be forged unless a trusted
    # proxy sets it, and the app isn't configured behind one
    return (request.remote_addr or "")[:45] or None


def mask_ip(ip):
    """27.34.10.10 -> 27.34.xxx.xxx; IPv6 keeps its first three groups."""
    if not ip:
        return ip
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return "masked"
    if address.version == 4:
        first, second = ip.split(".")[:2]
        return f"{first}.{second}.xxx.xxx"
    groups = address.exploded.split(":")[:3]
    return ":".join(group.lstrip("0") or "0" for group in groups) + ":xxxx::"


def shown_ip(row, full=False):
    """What an admin sees: masked unless `full` and still within retention."""
    if not row.ip:
        return "—"
    if row.ip_masked or not full:
        return row.ip if row.ip_masked else mask_ip(row.ip)
    return row.ip


_last_minimised = None


def enforce_retention(force=False):
    """Mask old IPs, drop old User-Agents and delete expired logs. Cheap
    enough to call on admin page loads; runs at most every 10 minutes."""
    global _last_minimised
    now = datetime.utcnow()
    if not force and _last_minimised and now - _last_minimised < timedelta(minutes=10):
        return
    _last_minimised = now

    cutoff = now - IP_RETENTION
    for model in (LoginEvent, SecurityEvent):
        for row in model.query.filter(model.ip_masked.is_(False), model.created_at < cutoff, model.ip.isnot(None)):
            row.ip = mask_ip(row.ip)
            row.ip_masked = True
        model.query.filter(model.ip_masked.is_(False), model.created_at < cutoff, model.ip.is_(None)).update(
            {"ip_masked": True}, synchronize_session=False)
    LoginEvent.query.filter(LoginEvent.created_at < cutoff, LoginEvent.user_agent.isnot(None)).update(
        {"user_agent": None}, synchronize_session=False)

    old = now - LOG_RETENTION
    SecurityEvent.query.filter(SecurityEvent.created_at < old).delete(synchronize_session=False)
    LoginEvent.query.filter(LoginEvent.created_at < old).delete(synchronize_session=False)
    AuthToken.query.filter(AuthToken.expires_at < now - timedelta(days=7)).delete(synchronize_session=False)
    db.session.commit()


# ---------------------------------------------------------------- Events

def add_event(kind, user=None, email=None, detail=None, severity="info", request=None, login=None):
    event = SecurityEvent(
        user_id=user.id if user else None,
        email=(email or (user.email if user else None) or "")[:120] or None,
        kind=kind,
        severity=severity,
        detail=(detail or None) and detail[:500],
        ip=client_ip(request) if request else None,
        login_log_id=login.id if login else None,
    )
    db.session.add(event)
    return event


def lockout_until(email, now=None):
    """When the email's lockout ends, or None if it isn't locked. Counted
    per typed email, so unknown emails lock exactly like real ones and the
    lockout message doesn't reveal which accounts exist."""
    now = now or datetime.utcnow()
    if not email:
        return None

    since = now - LOCKOUT_WINDOW - LOCKOUT_DURATION
    # A success, an admin unlock or a password reset starts the count afresh
    last_success = db.session.query(func.max(LoginEvent.created_at)).filter(
        LoginEvent.email == email, LoginEvent.result == "ok").scalar()
    last_reset = db.session.query(func.max(SecurityEvent.created_at)).filter(
        SecurityEvent.email == email, SecurityEvent.kind.in_(("unlocked", "password_reset_completed"))).scalar()
    since = max(t for t in (since, last_success, last_reset) if t)

    failures = [row.created_at for row in LoginEvent.query.filter(
        LoginEvent.email == email, LoginEvent.result.in_(FAILED_RESULTS), LoginEvent.created_at > since
    ).order_by(LoginEvent.created_at.desc()).limit(LOCKOUT_THRESHOLD)]

    if len(failures) < LOCKOUT_THRESHOLD or failures[0] - failures[-1] > LOCKOUT_WINDOW:
        return None
    until = failures[0] + LOCKOUT_DURATION
    return until if until > now else None


def record_attempt(request, email, user, result):
    """Write one login_logs row and raise any lockout / new-device /
    suspicious events it causes. Returns the LoginEvent."""
    user_agent = (request.headers.get("User-Agent") or "")[:255] or None
    device, browser, system = parse_user_agent(user_agent)
    now = datetime.utcnow()
    ip = client_ip(request)

    login = LoginEvent(
        user_id=user.id if user else None,
        email=(email or "")[:120] or None,
        success=result == "ok",
        result=result,
        ip=ip,
        user_agent=user_agent,
        device_type=device,
        browser=browser,
        os=system,
        created_at=now,
    )

    if result == "ok":
        login.session_ref = secrets.token_hex(16)
        earlier = LoginEvent.query.filter(LoginEvent.user_id == user.id, LoginEvent.result == "ok")
        if earlier.first() and not earlier.filter(
            LoginEvent.device_type == device, LoginEvent.browser == browser, LoginEvent.os == system
        ).first():
            login.new_device = True

    db.session.add(login)
    db.session.flush()

    if login.new_device:
        add_event("new_device", user=user, request=request, login=login,
                  severity="warning" if user.role == "admin" else "info",
                  detail=f"{browser} on {system} ({device})")
        recent_failures = LoginEvent.query.filter(
            LoginEvent.email == email, LoginEvent.result.in_(FAILED_RESULTS),
            LoginEvent.created_at >= now - LOCKOUT_WINDOW).count()
        if recent_failures >= 3 or user.role == "admin":
            reason = (f"New device right after {recent_failures} failed attempts" if recent_failures >= 3
                      else "Admin account signed in from a new device")
            add_event("suspicious", user=user, request=request, login=login, severity="critical",
                      detail=f"{reason}: {browser} on {system}")

    if result in FAILED_RESULTS:
        # This failure may have just tipped the email into a lockout
        if lockout_until(email, now + timedelta(seconds=1)):
            add_event("lockout", user=user, email=email, request=request, login=login, severity="warning",
                      detail=f"{LOCKOUT_THRESHOLD} failed attempts within {int(LOCKOUT_WINDOW.total_seconds() // 60)} minutes")
        check_stuffing(request, ip, now)

    return login


def check_stuffing(request, ip, now):
    if not ip:
        return
    emails = db.session.query(func.count(func.distinct(LoginEvent.email))).filter(
        LoginEvent.ip == ip, LoginEvent.result.in_(FAILED_RESULTS),
        LoginEvent.created_at >= now - LOCKOUT_WINDOW).scalar() or 0
    if emails < STUFFING_THRESHOLD:
        return
    already = SecurityEvent.query.filter(
        SecurityEvent.kind == "suspicious", SecurityEvent.ip == ip,
        SecurityEvent.created_at >= now - timedelta(hours=1)).first()
    if not already:
        add_event("suspicious", request=request, severity="critical",
                  detail=f"Failed logins on {emails} different emails from one IP within 15 minutes")


def record_logout(user_id, reason, request=None):
    """Close the session's login_logs row and log the logout."""
    ref = session.get("login_ref")
    login = LoginEvent.query.filter_by(session_ref=ref, user_id=user_id).first() if ref else None
    if login and not login.logout_at:
        login.logout_at = datetime.utcnow()
        login.logout_reason = reason
    user = db.session.get(User, user_id)
    if user:
        add_event("logout", user=user, request=request, login=login,
                  detail="Signed out" if reason == "signed_out" else "Signed out: account blocked")


# ---------------------------------------------------------------- Tokens and email

def hash_token(raw):
    return hashlib.sha256(raw.encode()).hexdigest()


def create_token(user, purpose, email=None):
    raw = secrets.token_urlsafe(32)
    db.session.add(AuthToken(
        user_id=user.id, purpose=purpose, token_hash=hash_token(raw), email=email,
        expires_at=datetime.utcnow() + (RESET_TTL if purpose == "reset" else VERIFY_TTL),
    ))
    return raw


def find_token(raw, purpose):
    """The valid, unused token row for a link, or None."""
    if not raw or len(raw) > 100:
        return None
    token = AuthToken.query.filter_by(token_hash=hash_token(raw), purpose=purpose).first()
    if not token or token.used_at or token.expires_at < datetime.utcnow():
        return None
    return token


def send_mail(to, subject, body, link=None):
    """Send through the MAIL_* settings the contact form uses. Without
    them nothing is sent; in debug mode the link is logged for testing."""
    username = os.environ.get("MAIL_USERNAME", "")
    password = os.environ.get("MAIL_PASSWORD", "")
    if not username or not password:
        current_app.logger.warning("Email not sent (MAIL_USERNAME / MAIL_PASSWORD not set): %s", subject)
        if current_app.debug and link:
            current_app.logger.warning("Debug only, link: %s", link)
        return False

    mail = EmailMessage()
    mail["Subject"] = subject
    mail["From"] = f"StickerNest <{username}>"
    mail["To"] = to
    mail.set_content(body)
    try:
        with smtplib.SMTP(os.environ.get("MAIL_SERVER", "smtp.gmail.com"), int(os.environ.get("MAIL_PORT", 587)), timeout=15) as server:
            server.starttls()
            server.login(username, password)
            server.send_message(mail)
    except (smtplib.SMTPException, OSError) as error:
        current_app.logger.error("Email failed: %s", error)
        return False
    return True


def send_verification(user, request, url_builder):
    raw = create_token(user, "verify", email=user.email)
    link = url_builder(raw)
    send_mail(user.email, "Verify your StickerNest email",
              f"Hi {user.name},\n\nConfirm this is your email address by opening:\n{link}\n\n"
              f"The link works for 24 hours. If you didn't create a StickerNest account, ignore this email.",
              link=link)
    add_event("email_verification_sent", user=user, request=request)
    return link


def mark_verified(user, email):
    verification = user.email_verification or EmailVerification(user_id=user.id, email=email, verified_at=datetime.utcnow())
    verification.email = email
    verification.verified_at = datetime.utcnow()
    user.email_verification = verification
