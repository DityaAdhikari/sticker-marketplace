"""Small helpers shared by the admin pages: month arithmetic, axis
scaling, short rupee labels and "5 minutes ago" times. The Overview
charts themselves are built in analytics.py."""

import math
from datetime import datetime


def month_start(when):
    return when.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def add_months(when, months):
    index = when.year * 12 + when.month - 1 + months
    return when.replace(year=index // 12, month=index % 12 + 1)


def nice_ceiling(value):
    """Round an axis maximum up to 1, 2, 2.5 or 5 x a power of ten."""
    if value <= 0:
        return 1000 * 100  # an empty chart still gets a Rs. 1,000 scale
    magnitude = 10 ** math.floor(math.log10(value))
    for step in (1, 2, 2.5, 5, 10):
        if value <= step * magnitude:
            return step * magnitude
    return 10 * magnitude


def compact_rupees(paisa):
    """Short axis labels in Nepali units: Rs. 500, Rs. 12K, Rs. 1.5L, Rs. 2Cr."""
    rupees = paisa / 100
    for size, suffix in ((10_000_000, "Cr"), (100_000, "L"), (1_000, "K")):
        if rupees >= size:
            return f"Rs. {rupees / size:.1f}".rstrip("0").rstrip(".") + suffix
    return f"Rs. {rupees:.0f}"


def relative_time(when, now=None):
    """'just now', '5 minutes ago', '3 days ago', then a date."""
    if not when:
        return ""
    seconds = int(((now or datetime.utcnow()) - when).total_seconds())
    if seconds < 60:
        return "just now"
    for size, unit in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= size:
            count = seconds // size
            if unit == "day" and count > 6:
                return when.strftime("%d %b %Y")
            return f"{count} {unit}{'s' if count != 1 else ''} ago"

