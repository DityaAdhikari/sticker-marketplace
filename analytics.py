"""Analytics and reports for the admin.

Periods are in Nepal time (UTC+5:45). Buckets are hours for "today",
days up to 31 days, and months beyond that. Money is whole paisa.
Revenue is shown as gross sales with the platform's commission inside it
(see earnings.py): gross sales are not platform profit.
"""

from collections import Counter, defaultdict
from datetime import datetime, timedelta

from sqlalchemy import func

import admin_stats
import earnings
from models import (db, Order, OrderItem, Sticker, Category, Artist, User, UserAccount,
                    Wishlist, Design)

NPT = timedelta(hours=5, minutes=45)

PERIODS = {
    "today": "Today",
    "7d": "Last 7 days",
    "30d": "Last 30 days",
    "3m": "Last 3 months",
    "6m": "Last 6 months",
    "custom": "Custom range",
}


# ---------------------------------------------------------------- Periods and buckets

def resolve_period(key, start_text=None, end_text=None, now=None):
    """(start_utc, end_utc, granularity, label, key) for a period choice."""
    now = now or datetime.utcnow()
    local_now = now + NPT
    today = local_now.replace(hour=0, minute=0, second=0, microsecond=0)

    if key == "custom":
        try:
            first = datetime.strptime(start_text, "%Y-%m-%d")
            last = datetime.strptime(end_text, "%Y-%m-%d")
        except (TypeError, ValueError):
            key = "30d"
        else:
            if last < first:
                first, last = last, first
            last = min(last, today)
            start_local, end_local = first, last + timedelta(days=1)
            days = (end_local - start_local).days
            label = f"{first:%d %b %Y} – {last:%d %b %Y}"
            gran = "hour" if days <= 1 else "day" if days <= 31 else "month"
            return start_local - NPT, end_local - NPT, gran, label, key

    if key not in PERIODS:
        key = "30d"
    if key == "today":
        return today - NPT, now, "hour", "Today", key
    if key in ("7d", "30d"):
        days = 7 if key == "7d" else 30
        start_local = today - timedelta(days=days - 1)
        return start_local - NPT, now, "day", PERIODS[key], key
    months = 3 if key == "3m" else 6
    start_local = admin_stats.add_months(today.replace(day=1), -(months - 1))
    return start_local - NPT, now, "month", PERIODS[key], key


def make_buckets(start, end, gran):
    """[(bucket_start_local, label)] covering start..end (UTC in, NPT out)."""
    local, local_end = start + NPT, end + NPT
    buckets = []
    if gran == "hour":
        cursor = local.replace(minute=0, second=0, microsecond=0)
        while cursor < local_end:
            buckets.append((cursor, cursor.strftime("%I %p").lstrip("0")))
            cursor += timedelta(hours=1)
    elif gran == "day":
        cursor = local.replace(hour=0, minute=0, second=0, microsecond=0)
        while cursor < local_end:
            buckets.append((cursor, cursor.strftime("%d %b")))
            cursor += timedelta(days=1)
    else:
        cursor = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        while cursor < local_end:
            buckets.append((cursor, cursor.strftime("%b %Y")))
            cursor = admin_stats.add_months(cursor, 1)
    return buckets


def bucket_index(when_utc, buckets, gran):
    local = when_utc + NPT
    if gran == "hour":
        key = local.replace(minute=0, second=0, microsecond=0)
    elif gran == "day":
        key = local.replace(hour=0, minute=0, second=0, microsecond=0)
    else:
        key = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    for index, (start, _) in enumerate(buckets):
        if start == key:
            return index
    return None


def series(events, buckets, gran):
    """Sum (when, value) pairs into bucket totals."""
    totals = [0] * len(buckets)
    for when, value in events:
        index = bucket_index(when, buckets, gran) if when else None
        if index is not None:
            totals[index] += value
    return totals


# ---------------------------------------------------------------- Chart geometry

CHART_W, CHART_H = 720, 240
WIDE_W, HALF_W = 1060, 520
PAD_L, PAD_R, PAD_T, PAD_B = 64, 8, 14, 30


