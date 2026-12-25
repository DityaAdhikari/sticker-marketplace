"""Cart, checkout, Khalti / eSewa payments and order history.

Prices always come from the database: the browser only sends which
stickers and how many. An order is marked paid only after the provider's
own server confirms the payment (Khalti lookup API / eSewa status API);
the redirect back to our site is never trusted on its own.
"""

import base64
import csv
import hashlib
import io
import hmac
import json
import os
import shutil
import uuid
import re
import secrets
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

from flask import Blueprint, Response, current_app, render_template, request, redirect, url_for, flash, session, abort
from sqlalchemy import func

from models import db, User, Sticker, CartItem, Order, OrderItem, Purchase, PaymentCheck, StickerListing, OrderAddress, OrderFulfilment, Refund, OrderEvent, Design, SheetPrice, OrderSheet
from currency import format_paisa
import earnings
import orders as order_ops
import invoice_pdf


payments = Blueprint("payments", __name__)

MAX_QUANTITY = 20

# Khalti won't take payments under Rs. 10
KHALTI_MIN_PAISA = 1000

# PAYMENT_MODE=live switches both providers to their real servers; anything
# else uses the sandboxes. Each URL can still be overridden on its own.
PAYMENT_LIVE = os.environ.get("PAYMENT_MODE", "test").lower() == "live"

KHALTI_BASE_URL = os.environ.get(
    "KHALTI_BASE_URL", "https://khalti.com/api/v2/" if PAYMENT_LIVE else "https://dev.khalti.com/api/v2/")
KHALTI_SECRET_KEY = os.environ.get("KHALTI_SECRET_KEY", "")

ESEWA_FORM_URL = os.environ.get(
    "ESEWA_FORM_URL", "https://epay.esewa.com.np/api/epay/main/v2/form" if PAYMENT_LIVE
    else "https://rc-epay.esewa.com.np/api/epay/main/v2/form")
ESEWA_STATUS_URL = os.environ.get(
    "ESEWA_STATUS_URL", "https://epay.esewa.com.np/api/epay/transaction/status/" if PAYMENT_LIVE
    else "https://rc.esewa.com.np/api/epay/transaction/status/")
# The test product code and key are public; live merchants get their own
ESEWA_PRODUCT_CODE = os.environ.get("ESEWA_PRODUCT_CODE", "" if PAYMENT_LIVE else "EPAYTEST")
ESEWA_SECRET_KEY = os.environ.get("ESEWA_SECRET_KEY", "" if PAYMENT_LIVE else "8gBm/:&EnhH.1/q")


def payment_setup_problems():
    """Settings that would break live payments, for a startup warning."""
    problems = []
    if PAYMENT_LIVE:
        if not KHALTI_SECRET_KEY:
            problems.append("KHALTI_SECRET_KEY is not set")
        if not ESEWA_PRODUCT_CODE or ESEWA_PRODUCT_CODE == "EPAYTEST":
            problems.append("ESEWA_PRODUCT_CODE is missing or still the test code")
        if not ESEWA_SECRET_KEY or ESEWA_SECRET_KEY == "8gBm/:&EnhH.1/q":
            problems.append("ESEWA_SECRET_KEY is missing or still the public test key")
        for name, url in (("KHALTI_BASE_URL", KHALTI_BASE_URL), ("ESEWA_FORM_URL", ESEWA_FORM_URL),
                          ("ESEWA_STATUS_URL", ESEWA_STATUS_URL)):
            if "dev." in url or "rc-epay" in url or "rc." in url:
                problems.append(f"{name} still points at the sandbox")
    return problems


class PaymentError(Exception):
    """The provider couldn't be reached or sent back something unusable."""


def to_paisa(rupees):
    return int(round(rupees * 100))


def current_user():
    if "user_id" not in session:
        return None
    return db.session.get(User, session["user_id"])


def login_required_redirect():
    flash("Please log in to continue.")
    return redirect(url_for("login", next=request.path))


def cart_lines(user):
    """The user's cart with live prices. Stickers that were deleted,
    unlisted or sent back for review are dropped from the cart."""
    lines = []
    removed = []
    reduced = []

    for item in CartItem.query.filter_by(user_id=user.id).order_by(CartItem.added_at):
        sticker = item.sticker
        if not sticker or not sticker.is_live or not sticker.in_stock:
            removed.append(sticker.name if sticker else "A sticker")
            db.session.delete(item)
            continue

        # Never more than what's left
        if sticker.stock is not None and item.quantity > sticker.stock:
            item.quantity = sticker.stock
            reduced.append(f"{sticker.name} (only {sticker.stock} left)")

        unit_paisa = to_paisa(sticker.price)
        lines.append({
            "item": item,
            "sticker": sticker,
            "name": sticker.name,
            "image": sticker.image,
            "quantity": item.quantity,
            "unit_paisa": unit_paisa,
            "line_paisa": unit_paisa * item.quantity,
        })

    if removed or reduced:
        db.session.commit()
    if removed:
        flash(f"Removed from your cart because it's no longer available: {', '.join(removed)}.")
    if reduced:
        flash(f"Quantity lowered to what's in stock: {', '.join(reduced)}.")

    return lines


def buy_now_lines(user, sticker_id, quantity):
    """A single sticker for "Buy Now", priced from the database. Leaves the
    cart untouched. Returns None if it can't be bought."""
    sticker = db.session.get(Sticker, sticker_id)

    if not sticker or not sticker.is_live:
        flash("That sticker isn't available.")
        return None

    if sticker.artist.user_id == user.id:
        flash("You can't buy your own sticker.")
        return None

    if not sticker.in_stock:
        flash(f"\"{sticker.name}\" is out of stock.")
        return None

    quantity = max(1, min(MAX_QUANTITY, quantity or 1))
    if sticker.stock is not None:
        quantity = min(quantity, sticker.stock)
    unit_paisa = to_paisa(sticker.price)
    return [{
        "item": None,
        "sticker": sticker,
        "name": sticker.name,
        "image": sticker.image,
        "quantity": quantity,
        "unit_paisa": unit_paisa,
        "line_paisa": unit_paisa * quantity,
    }]


# Prices for printing one sheet, used until an admin changes them
DEFAULT_SHEET_PRICES = {"A4": 30000, "A5": 25000, "A6": 20000}  # paisa


def ensure_sheet_prices():
    """Create the default sheet prices the first time the app starts."""
    for size, paisa in DEFAULT_SHEET_PRICES.items():
        if not db.session.get(SheetPrice, size):
            db.session.add(SheetPrice(size=size, price_paisa=paisa))
    db.session.commit()


