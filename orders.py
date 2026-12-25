"""Order fulfilment, cancellation and refunds.

An order has two separate states:
- payment (Order.status): pending (shown as unpaid), paid, failed, refunded
- fulfilment (OrderFulfilment.status): pending, processing, shipped,
  delivered, cancelled

Refunds are recorded here after the admin has sent the money back through
Khalti, eSewa, the bank or in cash; recording one doesn't move money.
"""

from datetime import datetime

import notifications
from models import db, Order, OrderAddress, OrderFulfilment, OrderEvent, Refund, Purchase, StickerListing, StockHold


# Where fulfilment may go next
NEXT_STEPS = {
    "pending": ("processing", "cancelled"),
    "processing": ("shipped", "cancelled"),
    "shipped": ("delivered",),
    "delivered": (),
    "cancelled": (),
}

COURIERS = ("Pathao Parcel", "Nepal Can Move", "Upaya", "Aramex Nepal", "Nepal Post", "Own delivery", "Other")
REFUND_METHODS = {"khalti": "Khalti", "esewa": "eSewa", "bank": "Bank transfer", "cash": "Cash"}


def can_record_cash(order):
    """Cash can be recorded for an unpaid COD order once it's on its way."""
    return order.is_cod and order.status == "pending" and order.fulfilment_status in ("shipped", "delivered")


class OrderError(Exception):
    """An order change that isn't allowed, with a message for the admin."""


class OutOfStock(OrderError):
    """Not enough stock left to hold for an order."""


# ---------------------------------------------------------------- Stock holds

def _tracked(sticker_id):
    return db.and_(StickerListing.sticker_id == sticker_id,
                   StickerListing.stock.isnot(None),
                   StickerListing.product_type != "digital")


def stock_is_held(order):
    return order.stock_hold is not None and order.stock_hold.released_at is None


def hold_stock(order, strict=True):
    """Take the order's units off stock now. Each update is conditional in
    the database, so two checkouts can't both take the last unit. strict:
    refuse (OutOfStock) when there isn't enough; otherwise take what's
    left (a payment confirmed after stock ran out still counts as sold)."""
    if stock_is_held(order):
        return
    for line in order.items:
        if not line.sticker_id:
            continue
        taken = StickerListing.query.filter(_tracked(line.sticker_id), StickerListing.stock >= line.quantity).update(
            {"stock": StickerListing.stock - line.quantity}, synchronize_session=False)
        if taken:
            continue
        listing = StickerListing.query.filter(_tracked(line.sticker_id)).first()
        if listing is None:
            continue  # stock isn't tracked for this product
        if strict:
            left = listing.stock
            raise OutOfStock(f"Only {left} of \"{line.sticker_name}\" left." if left else
                             f"\"{line.sticker_name}\" just sold out.")
        StickerListing.query.filter(_tracked(line.sticker_id)).update({"stock": 0}, synchronize_session=False)

    hold = order.stock_hold or StockHold()
    hold.held_at = datetime.utcnow()
    hold.released_at = None
    order.stock_hold = hold


def release_stock(order):
    """Put held units back. Returns False when the order held nothing."""
    if not stock_is_held(order):
        return False
    restore_stock(order)
    order.stock_hold.released_at = datetime.utcnow()
    return True


def log(order, kind, from_value=None, to_value=None, note=None, admin=None):
    db.session.add(OrderEvent(
        order_id=order.id, kind=kind, from_value=from_value, to_value=to_value,
        note=(note or None) and note[:500], admin_id=admin.id if admin else None,
    ))


def fulfilment_for(order):
    """The order's fulfilment row, created from its derived status."""
    if order.fulfilment is None:
        order.fulfilment = OrderFulfilment(status=order.fulfilment_status)
    return order.fulfilment


def on_cod_placed(order):
    """A cash-on-delivery order needs no online payment, so it's ready to
    prepare as soon as it's placed."""
    row = fulfilment_for(order)
    row.status = "processing"
    log(order, "fulfilment", "pending", "processing", "Cash on delivery: collect the cash when delivering")
    notifications.queue(order, "cod_placed")


