from flask_sqlalchemy import SQLAlchemy
from sqlalchemy.dialects.mysql import MEDIUMTEXT
from datetime import datetime

db = SQLAlchemy()


class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)

    name = db.Column(db.String(120), nullable=False)

    email = db.Column(db.String(120), unique=True, nullable=False)

    password_hash = db.Column(db.String(255), nullable=False)

    role = db.Column(db.String(20), default="customer")

    artist_status = db.Column(
        db.String(20),
        default="none"
    )

    profile_image = db.Column(db.String(255), nullable=True)

    bio = db.Column(db.String(255), nullable=True)

    location = db.Column(db.String(100), nullable=True)

    artist = db.relationship(
        "Artist",
        backref="user",
        uselist=False
    )

    @property
    def email_verified(self):
        verification = self.email_verification
        return bool(verification and verification.email.lower() == (self.email or "").lower())


class Artist(db.Model):
    id = db.Column(db.Integer, primary_key=True)

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("user.id"),
        nullable=True
    )

    name = db.Column(db.String(100), nullable=False)

    handle = db.Column(db.String(100))

    bio = db.Column(db.String(300))

    avatar = db.Column(db.String(200))

    stickers = db.relationship(
        "Sticker",
        backref="artist",
        lazy=True
    )

    # Artists with an account show their live user profile, so edits on
    # the profile page appear on the public artist page too.
    @property
    def display_name(self):
        return self.user.name if self.user else self.name

    @property
    def live_sticker_count(self):
        return sum(1 for sticker in self.stickers if sticker.is_live)

    @property
    def account(self):
        """The ArtistAccount (application, suspension, commission), if any.
        Artists from before applications existed have none."""
        return self.user.artist_account if self.user else None

    @property
    def is_suspended(self):
        """Out of the shop: artist account suspended, or the user's whole
        login account blocked."""
        if self.account and self.account.suspended:
            return True
        state = self.user.account_state if self.user else None
        return bool(state and state.blocked)

    @property
    def display_bio(self):
        return (self.user.bio if self.user else None) or self.bio

    @property
    def profile_image(self):
        return self.user.profile_image if self.user else None

    @property
    def cover_image(self):
        cover = self.user.profile_cover if self.user else None
        return cover.image if cover else None

    @property
    def cover(self):
        """The banner to draw: own cover or the default, with its framing."""
        return cover_view(self.user)

    @property
    def location(self):
        if not self.user:
            return None
        privacy = self.user.privacy_preferences
        if privacy and not privacy.show_location:
            return None
        return self.user.location


class Category(db.Model):
    id = db.Column(db.Integer, primary_key=True)

    name = db.Column(
        db.String(50),
        unique=True,
        nullable=False
    )

    icon = db.Column(db.String(50))

    stickers = db.relationship(
        "Sticker",
        backref="category",
        lazy=True
    )

class Sticker(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text, nullable=True)
    price = db.Column(db.Float, nullable=False)
    image = db.Column(db.String(200), nullable=False)
    rating = db.Column(db.Float, default=0.0)
    review_count = db.Column(db.Integer, default=0)
    artist_id = db.Column(db.Integer, db.ForeignKey("artist.id"), nullable=False)
    category_id = db.Column(db.Integer, db.ForeignKey("category.id"), nullable=False)

    # Stickers from before admin review existed have no review row and
    # count as approved.
    @property
    def status(self):
        return self.review.status if self.review else "approved"

    # Admin publishing state. Stickers without a listing row predate the
    # product manager and count as published.
    @property
    def publish_status(self):
        return self.listing.publish_status if self.listing else "published"

    @property
    def is_live(self):
        """In the shop: approved by an admin, published, and the artist's
        account isn't suspended."""
        return (
            self.status == "approved"
            and self.publish_status == "published"
            and not self.artist.is_suspended
        )

    @property
    def admin_state(self):
        """One status for the admin table: the review decides until the
        sticker is approved, then the publishing state does."""
        return self.status if self.status != "approved" else self.publish_status

    @property
    def is_featured(self):
        return bool(self.listing and self.listing.featured)

    @property
    def stock(self):
        """Units left, or None when stock isn't tracked (digital products
        and older listings)."""
        if not self.listing or self.listing.product_type == "digital":
            return None
        return self.listing.stock

    @property
    def in_stock(self):
        return self.stock is None or self.stock > 0


# Extra details live in their own tables so the existing `sticker` table
# doesn't need altering; db.create_all() adds these on startup.

class StickerPhoto(db.Model):
    """Extra photos of a sticker from other angles (up to 4)."""

    id = db.Column(db.Integer, primary_key=True)

    sticker_id = db.Column(
        db.Integer,
        db.ForeignKey("sticker.id"),
        nullable=False,
        index=True
    )

    filename = db.Column(db.String(255), nullable=False)

    position = db.Column(db.Integer, nullable=False, default=0)

    sticker = db.relationship(
        "Sticker",
        backref=db.backref(
            "photos",
            order_by="StickerPhoto.position",
            cascade="all, delete-orphan"
        )
    )


