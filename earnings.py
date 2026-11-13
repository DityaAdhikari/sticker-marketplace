"""Artist earnings versus platform revenue.

A sale's gross amount is not platform income: the platform keeps its
commission and the rest belongs to the artist. Each paid order line gets
a SaleSplit row when the payment is confirmed, recording the commission
rate at that moment. Sales from before splits existed have no row; their
split is estimated with the artist's current rate and marked estimated.

All amounts are whole paisa.
"""

import os
from decimal import Decimal, ROUND_HALF_UP

from models import db, Order, OrderItem, Sticker, Artist, SaleSplit


def default_commission():
    """Platform commission in percent, from PLATFORM_COMMISSION_PERCENT."""
    try:
        value = float(os.environ.get("PLATFORM_COMMISSION_PERCENT", "20"))
    except ValueError:
        value = 20.0
    return min(max(value, 0.0), 100.0)


def commission_for(artist):
    account = artist.account if artist else None
    if account and account.commission_percent is not None:
        return account.commission_percent
    return default_commission()


def split(gross_paisa, percent):
    """(platform_paisa, artist_paisa). The artist gets the remainder so the
    two always add up to the gross exactly."""
    platform = int((Decimal(gross_paisa) * Decimal(str(percent)) / 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return platform, gross_paisa - platform


def record_splits(order):
    """Write a SaleSplit for each line of a newly paid order. Called once
    per order by payments.mark_paid; lines that already have one are kept."""
    for line in order.items:
        if line.split is not None:
            continue
        artist = line.sticker.artist if line.sticker else None
        percent = commission_for(artist)
        gross = line.unit_price_paisa * line.quantity
        platform, artist_share = split(gross, percent)
        db.session.add(SaleSplit(
            order_item_id=line.id,
            artist_id=artist.id if artist else None,
            gross_paisa=gross,
            commission_percent=percent,
            platform_paisa=platform,
            artist_paisa=artist_share,
        ))


def paid_lines(artist_id=None, start=None, end=None):
    """Paid order lines as dicts with their split (recorded or estimated),
    newest first, optionally for one artist and a paid-at window."""
    query = (
        db.session.query(OrderItem, Order, SaleSplit, Sticker)
        .join(Order, OrderItem.order_id == Order.id)
        .outerjoin(SaleSplit, SaleSplit.order_item_id == OrderItem.id)
        .outerjoin(Sticker, OrderItem.sticker_id == Sticker.id)
        .filter(Order.status == "paid")
    )
    if artist_id is not None:
        # The split remembers the artist even if the sticker was deleted
        query = query.filter(db.or_(
            SaleSplit.artist_id == artist_id,
            db.and_(SaleSplit.order_item_id.is_(None), Sticker.artist_id == artist_id)
        ))
    if start is not None:
        query = query.filter(Order.paid_at >= start)
    if end is not None:
        query = query.filter(Order.paid_at < end)

    artists = {}
    lines = []
    for item, order, recorded, sticker in query.order_by(Order.paid_at.desc(), OrderItem.id.desc()):
        gross = item.unit_price_paisa * item.quantity
        if recorded:
            platform, artist_share, percent = recorded.platform_paisa, recorded.artist_paisa, recorded.commission_percent
        else:
            artist = None
            if sticker:
                artist = artists.get(sticker.artist_id) or db.session.get(Artist, sticker.artist_id)
                artists[sticker.artist_id] = artist
            percent = commission_for(artist)
            platform, artist_share = split(gross, percent)
        lines.append({
            "item": item,
            "order": order,
            "sticker": sticker,
            "artist_id": recorded.artist_id if recorded else (sticker.artist_id if sticker else None),
            "quantity": item.quantity,
            "gross": gross,
            "platform": platform,
            "artist": artist_share,
            "percent": percent,
            "estimated": recorded is None,
        })
    return lines


def order_split(order):
    """(platform_paisa, artist_paisa, estimated) for one paid order."""
    platform = artist_total = 0
    estimated = False
    for line in order.items:
        if line.split is not None:
            platform += line.split.platform_paisa
            artist_total += line.split.artist_paisa
        else:
            estimated = True
            part, rest = split(line.unit_price_paisa * line.quantity,
                               commission_for(line.sticker.artist if line.sticker else None))
            platform += part
            artist_total += rest
    return platform, artist_total, estimated


def totals(lines):
    return {
        "units": sum(line["quantity"] for line in lines),
        "orders": len({line["order"].id for line in lines}),
        "gross": sum(line["gross"] for line in lines),
        "platform": sum(line["platform"] for line in lines),
        "artist": sum(line["artist"] for line in lines),
        "estimated": any(line["estimated"] for line in lines),
    }