def on_paid(order):
    """Called once a payment is confirmed: the order moves to processing."""
    log(order, "payment", "unpaid", "paid",
        "Cash received on delivery" if order.is_cod else "Payment confirmed by the provider")
    row = fulfilment_for(order)
    # COD customers already got a confirmation when they ordered, and a
    # payment arriving for a cancelled order needs a refund, not a receipt
    if not order.is_cod and row.status != "cancelled":
        notifications.queue(order, "confirmed")
    if row.status == "pending":
        row.status = "processing"
        log(order, "fulfilment", "pending", "processing", "Ready to prepare")
    elif row.status == "cancelled":
        # Paid after being cancelled: it needs a refund
        log(order, "note", note="Payment arrived for a cancelled order; refund it.")


def on_failed(order, reason):
    log(order, "payment", "unpaid", "failed", reason)
    release_stock(order)
    row = fulfilment_for(order)
    if row.status == "pending":
        row.status = "cancelled"
        row.cancelled_at = datetime.utcnow()
        row.cancel_reason = "Payment failed"
        log(order, "fulfilment", "pending", "cancelled", "Payment failed")


def set_fulfilment(order, new_status, admin, note=None, courier=None, tracking=None):
    row = fulfilment_for(order)
    old = row.status

    if new_status == "cancelled":
        raise OrderError("Use Cancel order so the payment is handled too.")
    if new_status not in NEXT_STEPS.get(old, ()):
        raise OrderError(f"An order that is {old} can't be marked {new_status}.")
    if new_status == "processing" and order.status != "paid":
        raise OrderError("Only paid orders can be processed.")
    if new_status == "shipped" and order.needs_shipping and not order.address:
        raise OrderError("This order has no delivery address. Add a note with the address before shipping.")

    now = datetime.utcnow()
    row.status = new_status
    if new_status == "shipped":
        row.shipped_at = now
        row.courier = (courier or "").strip()[:60] or None
        row.tracking_number = (tracking or "").strip()[:80] or None
        detail = " · ".join(part for part in (row.courier, row.tracking_number and f"tracking {row.tracking_number}") if part)
        note = "; ".join(part for part in (detail, note) if part)
    elif new_status == "delivered":
        row.delivered_at = now
    log(order, "fulfilment", old, new_status, note, admin)
    if new_status in ("shipped", "delivered"):
        notifications.queue(order, new_status)


def cancel(order, admin, reason):
    """Cancel an unpaid order. Paid orders are cancelled through refund().
    An unpaid cash-on-delivery order can also be cancelled after shipping,
    when the customer refuses it or it comes back undelivered."""
    row = fulfilment_for(order)
    cancellable = ("pending", "processing", "shipped") if order.is_cod else ("pending", "processing")
    if row.status not in cancellable:
        raise OrderError(f"A {row.status} order can't be cancelled.")
    if order.status == "paid":
        raise OrderError("This order is paid: refund it to cancel it.")
    if not reason:
        raise OrderError("Give a reason for cancelling.")

    old = row.status
    row.status = "cancelled"
    row.cancelled_at = datetime.utcnow()
    row.cancel_reason = reason[:500]
    log(order, "cancelled", old, "cancelled", reason, admin)
    notifications.queue(order, "cancelled")

    # Put the order's stock back. Orders from before stock holds: only
    # cash-on-delivery ones had reserved stock
    if not release_stock(order) and order.is_cod and order.stock_hold is None:
        restore_stock(order)


def restore_stock(order):
    """Put refunded units back on tracked stock."""
    for line in order.items:
        if not line.sticker_id:
            continue
        StickerListing.query.filter(
            StickerListing.sticker_id == line.sticker_id,
            StickerListing.stock.isnot(None),
            StickerListing.product_type != "digital",
        ).update({"stock": StickerListing.stock + line.quantity}, synchronize_session=False)