class StickerListing(db.Model):
    """Shop listing settings managed by admins: publishing, stock, sizes,
    tags and so on. One row per sticker, created the first time an admin
    saves the product or an artist submits a new one."""

    PUBLISH_STATUSES = ("draft", "published", "archived")
    PRODUCT_TYPES = ("physical", "digital", "custom")
    SIZES = ("A3", "A4", "A5", "A6", "Small", "Medium", "Large")

    sticker_id = db.Column(
        db.Integer,
        db.ForeignKey("sticker.id"),
        primary_key=True
    )

    slug = db.Column(db.String(120), unique=True, nullable=True)

    subcategory = db.Column(db.String(60), nullable=True)

    # Shown struck through next to the selling price when higher
    original_price = db.Column(db.Float, nullable=True)

    product_type = db.Column(db.String(20), nullable=False, default="physical")

    # None = not tracked (always available)
    stock = db.Column(db.Integer, nullable=True)

    # Comma separated, e.g. "A4,A5"
    sizes = db.Column(db.String(120), nullable=True)

    # Comma separated, lower case
    tags = db.Column(db.String(255), nullable=True)

    featured = db.Column(db.Boolean, nullable=False, default=False, index=True)

    publish_status = db.Column(db.String(20), nullable=False, default="published", index=True)

    updated_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        onupdate=datetime.utcnow
    )

    sticker = db.relationship(
        "Sticker",
        backref=db.backref(
            "listing",
            uselist=False,
            cascade="all, delete-orphan"
        )
    )

    @property
    def size_list(self):
        return [size for size in (self.sizes or "").split(",") if size]

    @property
    def tag_list(self):
        return [tag for tag in (self.tags or "").split(",") if tag]


class StickerSpec(db.Model):
    """Optional product details shown under "About this product"."""

    sticker_id = db.Column(
        db.Integer,
        db.ForeignKey("sticker.id"),
        primary_key=True
    )

    material = db.Column(db.String(120), nullable=True)

    dimensions = db.Column(db.String(60), nullable=True)

    finish = db.Column(db.String(60), nullable=True)

    sticker = db.relationship(
        "Sticker",
        backref=db.backref(
            "spec",
            uselist=False,
            cascade="all, delete-orphan"
        )
    )


class Follow(db.Model):
    """A user following an artist."""

    id = db.Column(db.Integer, primary_key=True)

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("user.id"),
        nullable=False,
        index=True
    )

    artist_id = db.Column(
        db.Integer,
        db.ForeignKey("artist.id"),
        nullable=False,
        index=True
    )

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        nullable=False
    )

    __table_args__ = (
        db.UniqueConstraint(
            "user_id",
            "artist_id",
            name="unique_user_follow_artist"
        ),
    )

    user = db.relationship("User", backref="follows")
    artist = db.relationship("Artist", backref="followers")


class Wishlist(db.Model):
    id = db.Column(db.Integer, primary_key=True)

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("user.id"),
        nullable=False
    )

    sticker_id = db.Column(
        db.Integer,
        db.ForeignKey("sticker.id"),
        nullable=False
    )

    __table_args__ = (
        db.UniqueConstraint(
            "user_id",
            "sticker_id",
            name="unique_user_wishlist_sticker"
        ),
    )

    user = db.relationship("User", backref="wishlist_items")
    sticker = db.relationship("Sticker")


class Purchase(db.Model):
    id = db.Column(db.Integer, primary_key=True)

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("user.id"),
        nullable=False
    )

    sticker_id = db.Column(
        db.Integer,
        db.ForeignKey("sticker.id"),
        nullable=False
    )

    purchase_date = db.Column(
        db.DateTime,
        default=db.func.current_timestamp(),
        nullable=False
    )

    status = db.Column(
        db.String(20),
        default="completed",
        nullable=False
    )

    user = db.relationship("User", backref="purchases")
    sticker = db.relationship("Sticker")