def sheet_price_paisa(size):
    row = db.session.get(SheetPrice, size)
    return row.price_paisa if row else None


def sheet_lines(user, design_id, quantity):
    """One saved Studio sheet to be printed, priced from its paper size.
    Returns None if it can't be ordered."""
    design = Design.query.filter_by(id=design_id, user_id=user.id).first()
    if not design:
        flash("That sheet isn't in your collection.")
        return None

    try:
        stickers = (json.loads(design.data) or {}).get("stickers") or []
    except ValueError:
        stickers = []
    if not stickers:
        flash(f"\"{design.title}\" is empty. Add stickers in the Studio before ordering prints.")
        return None

    # Custom sizes are priced as the smallest standard sheet they fit on
    print_size = design.print_size
    unit_paisa = sheet_price_paisa(print_size) if print_size else None
    if unit_paisa is None:
        flash(f"{design.size_label} sheets can't be ordered. Use a size that fits on A4.")
        return None

    quantity = max(1, min(MAX_QUANTITY, quantity or 1))
    return [{
        "item": None,
        "sticker": None,
        "design": design,
        "name": f"{design.title} ({design.size_label} sticker sheet)",
        "image": design.thumbnail,
        "quantity": quantity,
        "unit_paisa": unit_paisa,
        "line_paisa": unit_paisa * quantity,
    }]


def copy_upload(relative_path, subfolder):
    """Copy an upload so an order keeps its picture after the original
    changes. Returns the new path, or None."""
    from flask import current_app
    if not relative_path:
        return None
    uploads = os.path.join(current_app.static_folder, "uploads")
    source = os.path.join(uploads, relative_path)
    if not os.path.isfile(source):
        return None
    os.makedirs(os.path.join(uploads, subfolder), exist_ok=True)
    extension = os.path.splitext(relative_path)[1] or ".jpg"
    target = f"{subfolder}/{uuid.uuid4().hex}{extension}"
    shutil.copyfile(source, os.path.join(uploads, target))
    return target


def mark_paid(order, transaction_id):
    # One provider transaction can only ever pay for one order
    if transaction_id and Order.query.filter(
        Order.id != order.id,
        Order.payment_method == order.payment_method,
        Order.transaction_id == transaction_id
    ).first():
        mark_failed(order, "This transaction was already used to pay for another order.")
        return

    # A conditional UPDATE rather than checking order.status in Python: if
    # two requests confirm the same order at once (the provider redirect
    # and a "check status" click, or an admin reconcile), the database lets
    # only one of them through, so purchases are never recorded twice.
    # Refunded orders are left alone: the provider still reports them as
    # completed, and re-checking one must not turn it back into a sale.
    claimed = Order.query.filter(
        Order.id == order.id,
        Order.status.in_(("pending", "failed"))
    ).update({
        "status": "paid",
        "transaction_id": transaction_id,
        "failure_reason": None,
        "paid_at": datetime.utcnow(),
    }, synchronize_session=False)

    if not claimed:
        db.session.commit()
        return

    # Purchases power the profile "Purchased" tab and sales counts
    for line in order.items:
        if line.sticker_id:
            db.session.add(Purchase(user_id=order.user_id, sticker_id=line.sticker_id))

    # Orders hold their stock from checkout, so usually nothing to do here.
    # Older orders, or one whose hold was released when its payment failed
    # before money arrived after all, take it now (only the request that
    # claimed the order above gets this far). Cash-on-delivery orders from
    # before holds reserved stock without a hold row.
    if not (order.is_cod and order.stock_hold is None):
        order_ops.hold_stock(order, strict=False)

    # Fix each line's artist / platform split at today's commission
    earnings.record_splits(order)

    # Paid orders move on to processing
    order_ops.on_paid(order)

    # Empty the cart of what was just bought
    bought = [line.sticker_id for line in order.items if line.sticker_id]
    if bought:
        CartItem.query.filter(
            CartItem.user_id == order.user_id,
            CartItem.sticker_id.in_(bought)
        ).delete(synchronize_session=False)

    db.session.commit()


def mark_failed(order, reason):
    # Only pending orders fail; the condition is checked by the database so
    # an order paid by a request running at the same time stays paid.
    failed = Order.query.filter(
        Order.id == order.id,
        Order.status == "pending"
    ).update({
        "status": "failed",
        "failure_reason": reason[:255],
    }, synchronize_session=False)
    if failed:
        order_ops.on_failed(order, reason)
    db.session.commit()


def record_check(order, source, provider_status, admin=None, note=None):
    db.session.add(PaymentCheck(
        order_id=order.id,
        source=source,
        admin_id=admin.id if admin else None,
        provider_status=(provider_status or "No status")[:40],
        order_status=order.status,
        note=note[:255] if note else None
    ))
    db.session.commit()


def call_json(url, data=None, headers=None):
    """GET (or POST JSON when data is given) and return (status, body)."""
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body, headers=headers or {})
    if body is not None:
        req.add_header("Content-Type", "application/json")

    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        try:
            return error.code, json.loads(error.read() or b"{}")
        except ValueError:
            return error.code, {}
    except (urllib.error.URLError, TimeoutError, ValueError) as error:
        raise PaymentError(f"Couldn't reach the payment provider ({error}).")


# ---------------------------------------------------------------- Khalti

def khalti_headers():
    if not KHALTI_SECRET_KEY:
        raise PaymentError("Khalti isn't configured yet (KHALTI_SECRET_KEY is missing).")
    return {"Authorization": f"Key {KHALTI_SECRET_KEY}"}


def khalti_start(order):
    user = order.user
    status, body = call_json(
        KHALTI_BASE_URL + "epayment/initiate/",
        {
            "return_url": url_for("payments.khalti_return", _external=True),
            "website_url": url_for("home", _external=True),
            "amount": order.total_paisa,
            "purchase_order_id": f"SN-{order.id}",
            "purchase_order_name": f"StickerNest order #{order.id}",
            "customer_info": {"name": user.name, "email": user.email},
        },
        khalti_headers()
    )

    if status != 200 or "payment_url" not in body:
        detail = body.get("detail") or body.get("error_key") or body
        raise PaymentError(f"Khalti couldn't start the payment: {detail}")

    order.payment_reference = body["pidx"]
    db.session.commit()
    return body["payment_url"]


