from typing import Union

from werkzeug import Response
from werkzeug.utils import secure_filename
import csv
import io
import logging
import math
import os
import re

from flask_wtf.csrf import CSRFProtect, CSRFError
from flask import Flask, render_template, request, redirect, url_for, flash, session, jsonify, make_response, abort
from models import db, User, Sticker, Artist, Category, Wishlist ,Purchase, StickerPhoto, StickerSpec, Follow, NotificationPreference, PrivacyPreference, StickerReview, CartItem, Order, OrderItem, StickerListing, ArtistAccount, SaleSplit, ProductReview, UserAccount, LoginEvent, AccountEvent, AdminNote, SecurityEvent, AuthToken, StaffRole, Design, ProfileCover, SheetPrice, OrderSheet, CoverFraming, COVER_ZOOM_RANGE, cover_view
from booth import booth
from effects_admin import effects_admin
from studio_api import studio_api, studio_asset_exists, claim_studio_asset, save_upload, remove_upload, image_extension

from werkzeug.security import generate_password_hash, check_password_hash
from sqlalchemy import func
from dotenv import load_dotenv
import secrets

import uuid
import smtplib
from email.message import EmailMessage
from datetime import datetime, timedelta

load_dotenv()

# Reads payment keys from the environment, so import after load_dotenv()
from payments import payments
import payments as payment_ops
import staff
from currency import format_rupees, format_paisa
import admin_stats
import earnings
import accounts
import security
import analytics


app = Flask(__name__)

# {{ sticker.price|rupees }} and {{ order.total_paisa|paisa }} -> "Rs. 1,249.50"
app.add_template_filter(format_rupees, "rupees")
app.add_template_filter(format_paisa, "paisa")
# {{ order.created_at|timeago }} -> "5 minutes ago"
app.add_template_filter(admin_stats.relative_time, "timeago")
# {{ 15000000|compact }} -> "Rs. 1.5L" (paisa in, short Nepali units out)
app.add_template_filter(admin_stats.compact_rupees, "compact")
# {{ user_account.last_login_at|npt }} -> "06 Nov 2026, 08:00 PM" (Nepal time)
app.add_template_filter(accounts.npt, "npt")
app.add_template_filter(accounts.device_label, "device")


def load_secret_key():
    """Use SECRET_KEY from the environment, otherwise a random key kept in
    instance/secret_key. A known default key would let anyone forge a
    session cookie and log in as any user without a password."""
    key = os.environ.get("SECRET_KEY")
    if key:
        return key

    path = os.path.join(app.instance_path, "secret_key")
    if os.path.exists(path):
        with open(path) as file:
            return file.read().strip()

    os.makedirs(app.instance_path, exist_ok=True)
    key = secrets.token_hex(32)
    with open(path, "w") as file:
        file.write(key)
    return key


app.secret_key = load_secret_key()

# Every POST form must carry the session's CSRF token, so another site
# can't submit forms (refunds, blocking users...) in an admin's browser.
# The token lasts as long as the session, so a long-open page still works.
app.config["WTF_CSRF_TIME_LIMIT"] = None
csrf = CSRFProtect(app)

# Session cookie: not readable by scripts, not sent on cross-site posts,
# and HTTPS-only once SESSION_COOKIE_SECURE=1 (set it when the site is on HTTPS)
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = os.environ.get("SESSION_COOKIE_SECURE") == "1"

MIN_PASSWORD_LENGTH = 8

# Checked when an email isn't registered, so a failed login takes the same
# time either way and doesn't reveal which emails have accounts.
DUMMY_PASSWORD_HASH = generate_password_hash(secrets.token_hex(16))


ADMIN_EMAIL = "adhikari2186@gmail.com"
staff.OWNER_EMAIL = ADMIN_EMAIL

app.config["SQLALCHEMY_DATABASE_URI"] = os.environ.get(
    "DATABASE_URL",
    "mysql+pymysql://root:@localhost:3307/sticker_site"
)

# Studio uploads (artwork, thumbnails, published stickers).
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024

app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False


class _QuietAssetLog(logging.Filter):
    """Drop the dev server's routine "GET /static/... 200/304" lines so the
    console only shows page requests and real problems (4xx/5xx)."""

    _noise = re.compile(r'"GET /(?:static|studio/assets)/\S* HTTP/[\d.]+" (?:200|304) ')

    def filter(self, record):
        return not self._noise.search(record.getMessage())


logging.getLogger("werkzeug").addFilter(_QuietAssetLog())

db.init_app(app)
# Templates draw cover banners with it (components/cover.html)
app.jinja_env.globals["cover_view"] = cover_view
app.register_blueprint(studio_api)
# The studio API has its own protection: a custom header cross-site forms can't send
csrf.exempt(studio_api)
app.register_blueprint(payments)
app.register_blueprint(booth)
app.register_blueprint(effects_admin)

with app.app_context():

    db.create_all()
    # Default print prices for Studio sheets (A4 / A5 / A6) on first run
    payment_ops.ensure_sheet_prices()


# Warn loudly at startup if live payments are half configured
for _problem in payment_ops.payment_setup_problems():
    app.logger.warning("PAYMENT_MODE=live but %s", _problem)

# Production servers (gunicorn) don't run the block at the bottom of this
# file: BACKGROUND_JOBS=1 starts the auto-reconcile job there
if os.environ.get("BACKGROUND_JOBS") == "1":
    payment_ops.start_background_jobs(app)


@app.cli.command("reconcile-orders")
def reconcile_orders_command():
    """Settle or close unpaid online orders (for cron, as an alternative
    to the background job)."""
    stale, results = payment_ops.reconcile_stale(source="system")
    print(f"Checked {len(stale)} orders: {results}")


@app.errorhandler(CSRFError)
def csrf_failed(error):
    """A form without a valid token: usually a page left open across a
    login or logout. Send the person back to try again."""
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(error="Your session changed. Reload the page and try again."), 400
    flash("That form expired. Please try again.")
    target = request.referrer or ""
    if not target.startswith(request.host_url):
        target = url_for("home")
    return redirect(target)


@app.before_request
def check_staff_access():
    """Every /admin URL belongs to a section; staff only reach the
    sections their role opens. Pages they can't open send them to one
    they can, so a shared link never shows an error."""
    if not request.path.startswith("/admin") or "user_id" not in session:
        return None
    user = db.session.get(User, session["user_id"])
    if not user or user.role != "admin" or staff.allowed_path(user, request.path):
        return None
    landing = staff.landing_endpoint(user)
    if request.method == "GET" and request.path in ("/admin", "/admin/", "/admin/dashboard") and landing:
        return redirect(url_for(landing))
    flash("Your staff role doesn't include that part of the admin panel.")
    return redirect(url_for(landing) if landing else url_for("home"))


@app.before_request
def sign_out_blocked_users():
    """A user blocked while logged in is signed out on their next request."""
    user_id = session.get("user_id")
    if not user_id or request.endpoint == "static":
        return None
    # An admin used "Sign out of all devices": this session's login row was closed
    ref = session.get("login_ref")
    if ref:
        login = LoginEvent.query.filter_by(session_ref=ref, user_id=user_id).first()
        if login and login.logout_reason == "admin_signout":
            session.clear()
            flash("You've been signed out. Please log in again.")
            return redirect(url_for("login"))

    state = db.session.get(UserAccount, user_id)
    if state and state.blocked:
        security.record_logout(user_id, "blocked", request)
        db.session.commit()
        session.clear()
        flash("This account is suspended. Contact us if you think this is a mistake.")
        return redirect(url_for("login"))
    return None


# Home page "Featured Stickers": two full rows of five.
FEATURED_LIMIT = 10

# Thumbnails in static/images/category/thumbs/. Unlisted categories show
# their icon.
CATEGORY_IMAGES = {
    "Animals": "animals.webp",
    "Anime": "anime.webp",
    "Gaming": "gaming.webp",
    "Kathmandu": "kathmandu.webp",
    "Minimal": "minimal.webp",
    "Nature": "nature.webp",
    "Pop Culture": "pop-culture.webp",
    "Quotes": "quotes.webp",
    "Travel": "travel.webp",
}


# Sticker page: extra photos from other angles, and "You may also like"
MAX_EXTRA_PHOTOS = 4
SIMILAR_LIMIT = 5
SEARCH_ARTIST_LIMIT = 8


def save_sticker_details(sticker, form, files):
    """Save the optional product details and extra photos from the create /
    edit sticker forms. Returns how many photo uploads were skipped."""
    material = (form.get("material") or "").strip()[:120] or None
    dimensions = (form.get("dimensions") or "").strip()[:60] or None
    finish = (form.get("finish") or "").strip()[:60] or None

    if material or dimensions or finish or sticker.spec:
        if not sticker.spec:
            sticker.spec = StickerSpec()
        sticker.spec.material = material
        sticker.spec.dimensions = dimensions
        sticker.spec.finish = finish

    remove_ids = set(form.getlist("remove_photo"))
    for photo in list(sticker.photos):
        if str(photo.id) in remove_ids:
            # Only delete files this feature saved, never a shared image
            if photo.filename.startswith("angles/"):
                remove_upload(photo.filename)
            sticker.photos.remove(photo)

    skipped = 0
    for file in files.getlist("photos"):
        if not file or not file.filename:
            continue
        if len(sticker.photos) >= MAX_EXTRA_PHOTOS:
            skipped += 1
            continue
        filename = save_upload(file, "angles")
        if not filename:
            skipped += 1
            continue
        sticker.photos.append(StickerPhoto(filename=filename))

    for position, photo in enumerate(sticker.photos):
        photo.position = position

    return skipped


def sticker_is_live():
    """Filter for stickers shoppers can see: approved by an admin (or from
    before reviews existed) and not unpublished. Matches Sticker.is_live."""
    unreviewed = db.select(StickerReview.sticker_id).where(
        StickerReview.status != "approved"
    )
    unpublished = db.select(StickerListing.sticker_id).where(
        StickerListing.publish_status != "published"
    )
    suspended = db.select(Artist.id).join(
        ArtistAccount, ArtistAccount.user_id == Artist.user_id
    ).where(ArtistAccount.suspended.is_(True))
    blocked = db.select(Artist.id).join(
        UserAccount, UserAccount.user_id == Artist.user_id
    ).where(UserAccount.blocked.is_(True))
    return db.and_(
        Sticker.id.notin_(unreviewed),
        Sticker.id.notin_(unpublished),
        Sticker.artist_id.notin_(suspended),
        Sticker.artist_id.notin_(blocked)
    )


def category_summaries():
    """Every category A-Z with its sticker count and thumbnail."""
    rows = (
        db.session.query(Category, func.count(Sticker.id))
        .outerjoin(
            Sticker,
            db.and_(Sticker.category_id == Category.id, sticker_is_live())
        )
        .group_by(Category.id)
        .order_by(Category.name)
        .all()
    )
    return [
        {
            "category": category,
            "count": count,
            "image": CATEGORY_IMAGES.get(category.name),
        }
        for category, count in rows
    ]


# Shop and search load this many stickers at a time; more load on scroll.
SHOP_PAGE_SIZE = 20


def render_sticker_list(query, title, active_category=None, search=None, matched_artists=None):
    """Render the shop page, or with ?partial=1 just the next batch of cards
    (used by the infinite scroll in static/js/main.js)."""
    page = max(1, request.args.get("page", 1, type=int))
    total = query.count()
    stickers = (
        query.order_by(Sticker.id.desc())
        .offset((page - 1) * SHOP_PAGE_SIZE)
        .limit(SHOP_PAGE_SIZE)
        .all()
    )

    next_url = None
    if page * SHOP_PAGE_SIZE < total:
        args = {k: v for k, v in request.args.items() if k not in ("page", "partial")}
        next_url = url_for(request.endpoint, page=page + 1, **args)

    context = dict(
        stickers=stickers,
        like_counts=like_counts_for(stickers),
        liked_ids=current_liked_ids(),
    )

    if request.args.get("partial"):
        response = make_response(render_template("components/sticker_grid_items.html", **context))
        response.headers["X-Next-Page"] = next_url or ""
        return response

    return render_template(
        "shop.html",
        title=title,
        total=total,
        next_url=next_url,
        categories=category_summaries(),
        all_count=Sticker.query.filter(sticker_is_live()).count(),
        active_category=active_category,
        search=search,
        matched_artists=matched_artists or [],
        **context
    )


def like_counts_for(stickers):
    """Map sticker id -> number of likes (wishlist saves)."""
    if not stickers:
        return {}
    return dict(
        db.session.query(Wishlist.sticker_id, func.count(Wishlist.id))
        .filter(Wishlist.sticker_id.in_([s.id for s in stickers]))
        .group_by(Wishlist.sticker_id)
        .all()
    )


def followed_artist_ids():
    """Ids of artists the signed-in user follows."""
    if "user_id" not in session:
        return set()
    return {
        follow.artist_id
        for follow in Follow.query.filter_by(user_id=session["user_id"])
    }


def current_liked_ids():
    """Ids of stickers the signed-in user has liked."""
    if "user_id" not in session:
        return set()
    return {
        item.sticker_id
        for item in Wishlist.query.filter_by(user_id=session["user_id"])
    }


@app.context_processor
def inject_navbar():
    # The navbar's account menu needs the signed-in user's role and photo.
    nav_user = None
    cart_count = 0
    if session.get("user_id"):
        nav_user = User.query.get(session["user_id"])
        cart_count = (
            db.session.query(func.coalesce(func.sum(CartItem.quantity), 0))
            .filter(CartItem.user_id == session["user_id"])
            .scalar()
        )

    return dict(
        nav_categories=Category.query.order_by(Category.name).all(),
        nav_user=nav_user,
        cart_count=cart_count,
        admin_nav_counts=admin_nav_counts,
        admin_alerts=lambda counts: admin_alerts(counts, nav_user),
        staff_can=lambda section: staff.can(nav_user, section),
        staff_role_label=staff.role_label(nav_user) if nav_user and nav_user.role == "admin" else None
    )


def admin_alerts(counts, user):
    """Things waiting for someone, for the bell menu: (icon, text, url),
    only from sections this staff member can open."""
    items = []
    if staff.can(user, "products") and counts["pending_stickers"]:
        n = counts["pending_stickers"]
        items.append(("fa-note-sticky", f"{n} {'product' if n == 1 else 'products'} waiting for review",
                      url_for("admin_stickers", status="pending")))
    if staff.can(user, "artists") and counts["pending_applications"]:
        n = counts["pending_applications"]
        items.append(("fa-palette", f"{n} artist {'application' if n == 1 else 'applications'}",
                      url_for("admin_artists", tab="applications")))
    if staff.can(user, "orders"):
        to_ship = payment_ops.Order.query.outerjoin(
            payment_ops.OrderFulfilment, payment_ops.OrderFulfilment.order_id == Order.id
        ).filter(payment_ops.fulfilment_expr() == "processing").count()
        if to_ship:
            items.append(("fa-truck-fast", f"{to_ship} {'order' if to_ship == 1 else 'orders'} to ship",
                          url_for("payments.admin_orders", fulfilment="processing")))
    if staff.can(user, "security") and counts["open_suspicious"]:
        n = counts["open_suspicious"]
        items.append(("fa-triangle-exclamation", f"{n} suspicious login {'event' if n == 1 else 'events'} to review",
                      url_for("admin_security")))
    return items


def admin_nav_counts():
    """Badge numbers for the admin sidebar. Called from the admin layout
    only, so other pages don't pay for these queries."""
    return {
        "pending_stickers": StickerReview.query.filter_by(status="pending").count(),
        "pending_orders": Order.query.filter_by(status="pending").count(),
        "pending_applications": ArtistAccount.query.join(User, ArtistAccount.user_id == User.id).filter(
            ArtistAccount.status == "pending", User.role != "artist"
        ).count(),
        "open_suspicious": SecurityEvent.query.filter(
            SecurityEvent.kind == "suspicious", SecurityEvent.reviewed_at.is_(None)
        ).count(),
    }

@app.route("/favicon.ico")
def favicon():
    # Browsers ask for /favicon.ico on pages without a <link rel="icon">
    # (PDF invoices, JSON); point them at the real icon instead of a 404.
    return redirect(url_for("static", filename="favicon.svg"), code=301)