class Design(db.Model):
    """A sticker sheet saved from the React print studio."""

    id = db.Column(db.Integer, primary_key=True)

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("user.id"),
        nullable=False,
        index=True
    )

    title = db.Column(db.String(120), nullable=False)

    # Sheet layout as JSON. Images are stored as upload URLs, not inline.
    data = db.Column(
        db.Text().with_variant(MEDIUMTEXT(), "mysql"),
        nullable=False
    )

    thumbnail = db.Column(db.String(255), nullable=True)

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        nullable=False
    )

    updated_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
        nullable=False
    )

    user = db.relationship("User", backref="designs")

    def _sheet(self):
        try:
            import json
            return (json.loads(self.data) or {}).get("sheet") or {}
        except (TypeError, ValueError):
            return {}

    @property
    def paper_size(self):
        """The sheet's paper size as saved from the Studio: A4 / A5 / A6 or Custom."""
        return self._sheet().get("size") or "A5"

    @property
    def orientation(self):
        return self._sheet().get("orientation") or "portrait"

    # Standard sheets, smallest first: (name, short side mm, long side mm)
    PRINT_SHEETS = (("A6", 105, 148), ("A5", 148, 210), ("A4", 210, 297))

    @property
    def custom_size_mm(self):
        """(width, height) in mm for a Custom sheet, else None. Same limits
        as the Studio: 50-297 mm a side."""
        if self.paper_size != "Custom":
            return None
        sheet = self._sheet()
        try:
            w = round(min(297, max(50, float(sheet.get("customWidthMm") or 120))))
            h = round(min(297, max(50, float(sheet.get("customHeightMm") or 170))))
        except (TypeError, ValueError):
            return None
        return w, h

    @property
    def print_size(self):
        """The standard sheet it's printed on, which sets the price: the
        size itself, or for a Custom sheet the smallest one it fits on.
        None if it can't be printed (bigger than A4)."""
        size = self.paper_size
        if size in ("A4", "A5", "A6"):
            return size
        dims = self.custom_size_mm
        if not dims:
            return None
        short, long = sorted(dims)
        for name, max_short, max_long in self.PRINT_SHEETS:
            if short <= max_short and long <= max_long:
                return name
        return None

    @property
    def size_label(self):
        """e.g. "A5" or "Custom 120 × 170 mm"."""
        dims = self.custom_size_mm
        if dims:
            w, h = dims if self.orientation != "landscape" else dims[::-1]
            return f"Custom {w} × {h} mm"
        return self.paper_size


class SheetPrice(db.Model):
    """Price for printing one sticker sheet of a paper size. Admins change
    these under Admin › Sheet Prices."""

    __tablename__ = "sheet_price"

    size = db.Column(db.String(4), primary_key=True)  # "A4", "A5", "A6"
    price_paisa = db.Column(db.Integer, nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
    updated_by = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)

    @property
    def price(self):
        return self.price_paisa / 100


class OrderSheet(db.Model):
    """A printed sheet in an order: a copy of the Studio design as it was
    when ordered, so the print stays the same if the design is later
    edited or deleted. The order line holds the name and price."""

    __tablename__ = "order_sheet"

    order_item_id = db.Column(
        db.Integer,
        db.ForeignKey("order_item.id", ondelete="CASCADE"),
        primary_key=True
    )

    # The design it came from (it may have been deleted since)
    design_id = db.Column(db.Integer, nullable=True)

    paper_size = db.Column(db.String(4), nullable=False)
    orientation = db.Column(db.String(10), nullable=False, default="portrait")

    data = db.Column(
        db.Text().with_variant(MEDIUMTEXT(), "mysql"),
        nullable=False
    )

    item = db.relationship(
        "OrderItem",
        backref=db.backref("sheet", uselist=False, cascade="all, delete-orphan")
    )


class StudioFolder(db.Model):
    """A folder in a user's Studio image library."""

    id = db.Column(db.Integer, primary_key=True)

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("user.id"),
        nullable=False,
        index=True
    )

    name = db.Column(db.String(60), nullable=False)

    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)


class StudioImage(db.Model):
    """An image kept in a user's Studio library, ready to add to sheets.
    Images with no folder show under "Unfiled"."""

    id = db.Column(db.Integer, primary_key=True)

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("user.id"),
        nullable=False,
        index=True
    )

    folder_id = db.Column(
        db.Integer,
        db.ForeignKey("studio_folder.id"),
        nullable=True,
        index=True
    )

    # Path under static/uploads/, e.g. "studio/<uuid>.png"
    path = db.Column(db.String(255), nullable=False)

    name = db.Column(db.String(120), nullable=False)

    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)


class NotificationPreference(db.Model):
    id = db.Column(db.Integer, primary_key=True)

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("user.id"),
        unique=True,
        nullable=False
    )

    new_followers = db.Column(db.Boolean, default=True, nullable=False)
    sticker_likes = db.Column(db.Boolean, default=True, nullable=False)
    order_updates = db.Column(db.Boolean, default=True, nullable=False)
    followed_artist_updates = db.Column(db.Boolean, default=True, nullable=False)
    stickernest_announcements = db.Column(db.Boolean, default=True, nullable=False)

    user = db.relationship(
        "User",
        backref=db.backref("notification_preferences", uselist=False)
    )


class PrivacyPreference(db.Model):
    """What a user shows on their public artist page. Its own table so the
    existing `user` table doesn't need altering."""

    id = db.Column(db.Integer, primary_key=True)

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("user.id"),
        unique=True,
        nullable=False
    )

    show_location = db.Column(db.Boolean, default=True, nullable=False)

    user = db.relationship(
        "User",
        backref=db.backref("privacy_preferences", uselist=False)
    )


class ProfileCover(db.Model):
    """The banner image on an artist's public page. Its own table so the
    existing `user` table doesn't need altering."""

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("user.id"),
        primary_key=True
    )

    # Path under static/uploads/, e.g. "covers/<uuid>.jpg"
    image = db.Column(db.String(255), nullable=False)

    updated_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        onupdate=datetime.utcnow,
        nullable=False
    )

    user = db.relationship(
        "User",
        backref=db.backref("profile_cover", uselist=False)
    )