def refund(order, admin, method, reference, reason):
    """Record a full refund. Not-yet-shipped orders are cancelled too;
    shipped or delivered ones keep their status (it's a return)."""
    if order.status != "paid":
        raise OrderError("Only paid orders can be refunded.")
    if order.refund:
        raise OrderError("This order was already refunded.")
    if method not in REFUND_METHODS:
        raise OrderError("Choose how the money was sent back.")
    if not reason:
        raise OrderError("Give a reason for the refund.")

    order.refund = Refund(amount_paisa=order.total_paisa, method=method,
                          reference=(reference or "").strip()[:100] or None,
                          reason=reason[:500], admin_id=admin.id)
    order.status = "refunded"
    log(order, "refund", "paid", "refunded", reason, admin)
    notifications.queue(order, "refunded")

    if not release_stock(order):
        restore_stock(order)

    # Refunded items leave the customer's Purchased list and review rights
    for line in order.items:
        if line.sticker_id:
            purchase = Purchase.query.filter_by(user_id=order.user_id, sticker_id=line.sticker_id).first()
            if purchase:
                db.session.delete(purchase)

    row = fulfilment_for(order)
    if row.status in ("pending", "processing"):
        old = row.status
        row.status = "cancelled"
        row.cancelled_at = datetime.utcnow()
        row.cancel_reason = f"Refunded: {reason}"[:500]
        log(order, "cancelled", old, "cancelled", "Cancelled with refund", admin)


# ---------------------------------------------------------------- Admin edits

def can_edit_address(order):
    """The delivery address can be corrected until the parcel leaves."""
    return order.needs_shipping and order.fulfilment_status in ("pending", "processing")


def can_edit_items(order):
    """Items and quantities can change only on an unpaid cash-on-delivery
    order that hasn't shipped: nothing has been charged, so the total can
    simply be recalculated. Online payments are fixed at the provider, and
    paid orders are changed through a refund instead."""
    return order.is_cod and order.status == "pending" and order.fulfilment_status in ("pending", "processing")


def can_edit_tracking(order):
    return order.fulfilment_status in ("shipped", "delivered")


def edit_address(order, address, admin):
    if not can_edit_address(order):
        raise OrderError("The address can only be changed before the order ships.")
    before = order.address.lines if order.address else []
    if order.address is None:
        order.address = OrderAddress(**address)
    else:
        for field, value in address.items():
            setattr(order.address, field, value)
    after = order.address.lines
    if before == after:
        return False
    log(order, "edited", note="Delivery address changed to: " + ", ".join(after), admin=admin)
    return True


def edit_items(order, quantities, admin, max_quantity, prices=None):
    """quantities: {item_id: new quantity}; 0 removes the line. Stock was
    reserved when the COD order was placed, so the difference is moved
    back to or taken from stock. prices: {item_id: new unit price in paisa}
    revises what a line costs (the customer pays the new total on delivery)."""
    if not can_edit_items(order):
        raise OrderError("Items can only be changed on an unpaid cash-on-delivery order that hasn't shipped.")

    lines = {item.id: item for item in order.items}
    changes = {}
    for item_id, quantity in quantities.items():
        item = lines.get(item_id)
        if item is None:
            continue
        quantity = max(0, min(max_quantity, quantity))
        if quantity != item.quantity:
            changes[item] = quantity

    from currency import format_paisa
    price_notes = []
    for item_id, paisa in (prices or {}).items():
        item = lines.get(item_id)
        if item is None or paisa == item.unit_price_paisa:
            continue
        if paisa < 100:
            raise OrderError(f"{item.sticker_name}: the price must be at least Rs. 1.")
        price_notes.append(f"{item.sticker_name} price {format_paisa(item.unit_price_paisa)} → {format_paisa(paisa)}")
        item.unit_price_paisa = paisa

    if not changes and not price_notes:
        return False
    if all(changes.get(item, item.quantity) == 0 for item in order.items):
        raise OrderError("An order needs at least one item. Cancel the order instead.")

    notes = list(price_notes)
    for item, quantity in changes.items():
        delta = quantity - item.quantity
        if item.sticker_id:
            tracked = db.and_(StickerListing.sticker_id == item.sticker_id,
                              StickerListing.stock.isnot(None),
                              StickerListing.product_type != "digital")
            if delta > 0:
                listing = StickerListing.query.filter(tracked).first()
                if listing is not None and listing.stock < delta:
                    raise OrderError(f"Only {listing.stock} more of {item.sticker_name} in stock.")
                StickerListing.query.filter(tracked).update(
                    {"stock": StickerListing.stock - delta}, synchronize_session=False)
            elif delta < 0:
                StickerListing.query.filter(tracked).update(
                    {"stock": StickerListing.stock - delta}, synchronize_session=False)
        if quantity == 0:
            notes.append(f"removed {item.sticker_name}")
            order.items.remove(item)
        else:
            notes.append(f"{item.sticker_name} {item.quantity} → {quantity}")
            item.quantity = quantity

    old_total = order.total_paisa
    order.total_paisa = sum(item.unit_price_paisa * item.quantity for item in order.items)
    from currency import format_paisa
    log(order, "edited", note="Items: " + "; ".join(notes)
        + f". Total {format_paisa(old_total)} → {format_paisa(order.total_paisa)}", admin=admin)
    return True