def column_chart(labels, rows, money=False, overlay=False, width=CHART_W):
    """Vertical bars. rows: [{"label", "values", "color"}]. overlay draws
    the second series inside the first (part of a whole, e.g. commission
    inside gross); otherwise bars are grouped side by side."""
    count = max(1, len(labels))
    top = admin_stats.nice_ceiling(max([v for row in rows for v in row["values"]] + [0])) if money else \
        nice_count(max([v for row in rows for v in row["values"]] + [0]))
    # The SVG scales to its card, so the drawing width should roughly match
    # the card width: then axis labels come out the same size everywhere
    plot_w, plot_h = width - PAD_L - PAD_R, CHART_H - PAD_T - PAD_B
    base = PAD_T + plot_h
    slot = plot_w / count

    def height(value):
        return plot_h * value / top if top else 0

    def fmt(value):
        return admin_stats.compact_rupees(value) if money else f"{value:,}"

    bars = []
    for i, label in enumerate(labels):
        if overlay:
            bar_w = max(2.0, min(slot * 0.62, 46))
            x = PAD_L + slot * i + (slot - bar_w) / 2
            for depth, row in enumerate(rows):
                value = row["values"][i]
                inner = bar_w if depth == 0 else max(1.0, bar_w - 8)
                bars.append({
                    "x": round(x + (bar_w - inner) / 2, 1), "w": round(inner, 1),
                    "y": round(base - height(value), 1), "h": round(height(value), 1),
                    "color": row["color"],
                    "title": f"{label} · {row['label']}: {format_value(value, money)}",
                })
        else:
            group = min(slot * 0.74, 22 * len(rows) + 6)
            bar_w = max(1.5, (group - 2 * (len(rows) - 1)) / len(rows))
            x0 = PAD_L + slot * i + (slot - group) / 2
            for j, row in enumerate(rows):
                value = row["values"][i]
                bars.append({
                    "x": round(x0 + j * (bar_w + 2), 1), "w": round(bar_w, 1),
                    "y": round(base - height(value), 1), "h": round(height(value), 1),
                    "color": row["color"],
                    "title": f"{label} · {row['label']}: {format_value(value, money)}",
                })

    step = max(1, -(-count // max(4, int(width // 85))))  # labels about 85 units apart
    axis = [{"x": round(PAD_L + slot * i + slot / 2, 1), "text": label}
            for i, label in enumerate(labels) if i % step == 0]

    return {
        "width": width, "height": CHART_H, "base": base, "left": PAD_L, "right": width - PAD_R,
        "ticks": [{"y": round(PAD_T + plot_h * (1 - k / 4), 1), "label": fmt(top * k / 4 if money else round(top * k / 4))}
                  for k in range(5)],
        "bars": bars, "axis": axis,
        "legend": [{"label": row["label"], "color": row["color"]} for row in rows],
        "table": {"labels": labels, "rows": rows, "money": money},
        "empty": not any(v for row in rows for v in row["values"]),
    }


def nice_count(value):
    """Axis top for counts: four whole, evenly spaced steps (1, 2, 5, 10...
    per gridline), so every gridline label is exact."""
    step = 1
    while step * 4 < value:
        for factor in (2, 2.5, 2):  # 1 -> 2 -> 5 -> 10 -> 20 -> 50 ...
            step = int(step * factor)
            if step * 4 >= value:
                break
    return step * 4


def format_value(value, money):
    from currency import format_paisa
    return format_paisa(value) if money else f"{value:,}"


def ranked(rows, key, limit=8):
    """Top rows by key, with a 0-100 width relative to the largest."""
    rows = sorted(rows, key=lambda row: row[key], reverse=True)[:limit]
    top = max([row[key] for row in rows] + [0])
    for row in rows:
        row["pct"] = round(row[key] / top * 100, 1) if top else 0
    return rows




DONUT_R = 52
DONUT_GAP = 2.5


def donut(parts, slices=5, colors=None):
    """Slices for a ring chart: the largest few plus "Other". parts is
    [(name, value)]. With `colors` ({name: slot}) every name keeps its own
    colour and the given order; otherwise slices are sorted by size and
    coloured in that order."""
    if colors:
        parts = [(name, value) for name, value in parts if value]
    else:
        parts = [(name, value) for name, value in sorted(parts, key=lambda p: p[1], reverse=True) if value]
    if len(parts) > slices:
        parts = parts[:slices - 1] + [("Other", sum(value for _, value in parts[slices - 1:]))]
    total = sum(value for _, value in parts)
    circumference = 2 * 3.141592653589793 * DONUT_R
    gap = DONUT_GAP if len(parts) > 1 else 0
    offset, items = 0, []
    for index, (name, value) in enumerate(parts):
        length = circumference * value / total if total else 0
        items.append({
            "name": name, "value": value,
            "percent": round(value / total * 100) if total else 0,
            "color": colors[name] if colors else ("other" if name == "Other" else f"c{index + 1}"),
            "dash": f"{max(length - gap, 0.01):.2f} {circumference:.2f}",
            "offset": f"{-offset:.2f}",
        })
        offset += length
    return {"total": total, "items": items, "radius": DONUT_R}


SPARK_W, SPARK_H = 240, 56


def sparkline(values):
    """Smooth line and filled area for a small trend chart (a Catmull-Rom
    curve drawn as cubic Béziers), scaled to SPARK_W x SPARK_H."""
    values = [float(v) for v in values] or [0.0]
    if len(values) == 1:
        values = values * 2
    # Long, sparse series (days of a month) read as spikes: show the trend
    # with a centred moving average instead
    radius = len(values) // 10
    if radius:
        values = [sum(values[max(0, i - radius):i + radius + 1]) / len(values[max(0, i - radius):i + radius + 1])
                  for i in range(len(values))]
    low, high = min(values), max(values)
    span = (high - low) or 1
    step = SPARK_W / (len(values) - 1)
    # Leave room at the top and bottom so the stroke isn't clipped; a flat
    # series sits low (all zero) or in the middle
    flat_y = SPARK_H - 8 if high == 0 else SPARK_H * 0.5
    points = [(i * step, flat_y if high == low else 8 + (SPARK_H - 14) * (1 - (v - low) / span))
              for i, v in enumerate(values)]

    def clamp(y):
        return min(max(y, 2), SPARK_H - 2)

    path = f"M{points[0][0]:.1f},{points[0][1]:.1f}"
    for i in range(len(points) - 1):
        p0 = points[i - 1] if i else points[i]
        p1, p2 = points[i], points[i + 1]
        p3 = points[i + 2] if i + 2 < len(points) else p2
        c1 = (p1[0] + (p2[0] - p0[0]) / 6, p1[1] + (p2[1] - p0[1]) / 6)
        c2 = (p2[0] - (p3[0] - p1[0]) / 6, p2[1] - (p3[1] - p1[1]) / 6)
        path += f" C{c1[0]:.1f},{clamp(c1[1]):.1f} {c2[0]:.1f},{clamp(c2[1]):.1f} {p2[0]:.1f},{p2[1]:.1f}"
    return {"line": path, "area": f"{path} L{SPARK_W},{SPARK_H} L0,{SPARK_H} Z",
            "width": SPARK_W, "height": SPARK_H}


def change(current, previous):
    """Percent change against the previous period, or None when there is
    nothing to compare with."""
    if not previous:
        return None
    return round((current - previous) / previous * 100, 1)


def active_users(start, end):
    """(user_id, login time) for successful logins in a window."""
    from models import LoginEvent
    return db.session.query(LoginEvent.user_id, LoginEvent.created_at).filter(
        LoginEvent.success.is_(True), LoginEvent.user_id.isnot(None),
        LoginEvent.created_at >= start, LoginEvent.created_at < end).all()


def kpi_cards(start, end, buckets, gran, gross, placed_count, placed_series, firsts):
    """The four headline cards: value, change against the previous period
    of the same length, and a trend line."""
    prev_start, prev_end = start - (end - start), start

    prev_gross = earnings.totals(earnings.paid_lines(start=prev_start, end=prev_end))["gross"]
    prev_orders = Order.query.filter(Order.created_at >= prev_start, Order.created_at < prev_end).count()

    logins = active_users(start, end)
    active_now = len({uid for uid, _ in logins})
    active_prev = len({uid for uid, _ in active_users(prev_start, prev_end)})
    per_bucket = [set() for _ in buckets]
    for uid, when in logins:
        index = bucket_index(when, buckets, gran)
        if index is not None:
            per_bucket[index].add(uid)

    first_paid = db.session.query(func.min(Order.paid_at)).filter(
        Order.status.in_(("paid", "refunded")), Order.paid_at.isnot(None)).group_by(Order.user_id).all()
    prev_customers = sum(1 for (when,) in first_paid if when and prev_start <= when < prev_end)
    customers = series(firsts, buckets, gran)

    cards = [
        ("Total Revenue", "money", sum(gross), prev_gross, gross, "fa-indian-rupee-sign", "c2"),
        ("Active Users", "count", active_now, active_prev, [len(s) for s in per_bucket], "fa-user-group", "c3"),
        ("Total Orders", "count", placed_count, prev_orders, placed_series, "fa-cart-shopping", "c1"),
        ("New Customers", "count", len(firsts), prev_customers, customers, "fa-user-plus", "c4"),
    ]
    return [{"label": label, "kind": kind, "value": value, "change": change(value, previous),
             "icon": icon, "color": color, "spark": sparkline(trend)}
            for label, kind, value, previous, trend, icon, color in cards]


PAYMENT_OUTCOMES = (("paid", "Paid"), ("refunded", "Refunded"), ("pending", "Unpaid"), ("failed", "Failed"))


def rupees(paisa):
    """Plain number for spreadsheets: 124950 paisa -> "1249.50"."""
    return f"{paisa // 100}.{paisa % 100:02d}"


# ---------------------------------------------------------------- The report
#
# Colours follow meaning across every chart: gross sales blue (c1),
# platform commission orange (c2), artist share aqua (c3). Multi-series
# charts only use those first three slots, which stay distinguishable for
# colour-blind viewers in any combination; payment outcomes use the status
# colours with labels.

def report(start, end, gran):
    buckets = make_buckets(start, end, gran)
    labels = [label for _, label in buckets]

    # Revenue: gross sales by payment time, with platform commission inside
    lines = earnings.paid_lines(start=start, end=end)
    gross = series([(l["order"].paid_at, l["gross"]) for l in lines], buckets, gran)
    platform = series([(l["order"].paid_at, l["platform"]) for l in lines], buckets, gran)
    totals = earnings.totals(lines)

    # Orders placed and orders paid, by when they were placed
    placed_orders = Order.query.filter(Order.created_at >= start, Order.created_at < end).all()
    placed = series([(o.created_at, 1) for o in placed_orders], buckets, gran)
    paid = series([(o.created_at, 1) for o in placed_orders if o.status in ("paid", "refunded")], buckets, gran)

    # Order status (fulfilment) of the orders placed in the period
    fulfilment = Counter(o.fulfilment_status for o in placed_orders)
    # Each status keeps its colour whatever its share; slots in this order
    # pass the colour-blind checks for neighbouring slices
    status_colors = {"Pending": "c1", "Processing": "c2", "Shipped": "c3", "Delivered": "c4", "Cancelled": "c5"}
    order_status = donut([(Order.FULFILMENT_LABELS[key], fulfilment[key])
                          for key in ("pending", "processing", "shipped", "delivered", "cancelled")],
                         slices=5, colors=status_colors)

    # New customers: people whose first paid order falls in the period
    first_paid = db.session.query(Order.user_id, func.min(Order.paid_at)).filter(
        Order.status.in_(("paid", "refunded")), Order.paid_at.isnot(None)).group_by(Order.user_id).all()
    firsts = [(when, 1) for _, when in first_paid if when and start <= when < end]
    new_customers = series(firsts, buckets, gran)

    # Registrations (only dated since registration tracking began)
    registered = [row[0] for row in db.session.query(UserAccount.registered_at).filter(
        UserAccount.registered_at >= start, UserAccount.registered_at < end)]
    registrations = series([(when, 1) for when in registered], buckets, gran)
    tracked_since = db.session.query(func.min(UserAccount.registered_at)).scalar()

    # Customization Studio: designs created, and who used it
    designs = db.session.query(Design.created_at, Design.user_id).filter(
        Design.created_at >= start, Design.created_at < end).all()
    designs_created = series([(when, 1) for when, _ in designs], buckets, gran)

    # Artists, categories, products from the paid lines
    by_artist, by_category, by_product = defaultdict(lambda: {"gross": 0, "artist": 0, "units": 0}), Counter(), {}
    for line in lines:
        artist = by_artist[line["artist_id"]]
        artist["gross"] += line["gross"]
        artist["artist"] += line["artist"]
        artist["units"] += line["quantity"]
        sticker = line["sticker"]
        by_category[sticker.category.name if sticker and sticker.category else "Deleted products"] += line["quantity"]
        key = line["item"].sticker_id or f"deleted:{line['item'].sticker_name}"
        product = by_product.setdefault(key, {"name": line["item"].sticker_name, "units": 0, "gross": 0,
                                              "sticker_id": line["item"].sticker_id})
        product["units"] += line["quantity"]
        product["gross"] += line["gross"]

    artists = {a.id: a for a in Artist.query.filter(Artist.id.in_([k for k in by_artist if k])).all()} if by_artist else {}
    artist_rows = ranked([
        {"name": artists[k].display_name if k in artists else "Deleted artist", "artist_id": k if k in artists else None,
         "gross": v["gross"], "artist": v["artist"], "units": v["units"],
         "share_pct": round(v["artist"] / v["gross"] * 100, 1) if v["gross"] else 0}
        for k, v in by_artist.items()], "gross")
    categories = donut(list(by_category.items()), slices=6)
    product_rows = ranked(list(by_product.values()), "units", limit=8)

    # Wishlist saves (all time: saves are not dated) vs units bought in the period
    saves = dict(db.session.query(Wishlist.sticker_id, func.count(Wishlist.id)).group_by(Wishlist.sticker_id).all())
    bought = Counter()
    for line in lines:
        if line["item"].sticker_id:
            bought[line["item"].sticker_id] += line["quantity"]
    candidates = sorted(set(saves) | set(bought), key=lambda sid: (saves.get(sid, 0), bought.get(sid, 0)), reverse=True)[:6]
    names = {s.id: s.name for s in Sticker.query.filter(Sticker.id.in_(candidates)).all()} if candidates else {}
    wish_top = max([saves.get(s, 0) for s in candidates] + [bought.get(s, 0) for s in candidates] + [0])
    wishlist_rows = [{
        "name": names.get(sid, "Deleted product"), "saves": saves.get(sid, 0), "bought": bought.get(sid, 0),
        "saves_pct": round(saves.get(sid, 0) / wish_top * 100, 1) if wish_top else 0,
        "bought_pct": round(bought.get(sid, 0) / wish_top * 100, 1) if wish_top else 0,
    } for sid in candidates]

    # Payment outcomes per provider for orders placed in the period
    outcome = defaultdict(Counter)
    for o in placed_orders:
        outcome[o.payment_method][o.status] += 1
    payment_rows = []
    for method, label in (("khalti", "Khalti"), ("esewa", "eSewa"), ("cod", "Cash on Delivery")):
        counts = outcome.get(method, Counter())
        total = sum(counts.values())
        succeeded = counts["paid"] + counts["refunded"]
        decided = succeeded + counts["failed"]
        payment_rows.append({
            "name": label, "total": total, "counts": counts,
            "segments": [{"key": key, "label": name, "count": counts[key],
                          "pct": round(counts[key] / total * 100, 1) if total else 0}
                         for key, name in PAYMENT_OUTCOMES],
            "success_rate": round(succeeded / decided * 100, 1) if decided else None,
        })
    all_succeeded = sum(r["counts"]["paid"] + r["counts"]["refunded"] for r in payment_rows)
    all_decided = all_succeeded + sum(r["counts"]["failed"] for r in payment_rows)

    def per_bucket(*columns):
        return [[label] + [column[i] for column in columns] for i, label in enumerate(labels)]

    # One table per chart, for that chart's export button
    exports = {
        "revenue": (["Period", "Gross sales (Rs.)", "Platform commission (Rs.)", "Artist earnings (Rs.)"],
                    [[label, rupees(g), rupees(p), rupees(g - p)] for label, g, p in zip(labels, gross, platform)]),
        "orders": (["Period", "Orders placed", "Orders paid"], per_bucket(placed, paid)),
        "order-status": (["Order status", "Orders"], [[item["name"], item["value"]] for item in order_status["items"]]),
        "payments": (["Provider"] + [name for _, name in PAYMENT_OUTCOMES] + ["Success rate (%)"],
                     [[r["name"]] + [r["counts"][key] for key, _ in PAYMENT_OUTCOMES]
                      + ["" if r["success_rate"] is None else r["success_rate"]] for r in payment_rows]),
        "categories": (["Category", "Units sold"], [[name, units] for name, units in by_category.most_common()]),
        "artists": (["Artist", "Units sold", "Gross sales (Rs.)", "Artist earnings (Rs.)"],
                    [[r["name"], r["units"], rupees(r["gross"]), rupees(r["artist"])] for r in artist_rows]),
        "products": (["Product", "Units sold", "Gross sales (Rs.)"],
                     [[r["name"], r["units"], rupees(r["gross"])] for r in product_rows]),
        "wishlist": (["Product", "Wishlist saves (all time)", "Units bought (period)"],
                     [[r["name"], r["saves"], r["bought"]] for r in wishlist_rows]),
        "customers": (["Period", "New customers"], per_bucket(new_customers)),
        "registrations": (["Period", "Registrations"], per_bucket(registrations)),
        "studio": (["Period", "Designs created"], per_bucket(designs_created)),
    }

    return {
        "kpis": kpi_cards(start, end, buckets, gran, gross, len(placed_orders), placed, firsts),
        "totals": {
            "gross": totals["gross"], "platform": totals["platform"], "artist": totals["artist"],
            "orders": len(placed_orders), "paid_orders": sum(paid),
            "new_customers": len(firsts), "registrations": len(registered),
            "success_rate": round(all_succeeded / all_decided * 100, 1) if all_decided else None,
            "designs": len(designs), "designers": len({uid for _, uid in designs}),
        },
        "revenue_chart": column_chart(labels, [
            {"label": "Gross sales", "values": gross, "color": "c1"},
            {"label": "Platform commission", "values": platform, "color": "c2"},
        ], money=True, overlay=True, width=WIDE_W),
        "orders_chart": column_chart(labels, [
            {"label": "Placed", "values": placed, "color": "c1"},
            {"label": "Paid", "values": paid, "color": "c3"},
        ], width=HALF_W),
        "customers_chart": column_chart(labels, [{"label": "New customers", "values": new_customers, "color": "c3"}], width=HALF_W),
        "registrations_chart": column_chart(labels, [{"label": "Registrations", "values": registrations, "color": "c7"}], width=HALF_W),
        "studio_chart": column_chart(labels, [{"label": "Designs created", "values": designs_created, "color": "c5"}], width=HALF_W),
        "order_status": order_status,
        "categories": categories,
        "artists": artist_rows,
        "products": product_rows,
        "wishlist": wishlist_rows,
        "payments": payment_rows,
        "registrations_tracked_since": tracked_since,
        "exports": exports,
    }