# The picture shown when a profile has no cover of its own (2172 x 724, 3:1),
# and the point kept in view: left of centre so phones still show the whole
# "stickers make life cuter" line, a third down so wide screens do too.
DEFAULT_COVER = "images/covers/stickernest-default-v2-{width}.webp"
DEFAULT_COVER_WIDTHS = (768, 1280, 2172)
DEFAULT_COVER_FRAMING = (35.0, 33.0, 1.0)

# How far the cover can be zoomed in when framing it.
COVER_ZOOM_RANGE = (1.0, 2.5)


class CoverFraming(db.Model):
    """How the owner framed their cover: which point of the picture stays
    in view (x / y, 0-100 %) and how far it's zoomed in. Applies to their
    own cover, or to the default picture if they have none. Its own table
    so profile_cover doesn't need altering."""

    __tablename__ = "cover_framing"

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("user.id"),
        primary_key=True
    )
    pos_x = db.Column(db.Float, nullable=False, default=50.0)
    pos_y = db.Column(db.Float, nullable=False, default=50.0)
    zoom = db.Column(db.Float, nullable=False, default=1.0)

    user = db.relationship(
        "User",
        backref=db.backref("cover_framing", uselist=False, cascade="all, delete-orphan")
    )


def cover_view(user):
    """Everything a page needs to draw a user's cover banner:
    {image (path under static/), sources [(path, width)] for srcset or None,
    is_default, x, y, zoom, default_x, default_y, default_zoom}."""
    cover = user.profile_cover if user else None
    framing = user.cover_framing if user else None
    if cover:
        view = {"image": "uploads/" + cover.image, "sources": None, "is_default": False,
                "x": 50.0, "y": 50.0, "zoom": 1.0}
    else:
        x, y, zoom = DEFAULT_COVER_FRAMING
        view = {"image": DEFAULT_COVER.format(width=DEFAULT_COVER_WIDTHS[1]),
                "sources": [(DEFAULT_COVER.format(width=w), w) for w in DEFAULT_COVER_WIDTHS],
                "is_default": True, "x": x, "y": y, "zoom": zoom}
    # What "Reset" goes back to
    view.update(default_x=view["x"], default_y=view["y"], default_zoom=view["zoom"])
    if framing:
        view.update(x=framing.pos_x, y=framing.pos_y, zoom=framing.zoom)
    return view


class StickerReview(db.Model):
    """Admin approval for a sticker. Artists suggest a price; the admin
    approves it (setting the final price) or rejects it with a note."""

    sticker_id = db.Column(
        db.Integer,
        db.ForeignKey("sticker.id"),
        primary_key=True
    )

    # pending, approved or rejected
    status = db.Column(db.String(20), default="pending", nullable=False, index=True)

    proposed_price = db.Column(db.Float, nullable=False)

    admin_note = db.Column(db.String(300), nullable=True)

    submitted_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        nullable=False
    )

    reviewed_at = db.Column(db.DateTime, nullable=True)

    sticker = db.relationship(
        "Sticker",
        backref=db.backref(
            "review",
            uselist=False,
            cascade="all, delete-orphan"
        )
    )


class CartItem(db.Model):
    """A sticker in a signed-in user's cart. Prices are read from the
    sticker at checkout, never stored here."""

    id = db.Column(db.Integer, primary_key=True)

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("user.id"),
        nullable=False,
        index=True
    )

    sticker_id = db.Column(
        db.Integer,
        db.ForeignKey("sticker.id", ondelete="CASCADE"),
        nullable=False
    )

    quantity = db.Column(db.Integer, default=1, nullable=False)

    added_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        nullable=False
    )

    __table_args__ = (
        db.UniqueConstraint(
            "user_id",
            "sticker_id",
            name="unique_user_cart_sticker"
        ),
    )

    user = db.relationship("User", backref="cart_items")
    sticker = db.relationship("Sticker")


