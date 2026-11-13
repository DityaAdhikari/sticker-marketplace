"""Order emails to customers.

Emails are queued while an order changes and sent only after the change
is committed, so a rolled-back change never emails anyone. Sending runs
in a background thread so a slow mail server doesn't hold up the page.

Receipts (placed, cancelled, refunded) always go out. Progress updates
(shipped, delivered) respect the customer's "Order updates" setting.
"""

import os
import threading

from flask import current_app, has_request_context, url_for
from sqlalchemy import event
from sqlalchemy.orm import Session

from currency import format_paisa

QUEUE_KEY = "order_emails"

# kind: (subject, opening line, respects the "order updates" preference)
MESSAGES = {
    "confirmed": ("Your StickerNest order SN-{id} is confirmed",
                  "Thanks for your order! We've received your payment and are getting it ready.", False),
    "cod_placed": ("Your StickerNest order SN-{id} is confirmed",
                   "Thanks for your order! You'll pay {total} in cash when it's delivered.", False),
    "shipped": ("Your StickerNest order SN-{id} is on its way",
                "Good news: your order has shipped.", True),
    "delivered": ("Your StickerNest order SN-{id} was delivered",
                  "Your order has been delivered. We hope you love your stickers!", True),
    "cancelled": ("Your StickerNest order SN-{id} was cancelled",
                  "Your order has been cancelled.", False),
    "refunded": ("Refund for your StickerNest order SN-{id}",
                 "We've refunded {total} for your order.", False),
}


def order_link(order_id):
    path_args = {"order_id": order_id}
    if has_request_context():
        return url_for("payments.order_detail", _external=True, **path_args)
    site = os.environ.get("SITE_URL", "").rstrip("/")
    return f"{site}/orders/{order_id}" if site else None


def queue(order, kind):
    """Send `kind` to the order's customer once the current change commits."""
    from models import db
    db.session.info.setdefault(QUEUE_KEY, []).append((order.id, kind, order_link(order.id)))


def build(order, kind, link):
    subject, opening, _ = MESSAGES[kind]
    total = format_paisa(order.total_paisa)
    lines = [f"Hi {order.user.name},", "", opening.format(total=total), ""]

    if kind == "shipped" and order.fulfilment:
        if order.fulfilment.courier:
            lines.append(f"Courier: {order.fulfilment.courier}")
        if order.fulfilment.tracking_number:
            lines.append(f"Tracking number: {order.fulfilment.tracking_number}")
        if order.is_cod and order.status == "pending":
            lines.append(f"Please have {total} ready in cash for the courier.")
        lines.append("")
    if kind == "cancelled" and order.fulfilment and order.fulfilment.cancel_reason:
        lines += [f"Reason: {order.fulfilment.cancel_reason}", ""]
    if kind == "refunded" and order.refund:
        lines += ["It can take a few days to show up, depending on your payment provider.", ""]

    lines.append(f"Order SN-{order.id}")
    for item in order.items:
        lines.append(f"  {item.quantity} × {item.sticker_name}  {format_paisa(item.unit_price_paisa * item.quantity)}")
    lines.append(f"Total: {total} ({order.method_label})")
    if order.address and kind in ("confirmed", "cod_placed", "shipped"):
        lines += ["", "Delivering to:"] + [f"  {line}" for line in order.address.lines]
    if link:
        lines += ["", f"View your order: {link}"]
    lines += ["", "Questions? Just reply to this email.", "", "StickerNest"]
    return subject.format(id=order.id), "\n".join(lines)


def wants(order, kind):
    from models import NotificationPreference
    if not MESSAGES[kind][2]:
        return True
    prefs = NotificationPreference.query.filter_by(user_id=order.user_id).first()
    return prefs is None or prefs.order_updates


def send_now(app, jobs):
    import security
    from models import db, Order
    with app.app_context():
        try:
            for order_id, kind, link in jobs:
                order = db.session.get(Order, order_id)
                if not order or not order.user or not order.user.email or not wants(order, kind):
                    continue
                subject, body = build(order, kind, link)
                security.send_mail(order.user.email, subject, body)
        except Exception:
            app.logger.exception("Order email failed")
        finally:
            db.session.remove()


@event.listens_for(Session, "after_commit")
def _send_after_commit(session):
    jobs = session.info.pop(QUEUE_KEY, None)
    if not jobs:
        return
    try:
        app = current_app._get_current_object()
    except RuntimeError:
        return
    if app.config.get("MAIL_SYNC"):
        send_now(app, jobs)
    else:
        threading.Thread(target=send_now, args=(app, jobs), daemon=True).start()


@event.listens_for(Session, "after_rollback")
def _drop_after_rollback(session):
    session.info.pop(QUEUE_KEY, None)