def khalti_verify(order):
    status, body = call_json(
        KHALTI_BASE_URL + "epayment/lookup/",
        {"pidx": order.payment_reference},
        khalti_headers()
    )

    if status == 401:
        raise PaymentError("Khalti rejected our secret key.")

    state = body.get("status")

    if state == "Completed" and body.get("pidx") != order.payment_reference:
        mark_failed(order, "Khalti's confirmation was for a different payment.")
    elif state == "Completed" and body.get("total_amount") == order.total_paisa:
        mark_paid(order, body.get("transaction_id"))
    elif state == "Completed":
        mark_failed(order, "Paid amount didn't match the order total.")
    elif state in ("User canceled", "Expired", "Refunded", "Partially Refunded", "Failed"):
        mark_failed(order, f"Khalti: {state}")
    # Initiated / Pending: leave the order pending and check again later

    return state


# ---------------------------------------------------------------- eSewa

def esewa_amount(paisa):
    """eSewa takes rupees; the exact same string has to be signed."""
    return str(paisa // 100) if paisa % 100 == 0 else f"{paisa / 100:.2f}"


def esewa_sign(fields, names):
    message = ",".join(f"{name}={fields[name]}" for name in names)
    digest = hmac.new(ESEWA_SECRET_KEY.encode(), message.encode(), hashlib.sha256).digest()
    return base64.b64encode(digest).decode()


def esewa_form(order):
    order.payment_reference = f"SN-{order.id}-{secrets.token_hex(4)}"
    db.session.commit()

    amount = esewa_amount(order.total_paisa)
    fields = {
        "amount": amount,
        "tax_amount": "0",
        "total_amount": amount,
        "transaction_uuid": order.payment_reference,
        "product_code": ESEWA_PRODUCT_CODE,
        "product_service_charge": "0",
        "product_delivery_charge": "0",
        "success_url": url_for("payments.esewa_success", _external=True),
        "failure_url": url_for("payments.esewa_failure", order_id=order.id, _external=True),
        "signed_field_names": "total_amount,transaction_uuid,product_code",
    }
    fields["signature"] = esewa_sign(fields, ["total_amount", "transaction_uuid", "product_code"])
    return fields


def esewa_verify(order):
    status, body = call_json(
        ESEWA_STATUS_URL + "?" + urllib.parse.urlencode({
            "product_code": ESEWA_PRODUCT_CODE,
            "total_amount": esewa_amount(order.total_paisa),
            "transaction_uuid": order.payment_reference,
        })
    )

    state = body.get("status")

    try:
        paid_paisa = to_paisa(float(body.get("total_amount") or 0))
    except (TypeError, ValueError):
        raise PaymentError("eSewa sent back an unreadable amount.")

    if state == "COMPLETE" and body.get("transaction_uuid") != order.payment_reference:
        mark_failed(order, "eSewa's confirmation was for a different payment.")
    elif state == "COMPLETE" and paid_paisa == order.total_paisa:
        mark_paid(order, body.get("ref_id"))
    elif state == "COMPLETE":
        mark_failed(order, "Paid amount didn't match the order total.")
    elif state in ("CANCELED", "NOT_FOUND"):
        mark_failed(order, "Payment was cancelled on eSewa.")
    elif state in ("FULL_REFUND", "PARTIAL_REFUND"):
        mark_failed(order, "eSewa refunded this payment.")
    # PENDING / AMBIGUOUS: leave pending and check again later

    return state


def verify_order(order, source, admin=None, note=None):
    """Ask the provider for the order's real status, update the order to
    match and log the check. Returns the provider's status."""
    if not order.payment_reference:
        return None

    try:
        if order.payment_method == "khalti":
            state = khalti_verify(order)
        else:
            state = esewa_verify(order)
    except PaymentError as error:
        db.session.rollback()
        record_check(order, source, "Error", admin, str(error))
        raise

    record_check(order, source, state, admin, note)
    return state


# ---------------------------------------------------------------- Cart

@payments.route("/cart")
def cart():
    user = current_user()
    if not user:
        return login_required_redirect()

    lines = cart_lines(user)

    return render_template(
        "cart.html",
        lines=lines,
        total=sum(line["line_paisa"] for line in lines) / 100,
        max_quantity=MAX_QUANTITY
    )


@payments.route("/cart/add/<int:sticker_id>", methods=["POST"])
def add_to_cart(sticker_id):
    user = current_user()
    if not user:
        return login_required_redirect()

    sticker = Sticker.query.get_or_404(sticker_id)

    if not sticker.is_live:
        abort(404)

    if sticker.artist.user_id == user.id:
        flash("You can't buy your own sticker.")
        return redirect(url_for("sticker_detail", sticker_id=sticker.id))

    if not sticker.in_stock:
        flash(f"\"{sticker.name}\" is out of stock.")
        return redirect(url_for("sticker_detail", sticker_id=sticker.id))

    quantity = max(1, min(MAX_QUANTITY, request.form.get("quantity", 1, type=int) or 1))
    limit = MAX_QUANTITY if sticker.stock is None else min(MAX_QUANTITY, sticker.stock)

    item = CartItem.query.filter_by(user_id=user.id, sticker_id=sticker.id).first()
    if item:
        item.quantity = min(limit, item.quantity + quantity)
    else:
        db.session.add(CartItem(user_id=user.id, sticker_id=sticker.id, quantity=min(limit, quantity)))
    db.session.commit()

    flash(f"Added \"{sticker.name}\" to your cart.")
    return redirect(request.referrer or url_for("payments.cart"))


@payments.route("/cart/update/<int:item_id>", methods=["POST"])
def update_cart(item_id):
    user = current_user()
    if not user:
        return login_required_redirect()

    item = CartItem.query.filter_by(id=item_id, user_id=user.id).first_or_404()
    quantity = request.form.get("quantity", type=int)

    if not quantity or quantity < 1:
        db.session.delete(item)
    else:
        stock = item.sticker.stock if item.sticker else None
        item.quantity = min(MAX_QUANTITY, quantity, stock if stock is not None else MAX_QUANTITY)
        if stock is not None and quantity > stock:
            flash(f"Only {stock} of \"{item.sticker.name}\" left in stock.")
    db.session.commit()

    return redirect(url_for("payments.cart"))


@payments.route("/cart/remove/<int:item_id>", methods=["POST"])
def remove_from_cart(item_id):
    user = current_user()
    if not user:
        return login_required_redirect()

    item = CartItem.query.filter_by(id=item_id, user_id=user.id).first_or_404()
    db.session.delete(item)
    db.session.commit()

    flash("Removed from your cart.")
    return redirect(url_for("payments.cart"))


# ---------------------------------------------------------------- Checkout

def lines_need_shipping(lines):
    """True unless every product in the order is a digital download."""
    return any(
        not line["sticker"]
        or not (line["sticker"].listing and line["sticker"].listing.product_type == "digital")
        for line in lines
    )


def last_address(user):
    """The address from the user's latest order, to pre-fill checkout."""
    previous = (
        OrderAddress.query.join(Order, OrderAddress.order_id == Order.id)
        .filter(Order.user_id == user.id)
        .order_by(Order.id.desc())
        .first()
    )
    if not previous:
        return {"full_name": user.name}
    return {field: getattr(previous, field) or "" for field in ADDRESS_FIELDS}


ADDRESS_FIELDS = {
    "full_name": 120, "phone": 20, "address_line": 200, "city": 80,
    "province": 30, "postal_code": 10, "landmark": 200,
}


def parse_address(form):
    """(address dict, errors) from the checkout form."""
    address = {field: " ".join((form.get(field) or "").split())[:limit] for field, limit in ADDRESS_FIELDS.items()}
    errors = {}
    for field, label in (("full_name", "Enter the recipient's name."),
                         ("address_line", "Enter the street or tole."),
                         ("city", "Enter the city or municipality.")):
        if not address[field]:
            errors[field] = label
    if not re.fullmatch(r"\+?[0-9][0-9 -]{6,18}", address["phone"]):
        errors["phone"] = "Enter a phone number the courier can call, e.g. 98XXXXXXXX."
    if address["province"] not in OrderAddress.PROVINCES:
        errors["province"] = "Choose a province."
    if address["postal_code"] and not address["postal_code"].isdigit():
        errors["postal_code"] = "Postal codes are numbers only."
    address = {field: value or None for field, value in address.items()}
    return address, errors


def place_cod_order(order):
    """A cash-on-delivery order is confirmed straight away: no online
    payment to wait for. Its stock is reserved now (and put back if it's
    cancelled) so two orders can't both take the last one. The sale
    itself (purchases, artist earnings) is recorded when the admin
    records the cash."""
    order_ops.hold_stock(order, strict=False)  # already held at checkout
    order_ops.on_cod_placed(order)

    bought = [line.sticker_id for line in order.items if line.sticker_id]
    if bought:
        CartItem.query.filter(
            CartItem.user_id == order.user_id,
            CartItem.sticker_id.in_(bought)
        ).delete(synchronize_session=False)
    db.session.commit()


@payments.route("/checkout", methods=["GET", "POST"])
def checkout():
    user = current_user()
    if not user:
        return login_required_redirect()

    # "Buy Now" checks out one sticker (?buy=<id>) without using the cart
    buy_id = request.values.get("buy", type=int)
    sheet_id = request.values.get("sheet", type=int)
    quantity = request.values.get("quantity", 1, type=int)

    if sheet_id:
        lines = sheet_lines(user, sheet_id, quantity)
        if not lines:
            return redirect(url_for("profile") + "#collection")
        back = url_for("payments.checkout", sheet=sheet_id, quantity=lines[0]["quantity"])
    elif buy_id:
        lines = buy_now_lines(user, buy_id, quantity)
        if not lines:
            return redirect(request.referrer or url_for("shop"))
        back = url_for("payments.checkout", buy=buy_id, quantity=lines[0]["quantity"])
    else:
        lines = cart_lines(user)
        if not lines:
            flash("Your cart is empty.")
            return redirect(url_for("payments.cart"))
        back = url_for("payments.checkout")

    total_paisa = sum(line["line_paisa"] for line in lines)
    needs_shipping = lines_need_shipping(lines)

    def show_checkout(address, errors=None):
        return render_template(
            "checkout.html",
            lines=lines,
            total=total_paisa / 100,
            buy_now=lines[0] if buy_id else None,
            sheet_order=lines[0] if sheet_id else None,
            max_quantity=MAX_QUANTITY,
            khalti_ready=bool(KHALTI_SECRET_KEY),
            khalti_min=KHALTI_MIN_PAISA / 100,
            needs_shipping=needs_shipping,
            address=address,
            address_errors=errors or {},
            provinces=OrderAddress.PROVINCES
        ), 400 if errors else 200

    if request.method == "GET":
        return show_checkout(last_address(user))

    address, address_errors = parse_address(request.form) if needs_shipping else (None, {})
    if address_errors:
        flash("Please check your delivery address.")
        return show_checkout(address, address_errors)

    method = request.form.get("payment_method")

    if method not in ("khalti", "esewa", "cod"):
        flash("Please choose how you'd like to pay.")
        return redirect(back)

    if method == "cod" and not needs_shipping:
        flash("Cash on delivery is only for orders we deliver. Pay digital downloads with Khalti or eSewa.")
        return redirect(back)

    if method == "khalti" and total_paisa < KHALTI_MIN_PAISA:
        flash(f"Khalti needs an order of at least {format_paisa(KHALTI_MIN_PAISA)}. Try eSewa or add more stickers.")
        return redirect(back)

    # The total is worked out here from database prices, never taken from
    # the form.
    order = Order(user_id=user.id, payment_method=method, total_paisa=total_paisa)
    for line in lines:
        item = OrderItem(
            sticker_id=line["sticker"].id if line["sticker"] else None,
            sticker_name=line["name"][:100],
            sticker_image=line["image"],
            unit_price_paisa=line["unit_paisa"],
            quantity=line["quantity"]
        )
        design = line.get("design")
        if design:
            # Keep a copy of the sheet as ordered, for printing
            item.sticker_image = copy_upload(design.thumbnail, "orders")
            item.sheet = OrderSheet(
                design_id=design.id,
                # The standard sheet it is printed on; the line name has the exact size
                paper_size=design.print_size,
                orientation=design.orientation,
                data=design.data,
            )
        order.items.append(item)
    if address:
        order.address = OrderAddress(**address)
    db.session.add(order)
    db.session.flush()

    # Hold the stock now, while the customer pays, so nobody else can buy
    # the same last units; it goes back if the payment fails or expires
    try:
        order_ops.hold_stock(order, strict=True)
    except order_ops.OutOfStock as error:
        db.session.rollback()
        flash(f"{error} Please adjust your order.")
        return redirect(back if (buy_id or sheet_id) else url_for("payments.cart"))
    db.session.commit()

    if method == "cod":
        place_cod_order(order)
        flash("Order placed! Pay in cash when it's delivered.")
        return redirect(url_for("payments.order_detail", order_id=order.id))

    try:
        if method == "khalti":
            return redirect(khalti_start(order))

        return render_template(
            "esewa_redirect.html",
            form_url=ESEWA_FORM_URL,
            fields=esewa_form(order),
            order=order
        )
    except PaymentError as error:
        mark_failed(order, str(error))
        flash(str(error))
        return redirect(url_for("payments.order_detail", order_id=order.id))


# ---------------------------------------------------------------- Provider returns

@payments.route("/payment/khalti/return")
def khalti_return():
    pidx = request.args.get("pidx", "")
    order = Order.query.filter_by(payment_method="khalti", payment_reference=pidx).first_or_404()

    try:
        verify_order(order, "return")
    except PaymentError as error:
        flash(f"{error} We'll keep checking; refresh this page in a moment.")

    return redirect(url_for("payments.order_detail", order_id=order.id))


@payments.route("/payment/esewa/success")
def esewa_success():
    try:
        data = json.loads(base64.b64decode(request.args.get("data", "")))
        names = data["signed_field_names"].split(",")
        signature_ok = hmac.compare_digest(esewa_sign(data, names), data.get("signature", ""))
    except (ValueError, KeyError, TypeError):
        abort(400)

    order = Order.query.filter_by(
        payment_method="esewa",
        payment_reference=data.get("transaction_uuid")
    ).first_or_404()

    if not signature_ok:
        flash("We couldn't verify eSewa's response. Checking with eSewa directly.")

    # The signed redirect is a hint; eSewa's status API decides.
    try:
        verify_order(order, "return", note=None if signature_ok else "Redirect signature didn't match.")
    except PaymentError as error:
        flash(f"{error} We'll keep checking; refresh this page in a moment.")

    return redirect(url_for("payments.order_detail", order_id=order.id))


@payments.route("/payment/esewa/failure/<int:order_id>")
def esewa_failure(order_id):
    user = current_user()
    if not user:
        return login_required_redirect()

    order = Order.query.filter_by(id=order_id, user_id=user.id, payment_method="esewa").first_or_404()

    # Ask eSewa rather than assuming: the customer may have paid anyway
    try:
        verify_order(order, "return")
    except PaymentError:
        pass

    if order.status == "pending":
        mark_failed(order, "Payment was cancelled on eSewa.")

    return redirect(url_for("payments.order_detail", order_id=order.id))


# ---------------------------------------------------------------- Orders

@payments.route("/orders")
def orders():
    user = current_user()
    if not user:
        return login_required_redirect()

    return render_template(
        "orders.html",
        orders=Order.query.filter_by(user_id=user.id).order_by(Order.id.desc()).all()
    )


@payments.route("/orders/<int:order_id>")
def order_detail(order_id):
    user = current_user()
    if not user:
        return login_required_redirect()

    order = Order.query.filter_by(id=order_id, user_id=user.id).first_or_404()

    return render_template("order_detail.html", order=order)


@payments.route("/orders/<int:order_id>/verify", methods=["POST"])
def verify_order_status(order_id):
    user = current_user()
    if not user:
        return login_required_redirect()

    order = Order.query.filter_by(id=order_id, user_id=user.id).first_or_404()

    if order.status != "pending":
        return redirect(url_for("payments.order_detail", order_id=order.id))

    try:
        verify_order(order, "customer")
    except PaymentError as error:
        flash(str(error))
    else:
        if order.status == "pending":
            flash("The payment is still being processed. Please check again shortly.")

    return redirect(url_for("payments.order_detail", order_id=order.id))


# ---------------------------------------------------------------- Admin

ORDER_STATUSES = ["pending", "paid", "failed", "refunded"]
FULFILMENT_STATUSES = ["pending", "processing", "shipped", "delivered", "cancelled"]


def fulfilment_expr():
    """Order.fulfilment_status in SQL: the stored status, or the one
    derived from the payment for orders without a fulfilment row."""
    return func.coalesce(OrderFulfilment.status, db.case(
        (Order.status == "paid", "processing"),
        (Order.status.in_(("failed", "refunded")), "cancelled"),
        else_="pending"
    ))
PAYMENT_METHODS = ["khalti", "esewa", "cod"]
ORDERS_PER_PAGE = 20

# Pending orders younger than this may still have a customer on the
# provider's page, so reconciling leaves them alone.
RECONCILE_AFTER = timedelta(minutes=15)

# Each order is one call to the provider, so keep a single run short.
RECONCILE_BATCH = 15


def current_admin():
    user = current_user()
    return user if user and user.role == "admin" else None


def admin_denied():
    if "user_id" not in session:
        return redirect(url_for("login"))
    flash("Access denied.")
    return redirect(url_for("home"))


def parse_date(value):
    try:
        return datetime.strptime(value, "%Y-%m-%d")
    except (TypeError, ValueError):
        return None


def stale_pending_orders():
    # Cash-on-delivery orders are unpaid until delivery; no provider to ask
    return Order.query.filter(
        Order.status == "pending",
        Order.payment_method != "cod",
        Order.created_at < datetime.utcnow() - RECONCILE_AFTER
    )


def filtered_orders():
    """The admin order query narrowed by the request's search / method /
    status / date filters, plus those filters cleaned up for the page."""
    search = request.args.get("search", "").strip()
    method = request.args.get("method", "")
    status = request.args.get("status", "")
    date_from = parse_date(request.args.get("from"))
    date_to = parse_date(request.args.get("to"))

    fulfilment = request.args.get("fulfilment", "")
    query = Order.query.join(User, Order.user_id == User.id).outerjoin(
        OrderFulfilment, OrderFulfilment.order_id == Order.id)

    if search:
        # "12", "#12" and "SN-12" find order 12; anything else matches the
        # customer or a Khalti / eSewa reference.
        order_id = re.fullmatch(r"(?:#|SN-)?(\d+)", search, re.IGNORECASE)
        if order_id:
            query = query.filter(Order.id == int(order_id.group(1)))
        else:
            like = f"%{search}%"
            query = query.filter(
                db.or_(
                    User.name.ilike(like),
                    User.email.ilike(like),
                    Order.payment_reference.ilike(like),
                    Order.transaction_id.ilike(like)
                )
            )

    if method in PAYMENT_METHODS:
        query = query.filter(Order.payment_method == method)
    else:
        method = ""

    if fulfilment in FULFILMENT_STATUSES:
        query = query.filter(fulfilment_expr() == fulfilment)
    else:
        fulfilment = ""

    if status in ORDER_STATUSES:
        query = query.filter(Order.status == status)
    else:
        status = ""

    if date_from:
        query = query.filter(Order.created_at >= date_from)
    if date_to:
        query = query.filter(Order.created_at < date_to + timedelta(days=1))

    filters = {
        "search": search,
        "method": method,
        "status": status,
        "fulfilment": fulfilment,
        "from": date_from.strftime("%Y-%m-%d") if date_from else "",
        "to": date_to.strftime("%Y-%m-%d") if date_to else "",
    }
    return query.order_by(Order.id.desc()), filters


def csv_cell(value):
    """Stop spreadsheet apps running a customer's name as a formula."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


@payments.route("/admin/orders/export.csv")
def admin_export_orders():
    """Every order matching the current filters, as a spreadsheet."""
    if not current_admin():
        return admin_denied()

    query, _ = filtered_orders()

    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow([
        "Order", "Placed (UTC)", "Customer", "Email", "Items", "Total (Rs.)",
        "Method", "Order status", "Payment status", "Payment reference", "Transaction ID", "Paid at (UTC)", "Failure reason"
    ])
    for order in query.yield_per(200):
        writer.writerow([csv_cell(value) for value in (
            f"SN-{order.id}",
            order.created_at.strftime("%Y-%m-%d %H:%M"),
            order.user.name,
            order.user.email,
            order.item_count,
            # Plain number so spreadsheets can add the column up
            f"{order.total_paisa // 100}.{order.total_paisa % 100:02d}",
            order.method_label,
            order.fulfilment_status,
            order.payment_status,
            order.payment_reference,
            order.transaction_id,
            order.paid_at.strftime("%Y-%m-%d %H:%M") if order.paid_at else "",
            order.failure_reason,
        )])

    filename = f"stickernest-orders-{datetime.utcnow():%Y-%m-%d}.csv"
    return Response(
        "﻿" + out.getvalue(),  # BOM so Excel reads names as UTF-8
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )


MAX_SHEET_PRICE = 50000  # rupees


@payments.route("/admin/orders/sheet-prices", methods=["GET", "POST"])
def admin_sheet_prices():
    """Print prices for Studio sheets, one per paper size."""
    admin = current_admin()
    if not admin:
        return admin_denied()

    rows = {row.size: row for row in SheetPrice.query.all()}

    if request.method == "POST":
        changed, errors = [], []
        for size in DEFAULT_SHEET_PRICES:
            raw = (request.form.get(f"price-{size}") or "").strip()
            try:
                rupees = float(raw)
            except ValueError:
                errors.append(f"Enter a price for {size}.")
                continue
            if not 1 <= rupees <= MAX_SHEET_PRICE:
                errors.append(f"{size} price must be between Rs. 1 and Rs. {MAX_SHEET_PRICE:,}.")
                continue
            paisa = to_paisa(rupees)
            row = rows.get(size)
            if row is None:
                row = rows[size] = SheetPrice(size=size, price_paisa=paisa)
                db.session.add(row)
            if row.price_paisa != paisa:
                changed.append(f"{size} {format_paisa(row.price_paisa)} → {format_paisa(paisa)}")
                row.price_paisa = paisa
            row.updated_by = admin.id

        if errors:
            db.session.rollback()
            flash(" ".join(errors))
        elif changed:
            db.session.commit()
            current_app.logger.info("Sheet prices changed by %s: %s", admin.email, "; ".join(changed))
            flash("Sheet prices updated: " + "; ".join(changed) + ". New orders use these prices.")
        else:
            flash("Nothing changed.")
        return redirect(url_for("payments.admin_sheet_prices"))

    ordered = dict(
        db.session.query(OrderSheet.paper_size, func.coalesce(func.sum(OrderItem.quantity), 0))
        .join(OrderItem, OrderSheet.order_item_id == OrderItem.id)
        .group_by(OrderSheet.paper_size)
        .all()
    )
    editors = {user.id: user for user in User.query.filter(
        User.id.in_([row.updated_by for row in rows.values() if row.updated_by])
    )} if rows else {}
    return render_template(
        "admin/sheet_prices.html",
        sizes=[(size, rows.get(size)) for size in DEFAULT_SHEET_PRICES],
        dimensions={"A4": "210 × 297 mm", "A5": "148 × 210 mm", "A6": "105 × 148 mm"},
        ordered=ordered,
        editors=editors,
        max_price=MAX_SHEET_PRICE,
    )


@payments.route("/admin/orders")
def admin_orders():
    if not current_admin():
        return admin_denied()

    query, filters = filtered_orders()

    pagination = query.paginate(
        page=request.args.get("page", 1, type=int),
        per_page=ORDERS_PER_PAGE,
        error_out=False
    )

    # Overview figures cover every order, not just the filtered ones
    status_counts = dict(
        db.session.query(Order.status, func.count(Order.id))
        .group_by(Order.status)
        .all()
    )
    revenue_paisa = (
        db.session.query(func.coalesce(func.sum(Order.total_paisa), 0))
        .filter(Order.status == "paid")
        .scalar()
    )

    return render_template(
        "admin/orders.html",
        pagination=pagination,
        orders=pagination.items,
        quick={order.id: order_ops.quick_options(order) for order in pagination.items},
        filters=filters,
        active_filters={key: value for key, value in filters.items() if value},
        status_counts=status_counts,
        total_orders=sum(status_counts.values()),
        revenue=revenue_paisa / 100,
        stale_count=stale_pending_orders().count(),
        to_ship=Order.query.outerjoin(OrderFulfilment, OrderFulfilment.order_id == Order.id)
            .filter(fulfilment_expr() == "processing").count(),
        reconcile_minutes=int(RECONCILE_AFTER.total_seconds() // 60)
    )


@payments.route("/admin/orders/<int:order_id>")
def admin_order_detail(order_id):
    if not current_admin():
        return admin_denied()

    order = db.get_or_404(Order, order_id)

    customer_orders = Order.query.filter_by(user_id=order.user_id)
    customer_spent_paisa = (
        db.session.query(func.coalesce(func.sum(Order.total_paisa), 0))
        .filter(Order.user_id == order.user_id, Order.status == "paid")
        .scalar()
    )

    return render_template(
        "admin/order_detail.html",
        order=order,
        checks=order.checks[:20],
        customer_order_count=customer_orders.count(),
        customer_paid_count=customer_orders.filter_by(status="paid").count(),
        customer_spent=customer_spent_paisa / 100,
        # Only paid orders are shared out between artists and the platform
        split=earnings.order_split(order) if order.status == "paid" else None,
        couriers=order_ops.COURIERS,
        can_record_cash=order_ops.can_record_cash(order),
        can_edit_address=order_ops.can_edit_address(order),
        can_edit_items=order_ops.can_edit_items(order),
        can_edit_tracking=order_ops.can_edit_tracking(order),
        provinces=OrderAddress.PROVINCES,
        max_quantity=MAX_QUANTITY,
        refund_methods=order_ops.REFUND_METHODS
    )


def order_action(order_id):
    """(admin, order, back) for the admin order actions, or a redirect."""
    admin = current_admin()
    if not admin:
        return None, None, admin_denied()
    order = db.get_or_404(Order, order_id)
    return admin, order, redirect(url_for("payments.admin_order_detail", order_id=order.id))


@payments.route("/admin/orders/<int:order_id>/fulfilment", methods=["POST"])
def admin_order_fulfilment(order_id):
    admin, order, back = order_action(order_id)
    if not order:
        return back
    try:
        order_ops.set_fulfilment(
            order, request.form.get("status", ""), admin,
            note=(request.form.get("note") or "").strip(),
            courier=request.form.get("courier"),
            tracking=request.form.get("tracking"),
        )
    except order_ops.OrderError as error:
        flash(str(error))
        return back
    db.session.commit()
    flash(f"Order SN-{order.id} is now {order.fulfilment_status}.")
    return back


@payments.route("/admin/orders/<int:order_id>/address", methods=["POST"])
def admin_order_address(order_id):
    admin, order, back = order_action(order_id)
    if not order:
        return back
    address, errors = parse_address(request.form)
    if errors:
        flash(" ".join(errors.values()))
        return back
    try:
        changed = order_ops.edit_address(order, address, admin)
    except order_ops.OrderError as error:
        flash(str(error))
        return back
    db.session.commit()
    flash("Delivery address updated." if changed else "Nothing changed.")
    return back


@payments.route("/admin/orders/<int:order_id>/items", methods=["POST"])
def admin_order_items(order_id):
    admin, order, back = order_action(order_id)
    if not order:
        return back
    quantities, prices = {}, {}
    for item in order.items:
        value = request.form.get(f"qty-{item.id}", type=int)
        if request.form.get(f"remove-{item.id}"):
            value = 0
        if value is not None:
            quantities[item.id] = value
        # Revised unit price in rupees (optional)
        price = request.form.get(f"price-{item.id}", type=float)
        if price is not None:
            if not 0 < price <= MAX_SHEET_PRICE:
                flash(f"{item.sticker_name}: enter a price between Rs. 1 and Rs. {MAX_SHEET_PRICE:,}.")
                return back
            prices[item.id] = to_paisa(price)
    try:
        changed = order_ops.edit_items(order, quantities, admin, MAX_QUANTITY, prices)
    except order_ops.OrderError as error:
        db.session.rollback()
        flash(str(error))
        return back
    db.session.commit()
    flash(f"Items updated. New total {format_paisa(order.total_paisa)}." if changed else "Nothing changed.")
    return back


@payments.route("/admin/orders/<int:order_id>/tracking", methods=["POST"])
def admin_order_tracking(order_id):
    admin, order, back = order_action(order_id)
    if not order:
        return back
    try:
        changed = order_ops.edit_tracking(order, request.form.get("courier"), request.form.get("tracking"), admin)
    except order_ops.OrderError as error:
        flash(str(error))
        return back
    db.session.commit()
    flash("Courier details updated." if changed else "Nothing changed.")
    return back


@payments.route("/admin/orders/<int:order_id>/cancel", methods=["POST"])
def admin_order_cancel(order_id):
    admin, order, back = order_action(order_id)
    if not order:
        return back
    try:
        order_ops.cancel(order, admin, (request.form.get("reason") or "").strip())
    except order_ops.OrderError as error:
        flash(str(error))
        return back
    db.session.commit()
    flash(f"Order SN-{order.id} cancelled. It was never paid, so there's nothing to refund.")
    return back


@payments.route("/admin/orders/<int:order_id>/cash", methods=["POST"])
def admin_order_cash(order_id):
    """Record the cash a courier collected for a cash-on-delivery order."""
    admin, order, back = order_action(order_id)
    if not order:
        return back
    if not order_ops.can_record_cash(order):
        flash("Cash can be recorded for unpaid cash-on-delivery orders once they've shipped.")
        return back
    if (request.form.get("confirm_total") or "").strip() != str(order.total_paisa // 100):
        flash(f"Type the amount collected in rupees ({order.total_paisa // 100}) to confirm.")
        return back

    # Cash is collected on delivery, so a shipped order is now delivered
    if order.fulfilment_status == "shipped":
        order_ops.set_fulfilment(order, "delivered", admin, note="Delivered and cash collected")
    note = (request.form.get("note") or "").strip()
    if note:
        order_ops.log(order, "note", note=note, admin=admin)
    mark_paid(order, f"COD-{order.id}")

    flash(f"Cash of {format_paisa(order.total_paisa)} recorded for SN-{order.id}. The order is paid.")
    return back


@payments.route("/admin/orders/<int:order_id>/quick", methods=["POST"])
def admin_order_quick(order_id):
    """Change method, order status or payment from the orders list."""
    admin, order, back = order_action(order_id)
    if not order:
        return back
    target = request.form.get("next") or ""
    back_to_list = redirect(target if target.startswith("/admin/orders") and "//" not in target
                            else url_for("payments.admin_orders"))
    field, value = request.form.get("field"), request.form.get("value", "")

    try:
        if field == "method":
            if value == order.payment_method:
                return back_to_list
            if value != "cod":
                raise order_ops.OrderError("That payment method can't be set from here.")
            order_ops.switch_to_cod(order, admin)
            message = f"SN-{order.id} is now cash on delivery."

        elif field == "fulfilment":
            if value == order.fulfilment_status:
                return back_to_list
            if value not in order_ops.fulfilment_options(order):
                raise order_ops.OrderError(f"SN-{order.id} can't be marked {value} from here.")
            if value == "cancelled":
                order_ops.cancel(order, admin, (request.form.get("reason") or "").strip())
            else:
                order_ops.set_fulfilment(order, value, admin)
            message = f"SN-{order.id} is now {order.FULFILMENT_LABELS[value].lower()}."

        elif field == "payment":
            if value == "refunded" and "refunded" in order_ops.payment_options(order):
                # A refund needs how and why: finish it on the order page
                return redirect(url_for("payments.admin_order_detail", order_id=order.id, _anchor="refund"))
            if value != "paid" or "paid" not in order_ops.payment_options(order):
                raise order_ops.OrderError(f"SN-{order.id}'s payment can't be changed from here.")
            if order.fulfilment_status == "shipped":
                order_ops.set_fulfilment(order, "delivered", admin, note="Delivered and cash collected")
            mark_paid(order, f"COD-{order.id}")
            flash(f"Cash of {format_paisa(order.total_paisa)} recorded for SN-{order.id}. The order is paid.")
            return back_to_list
        else:
            return back_to_list
    except order_ops.OrderError as error:
        db.session.rollback()
        flash(str(error))
        return back_to_list

    db.session.commit()
    flash(message)
    return back_to_list


@payments.route("/admin/orders/<int:order_id>/refund", methods=["POST"])
def admin_order_refund(order_id):
    admin, order, back = order_action(order_id)
    if not order:
        return back
    if (request.form.get("confirm_total") or "").strip() != str(order.total_paisa // 100):
        flash(f"Type the order total in rupees ({order.total_paisa // 100}) to confirm the refund.")
        return back
    try:
        order_ops.refund(
            order, admin,
            method=request.form.get("method", ""),
            reference=request.form.get("reference"),
            reason=(request.form.get("reason") or "").strip(),
        )
    except order_ops.OrderError as error:
        flash(str(error))
        return back
    db.session.commit()
    flash(f"Refund of {format_paisa(order.total_paisa)} recorded for SN-{order.id}. "
          "Stock was put back and the sale no longer counts towards revenue.")
    return back


@payments.route("/admin/orders/<int:order_id>/note", methods=["POST"])
def admin_order_note(order_id):
    admin, order, back = order_action(order_id)
    if not order:
        return back
    note = (request.form.get("note") or "").strip()
    if note:
        order_ops.log(order, "note", note=note, admin=admin)
        db.session.commit()
        flash("Note added to the order history.")
    return back


def invoice_response(order):
    pdf = invoice_pdf.render(order)
    return Response(pdf, mimetype="application/pdf", headers={
        "Content-Disposition": f"attachment; filename=StickerNest-invoice-SN-{order.id}.pdf"
    })


@payments.route("/admin/orders/<int:order_id>/invoice.pdf")
def admin_order_invoice(order_id):
    if not current_admin():
        return admin_denied()
    order = db.get_or_404(Order, order_id)
    return invoice_response(order)


@payments.route("/orders/<int:order_id>/invoice.pdf")
def order_invoice(order_id):
    user = current_user()
    if not user:
        return login_required_redirect()
    order = Order.query.filter_by(id=order_id, user_id=user.id).first_or_404()
    if order.status not in ("paid", "refunded"):
        flash("An invoice is available once the order is paid.")
        return redirect(url_for("payments.order_detail", order_id=order.id))
    return invoice_response(order)


@payments.route("/admin/orders/<int:order_id>/verify", methods=["POST"])
def admin_verify_order(order_id):
    """Re-check any order with the provider. Pending orders get settled,
    failed ones are switched to paid if the provider says the money
    arrived, and paid ones show up refunds in the check history."""
    admin = current_admin()
    if not admin:
        return admin_denied()

    order = db.get_or_404(Order, order_id)
    back = redirect(url_for("payments.admin_order_detail", order_id=order.id))

    if not order.payment_reference:
        flash("This order never reached the payment provider, so there's nothing to check.")
        return back

    before = order.status

    try:
        state = verify_order(order, "admin", admin)
    except PaymentError as error:
        flash(str(error))
        return back

    if order.status != before:
        flash(f"Order #{order.id} changed from {before} to {order.status}. The provider reports \"{state}\".")
    else:
        flash(f"No change: the provider reports \"{state or 'no status'}\", so order #{order.id} stays {order.status}.")

    return back


def reconcile_stale(source="system", admin=None):
    """Ask the provider about orders stuck in pending. Orders the customer
    abandoned come back as expired or cancelled and are closed (stock was
    never taken for them); paid ones are settled. Returns (orders, counts)."""
    # Least recently checked first, so orders the provider keeps calling
    # pending can't hold up the rest of the queue between runs.
    last_check = (
        db.session.query(PaymentCheck.order_id, func.max(PaymentCheck.checked_at).label("at"))
        .group_by(PaymentCheck.order_id)
        .subquery()
    )
    stale = (
        stale_pending_orders()
        .outerjoin(last_check, last_check.c.order_id == Order.id)
        .order_by(last_check.c.at.is_(None).desc(), last_check.c.at, Order.created_at)
        .limit(RECONCILE_BATCH)
        .all()
    )
    results = {"paid": 0, "failed": 0, "pending": 0, "error": 0}

    for order in stale:
        if not order.payment_reference:
            mark_failed(order, "The payment was never started.")
            record_check(order, source, "Not started", admin)
        else:
            try:
                verify_order(order, source, admin)
            except PaymentError:
                results["error"] += 1
                continue
        results[order.status] += 1

    return stale, results


@payments.route("/admin/orders/reconcile", methods=["POST"])
def admin_reconcile_orders():
    """Settle orders stuck in pending (customer closed the tab, the
    provider never redirected back, ...) by asking the provider."""
    admin = current_admin()
    if not admin:
        return admin_denied()

    stale, results = reconcile_stale(source="admin", admin=admin)

    if not stale:
        flash("No stuck orders to reconcile.")
        return redirect(url_for("payments.admin_orders"))

    summary = f"Checked {len(stale)} pending {'order' if len(stale) == 1 else 'orders'}: " \
              f"{results['paid']} paid, {results['failed']} failed, {results['pending']} still pending"
    if results["error"]:
        summary += f", {results['error']} couldn't reach the provider (see each order's history)"
    flash(summary + ".")

    remaining = stale_pending_orders().count() - results["pending"] - results["error"]
    if remaining > 0:
        flash(f"{remaining} more stuck {'order is' if remaining == 1 else 'orders are'} left; run reconcile again.")

    return redirect(url_for("payments.admin_orders", status="pending"))


# ---------------------------------------------------------------- Background job

AUTO_RECONCILE_EVERY = int(os.environ.get("AUTO_RECONCILE_MINUTES", "5")) * 60
_jobs_started = False


def start_background_jobs(app):
    """Every few minutes, settle or close online orders left unpaid (the
    customer closed the tab, the redirect back never happened...). Safe
    to run in several processes at once: each order is claimed by a
    conditional update. Set AUTO_RECONCILE_MINUTES=0 to turn it off and
    use `flask reconcile-orders` from cron instead."""
    global _jobs_started
    if _jobs_started or AUTO_RECONCILE_EVERY <= 0:
        return
    _jobs_started = True

    import threading
    import time

    def loop():
        while True:
            time.sleep(AUTO_RECONCILE_EVERY)
            with app.app_context():
                try:
                    stale, results = reconcile_stale(source="system")
                    if stale:
                        app.logger.info("Auto-reconcile: %s", results)
                except Exception:  # keep the loop alive; the next run retries
                    db.session.rollback()
                    app.logger.exception("Auto-reconcile failed")
                finally:
                    db.session.remove()

    threading.Thread(target=loop, name="order-reconcile", daemon=True).start()