class Order(db.Model):
    """One checkout attempt. Amounts are whole paisa (Rs. 1 = 100 paisa) so
    totals add up exactly and match what Khalti expects."""

    id = db.Column(db.Integer, primary_key=True)

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("user.id"),
        nullable=False,
        index=True
    )

    # The PAYMENT status: pending (unpaid), paid, failed or refunded.
    # Where the order is in fulfilment is separate: see OrderFulfilment.
    status = db.Column(db.String(20), default="pending", nullable=False, index=True)

    # khalti, esewa or cod (cash on delivery)
    payment_method = db.Column(db.String(20), nullable=False)

    total_paisa = db.Column(db.Integer, nullable=False)

    # Khalti pidx or eSewa transaction_uuid: how we find the order when
    # the provider sends the customer back.
    payment_reference = db.Column(db.String(100), unique=True, nullable=True)

    # Provider's own transaction id, once paid
    transaction_id = db.Column(db.String(100), nullable=True)

    failure_reason = db.Column(db.String(255), nullable=True)

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        nullable=False
    )

    paid_at = db.Column(db.DateTime, nullable=True)

    user = db.relationship("User", backref="orders")

    items = db.relationship(
        "OrderItem",
        backref="order",
        cascade="all, delete-orphan"
    )

    @property
    def total(self):
        return self.total_paisa / 100

    @property
    def item_count(self):
        return sum(item.quantity for item in self.items)

    METHOD_LABELS = {"khalti": "Khalti", "esewa": "eSewa", "cod": "Cash on Delivery"}

    @property
    def method_label(self):
        return self.METHOD_LABELS.get(self.payment_method, self.payment_method)

    @property
    def is_cod(self):
        """Cash on delivery: no online payment; an admin records the cash."""
        return self.payment_method == "cod"

    # Payment status names; "pending" is shown as unpaid
    PAYMENT_LABELS = {"pending": "Unpaid", "paid": "Paid", "failed": "Failed", "refunded": "Refunded"}
    FULFILMENT_LABELS = {"pending": "Pending", "processing": "Processing", "shipped": "Shipped",
                         "delivered": "Delivered", "cancelled": "Cancelled"}

    @property
    def payment_status(self):
        return "unpaid" if self.status == "pending" else self.status

    @property
    def fulfilment_status(self):
        """Where the order is. Orders from before fulfilment tracking have
        no row and follow their payment: paid -> processing, failed or
        refunded -> cancelled, otherwise pending."""
        if self.fulfilment:
            return self.fulfilment.status
        return {"paid": "processing", "failed": "cancelled", "refunded": "cancelled"}.get(self.status, "pending")

    @property
    def needs_shipping(self):
        """False only when every line is a digital product."""
        for item in self.items:
            listing = item.sticker.listing if item.sticker else None
            if not listing or listing.product_type != "digital":
                return True
        return False


class OrderItem(db.Model):
    """A sticker line in an order, with its name and price copied at
    checkout so history stays correct if the sticker changes later."""

    id = db.Column(db.Integer, primary_key=True)

    order_id = db.Column(
        db.Integer,
        db.ForeignKey("order.id"),
        nullable=False,
        index=True
    )

    sticker_id = db.Column(
        db.Integer,
        db.ForeignKey("sticker.id", ondelete="SET NULL"),
        nullable=True
    )

    sticker_name = db.Column(db.String(100), nullable=False)

    sticker_image = db.Column(db.String(200), nullable=True)

    unit_price_paisa = db.Column(db.Integer, nullable=False)

    quantity = db.Column(db.Integer, nullable=False)

    sticker = db.relationship("Sticker")

    @property
    def unit_price(self):
        return self.unit_price_paisa / 100

    @property
    def line_total(self):
        return self.unit_price_paisa * self.quantity / 100


class PaymentCheck(db.Model):
    """One time we asked Khalti / eSewa for an order's status. Kept as an
    audit trail so admins can reconcile orders against the provider."""

    id = db.Column(db.Integer, primary_key=True)

    order_id = db.Column(
        db.Integer,
        db.ForeignKey("order.id"),
        nullable=False,
        index=True
    )

    # return (provider redirect), customer ("check status") or admin
    source = db.Column(db.String(20), nullable=False)

    admin_id = db.Column(
        db.Integer,
        db.ForeignKey("user.id"),
        nullable=True
    )

    # What the provider said, e.g. "Completed", "COMPLETE", "Error"
    provider_status = db.Column(db.String(40), nullable=False)

    # The order's status after the check
    order_status = db.Column(db.String(20), nullable=False)

    note = db.Column(db.String(255), nullable=True)

    checked_at = db.Column(
        db.DateTime,
        default=datetime.utcnow,
        nullable=False
    )

    admin = db.relationship("User")

    order = db.relationship(
        "Order",
        backref=db.backref(
            "checks",
            order_by="PaymentCheck.id.desc()",
            cascade="all, delete-orphan"
        )
    )


class ArtistAccount(db.Model):
    """A user's artist application and, once approved, their seller
    account: suspension and commission. Artists approved before
    applications existed have no row and count as approved and active."""

    STATUSES = ("pending", "approved", "rejected")

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("user.id"),
        primary_key=True
    )

    status = db.Column(db.String(20), nullable=False, default="pending", index=True)

    # Set when the user applies; empty for artists approved before applications
    applied_at = db.Column(db.DateTime, nullable=True)

    application_note = db.Column(db.String(1000), nullable=True)

    portfolio_url = db.Column(db.String(255), nullable=True)

    reviewed_at = db.Column(db.DateTime, nullable=True)

    reviewed_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)

    rejection_reason = db.Column(db.String(500), nullable=True)

    # When the application was approved: the artist's joined date
    approved_at = db.Column(db.DateTime, nullable=True)

    suspended = db.Column(db.Boolean, nullable=False, default=False, index=True)

    suspended_at = db.Column(db.DateTime, nullable=True)

    suspension_reason = db.Column(db.String(500), nullable=True)

    # Platform's cut of each sale for this artist; None = the default
    commission_percent = db.Column(db.Float, nullable=True)

    user = db.relationship(
        "User",
        foreign_keys=[user_id],
        backref=db.backref("artist_account", uselist=False, cascade="all, delete-orphan")
    )

    reviewed_by = db.relationship("User", foreign_keys=[reviewed_by_id])