@app.route("/")
def home():
    # Likes are wishlist saves; count them per sticker.
    likes = (
        db.session.query(
            Wishlist.sticker_id,
            func.count(Wishlist.id).label("like_count")
        )
        .group_by(Wishlist.sticker_id)
        .subquery()
    )
    like_count = func.coalesce(likes.c.like_count, 0)

    # Stickers an admin marked as featured come first, then the most liked
    # from real artist accounts.
    is_featured = func.coalesce(StickerListing.featured, False)
    featured = (
        db.session.query(Sticker, like_count)
        .join(Artist, Sticker.artist_id == Artist.id)
        .outerjoin(StickerListing, StickerListing.sticker_id == Sticker.id)
        .outerjoin(likes, likes.c.sticker_id == Sticker.id)
        .filter(db.or_(Artist.user_id.isnot(None), is_featured), sticker_is_live())
        .order_by(is_featured.desc(), like_count.desc(), Sticker.id.desc())
        .limit(FEATURED_LIMIT)
        .all()
    )

    liked_ids = current_liked_ids()

    categories = category_summaries()

    return render_template(
        "index.html",
        featured=featured,
        liked_ids=liked_ids,
        followed_ids=followed_artist_ids(),
        categories=categories
    )

@app.route("/shop")
def shop():
    category_name = request.args.get("category")
    if category_name:
        query = Sticker.query.join(Category).filter(
            Category.name == category_name, sticker_is_live()
        )
        return render_sticker_list(query, category_name, active_category=category_name)

    return render_sticker_list(Sticker.query.filter(sticker_is_live()), "All Stickers")
@app.route("/sticker/<int:sticker_id>")
def sticker_detail(sticker_id):
    sticker = Sticker.query.get_or_404(sticker_id)

    # Unapproved stickers are only visible to their artist and admins
    if not sticker.is_live:
        viewer = db.session.get(User, session["user_id"]) if "user_id" in session else None
        is_owner = viewer and sticker.artist.user_id == viewer.id
        if not (is_owner or (viewer and viewer.role == "admin")):
            abort(404)

    # Main image first, then any extra angles the artist uploaded
    gallery = [sticker.image] + [photo.filename for photo in sticker.photos]

    # "You may also like": same category first, then more from the artist
    similar = (
        Sticker.query
        .filter(Sticker.category_id == sticker.category_id, Sticker.id != sticker.id, sticker_is_live())
        .order_by(Sticker.id.desc())
        .limit(SIMILAR_LIMIT)
        .all()
    )
    if len(similar) < SIMILAR_LIMIT:
        taken = {sticker.id, *(s.id for s in similar)}
        similar += (
            Sticker.query
            .filter(Sticker.artist_id == sticker.artist_id, Sticker.id.notin_(taken), sticker_is_live())
            .order_by(Sticker.id.desc())
            .limit(SIMILAR_LIMIT - len(similar))
            .all()
        )

    like_counts = like_counts_for([sticker, *similar])

    # Customer reviews: only people who bought the sticker can write one
    viewer_id = session.get("user_id")
    my_review = ProductReview.query.filter_by(sticker_id=sticker.id, user_id=viewer_id).first() if viewer_id else None
    can_review = bool(viewer_id) and Purchase.query.filter_by(user_id=viewer_id, sticker_id=sticker.id).first() is not None

    return render_template(
        "sticker_detail.html",
        sticker=sticker,
        gallery=gallery,
        similar=similar,
        like_counts=like_counts,
        liked_ids=current_liked_ids(),
        reviews=sticker.reviews.filter_by(hidden=False).order_by(ProductReview.created_at.desc()).limit(20).all(),
        my_review=my_review,
        can_review=can_review
    )


def refresh_rating(sticker):
    """Keep Sticker.rating / review_count in step with visible reviews."""
    count, average = db.session.query(
        func.count(ProductReview.id), func.avg(ProductReview.rating)
    ).filter(ProductReview.sticker_id == sticker.id, ProductReview.hidden.is_(False)).one()
    sticker.review_count = int(count or 0)
    sticker.rating = round(float(average), 1) if average else 0.0


@app.route("/sticker/<int:sticker_id>/review", methods=["POST"])
def review_sticker(sticker_id):
    if "user_id" not in session:
        return redirect(url_for("login", next=url_for("sticker_detail", sticker_id=sticker_id)))

    sticker = Sticker.query.get_or_404(sticker_id)
    back = redirect(url_for("sticker_detail", sticker_id=sticker.id) + "#reviews")

    if not Purchase.query.filter_by(user_id=session["user_id"], sticker_id=sticker.id).first():
        flash("Only customers who bought this sticker can review it.")
        return back

    rating = request.form.get("rating", type=int)
    if rating not in (1, 2, 3, 4, 5):
        flash("Choose a rating from 1 to 5 stars.")
        return back

    review = ProductReview.query.filter_by(sticker_id=sticker.id, user_id=session["user_id"]).first()
    if not review:
        review = ProductReview(sticker_id=sticker.id, user_id=session["user_id"])
        db.session.add(review)
    review.rating = rating
    review.comment = (request.form.get("comment") or "").strip()[:1000] or None
    review.created_at = datetime.utcnow()
    db.session.flush()
    refresh_rating(sticker)
    db.session.commit()

    flash("Thanks! Your review is posted." if not review.hidden else "Your review was updated.")
    return back

@app.route("/search")
def search():
    q = request.args.get("q", "").strip()
    query = Sticker.query.filter(sticker_is_live())
    matched_artists = []

    if q:
        like = f"%{q}%"

        # Match the sticker, its category, or its artist. Artists with an
        # account show their account name, so search that too.
        query = (
            query.join(Artist, Sticker.artist_id == Artist.id)
            .outerjoin(User, Artist.user_id == User.id)
            .join(Category, Sticker.category_id == Category.id)
            .outerjoin(StickerListing, StickerListing.sticker_id == Sticker.id)
            .filter(
                db.or_(
                    Sticker.name.ilike(like),
                    Category.name.ilike(like),
                    Artist.name.ilike(like),
                    Artist.handle.ilike(like),
                    User.name.ilike(like),
                    StickerListing.tags.ilike(like),
                    StickerListing.subcategory.ilike(like)
                )
            )
        )

        matched_artists = (
            Artist.query.outerjoin(User, Artist.user_id == User.id)
            .filter(
                db.or_(
                    Artist.name.ilike(like),
                    Artist.handle.ilike(like),
                    User.name.ilike(like)
                )
            )
            .order_by(Artist.name)
            .limit(SEARCH_ARTIST_LIMIT)
            .all()
        )

    title = f"Results for “{q}”" if q else "All Stickers"
    return render_sticker_list(query, title, search=q, matched_artists=matched_artists)

@app.route("/artists")
def artists():
    # The artist directory was removed; artists are found through their stickers.
    return redirect(url_for("home"))


@app.route("/artists/<int:artist_id>/follow", methods=["POST"])
def toggle_follow(artist_id):
    # Called with fetch() by the Follow buttons; a plain form post redirects back.
    wants_json = request.headers.get("X-Requested-With") == "fetch"

    if "user_id" not in session:
        if wants_json:
            return jsonify(error="login required", login_url=url_for("login")), 401
        flash("Please log in to follow artists.")
        return redirect(url_for("login"))

    artist = Artist.query.get_or_404(artist_id)

    if artist.user_id == session["user_id"]:
        if wants_json:
            return jsonify(error="You can't follow yourself."), 400
        flash("You can't follow yourself.")
        return redirect(request.referrer or url_for("home"))

    existing = Follow.query.filter_by(
        user_id=session["user_id"],
        artist_id=artist.id
    ).first()

    if existing:
        db.session.delete(existing)
        following = False
    else:
        db.session.add(Follow(user_id=session["user_id"], artist_id=artist.id))
        following = True

    db.session.commit()
    followers = Follow.query.filter_by(artist_id=artist.id).count()

    if wants_json:
        return jsonify(following=following, followers=followers)

    flash(f"You're now following {artist.display_name}." if following else f"You unfollowed {artist.display_name}.")
    return redirect(request.referrer or url_for("artist_profile", artist_id=artist.id))


@app.route("/artists/<int:artist_id>")
def artist_profile(artist_id):
    artist = Artist.query.get_or_404(artist_id)

    # Suspended artists' pages are hidden from everyone but admins
    if artist.is_suspended and not current_admin():
        abort(404)

    stickers = Sticker.query.filter(
        Sticker.artist_id == artist.id, sticker_is_live()
    ).order_by(Sticker.id.desc()).all()

    like_counts = {}
    if stickers:
        like_counts = dict(
            db.session.query(Wishlist.sticker_id, func.count(Wishlist.id))
            .filter(Wishlist.sticker_id.in_([s.id for s in stickers]))
            .group_by(Wishlist.sticker_id)
            .all()
        )

    # Sort menu above the sticker grid (newest first by default)
    sort = request.args.get("sort", "latest")
    if sort not in ARTIST_STICKER_SORTS:
        sort = "latest"
    if sort == "popular":
        stickers.sort(key=lambda s: like_counts.get(s.id, 0), reverse=True)
    elif sort == "price_low":
        stickers.sort(key=lambda s: s.price)
    elif sort == "price_high":
        stickers.sort(key=lambda s: s.price, reverse=True)


    liked_ids = set()
    if "user_id" in session:
        liked_ids = {
            item.sticker_id
            for item in Wishlist.query.filter_by(user_id=session["user_id"])
        }

    return render_template(
        "artist/profile.html",
        artist=artist,
        stickers=stickers,
        like_counts=like_counts,
        liked_ids=liked_ids,
        is_owner=artist.user_id is not None and artist.user_id == session.get("user_id"),
        followers_count=Follow.query.filter_by(artist_id=artist.id).count(),
        is_following=artist.id in followed_artist_ids(),
        sort=sort,
        sort_options=ARTIST_STICKER_SORTS,
    )


ARTIST_STICKER_SORTS = {
    "latest": "Latest first",
    "popular": "Most liked",
    "price_low": "Price: low to high",
    "price_high": "Price: high to low",
}


def back_to_own_page(user):
    """After a cover/photo change, return to the page the form was on:
    the public artist page or My Profile (the default)."""
    if request.form.get("next") == "artist" and user.artist:
        return redirect(url_for("artist_profile", artist_id=user.artist.id))
    return redirect(url_for("profile"))


@app.route("/profile/cover", methods=["POST"])
def upload_profile_cover():
    if "user_id" not in session:
        return redirect(url_for("login"))
    user = User.query.get_or_404(session["user_id"])

    image = save_upload(request.files.get("cover_image"), "covers")
    if not image:
        flash("Please choose a PNG, JPG or WebP image for your cover.")
        return back_to_own_page(user)

    cover = user.profile_cover
    if cover:
        remove_upload(cover.image)
        cover.image = image
    else:
        db.session.add(ProfileCover(user_id=user.id, image=image))
    # A new picture starts centred; the old framing was for the old one.
    if user.cover_framing:
        db.session.delete(user.cover_framing)
    db.session.commit()

    flash("Cover image updated.")
    return back_to_own_page(user)


@app.route("/profile/cover/remove", methods=["POST"])
def remove_profile_cover():
    if "user_id" not in session:
        return redirect(url_for("login"))
    user = User.query.get_or_404(session["user_id"])

    cover = user.profile_cover
    if cover:
        remove_upload(cover.image)
        db.session.delete(cover)
        # Back to the default picture, at its own framing
        if user.cover_framing:
            db.session.delete(user.cover_framing)
        db.session.commit()
        flash("Cover image removed.")
    return back_to_own_page(user)


def _clamped(value, low, high, default):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number != number:  # NaN
        return default
    return min(high, max(low, number))


@app.route("/profile/cover/framing", methods=["POST"])
def save_cover_framing():
    """Reposition / zoom the cover (own picture or the default): the point
    that stays in view, x and y in %, and the zoom."""
    if "user_id" not in session:
        if request.headers.get("X-Requested-With") == "fetch":
            return jsonify(error="Please log in.", login_url=url_for("login")), 401
        return redirect(url_for("login"))
    user = User.query.get_or_404(session["user_id"])

    if request.form.get("reset"):
        if user.cover_framing:
            db.session.delete(user.cover_framing)
    else:
        current = cover_view(user)
        framing = user.cover_framing or CoverFraming(user_id=user.id)
        framing.pos_x = round(_clamped(request.form.get("x"), 0, 100, current["x"]), 2)
        framing.pos_y = round(_clamped(request.form.get("y"), 0, 100, current["y"]), 2)
        framing.zoom = round(_clamped(request.form.get("zoom"), *COVER_ZOOM_RANGE, current["zoom"]), 3)
        db.session.add(framing)
    db.session.commit()

    view = cover_view(user)
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(x=view["x"], y=view["y"], zoom=view["zoom"])
    flash("Cover position saved.")
    return back_to_own_page(user)


@app.route("/profile/photo", methods=["POST"])
def upload_profile_photo():
    """The pencil button on the profile photo."""
    if "user_id" not in session:
        return redirect(url_for("login"))
    user = User.query.get_or_404(session["user_id"])

    # Checks the file really is an image, not just its name
    image = save_upload(request.files.get("profile_image"), "")
    if not image:
        flash("Please choose a PNG, JPG or WebP image for your profile photo.")
        return back_to_own_page(user)

    user.profile_image = image
    db.session.commit()
    flash("Profile photo updated.")
    return back_to_own_page(user)


@app.route("/apply-artist", methods=["POST"])
def apply_artist():
    if "user_id" not in session:
        return redirect(url_for("login"))

    user = User.query.get_or_404(session["user_id"])

    if user.role == "admin":
        flash("Admin accounts cannot apply as artists.")
        return redirect(url_for("settings", tab="artist"))

    if user.role == "artist":
        flash("You are already an artist.")
        return redirect(url_for("settings", tab="artist"))

    account = user.artist_account
    if account and account.status == "pending":
        flash("Your application is already with our team.")
        return redirect(url_for("settings", tab="artist"))

    portfolio = (request.form.get("portfolio_url") or "").strip()[:255]
    if portfolio and not re.match(r"^https?://", portfolio):
        portfolio = "https://" + portfolio

    # An admin approves or rejects it from Admin › Artists › Applications.
    # Rejected applicants can apply again.
    if not account:
        account = ArtistAccount(user_id=user.id)
        db.session.add(account)
    account.status = "pending"
    account.applied_at = datetime.utcnow()
    account.application_note = (request.form.get("note") or "").strip()[:1000] or None
    account.portfolio_url = portfolio or None
    account.reviewed_at = None
    account.rejection_reason = None
    user.artist_status = "pending"
    db.session.commit()

    flash("Application sent! We'll review it and let you know here on your profile.")
    return redirect(url_for("settings", tab="artist"))


def approve_artist_application(user, admin):
    """Make an applicant an artist: create their Artist profile (or reuse
    an old one) and mark the application approved."""
    artist = Artist.query.filter_by(user_id=user.id).first()
    if not artist:
        db.session.add(Artist(
            user_id=user.id,
            name=user.name,
            handle="@" + re.sub(r"[^a-z0-9_]", "", user.name.lower().replace(" ", "_")),
            bio=user.bio,
            avatar=user.profile_image
        ))

    account = user.artist_account or ArtistAccount(user_id=user.id, applied_at=None)
    user.artist_account = account
    now = datetime.utcnow()
    account.status = "approved"
    account.reviewed_at = now
    account.reviewed_by_id = admin.id
    account.approved_at = account.approved_at or now
    account.rejection_reason = None
    user.role = "artist"
    user.artist_status = "approved"


def artist_tools_blocked(artist):
    """Redirect away from artist tools when the account is suspended."""
    if artist and artist.is_suspended:
        reason = artist.account.suspension_reason
        flash("Your artist account is suspended" + (f": {reason}" if reason else ".") +
              " Contact us if you think this is a mistake.")
        return redirect(url_for("profile"))
    return None


@app.route("/about")
def about():
    return render_template("about.html")

# Contact form messages are emailed here through Gmail SMTP. MAIL_USERNAME
# is the Gmail account that sends them and MAIL_PASSWORD is a Gmail app
# password (Google Account > Security > App passwords), not the normal one.
CONTACT_EMAIL = os.environ.get("CONTACT_EMAIL", ADMIN_EMAIL)
MAIL_SERVER = os.environ.get("MAIL_SERVER", "smtp.gmail.com")
MAIL_PORT = int(os.environ.get("MAIL_PORT", 587))
MAIL_USERNAME = os.environ.get("MAIL_USERNAME", "")
MAIL_PASSWORD = os.environ.get("MAIL_PASSWORD", "")