def edit_tracking(order, courier, tracking, admin):
    if not can_edit_tracking(order):
        raise OrderError("Courier details can be changed once the order has shipped.")
    row = fulfilment_for(order)
    courier = (courier or "").strip()[:60] or None
    tracking = (tracking or "").strip()[:80] or None
    if (courier, tracking) == (row.courier, row.tracking_number):
        return False
    row.courier, row.tracking_number = courier, tracking
    log(order, "edited", note="Courier: " + " · ".join(
        part for part in (courier or "none", tracking and f"tracking {tracking}") if part), admin=admin)
    return True


# ---------------------------------------------------------------- Quick changes (orders list)

def method_options(order):
    """Methods an order can switch to. Only an unpaid online order that
    hasn't shipped can become cash on delivery (the customer pays the
    courier instead); there's no way to charge a customer online from the
    dashboard, so the reverse isn't offered."""
    if not order.is_cod and order.status == "pending" and order.fulfilment_status in ("pending", "processing"):
        return ["cod"]
    return []


def fulfilment_options(order):
    """Statuses the order can move to from the list."""
    options = [step for step in NEXT_STEPS.get(order.fulfilment_status, ()) if step != "cancelled"]
    if "processing" in options and order.status != "paid":
        options.remove("processing")
    cancellable = ("pending", "processing", "shipped") if order.is_cod else ("pending", "processing")
    if order.fulfilment_status in cancellable and order.status != "paid":
        options.append("cancelled")
    return options


def payment_options(order):
    """'paid' records COD cash; 'refunded' opens the refund form."""
    if can_record_cash(order):
        return ["paid"]
    if order.status == "paid" and not order.refund:
        return ["refunded"]
    return []


def quick_options(order):
    """[(value, label)] per list column, current value first; an empty
    list means the column can't be changed for this order."""
    def with_current(current, options):
        return [current] + options if options else []
    pay_labels = {"paid": "Paid (cash received)", "refunded": "Refund…"}
    return {
        "method": with_current((order.payment_method, order.method_label),
                               [("cod", "Cash on Delivery") for _ in method_options(order)]),
        "fulfilment": with_current((order.fulfilment_status, order.FULFILMENT_LABELS[order.fulfilment_status]),
                                   [(step, order.FULFILMENT_LABELS[step]) for step in fulfilment_options(order)]),
        "payment": with_current((order.status, order.PAYMENT_LABELS[order.status]),
                                [(value, pay_labels[value]) for value in payment_options(order)]),
    }


def switch_to_cod(order, admin):
    if "cod" not in method_options(order):
        raise OrderError("Only an unpaid online order that hasn't shipped can switch to cash on delivery.")
    old = order.method_label
    order.payment_method = "cod"
    # Orders hold their stock from checkout; older online orders didn't
    hold_stock(order, strict=True)
    row = fulfilment_for(order)
    if row.status == "pending":
        row.status = "processing"
        log(order, "fulfilment", "pending", "processing", "Switched to cash on delivery", admin)
    log(order, "edited", note=f"Payment method changed from {old} to Cash on Delivery", admin=admin)
    notifications.queue(order, "cod_placed")