class SaleSplit(db.Model):
    """How one paid order line was shared between the artist and the
    platform, fixed when the payment was confirmed so later commission
    changes don't rewrite past earnings."""

    order_item_id = db.Column(
        db.Integer,
        db.ForeignKey("order_item.id"),
        primary_key=True
    )

    # Kept here too so earnings stay with the artist if the sticker is deleted
    artist_id = db.Column(db.Integer, db.ForeignKey("artist.id"), nullable=True, index=True)

    gross_paisa = db.Column(db.Integer, nullable=False)

    commission_percent = db.Column(db.Float, nullable=False)

    platform_paisa = db.Column(db.Integer, nullable=False)

    artist_paisa = db.Column(db.Integer, nullable=False)

    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    order_item = db.relationship(
        "OrderItem",
        backref=db.backref("split", uselist=False, cascade="all, delete-orphan")
    )


class ProductReview(db.Model):
    """A customer's star rating and comment on a sticker they bought."""

    __table_args__ = (db.UniqueConstraint("sticker_id", "user_id", name="uq_review_sticker_user"),)

    id = db.Column(db.Integer, primary_key=True)

    sticker_id = db.Column(db.Integer, db.ForeignKey("sticker.id"), nullable=False, index=True)

    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)

    rating = db.Column(db.Integer, nullable=False)

    comment = db.Column(db.String(1000), nullable=True)

    # Hidden by an admin: kept, but not shown or counted
    hidden = db.Column(db.Boolean, nullable=False, default=False)

    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    sticker = db.relationship(
        "Sticker",
        backref=db.backref("reviews", cascade="all, delete-orphan", lazy="dynamic")
    )

    user = db.relationship("User")


class UserAccount(db.Model):
    """Account bookkeeping kept outside the user table: when they joined,
    their last login, blocking and deletion. Users from before this
    existed get a row on their next login, with no registration date."""

    user_id = db.Column(
        db.Integer,
        db.ForeignKey("user.id"),
        primary_key=True
    )

    registered_at = db.Column(db.DateTime, nullable=True)

    last_login_at = db.Column(db.DateTime, nullable=True)

    last_login_ip = db.Column(db.String(45), nullable=True)

    blocked = db.Column(db.Boolean, nullable=False, default=False, index=True)

    blocked_at = db.Column(db.DateTime, nullable=True)

    blocked_reason = db.Column(db.String(500), nullable=True)

    blocked_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)

    deletion_requested_at = db.Column(db.DateTime, nullable=True, index=True)

    deletion_reason = db.Column(db.String(500), nullable=True)

    # Set once the account's personal data has been removed
    deleted_at = db.Column(db.DateTime, nullable=True)

    user = db.relationship(
        "User",
        foreign_keys=[user_id],
        backref=db.backref("account_state", uselist=False, cascade="all, delete-orphan")
    )

    blocked_by = db.relationship("User", foreign_keys=[blocked_by_id])

    @property
    def status(self):
        if self.deleted_at:
            return "deleted"
        if self.blocked:
            return "blocked"
        return "active"


class LoginEvent(db.Model):
    """One login attempt: every attempt is a new row, never an update to
    an earlier one. The user table itself stores no login history."""

    __tablename__ = "login_logs"

    RESULTS = ("ok", "wrong_password", "unknown_account", "locked", "blocked")

    id = db.Column(db.Integer, primary_key=True)

    # None when the email didn't match any account
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True, index=True)

    # The email as typed (normalised), so attempts on unknown accounts and
    # renamed accounts still read correctly
    email = db.Column(db.String(120), nullable=True, index=True)

    success = db.Column(db.Boolean, nullable=False)

    result = db.Column(db.String(30), nullable=False, index=True)

    # Full address for a short time, then masked (see security.py)
    ip = db.Column(db.String(45), nullable=True, index=True)

    ip_masked = db.Column(db.Boolean, nullable=False, default=False)

    # Raw User-Agent, dropped together with the full IP
    user_agent = db.Column(db.String(255), nullable=True)

    device_type = db.Column(db.String(20), nullable=True, index=True)

    browser = db.Column(db.String(40), nullable=True)

    os = db.Column(db.String(40), nullable=True)

    # Random reference stored in the session, never the session cookie
    session_ref = db.Column(db.String(32), nullable=True, index=True)

    logout_at = db.Column(db.DateTime, nullable=True)

    # signed_out / blocked
    logout_reason = db.Column(db.String(30), nullable=True)

    new_device = db.Column(db.Boolean, nullable=False, default=False)

    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False, index=True)

    user = db.relationship(
        "User",
        backref=db.backref("login_events", lazy="dynamic", cascade="all, delete-orphan")
    )

    @property
    def device_key(self):
        return f"{self.device_type}|{self.browser}|{self.os}"