def send_contact_email(name, email, message):
    """Email a contact form message to CONTACT_EMAIL. Replying to the email
    goes straight to the visitor. Returns False if it couldn't be sent."""
    if not MAIL_USERNAME or not MAIL_PASSWORD:
        app.logger.warning("Contact form: MAIL_USERNAME / MAIL_PASSWORD not set.")
        return False

    mail = EmailMessage()
    mail["Subject"] = f"StickerNest contact: {name}"
    mail["From"] = f"StickerNest <{MAIL_USERNAME}>"
    mail["To"] = CONTACT_EMAIL
    mail["Reply-To"] = email
    mail.set_content(f"Name: {name}\nEmail: {email}\n\n{message}")

    try:
        with smtplib.SMTP(MAIL_SERVER, MAIL_PORT, timeout=15) as server:
            server.starttls()
            server.login(MAIL_USERNAME, MAIL_PASSWORD)
            server.send_message(mail)
    except (smtplib.SMTPException, OSError) as error:
        app.logger.error("Contact form email failed: %s", error)
        return False

    return True


@app.route("/contact", methods=["GET", "POST"])
def contact():
    form = {}

    if request.method == "POST":
        # Header fields can't contain line breaks
        name = " ".join(request.form.get("name", "").split())[:100]
        email = request.form.get("email", "").strip()[:120]
        message = request.form.get("message", "").strip()[:5000]
        form = {"name": name, "email": email, "message": message}

        if not name or not message or "@" not in email or any(c in email for c in "\r\n "):
            flash("Please fill in your name, a valid email and a message.")
        elif send_contact_email(name, email, message):
            flash("Thanks for getting in touch! We'll reply to your email soon.")
            return redirect(url_for("contact"))
        else:
            flash(f"Sorry, your message couldn't be sent right now. Please email us at {CONTACT_EMAIL}.")

    return render_template("contact.html", form=form, contact_email=CONTACT_EMAIL)


def find_user_by_email(email):
    return User.query.filter(func.lower(User.email) == email).first()