class SecurityEvent(db.Model):
    """Security-relevant events other than login attempts: lockouts,
    password resets, new devices, email verification, logouts and
    suspicious activity."""

    __tablename__ = "security_events"

    id = db.Column(db.Integer, primary_key=True)

    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True, index=True)

    email = db.Column(db.String(120), nullable=True)

    kind = db.Column(db.String(40), nullable=False, index=True)

    # info / warning / critical
    severity = db.Column(db.String(10), nullable=False, default="info", index=True)

    detail = db.Column(db.String(500), nullable=True)

    ip = db.Column(db.String(45), nullable=True)

    ip_masked = db.Column(db.Boolean, nullable=False, default=False)

    login_log_id = db.Column(db.Integer, db.ForeignKey("login_logs.id"), nullable=True)

    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False, index=True)

    # Suspicious events stay open until an admin reviews them
    reviewed_at = db.Column(db.DateTime, nullable=True)

    reviewed_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)

    user = db.relationship(
        "User",
        foreign_keys=[user_id],
        backref=db.backref("security_events", lazy="dynamic", cascade="all, delete-orphan")
    )

    reviewed_by = db.relationship("User", foreign_keys=[reviewed_by_id])


class AuthToken(db.Model):
    """A single-use link for password reset or email verification. Only a
    SHA-256 of the token is stored, so the database can't be used to
    reset anyone's password."""

    __tablename__ = "auth_tokens"

    id = db.Column(db.Integer, primary_key=True)

    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)

    # reset / verify
    purpose = db.Column(db.String(10), nullable=False)

    token_hash = db.Column(db.String(64), unique=True, nullable=False)

    # For verify tokens: the address being verified
    email = db.Column(db.String(120), nullable=True)

    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    expires_at = db.Column(db.DateTime, nullable=False)

    used_at = db.Column(db.DateTime, nullable=True)

    user = db.relationship(
        "User",
        backref=db.backref("auth_tokens", lazy="dynamic", cascade="all, delete-orphan")
    )


class EmailVerification(db.Model):
    """The address a user last proved they own. Verified only while it
    matches their current email."""

    __tablename__ = "email_verifications"

    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), primary_key=True)

    email = db.Column(db.String(120), nullable=False)

    verified_at = db.Column(db.DateTime, nullable=False)

    user = db.relationship(
        "User",
        backref=db.backref("email_verification", uselist=False, cascade="all, delete-orphan")
    )


class AccountEvent(db.Model):
    """Something that happened to an account: registered, password
    changed, blocked by an admin, and so on."""

    id = db.Column(db.Integer, primary_key=True)

    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)

    # Who did it: the user themselves, an admin, or None for the system
    actor_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)

    kind = db.Column(db.String(40), nullable=False)

    detail = db.Column(db.String(500), nullable=True)

    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False, index=True)

    user = db.relationship(
        "User",
        foreign_keys=[user_id],
        backref=db.backref("account_events", lazy="dynamic", cascade="all, delete-orphan")
    )

    actor = db.relationship("User", foreign_keys=[actor_id])


class StaffRole(db.Model):
    """Which part of the admin panel a staff account can use (see
    staff.py). The owner account needs no row."""

    __tablename__ = "staff_roles"

    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), primary_key=True)

    # admin / orders / catalog / support
    role = db.Column(db.String(20), nullable=False)

    granted_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)

    granted_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    user = db.relationship("User", foreign_keys=[user_id])

    granted_by = db.relationship("User", foreign_keys=[granted_by_id])


class AdminNote(db.Model):
    """A private note admins keep about a user."""

    id = db.Column(db.Integer, primary_key=True)

    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)

    admin_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)

    body = db.Column(db.String(2000), nullable=False)

    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    user = db.relationship(
        "User",
        foreign_keys=[user_id],
        backref=db.backref("admin_notes", lazy="dynamic", cascade="all, delete-orphan")
    )

    admin = db.relationship("User", foreign_keys=[admin_id])


class OrderFulfilment(db.Model):
    """Where an order is: pending -> processing -> shipped -> delivered,
    or cancelled. Kept apart from Order.status, which is the payment."""

    __tablename__ = "order_fulfilment"

    STATUSES = ("pending", "processing", "shipped", "delivered", "cancelled")

    order_id = db.Column(db.Integer, db.ForeignKey("order.id"), primary_key=True)

    status = db.Column(db.String(20), nullable=False, default="pending", index=True)

    courier = db.Column(db.String(60), nullable=True)

    tracking_number = db.Column(db.String(80), nullable=True)

    shipped_at = db.Column(db.DateTime, nullable=True)

    delivered_at = db.Column(db.DateTime, nullable=True)

    cancelled_at = db.Column(db.DateTime, nullable=True)

    cancel_reason = db.Column(db.String(500), nullable=True)

    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    order = db.relationship(
        "Order",
        backref=db.backref("fulfilment", uselist=False, cascade="all, delete-orphan")
    )


class OrderAddress(db.Model):
    """Where to deliver an order, copied at checkout."""

    __tablename__ = "order_addresses"

    PROVINCES = ("Koshi", "Madhesh", "Bagmati", "Gandaki", "Lumbini", "Karnali", "Sudurpashchim")

    order_id = db.Column(db.Integer, db.ForeignKey("order.id"), primary_key=True)

    full_name = db.Column(db.String(120), nullable=False)

    phone = db.Column(db.String(20), nullable=False)

    address_line = db.Column(db.String(200), nullable=False)

    city = db.Column(db.String(80), nullable=False)

    province = db.Column(db.String(30), nullable=False)

    postal_code = db.Column(db.String(10), nullable=True)

    landmark = db.Column(db.String(200), nullable=True)

    order = db.relationship(
        "Order",
        backref=db.backref("address", uselist=False, cascade="all, delete-orphan")
    )

    @property
    def lines(self):
        """The address as printable lines."""
        city = ", ".join(part for part in (self.city, self.postal_code) if part)
        return [part for part in (self.full_name, self.address_line, self.landmark,
                                  city, f"{self.province} Province, Nepal", self.phone) if part]


class StockHold(db.Model):
    """The order has taken its units off stock. Every order holds its
    stock from checkout, so two customers can't both pay for the last one;
    the hold is released (stock put back) if the payment fails, expires or
    the order is cancelled. Orders placed before holds existed have no row."""

    __tablename__ = "stock_holds"

    order_id = db.Column(db.Integer, db.ForeignKey("order.id"), primary_key=True)

    held_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    # Set when the units went back on stock
    released_at = db.Column(db.DateTime, nullable=True)

    order = db.relationship(
        "Order",
        backref=db.backref("stock_hold", uselist=False, cascade="all, delete-orphan")
    )


class OrderEvent(db.Model):
    """The history of an order: status changes, cancellation, refund."""

    __tablename__ = "order_events"

    id = db.Column(db.Integer, primary_key=True)

    order_id = db.Column(db.Integer, db.ForeignKey("order.id"), nullable=False, index=True)

    # fulfilment / payment / cancelled / refund / note
    kind = db.Column(db.String(20), nullable=False)

    from_value = db.Column(db.String(30), nullable=True)

    to_value = db.Column(db.String(30), nullable=True)

    note = db.Column(db.String(500), nullable=True)

    # None when the system did it (payment confirmed, for example)
    admin_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)

    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    order = db.relationship(
        "Order",
        backref=db.backref("events", order_by="OrderEvent.created_at.desc()", cascade="all, delete-orphan")
    )

    admin = db.relationship("User")


class Refund(db.Model):
    """A refund an admin made through the payment provider (or by bank or
    cash) and recorded here. Recording it doesn't move money by itself."""

    __tablename__ = "refunds"

    id = db.Column(db.Integer, primary_key=True)

    order_id = db.Column(db.Integer, db.ForeignKey("order.id"), unique=True, nullable=False)

    amount_paisa = db.Column(db.Integer, nullable=False)

    # khalti / esewa / bank / cash
    method = db.Column(db.String(20), nullable=False)

    reference = db.Column(db.String(100), nullable=True)

    reason = db.Column(db.String(500), nullable=False)

    admin_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)

    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    order = db.relationship(
        "Order",
        backref=db.backref("refund", uselist=False, cascade="all, delete-orphan")
    )

    admin = db.relationship("User")


# ---------------------------------------------------------------- Effects Studio (photo booth)

class BoothAccessoryCategory(db.Model):
    """A group of booth accessories (Ears, Glasses, Crowns...), managed
    under Admin › Effects Studio."""

    __tablename__ = "booth_accessory_category"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), unique=True, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)


class BoothAccessory(db.Model):
    """A transparent image the booth places on a face, e.g. bunny ears.

    Positioning (see effects_admin.ANCHORS):
    - anchor:   the face point it attaches to ("head_top", "eyes"...)
    - scale:    its width as a multiple of the face width (1.0 = face width)
    - offset_x, offset_y: a nudge from the anchor, in percent of the face
      width; positive is right / down.
    """

    __tablename__ = "booth_accessory"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False)
    # Under static/uploads/, e.g. "booth/3f2a....png"
    image = db.Column(db.String(255), nullable=False)
    category_id = db.Column(
        db.Integer,
        db.ForeignKey("booth_accessory_category.id", ondelete="SET NULL"),
        nullable=True
    )
    anchor = db.Column(db.String(20), nullable=False, default="head_top")
    scale = db.Column(db.Float, nullable=False, default=1.0)
    offset_x = db.Column(db.Integer, nullable=False, default=0)
    offset_y = db.Column(db.Integer, nullable=False, default=0)
    active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
    updated_by = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)

    category = db.relationship("BoothAccessoryCategory", backref="accessories")
    editor = db.relationship("User", foreign_keys=[updated_by])


class BoothPreset(db.Model):
    """Whether one of the booth's built-in filters or templates is shown.
    No row means shown, so new presets appear without a setup step."""

    __tablename__ = "booth_preset"

    kind = db.Column(db.String(10), primary_key=True)  # "filter" or "template"
    key = db.Column(db.String(30), primary_key=True)   # e.g. "vintage", "strip"
    enabled = db.Column(db.Boolean, nullable=False, default=True)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
    updated_by = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)