@app.route("/login", methods=["GET", "POST"])
def login():

    if session.get("user_id"):
        return redirect(url_for("home"))

    if request.method == "POST":

        email = request.form.get("email", "").strip().lower()[:120]
        password = request.form.get("password", "")

        user = find_user_by_email(email)
        password_hash = user.password_hash if user else DUMMY_PASSWORD_HASH
        password_ok = check_password_hash(password_hash, password)

        # Too many recent failures for this email: refuse without saying
        # whether the password was right
        locked_until = security.lockout_until(email)
        if locked_until:
            security.record_attempt(request, email, user, "locked")
            db.session.commit()
            minutes = max(1, int((locked_until - datetime.utcnow()).total_seconds() // 60) + 1)
            flash(f"Too many failed attempts. Try again in {minutes} minute{'s' if minutes != 1 else ''}, "
                  "or reset your password.")
            return render_template("login.html", email=email)

        if not (user and password_ok):
            security.record_attempt(request, email, user, "wrong_password" if user else "unknown_account")
            db.session.commit()
            flash("Invalid email or password.")
            return render_template("login.html", email=email)

        # Only revealed after the right password, so it can't be used to
        # find out which emails have accounts
        if accounts.is_blocked(user):
            security.record_attempt(request, email, user, "blocked")
            db.session.commit()
            flash("This account is suspended. Contact us if you think this is a mistake.")
            return render_template("login.html", email=email)

        login_log = security.record_attempt(request, email, user, "ok")
        state = accounts.state_for(user)
        state.last_login_at = login_log.created_at
        state.last_login_ip = login_log.ip

        # Assign admin role to the designated admin account.
        if user.email.lower() == ADMIN_EMAIL.lower():
            user.role = "admin"
        db.session.commit()

        # Start a fresh session. login_ref links it to its login_logs row
        # (for the logout time); it is not the session cookie.
        session.clear()
        session["user_id"] = user.id
        session["user_name"] = user.name
        session["login_ref"] = login_log.session_ref
        security.enforce_retention()

        flash("Welcome back!")

        if user.role == "admin":
            return redirect(url_for(staff.landing_endpoint(user) or "home"))

        return redirect(url_for("home"))

    return render_template("login.html")



@app.route("/register", methods=["GET", "POST"])
def register():

    if session.get("user_id"):
        return redirect(url_for("home"))

    if request.method == "POST":

        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        if not name or not email or not password:
            flash("Please fill in all fields.")
            return redirect(url_for("register"))

        if len(password) < MIN_PASSWORD_LENGTH:
            flash(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")
            return redirect(url_for("register"))

        if password != confirm_password:
            flash("Passwords do not match.")
            return redirect(url_for("register"))

        existing_user = find_user_by_email(email)

        if existing_user:
            flash("Email already exists.")
            return redirect(url_for("register"))

        hashed_password = generate_password_hash(password)

        user = User(
            name=name,
            email=email,
            password_hash=hashed_password
        )
        user.account_state = UserAccount(registered_at=datetime.utcnow())

        db.session.add(user)
        db.session.flush()
        accounts.log_event(user, "registered", actor=user)
        security.send_verification(user, request, lambda raw: url_for("verify_email", token=raw, _external=True))
        db.session.commit()

        flash("Registration successful!")

        return redirect(url_for("login"))

    return render_template("register.html")


@app.route("/profile")
def profile():

    if "user_id" not in session:
        flash("Please login to view your profile.")
        return redirect(url_for("login"))

    user = User.query.get_or_404(session["user_id"])
    artist = Artist.query.filter_by(user_id=user.id).first()

    # Only My Collection comes with the page; the other tabs are fetched
    # when first opened (profile_tab). Their counts show on the tabs now.
    return render_template(
        "profile/profile.html",
        user=user,
        wishlist_count=Wishlist.query.join(Sticker)
        .filter(Wishlist.user_id == user.id, sticker_is_live())
        .count(),
        purchased_count=Purchase.query.filter_by(user_id=user.id, status="completed").count(),
        created_count=Sticker.query.filter(Sticker.artist_id == artist.id, sticker_is_live()).count()
        if artist
        else 0,
        following_count=Follow.query.filter_by(user_id=user.id).count(),
        # Sheets saved from the Studio ("Save to account"), newest first
        designs=Design.query.filter_by(user_id=user.id).order_by(Design.updated_at.desc()).all(),
        # Print price per paper size, for the order button on each sheet
        sheet_prices={row.size: row.price_paisa for row in SheetPrice.query.all()},
    )


@app.route("/profile/tab/<name>")
def profile_tab(name):
    """One profile tab's contents (Wishlist, Purchased, Created, Following),
    fetched by the profile page the first time the tab is opened."""
    if "user_id" not in session:
        return "", 401
    user = User.query.get_or_404(session["user_id"])

    if name == "wishlist":
        # Newest saves first; counts are total likes from every user
        wishlist_items = (
            Wishlist.query.join(Sticker)
            .filter(Wishlist.user_id == user.id, sticker_is_live())
            .order_by(Wishlist.id.desc())
            .all()
        )
        html = render_template(
            "profile/tabs/wishlist.html",
            wishlist_items=wishlist_items,
            wishlist_like_counts=like_counts_for([item.sticker for item in wishlist_items]),
        )
    elif name == "purchased":
        purchases = Purchase.query.filter_by(user_id=user.id, status="completed").all()
        html = render_template("profile/tabs/purchased.html", purchases=purchases)
    elif name == "created" and user.role == "artist":
        artist = Artist.query.filter_by(user_id=user.id).first()
        created_stickers = (
            Sticker.query.filter(Sticker.artist_id == artist.id, sticker_is_live()).all() if artist else []
        )
        html = render_template("profile/tabs/created.html", created_stickers=created_stickers)
    elif name == "following":
        # Artists this user follows, most recently followed first
        following = [
            follow.artist
            for follow in Follow.query.filter_by(user_id=user.id).order_by(Follow.id.desc())
        ]
        html = render_template("profile/tabs/following.html", following=following)
    else:
        abort(404)

    response = make_response(html)
    # Personal data: never kept by shared caches or the back/forward cache
    response.headers["Cache-Control"] = "no-store"
    return response


@app.route("/profile/designs/<int:design_id>/delete", methods=["POST"])
def delete_design(design_id):
    """Remove a Studio sheet from the owner's collection."""
    if "user_id" not in session:
        return redirect(url_for("login"))
    design = Design.query.filter_by(id=design_id, user_id=session["user_id"]).first_or_404()
    remove_upload(design.thumbnail)
    db.session.delete(design)
    db.session.commit()
    flash(f"\"{design.title}\" deleted from your collection.")
    return redirect(url_for("profile") + "#collection")

@app.route("/edit-profile", methods=["GET", "POST"])
def edit_profile():

    if "user_id" not in session:
        return redirect(url_for("login"))

    user = User.query.get(session["user_id"])

    if request.method == "POST":

        user.name = request.form["name"]
        user.bio = request.form["bio"]
        user.location = request.form["location"]

        # Profile picture: only real PNG/JPG/WebP images are saved
        file = request.files.get("profile_image")

        if file and file.filename:
            image = save_upload(file, "")
            if not image:
                flash("Please choose a PNG, JPG or WebP image for your profile photo.")
                if request.form.get("next") == "settings":
                    return redirect(url_for("settings", tab="profile"))
                return redirect(url_for("edit_profile"))
            user.profile_image = image

        db.session.commit()

        flash("Profile updated successfully!")

        # The settings page reuses this form; send the user back there
        if request.form.get("next") == "settings":
            return redirect(url_for("settings", tab="profile"))

        return redirect(url_for("profile"))

    return render_template(
        "profile/edit_profile.html",
        user=user
    )

@app.route("/artist-dashboard")
def artist_dashboard():
    if "user_id" not in session:
        return redirect(url_for("login"))

    user = User.query.get(session["user_id"])
    artist = Artist.query.filter_by(user_id=user.id).first()

    if not artist or user.role != "artist":
        flash("Access denied.")
        return redirect(url_for("profile"))

    blocked = artist_tools_blocked(artist)
    if blocked:
        return blocked

    stickers = Sticker.query.filter_by(
        artist_id=artist.id
    ).order_by(Sticker.id.desc()).all()

    like_counts = {}
    if stickers:
        like_counts = dict(
            db.session.query(Wishlist.sticker_id, func.count(Wishlist.id))
            .filter(Wishlist.sticker_id.in_([s.id for s in stickers]))
            .group_by(Wishlist.sticker_id)
            .all()
        )

    return render_template(
        "artist/dashboard.html",
        user=user,
        artist=artist,
        stickers=stickers,
        like_counts=like_counts,
        total_likes=sum(like_counts.values())
    )



def current_artist_or_redirect():
    """(user, artist, None) for a signed-in, active artist, or
    (None, None, redirect)."""
    if "user_id" not in session:
        return None, None, redirect(url_for("login"))
    user = db.session.get(User, session["user_id"])
    if not user or user.role != "artist":
        flash("Access denied.")
        return None, None, redirect(url_for("profile"))
    artist = Artist.query.filter_by(user_id=user.id).first()
    if not artist:
        flash("Artist profile not found.")
        return None, None, redirect(url_for("profile"))
    blocked = artist_tools_blocked(artist)
    if blocked:
        return None, None, blocked
    return user, artist, None


def parse_artist_product(form):
    """(values, errors) for the artist product form. The artist only
    suggests a price; the admin sets the real one when approving."""
    values, errors = {}, {}

    values["name"] = " ".join((form.get("name") or "").split())[:100]
    if not values["name"]:
        errors["name"] = "Give the sticker a name."

    values["description"] = (form.get("description") or "").strip()[:2000]

    category = db.session.get(Category, form.get("category_id", type=int) or 0)
    if not category:
        errors["category_id"] = "Choose a category."
    values["category_id"] = category.id if category else None

    raw_price = (form.get("price") or "").strip()
    try:
        price = round(float(raw_price), 2)
    except ValueError:
        price = None
    if price is None or price < 1 or price > 100000:
        errors["price"] = "Enter a price between Rs. 1 and Rs. 1,00,000."
    values["price"] = price

    tags = []
    for tag in (form.get("tags") or "").split(","):
        tag = re.sub(r"\s+", " ", tag).strip().lower()[:30]
        if tag and tag not in tags:
            tags.append(tag)
    if len(tags) > MAX_TAGS:
        errors["tags"] = f"Use at most {MAX_TAGS} tags."
    values["tags"] = tags

    for field, limit in (("material", 120), ("dimensions", 60), ("finish", 60)):
        values[field] = (form.get(field) or "").strip()[:limit]
    return values, errors


def artist_product_page(user, artist, sticker=None):
    """Create (sticker None) or edit an artist's sticker. Both go to the
    admin for review; nothing is in the shop until approved."""
    editing = sticker is not None

    # A sticker sent over from the Studio, e.g. ?studio_asset=studio/<id>.png
    studio_asset = "" if editing else request.values.get("studio_asset", "")
    if studio_asset and not studio_asset_exists(studio_asset):
        flash("That Studio sticker could not be found. Please send it again.")
        studio_asset = ""

    def show(values, errors):
        return render_template(
            "artist/product_form.html",
            artist=artist, product=sticker, values=values, errors=errors,
            categories=Category.query.order_by(Category.name).all(),
            studio_asset=studio_asset, max_photos=MAX_EXTRA_PHOTOS,
        ), 400 if errors else 200

    if request.method == "GET":
        if editing:
            spec = sticker.spec
            values = {
                "name": sticker.name, "description": sticker.description or "",
                "category_id": sticker.category_id,
                "price": sticker.review.proposed_price if sticker.review and sticker.status != "approved" else sticker.price,
                "tags": (sticker.listing.tags if sticker.listing and sticker.listing.tags else ""),
                "material": spec.material if spec else "", "dimensions": spec.dimensions if spec else "",
                "finish": spec.finish if spec else "",
            }
        else:
            values = {"name": request.args.get("name", ""), "category_id": request.args.get("category_id", type=int)}
        return show(values, {})

    values, errors = parse_artist_product(request.form)
    # The main image is only optional when editing or coming from the Studio
    check_product_images(errors, editing=editing or bool(studio_asset))
    if errors:
        flash("Please fix the highlighted fields.")
        return show({**request.form.to_dict(), **values}, errors)

    image = request.files.get("image")
    new_image = save_upload(image, "products") if image and image.filename else None
    if not editing:
        sticker = Sticker(artist_id=artist.id, image=new_image or claim_studio_asset(studio_asset))
        db.session.add(sticker)
    elif new_image:
        # Only remove files this form saved, never a shared or older upload
        if sticker.image and sticker.image.startswith("products/"):
            remove_upload(sticker.image)
        sticker.image = new_image

    sticker.name = values["name"]
    sticker.description = values["description"] or None
    sticker.category_id = values["category_id"]
    if not editing:
        sticker.price = values["price"]

    # Every save goes (back) to the admin; the live price only changes when
    # the admin approves the suggested one
    review = sticker.review or StickerReview(proposed_price=values["price"])
    sticker.review = review
    review.status = "pending"
    review.proposed_price = values["price"]
    review.admin_note = None
    review.submitted_at = datetime.utcnow()
    review.reviewed_at = None

    listing = sticker.listing or StickerListing()
    sticker.listing = listing
    listing.tags = ",".join(values["tags"]) or None

    save_sticker_details(sticker, request.form, request.files)
    db.session.commit()

    flash("Sticker updated and sent for review." if editing else
          "Sticker submitted! It will appear in the shop once it's approved.")
    return redirect(url_for("artist_dashboard"))


@app.route("/create-sticker", methods=["GET", "POST"])
def create_sticker():
    user, artist, denied = current_artist_or_redirect()
    if denied:
        return denied
    return artist_product_page(user, artist)


@app.route("/artist/sticker/edit/<int:sticker_id>", methods=["GET", "POST"])
@app.route("/edit-sticker/<int:sticker_id>", methods=["GET", "POST"])
def edit_sticker(sticker_id):
    user, artist, denied = current_artist_or_redirect()
    if denied:
        return denied
    sticker = Sticker.query.get_or_404(sticker_id)
    if sticker.artist_id != artist.id:
        flash("You can only edit your own stickers.")
        return redirect(url_for("artist_dashboard"))
    return artist_product_page(user, artist, sticker)

@app.route("/delete-sticker/<int:sticker_id>", methods=["POST"])
def delete_sticker(sticker_id):
    if "user_id" not in session:
        return redirect(url_for("login"))

    user = User.query.get(session["user_id"])

    if user.role != "artist":
        flash("Access denied.")
        return redirect(url_for("profile"))

    artist = Artist.query.filter_by(user_id=user.id).first()

    if not artist:
        flash("Artist profile not found.")
        return redirect(url_for("profile"))

    blocked = artist_tools_blocked(artist)
    if blocked:
        return blocked

    sticker = Sticker.query.get_or_404(sticker_id)

    if sticker.artist_id != artist.id:
        flash("You can only delete your own stickers.")
        return redirect(url_for("artist_dashboard"))

    # Keep order history intact: purchased stickers can't be deleted.
    if Purchase.query.filter_by(sticker_id=sticker.id).first():
        flash("This sticker has been purchased, so it can't be deleted. Edit it instead.")
        return redirect(url_for("artist_dashboard"))

    Wishlist.query.filter_by(sticker_id=sticker.id).delete()
    CartItem.query.filter_by(sticker_id=sticker.id).delete()
    db.session.delete(sticker)
    db.session.commit()

    flash("Sticker deleted successfully!")
    return redirect(url_for("artist_dashboard"))

@app.route("/wishlist/toggle/<int:sticker_id>", methods=["POST"])
def toggle_wishlist(sticker_id):
    # The heart button calls this with fetch() to like/unlike without a page
    # reload; a plain form post (no JavaScript) still redirects back.
    wants_json = request.headers.get("X-Requested-With") == "fetch"

    if "user_id" not in session:
        if wants_json:
            return jsonify(error="login required", login_url=url_for("login")), 401
        flash("Please log in to save stickers to your wishlist.")
        return redirect(url_for("login"))

    user = User.query.get_or_404(session["user_id"])
    sticker = Sticker.query.get_or_404(sticker_id)

    existing_item = Wishlist.query.filter_by(
        user_id=user.id,
        sticker_id=sticker.id
    ).first()

    if existing_item:
        db.session.delete(existing_item)
        liked = False
    elif not sticker.is_live:
        abort(404)
    else:
        db.session.add(
            Wishlist(user_id=user.id, sticker_id=sticker.id)
        )
        liked = True

    db.session.commit()

    if wants_json:
        count = Wishlist.query.filter_by(sticker_id=sticker.id).count()
        return jsonify(liked=liked, count=count)

    flash("Sticker added to your wishlist." if liked else "Sticker removed from your wishlist.")
    return redirect(request.referrer or url_for("shop"))

@app.route("/admin/dashboard")
def admin_dashboard():

    # 1. Check whether the user is logged in
    if "user_id" not in session:
        return redirect(url_for("login"))

    # 2. Find the logged-in user
    admin = db.session.get(User, session["user_id"])

    # 3. Verify administrator permission
    if not admin or admin.role != "admin":
        flash("Access denied.")
        return redirect(url_for("home"))

    # 4. Charts for the chosen period; money is in paisa (see analytics.py)
    start, end, gran, label, period = dashboard_period()

    return render_template(
        "admin/dashboard.html",
        report=analytics.report(start, end, gran),
        period=period,
        period_label=label,
        periods=analytics.PERIODS,
        granularity=gran,
        period_args=period_args(period),
        custom_from=request.args.get("from", ""),
        custom_to=request.args.get("to", ""),
        recent_orders=Order.query.order_by(Order.id.desc()).limit(6).all()
    )


def dashboard_period():
    """The Overview period from ?period= (and ?from= / ?to= for custom)."""
    return analytics.resolve_period(
        request.args.get("period", "30d"), request.args.get("from"), request.args.get("to"))


def period_args(period):
    """Query arguments that reproduce the current period in links."""
    args = {"period": period}
    if period == "custom":
        args.update({"from": request.args.get("from", ""), "to": request.args.get("to", "")})
    return args


@app.route("/admin/dashboard/export/<chart>.csv")
def admin_dashboard_export(chart):
    """One chart's numbers for the chosen period, as a spreadsheet."""
    admin, denied = admin_or_redirect()
    if denied:
        return denied

    start, end, gran, label, period = dashboard_period()
    exports = analytics.report(start, end, gran)["exports"]
    if chart not in exports:
        abort(404)

    headers, rows = exports[chart]
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow([f"StickerNest {chart.replace('-', ' ')}", label])
    writer.writerow(headers)
    for row in rows:
        # Names come from users and artists: stop spreadsheets running them as formulas
        writer.writerow(["'" + cell if isinstance(cell, str) and cell[:1] in "=+-@" else cell for cell in row])

    filename = f"stickernest-{chart}-{period}-{datetime.utcnow():%Y-%m-%d}.csv"
    return make_response(("\ufeff" + out.getvalue(), 200, {
        "Content-Type": "text/csv; charset=utf-8",
        "Content-Disposition": f"attachment; filename={filename}",
    }))


# Admin product states: review first (pending / rejected), then the
# publishing state once approved (published / draft / archived)
PRODUCT_STATES = ["published", "pending", "draft", "rejected", "archived"]

# Product table columns that can be sorted, with each one's first direction
PRODUCT_SORTS = {
    "newest": "desc",
    "name": "asc",
    "category": "asc",
    "artist": "asc",
    "sold": "desc",
    "likes": "desc",
    "price": "desc",
    "stock": "asc",
}
PRODUCTS_PER_PAGE = 15


def product_state_filter(state):
    """SQL filter matching Sticker.admin_state == state."""
    if state in ("pending", "rejected"):
        return Sticker.id.in_(
            db.select(StickerReview.sticker_id).where(StickerReview.status == state)
        )
    if state == "published":
        return sticker_is_live()

    # draft / archived: approved, with that publishing state
    unreviewed = db.select(StickerReview.sticker_id).where(StickerReview.status != "approved")
    return db.and_(
        Sticker.id.notin_(unreviewed),
        Sticker.id.in_(
            db.select(StickerListing.sticker_id).where(StickerListing.publish_status == state)
        )
    )


def current_admin():
    """Return the logged-in admin, or None if the visitor isn't one."""
    if "user_id" not in session:
        return None

    user = db.session.get(User, session["user_id"])

    if not user or user.role != "admin":
        return None

    return user


ARTIST_TABS = ["artists", "applications", "suspended", "rejected"]


def artist_sales_by_id():
    """{artist_id: totals} over every paid order line (see earnings.py)."""
    grouped = {}
    for line in earnings.paid_lines():
        grouped.setdefault(line["artist_id"], []).append(line)
    return {artist_id: earnings.totals(lines) for artist_id, lines in grouped.items()}


@app.route("/admin/artists")
def admin_artists():
    if "user_id" not in session:
        return redirect(url_for("login"))

    if not current_admin():
        flash("Access denied.")
        return redirect(url_for("home"))

    search = request.args.get("search", "").strip()
    tab = request.args.get("tab", "artists")
    if tab not in ARTIST_TABS:
        tab = "artists"
    like = f"%{search}%"

    is_suspended = db.and_(ArtistAccount.suspended.is_(True))
    artist_query = Artist.query.outerjoin(User, Artist.user_id == User.id).outerjoin(
        ArtistAccount, ArtistAccount.user_id == Artist.user_id
    )
    application_query = ArtistAccount.query.join(User, ArtistAccount.user_id == User.id).filter(
        User.role != "artist"
    )

    counts = {
        "artists": artist_query.filter(db.not_(db.func.coalesce(ArtistAccount.suspended, False))).count(),
        "suspended": artist_query.filter(is_suspended).count(),
        "applications": application_query.filter(ArtistAccount.status == "pending").count(),
        "rejected": application_query.filter(ArtistAccount.status == "rejected").count(),
    }

    artists, applications, sales, sticker_counts = [], [], {}, {}

    if tab in ("artists", "suspended"):
        query = artist_query.filter(
            is_suspended if tab == "suspended" else db.not_(db.func.coalesce(ArtistAccount.suspended, False))
        )
        if search:
            query = query.filter(db.or_(
                Artist.name.ilike(like), Artist.handle.ilike(like), User.name.ilike(like), User.email.ilike(like)
            ))
        artists = query.order_by(Artist.id.desc()).all()
        sales = artist_sales_by_id()
        ids = [artist.id for artist in artists]
        if ids:
            for artist_id, total, live in db.session.query(
                Sticker.artist_id, func.count(Sticker.id),
                func.sum(db.case((sticker_is_live(), 1), else_=0))
            ).filter(Sticker.artist_id.in_(ids)).group_by(Sticker.artist_id):
                sticker_counts[artist_id] = (int(total), int(live or 0))
    else:
        query = application_query.filter(ArtistAccount.status == ("pending" if tab == "applications" else "rejected"))
        if search:
            query = query.filter(db.or_(User.name.ilike(like), User.email.ilike(like)))
        applications = query.order_by(ArtistAccount.applied_at.desc()).all()

    return render_template(
        "admin/artists.html",
        tab=tab,
        counts=counts,
        artists=artists,
        applications=applications,
        sales=sales,
        sticker_counts=sticker_counts,
        search=search,
        default_commission=earnings.default_commission()
    )


def monthly_artist_sales(lines, months=6):
    """Gross and artist earnings per month for the last few months."""
    first = admin_stats.add_months(admin_stats.month_start(datetime.utcnow()), -(months - 1))
    buckets = [{"label": admin_stats.add_months(first, i).strftime("%b"), "gross": 0, "artist": 0}
               for i in range(months)]
    for line in lines:
        paid = line["order"].paid_at
        if not paid:
            continue
        offset = (paid.year - first.year) * 12 + paid.month - first.month
        if 0 <= offset < months:
            buckets[offset]["gross"] += line["gross"]
            buckets[offset]["artist"] += line["artist"]
    top = max([bucket["gross"] for bucket in buckets] or [0])
    for bucket in buckets:
        bucket["gross_pct"] = round(bucket["gross"] / top * 100, 1) if top else 0
        bucket["artist_pct"] = round(bucket["artist"] / top * 100, 1) if top else 0
    return buckets


@app.route("/admin/artists/<int:artist_id>")
def admin_artist_detail(artist_id):
    admin, denied = admin_or_redirect()
    if denied:
        return denied

    artist = Artist.query.get_or_404(artist_id)
    stickers = Sticker.query.filter_by(artist_id=artist.id).order_by(Sticker.id.desc()).all()

    lines = earnings.paid_lines(artist_id=artist.id)
    totals = earnings.totals(lines)

    per_sticker = {}
    for line in lines:
        if line["sticker"]:
            entry = per_sticker.setdefault(line["sticker"].id, {"units": 0, "gross": 0, "artist": 0})
            entry["units"] += line["quantity"]
            entry["gross"] += line["gross"]
            entry["artist"] += line["artist"]

    sticker_ids = [sticker.id for sticker in stickers]
    reviews = (
        ProductReview.query.join(Sticker, ProductReview.sticker_id == Sticker.id)
        .filter(Sticker.artist_id == artist.id)
        .order_by(ProductReview.created_at.desc())
        .limit(30)
        .all()
    )
    rating_count, rating_avg = db.session.query(
        func.count(ProductReview.id), func.avg(ProductReview.rating)
    ).join(Sticker, ProductReview.sticker_id == Sticker.id).filter(
        Sticker.artist_id == artist.id, ProductReview.hidden.is_(False)
    ).one()

    purchased_ids = {
        sticker_id for (sticker_id,) in
        db.session.query(Purchase.sticker_id).filter(Purchase.sticker_id.in_(sticker_ids)).distinct()
    } if sticker_ids else set()

    return render_template(
        "admin/artist_detail.html",
        artist=artist,
        account=artist.account,
        stickers=stickers,
        per_sticker=per_sticker,
        purchased_ids=purchased_ids,
        lines=lines[:25],
        line_count=len(lines),
        totals=totals,
        months=monthly_artist_sales(lines),
        reviews=reviews,
        rating_count=int(rating_count or 0),
        rating_avg=round(float(rating_avg), 1) if rating_avg else None,
        followers=Follow.query.filter_by(artist_id=artist.id).count(),
        likes=sum(like_counts_for(stickers).values()),
        live_count=sum(1 for sticker in stickers if sticker.is_live),
        commission=earnings.commission_for(artist),
        default_commission=earnings.default_commission()
    )


@app.route("/admin/artists/<int:artist_id>/update", methods=["POST"])
def admin_artist_update(artist_id):
    admin, denied = admin_or_redirect()
    if denied:
        return denied

    artist = Artist.query.get_or_404(artist_id)
    back = redirect(url_for("admin_artist_detail", artist_id=artist.id))

    name = (request.form.get("name") or "").strip()[:100]
    if not name:
        flash("The artist needs a name.")
        return back

    handle = re.sub(r"[^a-z0-9_.]", "", (request.form.get("handle") or "").strip().lower().lstrip("@"))[:40]
    bio = (request.form.get("bio") or "").strip()

    commission_raw = (request.form.get("commission") or "").strip()
    commission = None
    if commission_raw:
        try:
            commission = float(commission_raw)
        except ValueError:
            commission = -1
        if not math.isfinite(commission) or not 0 <= commission <= 100:
            flash("Commission must be a percentage from 0 to 100, or empty for the default.")
            return back

    # The public page shows the account's name and bio when there is one,
    # so keep both in step
    artist.name = name
    artist.handle = "@" + handle if handle else None
    artist.bio = bio[:300] or None
    if artist.user:
        artist.user.name = name[:120]
        artist.user.bio = bio[:255] or None

    if commission is not None or (artist.account and artist.account.commission_percent is not None):
        if artist.user:
            account = artist.account or ArtistAccount(user_id=artist.user.id, status="approved", applied_at=None)
            artist.user.artist_account = account
            account.commission_percent = commission
        elif commission is not None:
            flash("This artist has no account, so they use the default commission.")

    db.session.commit()
    flash(f"{name}'s profile saved.")
    return back


@app.route("/admin/artists/<int:artist_id>/photo/remove", methods=["POST"])
def admin_artist_remove_photo(artist_id):
    admin, denied = admin_or_redirect()
    if denied:
        return denied

    artist = Artist.query.get_or_404(artist_id)
    # Only unlinked here; the file may be shared with other records
    if artist.user:
        artist.user.profile_image = None
    artist.avatar = None
    db.session.commit()
    flash(f"Removed {artist.display_name}'s profile photo.")
    return redirect(url_for("admin_artist_detail", artist_id=artist.id))


@app.route("/admin/artists/<int:artist_id>/suspend", methods=["POST"])
def admin_artist_suspend(artist_id):
    admin, denied = admin_or_redirect()
    if denied:
        return denied

    artist = Artist.query.get_or_404(artist_id)
    back = redirect(url_for("admin_artist_detail", artist_id=artist.id))

    if not artist.user:
        flash("This artist has no account to suspend. Archive their products to take them out of the shop.")
        return back

    reason = (request.form.get("reason") or "").strip()[:500]
    if not reason:
        flash("Give a reason for the suspension. The artist sees it on their profile.")
        return back

    account = artist.account or ArtistAccount(user_id=artist.user.id, status="approved", applied_at=None)
    artist.user.artist_account = account
    account.suspended = True
    account.suspended_at = datetime.utcnow()
    account.suspension_reason = reason
    db.session.commit()

    flash(f"{artist.display_name} is suspended. Their products and page are hidden from the shop.")
    return back


@app.route("/admin/artists/<int:artist_id>/reactivate", methods=["POST"])
def admin_artist_reactivate(artist_id):
    admin, denied = admin_or_redirect()
    if denied:
        return denied

    artist = Artist.query.get_or_404(artist_id)
    if artist.account:
        artist.account.suspended = False
        artist.account.suspended_at = None
        artist.account.suspension_reason = None
        db.session.commit()
    flash(f"{artist.display_name} is active again. Their published products are back in the shop.")
    return redirect(url_for("admin_artist_detail", artist_id=artist.id))


@app.route("/admin/applications/<int:user_id>/approve", methods=["POST"])
def admin_application_approve(user_id):
    admin, denied = admin_or_redirect()
    if denied:
        return denied

    user = User.query.get_or_404(user_id)
    if user.role == "admin":
        flash("Admin accounts can't become artists.")
        return redirect(url_for("admin_artists", tab="applications"))

    approve_artist_application(user, admin)
    db.session.commit()

    flash(f"{user.name} is now an artist and can start submitting stickers.")
    return redirect(url_for("admin_artist_detail", artist_id=user.artist.id))


@app.route("/admin/applications/<int:user_id>/reject", methods=["POST"])
def admin_application_reject(user_id):
    admin, denied = admin_or_redirect()
    if denied:
        return denied

    user = User.query.get_or_404(user_id)
    back = redirect(request.referrer or url_for("admin_artists", tab="applications"))

    reason = (request.form.get("reason") or "").strip()[:500]
    if not reason:
        flash("Give a reason. The applicant sees it on their profile and can apply again.")
        return back

    account = user.artist_account or ArtistAccount(user_id=user.id)
    user.artist_account = account
    account.status = "rejected"
    account.rejection_reason = reason
    account.reviewed_at = datetime.utcnow()
    account.reviewed_by_id = admin.id
    user.artist_status = "rejected"
    db.session.commit()

    flash(f"{user.name}'s application was rejected.")
    return back


@app.route("/admin/reviews/<int:review_id>/visibility", methods=["POST"])
def admin_review_visibility(review_id):
    admin, denied = admin_or_redirect()
    if denied:
        return denied

    review = ProductReview.query.get_or_404(review_id)
    review.hidden = not review.hidden
    db.session.flush()
    refresh_rating(review.sticker)
    db.session.commit()

    flash("Review hidden from the shop." if review.hidden else "Review is visible again.")
    return redirect(request.referrer or url_for("admin_artists"))


@app.route("/admin/stickers")
def admin_stickers():
    if "user_id" not in session:
        return redirect(url_for("login"))

    if not current_admin():
        flash("Access denied.")
        return redirect(url_for("home"))

    search = request.args.get("search", "").strip()
    selected_category = request.args.get("category", type=int)
    selected_artist = request.args.get("artist", type=int)

    # "all" by default; the sidebar badge and review buttons open "pending".
    # "approved" is the old name for the published tab.
    selected_status = request.args.get("status", "all")
    if selected_status == "approved":
        selected_status = "published"
    if selected_status not in PRODUCT_STATES + ["all"]:
        selected_status = "all"

    sort = request.args.get("sort", "newest")
    if sort not in PRODUCT_SORTS:
        sort = "newest"
    direction = request.args.get("dir", PRODUCT_SORTS[sort])
    if direction not in ("asc", "desc"):
        direction = PRODUCT_SORTS[sort]

    query = Sticker.query.join(Artist).outerjoin(
        StickerListing, StickerListing.sticker_id == Sticker.id
    )

    if selected_status != "all":
        query = query.filter(product_state_filter(selected_status))

    # Search by sticker or artist name, tag or slug
    if search:
        like = f"%{search}%"
        query = query.filter(
            db.or_(
                Sticker.name.ilike(like),
                Artist.name.ilike(like),
                StickerListing.tags.ilike(like),
                StickerListing.slug.ilike(like)
            )
        )

    if selected_category:
        query = query.filter(Sticker.category_id == selected_category)

    if selected_artist:
        query = query.filter(Sticker.artist_id == selected_artist)

    stickers = query.order_by(Sticker.id.desc()).all()

    status_counts = {
        state: Sticker.query.filter(product_state_filter(state)).count()
        for state in PRODUCT_STATES
    }
    status_counts["all"] = Sticker.query.count()

    sticker_ids = [s.id for s in stickers]
    purchase_counts = {}
    sales = {}

    if sticker_ids:
        # Purchases decide whether a sticker can still be deleted
        purchase_counts = dict(
            db.session.query(Purchase.sticker_id, func.count(Purchase.id))
            .filter(Purchase.sticker_id.in_(sticker_ids))
            .group_by(Purchase.sticker_id)
            .all()
        )
        # Units and revenue come from paid orders
        sales = {
            sticker_id: (int(units), int(paisa))
            for sticker_id, units, paisa in db.session.query(
                OrderItem.sticker_id,
                func.sum(OrderItem.quantity),
                func.sum(OrderItem.unit_price_paisa * OrderItem.quantity)
            )
            .join(Order, OrderItem.order_id == Order.id)
            .filter(Order.status == "paid", OrderItem.sticker_id.in_(sticker_ids))
            .group_by(OrderItem.sticker_id)
            .all()
        }

    like_counts = like_counts_for(stickers)

    def shown_price(sticker):
        # Before approval the artist's suggestion is the only price
        if sticker.status == "approved":
            return sticker.price
        return sticker.review.proposed_price

    sort_keys = {
        "newest": lambda s: s.id,
        "name": lambda s: s.name.lower(),
        "category": lambda s: (s.category.name if s.category else "").lower(),
        "artist": lambda s: s.artist.display_name.lower(),
        "sold": lambda s: sales.get(s.id, (0, 0))[0],
        "likes": lambda s: like_counts.get(s.id, 0),
        "price": shown_price,
        # Untracked stock sorts as unlimited
        "stock": lambda s: float("inf") if s.stock is None else s.stock,
    }
    stickers.sort(key=sort_keys[sort], reverse=direction == "desc")

    # Paginate the sorted list
    total = len(stickers)
    pages = max(1, -(-total // PRODUCTS_PER_PAGE))
    page = min(max(1, request.args.get("page", 1, type=int)), pages)
    page_stickers = stickers[(page - 1) * PRODUCTS_PER_PAGE: page * PRODUCTS_PER_PAGE]

    # Kept in every tab, sort and page link
    params = {
        key: value for key, value in {
            "status": selected_status,
            "search": search,
            "category": selected_category,
            "artist": selected_artist,
            "sort": sort if sort != "newest" else None,
            "dir": direction if sort != "newest" else None,
        }.items() if value
    }

    return render_template(
        "admin/stickers.html",
        stickers=page_stickers,
        total=total,
        page=page,
        pages=pages,
        first_index=(page - 1) * PRODUCTS_PER_PAGE + 1,
        params=params,
        sort=sort,
        direction=direction,
        sort_defaults=PRODUCT_SORTS,
        categories=Category.query.order_by(Category.name).all(),
        artists=Artist.query.order_by(Artist.name).all(),
        search=search,
        selected_category=selected_category,
        selected_artist=selected_artist,
        selected_status=selected_status,
        status_counts=status_counts,
        like_counts=like_counts,
        purchase_counts=purchase_counts,
        sales=sales,
        max_sold=max([units for units, _ in sales.values()] or [0]),
        shown_price=shown_price,
        low_stock=LOW_STOCK
    )


@app.route("/admin/stickers/<int:sticker_id>/approve", methods=["POST"])
def admin_approve_sticker(sticker_id):
    """Approve a sticker at the admin's price. Also used to change the
    price of a sticker that's already live."""
    if "user_id" not in session:
        return redirect(url_for("login"))

    if not current_admin():
        flash("Access denied.")
        return redirect(url_for("home"))

    sticker = Sticker.query.get_or_404(sticker_id)
    price = request.form.get("price", type=float)

    if price is None or price <= 0:
        flash("Please enter a price greater than 0.")
        return redirect(request.referrer or url_for("admin_stickers"))

    was_live = sticker.is_live
    sticker.price = round(price, 2)

    if not sticker.review:
        sticker.review = StickerReview(proposed_price=sticker.price)
    sticker.review.status = "approved"
    sticker.review.admin_note = None
    sticker.review.reviewed_at = datetime.utcnow()

    # Approving a submission puts it in the shop; a price change on a
    # draft or archived product leaves it where it is
    if not was_live and sticker.listing and request.form.get("publish", "1") == "1":
        sticker.listing.publish_status = "published"

    db.session.commit()

    if was_live:
        flash(f"Price of \"{sticker.name}\" updated to {format_rupees(sticker.price)}.")
    else:
        flash(f"\"{sticker.name}\" approved at {format_rupees(sticker.price)}. It's now live in the shop.")
    return redirect(request.referrer or url_for("admin_stickers"))


@app.route("/admin/stickers/<int:sticker_id>/reject", methods=["POST"])
def admin_reject_sticker(sticker_id):
    if "user_id" not in session:
        return redirect(url_for("login"))

    if not current_admin():
        flash("Access denied.")
        return redirect(url_for("home"))

    sticker = Sticker.query.get_or_404(sticker_id)
    note = request.form.get("note", "").strip()[:300]

    if not sticker.review:
        sticker.review = StickerReview(proposed_price=sticker.price)
    sticker.review.status = "rejected"
    sticker.review.admin_note = note or None
    sticker.review.reviewed_at = datetime.utcnow()

    db.session.commit()

    flash(f"\"{sticker.name}\" rejected. The artist can edit and resubmit it.")
    return redirect(request.referrer or url_for("admin_stickers"))


@app.route("/admin/stickers/<int:sticker_id>/delete", methods=["POST"])
def admin_delete_sticker(sticker_id):
    if "user_id" not in session:
        return redirect(url_for("login"))

    if not current_admin():
        flash("Access denied.")
        return redirect(url_for("home"))

    sticker = Sticker.query.get_or_404(sticker_id)

    # Same rule as artists: keep order history intact.
    if Purchase.query.filter_by(sticker_id=sticker.id).first():
        flash("This sticker has been purchased, so it can't be deleted. Archive it instead to take it out of the shop.")
        return redirect(request.referrer or url_for("admin_stickers"))

    Wishlist.query.filter_by(sticker_id=sticker.id).delete()
    CartItem.query.filter_by(sticker_id=sticker.id).delete()
    db.session.delete(sticker)
    db.session.commit()

    flash(f"Sticker \"{sticker.name}\" deleted.")
    return redirect(request.referrer or url_for("admin_stickers"))


# ---------------------------------------------------------------- Admin product editor

# The product table flags stock at or below this as low
LOW_STOCK = 5
MAX_TAGS = 12


def slugify(text):
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return slug[:100].strip("-")


def unique_slug(base, sticker_id=None):
    """base, or base-2, base-3... so no two products share a URL."""
    base = base or "sticker"
    slug, number = base, 2
    while True:
        taken = StickerListing.query.filter(
            StickerListing.slug == slug,
            StickerListing.sticker_id != (sticker_id or 0)
        ).first()
        if not taken:
            return slug
        slug = f"{base[:95]}-{number}"
        number += 1


def product_values(sticker):
    """The product editor's fields filled from a saved sticker."""
    listing = sticker.listing
    spec = sticker.spec
    return {
        "name": sticker.name,
        "slug": listing.slug if listing and listing.slug else "",
        "description": sticker.description or "",
        "category_id": sticker.category_id,
        "subcategory": (listing.subcategory if listing else None) or "",
        "artist_id": sticker.artist_id,
        "price": "%g" % (sticker.price if sticker.status == "approved" else sticker.review.proposed_price),
        "original_price": "%g" % listing.original_price if listing and listing.original_price else "",
        "product_type": listing.product_type if listing else "physical",
        "sizes": listing.size_list if listing else [],
        "stock": "" if not listing or listing.stock is None else listing.stock,
        "tags": ", ".join(listing.tag_list) if listing else "",
        "featured": bool(listing and listing.featured),
        "publish_status": sticker.publish_status,
        "material": (spec.material if spec else None) or "",
        "dimensions": (spec.dimensions if spec else None) or "",
        "finish": (spec.finish if spec else None) or "",
    }


def parse_product_form(form, sticker=None):
    """Validate the product editor. Returns (values, errors); values hold
    cleaned data ready to save, errors map field name -> message."""
    errors = {}

    def number(field, required=False, minimum=0.0):
        raw = (form.get(field) or "").strip()
        if not raw:
            if required:
                errors[field] = "Required."
            return None
        try:
            value = round(float(raw), 2)
        except ValueError:
            errors[field] = "Enter a number."
            return None
        if not math.isfinite(value) or value < minimum:
            errors[field] = f"Must be at least {minimum:g}."
            return None
        return value

    values = {
        "name": (form.get("name") or "").strip()[:100],
        "description": (form.get("description") or "").strip(),
        "product_type": form.get("product_type", "physical"),
        "publish_status": form.get("publish_status", "draft"),
        "featured": form.get("featured") == "on",
        "sizes": [size for size in StickerListing.SIZES if size in form.getlist("sizes")],
        "material": (form.get("material") or "").strip()[:120],
        "dimensions": (form.get("dimensions") or "").strip()[:60],
        "finish": (form.get("finish") or "").strip()[:60],
    }

    if not values["name"]:
        errors["name"] = "Give the product a name."

    slug = slugify(form.get("slug") or values["name"])
    if form.get("slug") and not slug:
        errors["slug"] = "Use letters and numbers."
    elif slug and StickerListing.query.filter(
        StickerListing.slug == slug,
        StickerListing.sticker_id != (sticker.id if sticker else 0)
    ).first():
        if form.get("slug"):
            errors["slug"] = "Another product already uses this URL."
        else:
            slug = unique_slug(slug, sticker.id if sticker else None)
    values["slug"] = slug

    category = db.session.get(Category, form.get("category_id", type=int) or 0)
    if not category:
        errors["category_id"] = "Choose a category."
    values["category_id"] = category.id if category else None

    artist = db.session.get(Artist, form.get("artist_id", type=int) or 0)
    if not artist:
        errors["artist_id"] = "Choose the artist this product belongs to."
    values["artist_id"] = artist.id if artist else None

    values["price"] = number("price", required=True, minimum=0.01)
    values["original_price"] = number("original_price", minimum=0.01)
    if values["price"] and values["original_price"] and values["original_price"] <= values["price"]:
        errors["original_price"] = "Should be higher than the selling price, or leave it empty."

    if values["product_type"] not in StickerListing.PRODUCT_TYPES:
        values["product_type"] = "physical"
    if values["publish_status"] not in StickerListing.PUBLISH_STATUSES:
        values["publish_status"] = "draft"

    stock_raw = (form.get("stock") or "").strip()
    values["stock"] = None
    if values["product_type"] != "digital" and stock_raw:
        if stock_raw.isdigit():
            values["stock"] = int(stock_raw)
        else:
            errors["stock"] = "Whole number, or leave empty to not track stock."

    tags = []
    for tag in (form.get("tags") or "").split(","):
        tag = re.sub(r"\s+", " ", tag).strip().lower()[:30]
        if tag and tag not in tags:
            tags.append(tag)
    if len(tags) > MAX_TAGS:
        errors["tags"] = f"Use at most {MAX_TAGS} tags."
    values["tags"] = tags

    return values, errors


def save_product(sticker, values):
    """Write cleaned editor values onto a sticker and its listing."""
    sticker.name = values["name"]
    sticker.description = values["description"] or None
    sticker.category_id = values["category_id"]
    sticker.artist_id = values["artist_id"]
    sticker.price = values["price"]

    # Saving in the editor is an admin decision, so it also settles any
    # pending review; the publishing status decides if it's in the shop
    if not sticker.review:
        sticker.review = StickerReview(proposed_price=values["price"])
    if sticker.review.status != "approved":
        sticker.review.status = "approved"
        sticker.review.admin_note = None
        sticker.review.reviewed_at = datetime.utcnow()

    listing = sticker.listing or StickerListing()
    sticker.listing = listing
    listing.slug = values["slug"] or None
    listing.original_price = values["original_price"]
    listing.product_type = values["product_type"]
    listing.stock = values["stock"]
    listing.sizes = ",".join(values["sizes"]) or None
    listing.tags = ",".join(values["tags"]) or None
    listing.featured = values["featured"]
    listing.publish_status = values["publish_status"]


def admin_or_redirect():
    """(admin, None) or (None, a redirect response) for admin-only routes."""
    if "user_id" not in session:
        return None, redirect(url_for("login"))
    admin = current_admin()
    if not admin:
        flash("Access denied.")
        return None, redirect(url_for("home"))
    return admin, None


def render_product_form(sticker, values, errors):
    return render_template(
        "admin/product_form.html",
        product=sticker,
        values=values,
        errors=errors,
        categories=Category.query.order_by(Category.name).all(),
        artists=Artist.query.order_by(Artist.name).all(),
        sizes=StickerListing.SIZES,
        max_photos=MAX_EXTRA_PHOTOS
    ), 400 if errors else 200


# New products start with this artist selected (name set by DEFAULT_ARTIST_NAME)
DEFAULT_ARTIST_NAME = os.getenv("DEFAULT_ARTIST_NAME", "Sahara Adhikari")


def default_artist_id():
    """The default artist's id, matched by artist name or account name;
    None when no such artist exists."""
    wanted = DEFAULT_ARTIST_NAME.strip().lower()
    if not wanted:
        return None
    for artist in Artist.query.all():
        if artist.display_name.strip().lower() == wanted or (artist.name or "").strip().lower() == wanted:
            return artist.id
    return None



PRODUCT_IMAGE_TYPES = ("png", "jpg", "webp")


def check_product_images(errors, editing):
    """Check the main image and every extra-image slot before anything is
    saved, so a bad file marks its own box instead of being skipped."""
    image = request.files.get("image")
    if image and image.filename:
        if image_extension(image) not in PRODUCT_IMAGE_TYPES:
            errors["image"] = f"\"{image.filename[:60]}\" isn't a PNG, JPG or WebP image."
    elif not editing:
        errors["image"] = "Upload the main product image."

    # One entry per empty slot, in order, including slots left empty
    bad = [index for index, file in enumerate(request.files.getlist("photos"))
           if file and file.filename and image_extension(file) not in PRODUCT_IMAGE_TYPES]
    if bad:
        errors["photo_slots"] = bad
        errors["photos"] = "Marked images aren't PNG, JPG or WebP. Choose them again."

    # Browsers can't keep chosen files when the form comes back with errors
    if errors:
        chose_image = image and image.filename and "image" not in errors
        if chose_image:
            errors["image"] = "Choose the main image again: files aren't kept when the form has errors."
        if any(f and f.filename for f in request.files.getlist("photos")) and "photos" not in errors:
            errors["photos"] = "Choose the extra images again: files aren't kept when the form has errors."


@app.route("/admin/products/new", methods=["GET", "POST"])
def admin_product_new():
    admin, denied = admin_or_redirect()
    if denied:
        return denied

    if request.method == "GET":
        return render_product_form(None, {
            "product_type": "physical",
            "publish_status": "draft",
            "sizes": [],
            "artist_id": request.args.get("artist", type=int) or default_artist_id(),
        }, {})

    values, errors = parse_product_form(request.form)
    check_product_images(errors, editing=False)
    image = request.files.get("image")

    if errors:
        flash("Please fix the highlighted fields.")
        return render_product_form(None, {**request.form.to_dict(), **values}, errors)

    filename = save_upload(image, "products")
    if not filename:
        errors["image"] = "Use a PNG, JPG or WebP image."
        return render_product_form(None, {**request.form.to_dict(), **values}, errors)

    sticker = Sticker(image=filename, name=values["name"], price=values["price"],
                      category_id=values["category_id"], artist_id=values["artist_id"])
    save_product(sticker, values)
    db.session.add(sticker)
    skipped = save_sticker_details(sticker, request.form, request.files)
    db.session.commit()

    state = {"published": "and published in the shop", "draft": "as a draft",
             "archived": "as archived"}[values["publish_status"]]
    flash(f"\"{sticker.name}\" created {state}.")
    if skipped:
        flash(f"{skipped} extra photo(s) skipped: use PNG, JPG or WebP, up to {MAX_EXTRA_PHOTOS} photos.")
    return redirect(url_for("admin_product_edit", sticker_id=sticker.id))


@app.route("/admin/products/<int:sticker_id>/edit", methods=["GET", "POST"])
def admin_product_edit(sticker_id):
    admin, denied = admin_or_redirect()
    if denied:
        return denied

    sticker = Sticker.query.get_or_404(sticker_id)

    if request.method == "GET":
        return render_product_form(sticker, product_values(sticker), {})

    values, errors = parse_product_form(request.form, sticker)
    check_product_images(errors, editing=True)

    if errors:
        flash("Please fix the highlighted fields.")
        return render_product_form(sticker, {**request.form.to_dict(), **values}, errors)

    new_image = None
    image = request.files.get("image")
    if image and image.filename:
        new_image = save_upload(image, "products")

    if new_image:
        # Only remove files the editor saved, never a shared or artist upload
        if sticker.image.startswith("products/"):
            remove_upload(sticker.image)
        sticker.image = new_image

    was_pending = sticker.status != "approved"
    save_product(sticker, values)
    skipped = save_sticker_details(sticker, request.form, request.files)
    db.session.commit()

    flash(f"\"{sticker.name}\" saved." + (" The artist's submission is now approved." if was_pending else ""))
    if skipped:
        flash(f"{skipped} extra photo(s) skipped: use PNG, JPG or WebP, up to {MAX_EXTRA_PHOTOS} photos.")
    return redirect(url_for("admin_product_edit", sticker_id=sticker.id))


def set_publish_status(sticker, status):
    """Publish / unpublish (draft) / archive an approved sticker. Returns
    False for stickers still waiting on review."""
    if sticker.status != "approved":
        return False
    if not sticker.listing:
        sticker.listing = StickerListing(slug=unique_slug(slugify(sticker.name), sticker.id))
    sticker.listing.publish_status = status
    return True


@app.route("/admin/products/<int:sticker_id>/status", methods=["POST"])
def admin_product_status(sticker_id):
    admin, denied = admin_or_redirect()
    if denied:
        return denied

    sticker = Sticker.query.get_or_404(sticker_id)
    status = request.form.get("status")

    if status not in StickerListing.PUBLISH_STATUSES:
        abort(400)

    if not set_publish_status(sticker, status):
        flash(f"Review \"{sticker.name}\" first: approve it at a price, or open it in the editor.")
    else:
        db.session.commit()
        flash({
            "published": f"\"{sticker.name}\" is published in the shop.",
            "draft": f"\"{sticker.name}\" is unpublished and saved as a draft.",
            "archived": f"\"{sticker.name}\" is archived. It's out of the shop and kept for order history.",
        }[status])
    return redirect(request.referrer or url_for("admin_stickers"))


@app.route("/admin/products/<int:sticker_id>/feature", methods=["POST"])
def admin_product_feature(sticker_id):
    admin, denied = admin_or_redirect()
    if denied:
        return denied

    sticker = Sticker.query.get_or_404(sticker_id)
    if not sticker.listing:
        sticker.listing = StickerListing(slug=unique_slug(slugify(sticker.name), sticker.id))
    sticker.listing.featured = not sticker.listing.featured
    db.session.commit()

    if sticker.listing.featured:
        note = "" if sticker.is_live else " It shows once it's published."
        flash(f"\"{sticker.name}\" is featured on the homepage.{note}")
    else:
        flash(f"\"{sticker.name}\" removed from the homepage.")
    return redirect(request.referrer or url_for("admin_stickers"))


BULK_ACTIONS = {"publish", "unpublish", "archive", "category", "feature", "unfeature"}


@app.route("/admin/products/bulk", methods=["POST"])
def admin_products_bulk():
    admin, denied = admin_or_redirect()
    if denied:
        return denied

    back = redirect(request.referrer or url_for("admin_stickers"))
    action = request.form.get("bulk_action")
    ids = [int(i) for i in request.form.getlist("ids") if i.isdigit()]

    if action not in BULK_ACTIONS or not ids:
        flash("Select some products and an action.")
        return back

    stickers = Sticker.query.filter(Sticker.id.in_(ids)).all()
    changed, skipped = 0, 0

    if action == "category":
        category = db.session.get(Category, request.form.get("category_id", type=int) or 0)
        if not category:
            flash("Choose the category to move the products to.")
            return back
        for sticker in stickers:
            sticker.category_id = category.id
        changed = len(stickers)
        message = f"Moved {changed} {'product' if changed == 1 else 'products'} to {category.name}."

    elif action in ("feature", "unfeature"):
        for sticker in stickers:
            if not sticker.listing:
                sticker.listing = StickerListing(slug=unique_slug(slugify(sticker.name), sticker.id))
            sticker.listing.featured = action == "feature"
        changed = len(stickers)
        message = f"{'Featured' if action == 'feature' else 'Unfeatured'} {changed} {'product' if changed == 1 else 'products'}."

    else:
        status = {"publish": "published", "unpublish": "draft", "archive": "archived"}[action]
        for sticker in stickers:
            if set_publish_status(sticker, status):
                changed += 1
            else:
                skipped += 1
        verb = {"publish": "Published", "unpublish": "Unpublished", "archive": "Archived"}[action]
        message = f"{verb} {changed} {'product' if changed == 1 else 'products'}."
        if skipped:
            message += f" Skipped {skipped} still waiting on review: approve {'it' if skipped == 1 else 'them'} first."

    db.session.commit()
    flash(message)
    return back


@app.route("/products/<slug>")
def product_by_slug(slug):
    """Readable product URLs: /products/kathmandu-temple-badge"""
    listing = StickerListing.query.filter_by(slug=slug).first_or_404()
    return sticker_detail(listing.sticker_id)


USER_TABS = ["all", "active", "blocked", "deletion", "deleted"]
USERS_PER_PAGE = 25


def order_stats_by_user(user_ids):
    """{user_id: (paid_orders, all_orders, spent_paisa)}"""
    if not user_ids:
        return {}
    rows = db.session.query(
        Order.user_id,
        func.sum(db.case((Order.status == "paid", 1), else_=0)),
        func.count(Order.id),
        func.sum(db.case((Order.status == "paid", Order.total_paisa), else_=0)),
    ).filter(Order.user_id.in_(user_ids)).group_by(Order.user_id)
    return {user_id: (int(paid or 0), int(total or 0), int(spent or 0)) for user_id, paid, total, spent in rows}


# ---------------------------------------------------------------- Categories

CATEGORY_ICON_CHOICES = (
    "fa-solid fa-tag", "fa-solid fa-paw", "fa-solid fa-leaf", "fa-solid fa-mountain-sun",
    "fa-solid fa-gamepad", "fa-solid fa-dragon", "fa-solid fa-quote-left", "fa-solid fa-plane",
    "fa-solid fa-gopuram", "fa-solid fa-utensils", "fa-solid fa-music", "fa-solid fa-heart",
    "fa-solid fa-star", "fa-solid fa-film", "fa-solid fa-futbol", "fa-solid fa-shapes",
)


@app.route("/admin/categories")
def admin_categories():
    admin, denied = admin_or_redirect()
    if denied:
        return denied
    totals = dict(db.session.query(Sticker.category_id, func.count(Sticker.id)).group_by(Sticker.category_id).all())
    live = dict(
        db.session.query(Sticker.category_id, func.count(Sticker.id))
        .filter(sticker_is_live()).group_by(Sticker.category_id).all()
    )
    return render_template(
        "admin/categories.html",
        categories=Category.query.order_by(Category.name).all(),
        totals=totals, live=live, icons=CATEGORY_ICON_CHOICES,
        has_image=CATEGORY_IMAGES,
    )


def category_form_values():
    name = " ".join((request.form.get("name") or "").split())[:50]
    icon = request.form.get("icon") or "fa-solid fa-tag"
    if icon not in CATEGORY_ICON_CHOICES:
        icon = "fa-solid fa-tag"
    return name, icon


def category_name_taken(name, exclude_id=None):
    query = Category.query.filter(func.lower(Category.name) == name.lower())
    if exclude_id:
        query = query.filter(Category.id != exclude_id)
    return query.first() is not None


@app.route("/admin/categories/new", methods=["POST"])
def admin_category_new():
    admin, denied = admin_or_redirect()
    if denied:
        return denied
    name, icon = category_form_values()
    if not name:
        flash("Give the category a name.")
    elif category_name_taken(name):
        flash(f"There's already a category called \"{name}\".")
    else:
        db.session.add(Category(name=name, icon=icon))
        db.session.commit()
        flash(f"Category \"{name}\" added.")
    return redirect(url_for("admin_categories"))


@app.route("/admin/categories/<int:category_id>/edit", methods=["POST"])
def admin_category_edit(category_id):
    admin, denied = admin_or_redirect()
    if denied:
        return denied
    category = Category.query.get_or_404(category_id)
    name, icon = category_form_values()
    if not name:
        flash("Give the category a name.")
    elif category_name_taken(name, category.id):
        flash(f"There's already a category called \"{name}\".")
    else:
        old = category.name
        category.name, category.icon = name, icon
        db.session.commit()
        flash(f"Category \"{old}\" renamed to \"{name}\"." if old != name else "Category saved.")
    return redirect(url_for("admin_categories"))


@app.route("/admin/categories/<int:category_id>/delete", methods=["POST"])
def admin_category_delete(category_id):
    admin, denied = admin_or_redirect()
    if denied:
        return denied
    category = Category.query.get_or_404(category_id)
    used = Sticker.query.filter_by(category_id=category.id).count()
    if used:
        flash(f"\"{category.name}\" still has {used} {'product' if used == 1 else 'products'}. Move them to another category first.")
    else:
        db.session.delete(category)
        db.session.commit()
        flash(f"Category \"{category.name}\" deleted.")
    return redirect(url_for("admin_categories"))


# ---------------------------------------------------------------- Search (top bar)

@app.route("/admin/search")
def admin_search():
    """One box for everything: order numbers, people, products, artists.
    Each staff member only sees results from sections their role opens."""
    admin, denied = admin_or_redirect()
    if denied:
        return denied
    q = " ".join((request.args.get("q") or "").split())[:100]
    results = {}
    if q:
        like = f"%{q}%"
        order_number = re.fullmatch(r"(?:sn-?)?(\d+)", q, re.I)
        if staff.can(admin, "orders"):
            orders_q = Order.query.join(User, Order.user_id == User.id)
            conditions = [User.email.ilike(like), User.name.ilike(like),
                          Order.payment_reference.ilike(like), Order.transaction_id.ilike(like)]
            if order_number:
                conditions.append(Order.id == int(order_number.group(1)))
            results["orders"] = orders_q.filter(db.or_(*conditions)).order_by(Order.id.desc()).limit(8).all()
        if staff.can(admin, "users"):
            results["users"] = User.query.filter(db.or_(User.name.ilike(like), User.email.ilike(like))) \
                .order_by(User.name).limit(8).all()
        if staff.can(admin, "products"):
            results["products"] = Sticker.query.outerjoin(StickerListing, StickerListing.sticker_id == Sticker.id) \
                .filter(db.or_(Sticker.name.ilike(like), StickerListing.tags.ilike(like), StickerListing.slug.ilike(like))) \
                .order_by(Sticker.name).limit(8).all()
        if staff.can(admin, "artists"):
            results["artists"] = Artist.query.outerjoin(User, Artist.user_id == User.id) \
                .filter(db.or_(Artist.name.ilike(like), Artist.handle.ilike(like), User.name.ilike(like))) \
                .order_by(Artist.name).limit(8).all()
        # An exact order number goes straight to the order
        found = results.get("orders") or []
        if order_number and len(found) >= 1 and found[0].id == int(order_number.group(1)) and \
                sum(len(v) for v in results.values()) == 1:
            return redirect(url_for("payments.admin_order_detail", order_id=found[0].id))
    return render_template("admin/search.html", q=q, results=results,
                           total=sum(len(v) for v in results.values()))


@app.route("/admin/staff")
def admin_staff():
    admin, denied = admin_or_redirect()
    if denied:
        return denied
    members = staff.staff_members()
    rows = {row.user_id: row for row in StaffRole.query.all()}
    return render_template(
        "admin/staff.html",
        members=members,
        rows=rows,
        roles=staff.ROLES,
        sections=staff.SECTIONS,
        role_of=staff.role_of,
        is_owner=staff.is_owner,
        prefill=request.args.get("email", ""),
    )


@app.route("/admin/staff/add", methods=["POST"])
def admin_staff_add():
    admin, denied = admin_or_redirect()
    if denied:
        return denied
    email = (request.form.get("email") or "").strip().lower()
    user = find_user_by_email(email) if email else None
    if not user:
        flash("No account uses that email. Ask them to register first, then add them here.")
        return redirect(url_for("admin_staff", email=email))
    try:
        changed = staff.grant(user, request.form.get("role", ""), admin)
    except staff.StaffError as error:
        flash(str(error))
        return redirect(url_for("admin_staff", email=email))
    db.session.commit()
    flash(f"{user.name} is now {staff.role_label(user)}." if changed else f"{user.name} already has that role.")
    return redirect(url_for("admin_staff"))


@app.route("/admin/staff/<int:user_id>/role", methods=["POST"])
def admin_staff_role(user_id):
    admin, denied = admin_or_redirect()
    if denied:
        return denied
    user = User.query.get_or_404(user_id)
    try:
        if request.form.get("role") == "remove":
            staff.revoke(user, admin)
            message = f"{user.name} no longer has staff access."
        else:
            staff.grant(user, request.form.get("role", ""), admin)
            message = f"{user.name} is now {staff.role_label(user)}."
    except staff.StaffError as error:
        flash(str(error))
        return redirect(url_for("admin_staff"))
    db.session.commit()
    flash(message)
    return redirect(url_for("admin_staff"))


@app.route("/admin/users")
def admin_users():
    admin, denied = admin_or_redirect()
    if denied:
        return denied

    search = request.args.get("search", "").strip()
    selected_role = request.args.get("role", "").strip().lower()
    if selected_role not in ("customer", "artist", "admin"):
        selected_role = ""
    tab = request.args.get("tab", "all")
    if tab not in USER_TABS:
        tab = "all"

    base = User.query.outerjoin(UserAccount, UserAccount.user_id == User.id)
    not_deleted = UserAccount.deleted_at.is_(None)
    tab_filters = {
        "all": not_deleted,
        "active": db.and_(not_deleted, db.not_(func.coalesce(UserAccount.blocked, False))),
        "blocked": db.and_(not_deleted, UserAccount.blocked.is_(True)),
        "deletion": db.and_(not_deleted, UserAccount.deletion_requested_at.isnot(None)),
        "deleted": UserAccount.deleted_at.isnot(None),
    }
    counts = {name: base.filter(condition).count() for name, condition in tab_filters.items()}

    query = base.filter(tab_filters[tab])
    if search:
        like = f"%{search}%"
        query = query.filter(db.or_(User.name.ilike(like), User.email.ilike(like)))
    if selected_role:
        query = query.filter(User.role == selected_role)

    pagination = query.order_by(User.id.desc()).paginate(
        page=request.args.get("page", 1, type=int), per_page=USERS_PER_PAGE, error_out=False
    )
    users = pagination.items

    return render_template(
        "admin/users.html",
        users=users,
        pagination=pagination,
        stats=order_stats_by_user([user.id for user in users]),
        counts=counts,
        tab=tab,
        search=search,
        selected_role=selected_role,
        params={key: value for key, value in
                {"tab": tab, "search": search, "role": selected_role}.items() if value}
    )


def customer_activity(user, limit=30):
    """Account events, orders and reviews merged newest first. Logins have
    their own section, so they're left out here."""
    items = []
    for event in user.account_events.order_by(AccountEvent.created_at.desc()).limit(limit):
        items.append({
            "at": event.created_at,
            "icon": {"blocked": "fa-ban", "reactivated": "fa-play", "deleted": "fa-trash-can",
                     "deletion_requested": "fa-user-xmark", "deletion_cancelled": "fa-rotate-left",
                     "registered": "fa-user-plus", "note_added": "fa-note-sticky",
                     "profile_edited": "fa-pen", "email_changed": "fa-envelope", "reset_sent": "fa-key",
                     "email_marked_verified": "fa-circle-check", "signed_out_everywhere": "fa-right-from-bracket"}.get(event.kind, "fa-user-gear"),
            "title": accounts.EVENT_LABELS.get(event.kind, event.kind.replace("_", " ").capitalize()),
            "detail": event.detail,
            "by": event.actor.name if event.actor and event.actor_id != user.id else None,
        })
    for order in Order.query.filter_by(user_id=user.id).order_by(Order.created_at.desc()).limit(limit):
        items.append({"at": order.created_at, "icon": "fa-cart-shopping",
                      "title": f"Placed order SN-{order.id}", "detail": format_paisa(order.total_paisa),
                      "url": url_for("payments.admin_order_detail", order_id=order.id)})
        if order.paid_at:
            items.append({"at": order.paid_at, "icon": "fa-wallet",
                          "title": f"Paid order SN-{order.id}", "detail": order.method_label,
                          "url": url_for("payments.admin_order_detail", order_id=order.id)})
    for review in ProductReview.query.filter_by(user_id=user.id).order_by(ProductReview.created_at.desc()).limit(limit):
        items.append({"at": review.created_at, "icon": "fa-star",
                      "title": f"Reviewed {review.sticker.name}", "detail": f"{review.rating} / 5"})
    items.sort(key=lambda item: item["at"], reverse=True)
    return items[:limit]


@app.route("/admin/users/<int:user_id>")
def admin_user_detail(user_id):
    admin, denied = admin_or_redirect()
    if denied:
        return denied

    user = User.query.get_or_404(user_id)
    state = user.account_state
    since = datetime.utcnow() - timedelta(days=30)
    security.enforce_retention()

    logins = user.login_events.order_by(LoginEvent.created_at.desc()).limit(50).all()
    recent = user.login_events.filter(LoginEvent.created_at >= since)
    login_summary = {
        "success": recent.filter(LoginEvent.success.is_(True)).count(),
        "failed": recent.filter(LoginEvent.result == "wrong_password").count(),
        "blocked": recent.filter(LoginEvent.result.in_(("blocked", "locked"))).count(),
        "new_devices": recent.filter(LoginEvent.new_device.is_(True)).count(),
        "ips": db.session.query(func.count(func.distinct(LoginEvent.ip))).filter(
            LoginEvent.user_id == user.id, LoginEvent.created_at >= since).scalar() or 0,
        "total": user.login_events.count(),
    }

    orders = Order.query.filter_by(user_id=user.id).order_by(Order.id.desc()).all()
    paid = [order for order in orders if order.status == "paid"]
    wishlist = (
        Wishlist.query.filter_by(user_id=user.id).join(Sticker).order_by(Wishlist.id.desc()).all()
    )

    return render_template(
        "admin/user_detail.html",
        user=user,
        state=state,
        is_self=user.id == admin.id,
        protected=user.role == "admin",
        logins=logins,
        login_summary=login_summary,
        orders=orders[:25],
        order_count=len(orders),
        paid_count=len(paid),
        spent=sum(order.total_paisa for order in paid),
        wishlist=wishlist,
        reviews=ProductReview.query.filter_by(user_id=user.id).order_by(ProductReview.created_at.desc()).all(),
        activity=customer_activity(user),
        notes=user.admin_notes.order_by(AdminNote.created_at.desc()).all(),
        locked_until=security.lockout_until((user.email or "").lower()),
        security_events=user.security_events.order_by(SecurityEvent.created_at.desc()).limit(15).all(),
        event_kinds=security.EVENT_KINDS,
        result_labels=security.RESULT_LABELS,
        shown_ip=security.shown_ip
    )


def managed_user(user_id, admin):
    """The user an admin action targets, or (None, redirect) if it's not
    allowed: admins can't act on themselves or other admins."""
    user = User.query.get_or_404(user_id)
    back = redirect(url_for("admin_user_detail", user_id=user.id))
    if user.id == admin.id or user.role == "admin":
        flash("Admin accounts can't be changed from here.")
        return None, back
    return user, back


@app.route("/admin/users/<int:user_id>/block", methods=["POST"])
def admin_user_block(user_id):
    admin, denied = admin_or_redirect()
    if denied:
        return denied
    user, back = managed_user(user_id, admin)
    if not user:
        return back

    reason = (request.form.get("reason") or "").strip()[:500]
    if not reason:
        flash("Give a reason for blocking the account.")
        return back

    state = accounts.state_for(user)
    state.blocked = True
    state.blocked_at = datetime.utcnow()
    state.blocked_reason = reason
    state.blocked_by_id = admin.id
    accounts.log_event(user, "blocked", reason, admin)
    db.session.commit()

    note = " Their artist products are hidden too." if user.artist else ""
    flash(f"{user.name} is blocked and will be signed out.{note}")
    return back


def editable_user(user_id, admin):
    """managed_user, plus: deleted accounts can't be changed."""
    user, back = managed_user(user_id, admin)
    if user and user.account_state and user.account_state.deleted_at:
        flash("This account's personal data was deleted; it can't be changed.")
        return None, back
    return user, back


@app.route("/admin/users/<int:user_id>/edit", methods=["POST"])
def admin_user_edit(user_id):
    """Correct a customer's name, email, location or bio. Passwords are
    never set here: send a reset link instead."""
    admin, denied = admin_or_redirect()
    if denied:
        return denied
    user, back = editable_user(user_id, admin)
    if not user:
        return back

    name = (request.form.get("name") or "").strip()[:100]
    email = (request.form.get("email") or "").strip().lower()[:120]
    location = (request.form.get("location") or "").strip()[:100] or None
    bio = (request.form.get("bio") or "").strip()[:255] or None

    if not name:
        flash("Name can't be empty.")
        return back
    if not email or "@" not in email or "." not in email.split("@")[-1]:
        flash("Enter a valid email address.")
        return back
    if email != user.email.lower() and (email == ADMIN_EMAIL.lower() or find_user_by_email(email)):
        flash("Another account already uses that email.")
        return back

    changes = []
    if name != user.name:
        changes.append(f'name from "{user.name}" to "{name}"')
        user.name = name
    if location != user.location:
        changes.append("location")
        user.location = location
    if bio != user.bio:
        changes.append("bio")
        user.bio = bio

    email_changed = email != user.email.lower()
    if email_changed:
        accounts.log_event(user, "email_changed", f"From {user.email} to {email} (by admin)", actor=admin)
        user.email = email

    if not changes and not email_changed:
        flash("Nothing changed.")
        return back
    if changes:
        accounts.log_event(user, "profile_edited", "Changed " + ", ".join(changes), actor=admin)

    # A new address is unverified until its owner confirms it
    if email_changed and request.form.get("send_verification"):
        security.send_verification(user, request, lambda raw: url_for("verify_email", token=raw, _external=True))
    db.session.commit()
    flash("Details saved." + (" The new email needs verifying." if email_changed else ""))
    return back


@app.route("/admin/users/<int:user_id>/password-reset", methods=["POST"])
def admin_user_password_reset(user_id):
    """Email the customer a one-time link to choose a new password. The
    admin never sees or sets the password."""
    admin, denied = admin_or_redirect()
    if denied:
        return denied
    user, back = editable_user(user_id, admin)
    if not user:
        return back
    if accounts.is_blocked(user):
        flash("Reactivate the account before sending a reset link.")
        return back

    raw = security.create_token(user, "reset")
    link = url_for("reset_password", token=raw, _external=True)
    sent = security.send_mail(
        user.email, "Reset your StickerNest password",
        f"Hi {user.name},\n\nStickerNest support sent you a link to choose a new password:\n{link}\n\n"
        f"The link works for one hour and only once. If you didn't ask for this, ignore this email; "
        f"your password stays the same.",
        link=link)
    security.add_event("password_reset_requested", user=user, request=request,
                       detail=f"Sent by admin {admin.name}" + ("" if sent else " (email not configured, not delivered)"))
    accounts.log_event(user, "reset_sent", actor=admin)
    db.session.commit()
    flash(f"Password reset link sent to {user.email}." if sent else
          "Email isn't set up (MAIL_USERNAME / MAIL_PASSWORD in .env), so the reset link couldn't be sent.")
    return back


@app.route("/admin/users/<int:user_id>/verification", methods=["POST"])
def admin_user_verification(user_id):
    """Resend the verification email, or mark the address verified after
    confirming it with the customer another way."""
    admin, denied = admin_or_redirect()
    if denied:
        return denied
    user, back = editable_user(user_id, admin)
    if not user:
        return back
    if user.email_verified:
        flash("This email is already verified.")
        return back

    if request.form.get("action") == "mark":
        security.mark_verified(user, user.email)
        security.add_event("email_verified", user=user, request=request, detail=f"Marked verified by admin {admin.name}")
        accounts.log_event(user, "email_marked_verified", user.email, actor=admin)
        flash("Email marked as verified.")
    else:
        security.send_verification(user, request, lambda raw: url_for("verify_email", token=raw, _external=True))
        flash(f"Verification email sent to {user.email}.")
    db.session.commit()
    return back


@app.route("/admin/users/<int:user_id>/sign-out", methods=["POST"])
def admin_user_sign_out(user_id):
    """End every session the customer has open; they must log in again."""
    admin, denied = admin_or_redirect()
    if denied:
        return denied
    user, back = editable_user(user_id, admin)
    if not user:
        return back

    open_logins = LoginEvent.query.filter(
        LoginEvent.user_id == user.id, LoginEvent.success.is_(True), LoginEvent.logout_at.is_(None)).all()
    now = datetime.utcnow()
    for login in open_logins:
        login.logout_at = now
        login.logout_reason = "admin_signout"
    accounts.log_event(user, "signed_out_everywhere", f"{len(open_logins)} session(s) ended", actor=admin)
    db.session.commit()
    count = len(open_logins)
    flash(f"Signed {user.name} out of {count} session{'' if count == 1 else 's'}.")
    return back


@app.route("/admin/users/<int:user_id>/reactivate", methods=["POST"])
def admin_user_reactivate(user_id):
    admin, denied = admin_or_redirect()
    if denied:
        return denied
    user, back = managed_user(user_id, admin)
    if not user:
        return back

    state = accounts.state_for(user)
    if state.deleted_at:
        flash("Deleted accounts can't be reactivated.")
        return back
    state.blocked = False
    state.blocked_at = None
    state.blocked_reason = None
    state.blocked_by_id = None
    accounts.log_event(user, "reactivated", actor=admin)
    db.session.commit()
    flash(f"{user.name} can log in again.")
    return back


@app.route("/admin/users/<int:user_id>/deletion", methods=["POST"])
def admin_user_deletion(user_id):
    """Record a deletion request (e.g. the customer emailed us), cancel
    one, or carry it out. Carrying out needs an open request first."""
    admin, denied = admin_or_redirect()
    if denied:
        return denied
    user, back = managed_user(user_id, admin)
    if not user:
        return back

    state = accounts.state_for(user)
    action = request.form.get("action")

    if state.deleted_at:
        flash("This account's data was already deleted.")
        return back

    if action == "request":
        reason = (request.form.get("reason") or "").strip()[:500]
        if not reason:
            flash("Note who asked for the deletion and how (e.g. customer email on 6 Nov).")
            return back
        state.deletion_requested_at = datetime.utcnow()
        state.deletion_reason = reason
        accounts.log_event(user, "deletion_requested", reason, admin)
        flash("Deletion request recorded. Review it, then confirm the deletion.")

    elif action == "cancel":
        state.deletion_requested_at = None
        state.deletion_reason = None
        accounts.log_event(user, "deletion_cancelled", actor=admin)
        flash("Deletion request cancelled.")

    elif action == "confirm":
        if not state.deletion_requested_at:
            flash("Record the deletion request first.")
            return back
        if user.role == "artist" or user.artist:
            flash("Artist accounts hold products and earnings, so they can't be deleted here. Suspend the artist instead.")
            return back
        if (request.form.get("confirm_email") or "").strip().lower() != user.email.lower():
            flash("Type the customer's email exactly to confirm the deletion.")
            return back
        name = user.name
        accounts.anonymise(user, admin, refresh_rating)
        flash(f"{name}'s personal data was deleted. Their orders are kept, anonymised.")

    else:
        abort(400)

    db.session.commit()
    return back


@app.route("/admin/users/<int:user_id>/notes", methods=["POST"])
def admin_user_note(user_id):
    admin, denied = admin_or_redirect()
    if denied:
        return denied

    user = User.query.get_or_404(user_id)
    body = (request.form.get("body") or "").strip()[:2000]
    if body:
        db.session.add(AdminNote(user_id=user.id, admin_id=admin.id, body=body))
        db.session.commit()
        flash("Note added.")
    return redirect(url_for("admin_user_detail", user_id=user.id) + "#notes")


@app.route("/admin/users/<int:user_id>/notes/<int:note_id>/delete", methods=["POST"])
def admin_user_note_delete(user_id, note_id):
    admin, denied = admin_or_redirect()
    if denied:
        return denied

    note = AdminNote.query.filter_by(id=note_id, user_id=user_id).first_or_404()
    db.session.delete(note)
    db.session.commit()
    flash("Note deleted.")
    return redirect(url_for("admin_user_detail", user_id=user_id) + "#notes")


SECURITY_PER_PAGE = 50
LOGIN_STATUS_FILTERS = {
    "success": ["ok"],
    "failed": list(security.FAILED_RESULTS),
    "locked": ["locked"],
    "blocked": ["blocked"],
}
DEVICE_TYPES = ["Desktop", "Mobile", "Tablet", "Bot / script", "Unknown"]


def npt_day_bounds(value, end=False):
    """A 'YYYY-MM-DD' Nepal date as the UTC moment it starts (or ends)."""
    try:
        day = datetime.strptime(value, "%Y-%m-%d")
    except (TypeError, ValueError):
        return None
    if end:
        day += timedelta(days=1)
    return day - accounts.NPT


@app.route("/admin/security")
def admin_security():
    admin, denied = admin_or_redirect()
    if denied:
        return denied

    # Mask old IPs and delete expired logs before showing anything
    security.enforce_retention()

    view = request.args.get("view", "logins")
    if view not in ("logins", "events"):
        view = "logins"

    filters = {
        "from": request.args.get("from", ""),
        "to": request.args.get("to", ""),
        "email": request.args.get("email", "").strip().lower()[:120],
        "status": request.args.get("status", ""),
        "device": request.args.get("device", ""),
        "role": request.args.get("role", ""),
        "kind": request.args.get("kind", ""),
        "severity": request.args.get("severity", ""),
        "open": request.args.get("open", ""),
    }
    start = npt_day_bounds(filters["from"])
    end = npt_day_bounds(filters["to"], end=True)
    if not start:
        filters["from"] = ""
    if not end:
        filters["to"] = ""

    model = LoginEvent if view == "logins" else SecurityEvent
    query = model.query.outerjoin(User, model.user_id == User.id)
    if start:
        query = query.filter(model.created_at >= start)
    if end:
        query = query.filter(model.created_at < end)
    if filters["email"]:
        query = query.filter(db.or_(model.email.ilike(f"%{filters['email']}%"), User.email.ilike(f"%{filters['email']}%")))
    if filters["role"] == "none":
        query = query.filter(model.user_id.is_(None))
    elif filters["role"] in ("customer", "artist", "admin"):
        query = query.filter(User.role == filters["role"])
    else:
        filters["role"] = ""

    if view == "logins":
        if filters["status"] in LOGIN_STATUS_FILTERS:
            query = query.filter(LoginEvent.result.in_(LOGIN_STATUS_FILTERS[filters["status"]]))
        elif filters["status"] == "new_device":
            query = query.filter(LoginEvent.new_device.is_(True))
        else:
            filters["status"] = ""
        if filters["device"] in DEVICE_TYPES:
            query = query.filter(LoginEvent.device_type == filters["device"])
        else:
            filters["device"] = ""
    else:
        if filters["kind"] in security.EVENT_KINDS:
            query = query.filter(SecurityEvent.kind == filters["kind"])
        else:
            filters["kind"] = ""
        if filters["severity"] in ("info", "warning", "critical"):
            query = query.filter(SecurityEvent.severity == filters["severity"])
        else:
            filters["severity"] = ""
        if filters["open"]:
            query = query.filter(SecurityEvent.kind == "suspicious", SecurityEvent.reviewed_at.is_(None))

    pagination = query.order_by(model.created_at.desc(), model.id.desc()).paginate(
        page=request.args.get("page", 1, type=int), per_page=SECURITY_PER_PAGE, error_out=False
    )

    day_ago = datetime.utcnow() - timedelta(hours=24)
    summary = {
        "success": LoginEvent.query.filter(LoginEvent.result == "ok", LoginEvent.created_at >= day_ago).count(),
        "failed": LoginEvent.query.filter(LoginEvent.result.in_(security.FAILED_RESULTS), LoginEvent.created_at >= day_ago).count(),
        "lockouts": SecurityEvent.query.filter(SecurityEvent.kind == "lockout", SecurityEvent.created_at >= day_ago).count(),
        "new_devices": LoginEvent.query.filter(LoginEvent.new_device.is_(True), LoginEvent.created_at >= day_ago).count(),
        "open_suspicious": SecurityEvent.query.filter(SecurityEvent.kind == "suspicious", SecurityEvent.reviewed_at.is_(None)).count(),
    }

    active = {key: value for key, value in filters.items() if value}
    return render_template(
        "admin/security.html",
        view=view,
        rows=pagination.items,
        pagination=pagination,
        filters=filters,
        params=dict(active, view=view),
        has_filters=bool(active),
        summary=summary,
        device_types=DEVICE_TYPES,
        event_kinds=security.EVENT_KINDS,
        result_labels=security.RESULT_LABELS,
        shown_ip=security.shown_ip,
        ip_days=security.IP_RETENTION.days,
        log_days=security.LOG_RETENTION.days
    )


@app.route("/admin/security/events/<int:event_id>/review", methods=["POST"])
def admin_security_review(event_id):
    admin, denied = admin_or_redirect()
    if denied:
        return denied

    event = SecurityEvent.query.get_or_404(event_id)
    event.reviewed_at = datetime.utcnow()
    event.reviewed_by_id = admin.id
    db.session.commit()
    flash("Marked as reviewed.")
    return redirect(request.referrer or url_for("admin_security", view="events"))


@app.route("/admin/users/<int:user_id>/unlock", methods=["POST"])
def admin_user_unlock(user_id):
    admin, denied = admin_or_redirect()
    if denied:
        return denied

    user = User.query.get_or_404(user_id)
    security.add_event("unlocked", user=user, email=user.email.lower(), request=request,
                       detail=f"Lockout cleared by {admin.name}")
    accounts.log_event(user, "unlocked", "Login lockout cleared", admin)
    db.session.commit()
    flash(f"{user.name} can try logging in again.")
    return redirect(url_for("admin_user_detail", user_id=user.id))


@app.route("/admin/analytics")
def admin_analytics():
    """Analytics now lives on the Overview; keep old links working."""
    return redirect(url_for("admin_dashboard", **request.args))


SETTINGS_TABS = ["profile", "notifications", "security", "privacy", "artist"]

@app.route("/settings")
def settings():
    if "user_id" not in session:
        return redirect(url_for("login"))

    user = db.session.get(User, session["user_id"])

    if not user:
        session.clear()
        return redirect(url_for("login"))

    # Get this user's notification preferences
    notification_preferences = NotificationPreference.query.filter_by(
        user_id=user.id
    ).first()

    # Create default preferences if they don't exist
    if not notification_preferences:
        notification_preferences = NotificationPreference(
            user_id=user.id
        )
        db.session.add(notification_preferences)
        db.session.commit()

    # Open the tab the user was on before saving
    active_tab = request.args.get("tab", "profile")
    if active_tab not in SETTINGS_TABS:
        active_tab = "profile"

    return render_template(
        "settings.html",
        user=user,
        notification_preferences=notification_preferences,
        privacy_preferences=user.privacy_preferences,
        active_tab=active_tab,
        min_password_length=MIN_PASSWORD_LENGTH,
        is_admin_email=user.email.lower() == ADMIN_EMAIL.lower()
    )

@app.route("/settings/notifications", methods=["POST"])
def save_notification_preferences():
    if "user_id" not in session:
        return redirect(url_for("login"))

    user = db.session.get(User, session["user_id"])

    if not user:
        session.clear()
        return redirect(url_for("login"))

    preferences = NotificationPreference.query.filter_by(
        user_id=user.id
    ).first()

    if not preferences:
        preferences = NotificationPreference(user_id=user.id)
        db.session.add(preferences)

    preferences.new_followers = "new_followers" in request.form
    preferences.sticker_likes = "sticker_likes" in request.form
    preferences.order_updates = "order_updates" in request.form
    preferences.followed_artist_updates = "followed_artist_updates" in request.form
    preferences.stickernest_announcements = "stickernest_announcements" in request.form

    db.session.commit()

    flash("Notification preferences saved successfully!")

    return redirect(url_for("settings", tab="notifications"))

@app.route("/settings/password", methods=["POST"])
def change_password():
    if "user_id" not in session:
        return redirect(url_for("login"))

    user = db.session.get(User, session["user_id"])

    if not user:
        session.clear()
        return redirect(url_for("login"))

    current_password = request.form.get("current_password", "")
    new_password = request.form.get("new_password", "")
    confirm_password = request.form.get("confirm_password", "")

    if not check_password_hash(user.password_hash, current_password):
        flash("Your current password is incorrect.")
    elif len(new_password) < MIN_PASSWORD_LENGTH:
        flash(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")
    elif new_password != confirm_password:
        flash("New passwords do not match.")
    elif check_password_hash(user.password_hash, new_password):
        flash("Your new password must be different from the current one.")
    else:
        user.password_hash = generate_password_hash(new_password)
        accounts.log_event(user, "password_changed", actor=user)
        db.session.commit()
        flash("Password updated successfully!")

    return redirect(url_for("settings", tab="security"))

@app.route("/settings/email", methods=["POST"])
def change_email():
    if "user_id" not in session:
        return redirect(url_for("login"))

    user = db.session.get(User, session["user_id"])

    if not user:
        session.clear()
        return redirect(url_for("login"))

    new_email = request.form.get("email", "").strip().lower()
    current_password = request.form.get("current_password", "")

    # Admin rights are tied to ADMIN_EMAIL at login, so that address can't
    # be moved away from or claimed through this form.
    if user.email.lower() == ADMIN_EMAIL.lower():
        flash("The administrator email can't be changed here.")
    elif not check_password_hash(user.password_hash, current_password):
        flash("Your current password is incorrect.")
    elif not new_email or "@" not in new_email:
        flash("Please enter a valid email address.")
    elif new_email == user.email.lower():
        flash("That's already your email address.")
    elif new_email == ADMIN_EMAIL.lower() or find_user_by_email(new_email):
        flash("Email already exists.")
    else:
        accounts.log_event(user, "email_changed", f"From {user.email} to {new_email}", actor=user)
        user.email = new_email
        # The new address needs verifying; the old verification no longer matches
        security.send_verification(user, request, lambda raw: url_for("verify_email", token=raw, _external=True))
        db.session.commit()
        flash("Email updated. We've sent a link to verify the new address.")

    return redirect(url_for("settings", tab="security"))

@app.route("/settings/privacy", methods=["POST"])
def save_privacy_preferences():
    if "user_id" not in session:
        return redirect(url_for("login"))

    user = db.session.get(User, session["user_id"])

    if not user:
        session.clear()
        return redirect(url_for("login"))

    preferences = user.privacy_preferences

    if not preferences:
        preferences = PrivacyPreference(user_id=user.id)
        db.session.add(preferences)

    preferences.show_location = "show_location" in request.form

    db.session.commit()

    flash("Privacy settings saved successfully!")

    return redirect(url_for("settings", tab="privacy"))

@app.route("/settings/export")
def export_account_data():
    if "user_id" not in session:
        return redirect(url_for("login"))

    user = db.session.get(User, session["user_id"])

    if not user:
        session.clear()
        return redirect(url_for("login"))

    notifications = user.notification_preferences
    privacy = user.privacy_preferences

    data = {
        "account": {
            "name": user.name,
            "email": user.email,
            "role": user.role,
            "bio": user.bio,
            "location": user.location,
        },
        "wishlist": [
            {"sticker_id": item.sticker_id, "sticker": item.sticker.name}
            for item in user.wishlist_items
        ],
        "purchases": [
            {
                "sticker_id": purchase.sticker_id,
                "sticker": purchase.sticker.name,
                "price": purchase.sticker.price,
                "status": purchase.status,
                "date": purchase.purchase_date.isoformat(),
            }
            for purchase in user.purchases
        ],
        "following": [
            {"artist_id": follow.artist_id, "artist": follow.artist.display_name}
            for follow in user.follows
        ],
        "notification_preferences": {
            "new_followers": notifications.new_followers,
            "sticker_likes": notifications.sticker_likes,
            "order_updates": notifications.order_updates,
            "followed_artist_updates": notifications.followed_artist_updates,
            "stickernest_announcements": notifications.stickernest_announcements,
        } if notifications else None,
        "privacy_preferences": {
            "show_location": privacy.show_location if privacy else True,
        },
    }

    response = jsonify(data)
    response.headers["Content-Disposition"] = (
        "attachment; filename=stickernest-account-data.json"
    )
    return response

@app.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()[:120]
        user = find_user_by_email(email) if email else None

        # Same answer whether or not the account exists, so this page can't
        # be used to find out who has an account
        if user and not accounts.is_blocked(user):
            recent = SecurityEvent.query.filter(
                SecurityEvent.user_id == user.id, SecurityEvent.kind == "password_reset_requested",
                SecurityEvent.created_at >= datetime.utcnow() - timedelta(hours=1)
            ).count()
            if recent < security.RESET_REQUESTS_PER_HOUR:
                raw = security.create_token(user, "reset")
                link = url_for("reset_password", token=raw, _external=True)
                security.send_mail(
                    user.email, "Reset your StickerNest password",
                    f"Hi {user.name},\n\nSomeone (hopefully you) asked to reset your StickerNest password. "
                    f"Choose a new one here:\n{link}\n\nThe link works for one hour and only once. "
                    f"If you didn't ask for this, ignore this email; your password stays the same.",
                    link=link)
                security.add_event("password_reset_requested", user=user, request=request)
            else:
                security.add_event("password_reset_requested", user=user, request=request, severity="warning",
                                   detail=f"Ignored: more than {security.RESET_REQUESTS_PER_HOUR} requests in an hour")
            db.session.commit()

        flash("If that email has an account, we've sent a link to reset the password. Check your inbox.")
        return redirect(url_for("login"))

    return render_template("forgot_password.html")


@app.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token):
    record = security.find_token(token, "reset")
    if not record:
        flash("That reset link has expired or was already used. Ask for a new one.")
        return redirect(url_for("forgot_password"))

    if request.method == "POST":
        password = request.form.get("password", "")
        if len(password) < MIN_PASSWORD_LENGTH:
            flash(f"Password must be at least {MIN_PASSWORD_LENGTH} characters.")
        elif password != request.form.get("confirm_password", ""):
            flash("Passwords do not match.")
        else:
            user = record.user
            user.password_hash = generate_password_hash(password)
            now = datetime.utcnow()
            # Every outstanding reset link for this user stops working
            AuthToken.query.filter_by(user_id=user.id, purpose="reset", used_at=None).update(
                {"used_at": now}, synchronize_session=False)
            security.add_event("password_reset_completed", user=user, request=request)
            accounts.log_event(user, "password_changed", "Through a password reset link", actor=user)
            # The emailed link proves they can read that inbox
            if not user.email_verified:
                security.mark_verified(user, user.email)
            db.session.commit()
            flash("Password changed. You can log in with your new password.")
            return redirect(url_for("login"))

    return render_template("reset_password.html", token=token)


@app.route("/verify-email/<token>")
def verify_email(token):
    record = security.find_token(token, "verify")
    if not record or record.email.lower() != record.user.email.lower():
        flash("That verification link has expired or is for an old email address.")
        return redirect(url_for("profile") if session.get("user_id") else url_for("login"))

    record.used_at = datetime.utcnow()
    security.mark_verified(record.user, record.email)
    security.add_event("email_verified", user=record.user, request=request, detail=record.email)
    db.session.commit()
    flash("Thanks! Your email is verified.")
    return redirect(url_for("profile") if session.get("user_id") else url_for("login"))


@app.route("/verify-email/resend", methods=["POST"])
def resend_verification():
    if "user_id" not in session:
        return redirect(url_for("login"))
    user = db.session.get(User, session["user_id"])

    if user.email_verified:
        flash("Your email is already verified.")
    elif SecurityEvent.query.filter(
        SecurityEvent.user_id == user.id, SecurityEvent.kind == "email_verification_sent",
        SecurityEvent.created_at >= datetime.utcnow() - timedelta(minutes=10)
    ).first():
        flash("We sent a link a few minutes ago. Check your inbox (and spam) before asking again.")
    else:
        security.send_verification(user, request, lambda raw: url_for("verify_email", token=raw, _external=True))
        db.session.commit()
        flash(f"Verification link sent to {user.email}.")
    return redirect(url_for("profile"))


@app.route("/logout")
def logout():
    if session.get("user_id"):
        security.record_logout(session["user_id"], "signed_out", request)
        db.session.commit()
    session.clear()          # Remove all session data
    flash("Logged out successfully!")
    return redirect(url_for("home"))

if __name__ == "__main__":
   
    # Debug mode lets anyone with access run code on the server: only with FLASK_DEBUG=1
    debug = os.environ.get("FLASK_DEBUG") == "1"
    if os.environ.get("WERKZEUG_RUN_MAIN") == "true" or not debug:
        payment_ops.start_background_jobs(app)
    app.run(debug=debug)
