"""Admin › Effects Studio: what the photo booth (/booth/) offers.

- Accessory Library: transparent images (ears, glasses, crowns...) the booth
  places on faces, grouped into categories, each with its face anchor,
  scale and offsets.
- Filters / Templates: turn the booth's built-in presets on or off.

The booth reads all of this from /api/booth/config (booth.py).
"""

import os
import shutil
import uuid

import click
from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for
from sqlalchemy import func

from models import db, BoothAccessory, BoothAccessoryCategory, BoothPreset
from payments import admin_denied, current_admin
from studio_api import remove_upload, save_upload, upload_url

# cli_group=None: its commands are top level, e.g. `flask import-accessories`
effects_admin = Blueprint("effects_admin", __name__, cli_group=None)

# Face points an accessory can attach to: (key, label, examples).
# "head_top" sits the image's bottom edge on the top of the head (ears grow
# upwards); every other anchor centres the image on its point.
ANCHORS = (
    ("head_top", "Top of head", "Ears, crowns, bows"),
    ("forehead", "Forehead", "Headbands, flower crowns"),
    ("eyes", "Eyes", "Glasses, eye masks"),
    ("nose", "Nose", "Nose tips, whiskers"),
    ("cheeks", "Cheeks", "Blush, freckles"),
    ("mouth", "Mouth", "Lips, moustaches"),
    ("chin", "Chin", "Beards, bow ties"),
    ("face", "Whole face", "Masks, face paint"),
)
ANCHOR_KEYS = {key for key, _, _ in ANCHORS}
ANCHOR_LABELS = {key: label for key, label, _ in ANCHORS}

# The booth's built-in presets. Keep in step with
# effects-studio-lab/src/effects/filters.js and src/booth/templates.js.
FILTERS = (
    ("original", "Original", "none"),
    ("warm", "Warm", "sepia(0.22) saturate(1.25) brightness(1.04)"),
    ("cool", "Cool", "hue-rotate(-12deg) saturate(0.9) brightness(1.04) contrast(1.04)"),
    ("vintage", "Vintage", "sepia(0.45) contrast(0.9) brightness(1.08) saturate(0.85)"),
    ("sepia", "Sepia", "sepia(0.85)"),
    ("mono", "Mono", "grayscale(1) contrast(1.1)"),
    ("pop", "Pop", "saturate(1.6) contrast(1.1)"),
    ("soft", "Soft", "brightness(1.08) contrast(0.88) saturate(0.95)"),
)
TEMPLATES = (
    ("single", "Single", "Each photo on its own", 1, 1),
    ("polaroid", "Polaroid", "1 photo, instant-film frame", 1, 1),
    ("duo", "Side by Side", "2 photos", 2, 1),
    ("strip", "Photo Strip", "3 photos, booth strip", 1, 3),
    ("grid", "2 × 2 Grid", "4 photos", 2, 2),
)
# Always on, so the booth never ends up with nothing to choose
ALWAYS_ON = {"filter": "original", "template": "single"}

NAME_LENGTH = 80
CATEGORY_LENGTH = 50
MAX_IMAGE_BYTES = 5 * 1024 * 1024
SCALE_RANGE = (0.2, 3.0)
OFFSET_RANGE = (-100, 100)


# ---------------------------------------------------------------- Shared

def enabled_presets(kind):
    """Keys of the presets of this kind the booth shows, in display order."""
    presets = FILTERS if kind == "filter" else TEMPLATES
    off = {
        row.key for row in BoothPreset.query.filter_by(kind=kind, enabled=False)
    }
    return [preset[0] for preset in presets if preset[0] not in off or preset[0] == ALWAYS_ON[kind]]


def accessory_summary(accessory):
    return {
        "id": accessory.id,
        "name": accessory.name,
        "image_url": upload_url(accessory.image),
        "category": accessory.category.name if accessory.category else None,
        "anchor": accessory.anchor,
        "scale": accessory.scale,
        "offset_x": accessory.offset_x,
        "offset_y": accessory.offset_y,
    }


def booth_config():
    """Everything the booth needs from the admin side."""
    accessories = (
        BoothAccessory.query.filter_by(active=True)
        .outerjoin(BoothAccessoryCategory)
        # Named categories first, uncategorised last
        .order_by(BoothAccessoryCategory.name.is_(None), BoothAccessoryCategory.name, BoothAccessory.name)
        .all()
    )
    return {
        "accessories": [accessory_summary(accessory) for accessory in accessories],
        "filters": enabled_presets("filter"),
        "templates": enabled_presets("template"),
    }


def file_size(file):
    file.stream.seek(0, os.SEEK_END)
    size = file.stream.tell()
    file.stream.seek(0)
    return size


def clamp_number(raw, low, high, default, cast):
    try:
        value = cast(raw)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, value))


# ---------------------------------------------------------------- Accessory Library

@effects_admin.route("/admin/effects")
def accessories():
    if not current_admin():
        return admin_denied()

    filters = {
        "q": (request.args.get("q") or "").strip()[:NAME_LENGTH],
        "category": request.args.get("category", ""),
        "status": request.args.get("status", ""),
    }
    query = BoothAccessory.query
    if filters["q"]:
        query = query.filter(BoothAccessory.name.ilike(f"%{filters['q']}%"))
    if filters["category"] == "none":
        query = query.filter(BoothAccessory.category_id.is_(None))
    elif filters["category"].isdigit():
        query = query.filter(BoothAccessory.category_id == int(filters["category"]))
    if filters["status"] in ("active", "inactive"):
        query = query.filter(BoothAccessory.active.is_(filters["status"] == "active"))

    categories = BoothAccessoryCategory.query.order_by(BoothAccessoryCategory.name).all()
    counts = dict(
        db.session.query(BoothAccessory.category_id, func.count(BoothAccessory.id))
        .group_by(BoothAccessory.category_id)
        .all()
    )
    total = BoothAccessory.query.count()
    active = BoothAccessory.query.filter_by(active=True).count()

    return render_template(
        "admin/effects/accessories.html",
        accessories=query.order_by(BoothAccessory.updated_at.desc()).all(),
        categories=categories,
        counts=counts,
        stats={"total": total, "active": active, "inactive": total - active, "categories": len(categories)},
        filters=filters,
        filtered=any(filters.values()),
        anchor_labels=ANCHOR_LABELS,
        upload_url=upload_url,
    )


def read_accessory_form(accessory):
    """Validate the form into `accessory`. Returns (errors, new image file)."""
    errors = {}

    name = " ".join((request.form.get("name") or "").split())[:NAME_LENGTH]
    if not name:
        errors["name"] = "Give the accessory a name."
    accessory.name = name

    category_id = request.form.get("category_id") or ""
    if category_id.isdigit() and db.session.get(BoothAccessoryCategory, int(category_id)):
        accessory.category_id = int(category_id)
    else:
        accessory.category_id = None

    anchor = request.form.get("anchor")
    if anchor not in ANCHOR_KEYS:
        errors["anchor"] = "Choose where on the face it goes."
    else:
        accessory.anchor = anchor

    accessory.scale = round(clamp_number(request.form.get("scale"), *SCALE_RANGE, 1.0, float), 2)
    accessory.offset_x = clamp_number(request.form.get("offset_x"), *OFFSET_RANGE, 0, int)
    accessory.offset_y = clamp_number(request.form.get("offset_y"), *OFFSET_RANGE, 0, int)
    accessory.active = request.form.get("active") == "on"

    image = request.files.get("image")
    if image and image.filename:
        if file_size(image) > MAX_IMAGE_BYTES:
            errors["image"] = "Use an image up to 5 MB."
            image = None
    else:
        image = None
        if not accessory.image:
            errors["image"] = "Upload a PNG or WebP image."

    return errors, image


def accessory_form(accessory, errors=None, status=200):
    categories = BoothAccessoryCategory.query.order_by(BoothAccessoryCategory.name).all()
    return render_template(
        "admin/effects/accessory_form.html",
        accessory=accessory,
        categories=categories,
        anchors=ANCHORS,
        errors=errors or {},
        scale_range=SCALE_RANGE,
        offset_range=OFFSET_RANGE,
        image_url=upload_url(accessory.image) if accessory.image else None,
    ), status


@effects_admin.route("/admin/effects/accessories/new", methods=["GET", "POST"])
def accessory_new():
    admin = current_admin()
    if not admin:
        return admin_denied()

    accessory = BoothAccessory(anchor="head_top", scale=1.0, offset_x=0, offset_y=0, active=True)
    if request.method == "GET":
        category = request.args.get("category", "")
        if category.isdigit():
            accessory.category_id = int(category)
        return accessory_form(accessory)

    errors, image = read_accessory_form(accessory)
    if not errors and image:
        accessory.image = save_upload(image, "booth", allowed=("png", "webp"))
        if not accessory.image:
            errors["image"] = "That file isn't a PNG or WebP image."
    if errors:
        accessory.image = None
        return accessory_form(accessory, errors, 400)

    accessory.updated_by = admin.id
    db.session.add(accessory)
    db.session.commit()
    current_app.logger.info("Booth accessory %s added by %s", accessory.id, admin.email)
    flash(f"\u201c{accessory.name}\u201d added to the accessory library.")
    return redirect(url_for("effects_admin.accessories"))


@effects_admin.route("/admin/effects/accessories/<int:accessory_id>", methods=["GET", "POST"])
def accessory_edit(accessory_id):
    admin = current_admin()
    if not admin:
        return admin_denied()

    accessory = db.get_or_404(BoothAccessory, accessory_id)
    if request.method == "GET":
        return accessory_form(accessory)

    errors, image = read_accessory_form(accessory)
    new_path = None
    if not errors and image:
        new_path = save_upload(image, "booth", allowed=("png", "webp"))
        if not new_path:
            errors["image"] = "That file isn't a PNG or WebP image."
    if errors:
        # Shows what was typed; nothing is committed, and the session is
        # rolled back when the request ends
        return accessory_form(accessory, errors, 400)

    old_path = None
    if new_path:
        old_path, accessory.image = accessory.image, new_path
    accessory.updated_by = admin.id
    db.session.commit()
    remove_upload(old_path)
    flash(f"\u201c{accessory.name}\u201d saved.")
    return redirect(url_for("effects_admin.accessories"))


@effects_admin.route("/admin/effects/accessories/<int:accessory_id>/toggle", methods=["POST"])
def accessory_toggle(accessory_id):
    admin = current_admin()
    if not admin:
        return admin_denied()

    accessory = db.get_or_404(BoothAccessory, accessory_id)
    accessory.active = not accessory.active
    accessory.updated_by = admin.id
    db.session.commit()
    flash(f"\u201c{accessory.name}\u201d is now {'shown in' if accessory.active else 'hidden from'} the Effects Studio.")
    return redirect(request.referrer or url_for("effects_admin.accessories"))


@effects_admin.route("/admin/effects/accessories/<int:accessory_id>/delete", methods=["POST"])
def accessory_delete(accessory_id):
    admin = current_admin()
    if not admin:
        return admin_denied()

    accessory = db.get_or_404(BoothAccessory, accessory_id)
    name, path = accessory.name, accessory.image
    db.session.delete(accessory)
    db.session.commit()
    remove_upload(path)
    current_app.logger.info("Booth accessory %s deleted by %s", accessory_id, admin.email)
    flash(f"\u201c{name}\u201d deleted.")
    return redirect(url_for("effects_admin.accessories"))


# ---------------------------------------------------------------- Categories

def category_name_from_form():
    return " ".join((request.form.get("name") or "").split())[:CATEGORY_LENGTH]


def name_taken(name, except_id=None):
    query = BoothAccessoryCategory.query.filter(func.lower(BoothAccessoryCategory.name) == name.lower())
    if except_id:
        query = query.filter(BoothAccessoryCategory.id != except_id)
    return db.session.query(query.exists()).scalar()


@effects_admin.route("/admin/effects/categories", methods=["POST"])
def category_new():
    if not current_admin():
        return admin_denied()

    name = category_name_from_form()
    if not name:
        flash("Give the category a name.")
    elif name_taken(name):
        flash(f"There's already a category called \u201c{name}\u201d.")
    else:
        db.session.add(BoothAccessoryCategory(name=name))
        db.session.commit()
        flash(f"Category \u201c{name}\u201d added.")
    return redirect(url_for("effects_admin.accessories", _anchor="categories"))


@effects_admin.route("/admin/effects/categories/<int:category_id>", methods=["POST"])
def category_edit(category_id):
    if not current_admin():
        return admin_denied()

    category = db.get_or_404(BoothAccessoryCategory, category_id)
    name = category_name_from_form()
    if not name:
        flash("Give the category a name.")
    elif name_taken(name, category.id):
        flash(f"There's already a category called \u201c{name}\u201d.")
    else:
        category.name = name
        db.session.commit()
        flash("Category renamed.")
    return redirect(url_for("effects_admin.accessories", _anchor="categories"))


@effects_admin.route("/admin/effects/categories/<int:category_id>/delete", methods=["POST"])
def category_delete(category_id):
    """Delete a category; its accessories stay, uncategorised."""
    if not current_admin():
        return admin_denied()

    category = db.get_or_404(BoothAccessoryCategory, category_id)
    BoothAccessory.query.filter_by(category_id=category.id).update({"category_id": None})
    name = category.name
    db.session.delete(category)
    db.session.commit()
    flash(f"Category \u201c{name}\u201d deleted. Its accessories are now uncategorised.")
    return redirect(url_for("effects_admin.accessories", _anchor="categories"))


# ---------------------------------------------------------------- Filters and templates

def save_presets(kind, presets, admin):
    """Store which presets were ticked; returns how many changed."""
    chosen = set(request.form.getlist("enabled")) | {ALWAYS_ON[kind]}
    rows = {row.key: row for row in BoothPreset.query.filter_by(kind=kind)}
    changed = 0
    for key in (preset[0] for preset in presets):
        enabled = key in chosen
        row = rows.get(key)
        if row is None:
            if enabled:
                continue  # no row already means shown
            row = BoothPreset(kind=kind, key=key)
            db.session.add(row)
        elif row.enabled == enabled:
            continue
        row.enabled = enabled
        row.updated_by = admin.id
        changed += 1
    db.session.commit()
    return changed


def preset_page(kind, presets, template, endpoint, noun):
    admin = current_admin()
    if not admin:
        return admin_denied()

    if request.method == "POST":
        changed = save_presets(kind, presets, admin)
        flash(f"{noun.capitalize()} saved. The Effects Studio shows the new choice straight away."
              if changed else "Nothing changed.")
        return redirect(url_for(endpoint))

    enabled = set(enabled_presets(kind))
    return render_template(
        template,
        presets=presets,
        enabled=enabled,
        always_on=ALWAYS_ON[kind],
        shown=len(enabled),
    )


@effects_admin.route("/admin/effects/filters", methods=["GET", "POST"])
def filters():
    return preset_page("filter", FILTERS, "admin/effects/filters.html", "effects_admin.filters", "filters")


@effects_admin.route("/admin/effects/templates", methods=["GET", "POST"])
def templates():
    return preset_page("template", TEMPLATES, "admin/effects/templates.html", "effects_admin.templates", "templates")


# ---------------------------------------------------------------- Starter accessories

# Starting positions for the StickerNest starter set (assets/accessories/),
# by file name: (name, category, anchor, scale, offset_x, offset_y).
# Scale and offsets are measured on the image with its transparent margins
# trimmed, as the booth draws it. Fine-tune them in the admin afterwards.
STARTER_ACCESSORIES = {
    "01_bunny_ears": ("Bunny Ears", "Ears", "head_top", 1.15, 0, 16),
    "02_cat_ears": ("Cat Ears", "Ears", "head_top", 1.15, 0, 16),
    "03_heart_glasses": ("Heart Glasses", "Glasses", "eyes", 1.05, 0, 3),
    "04_flower_crown": ("Flower Crown", "Headwear", "head_top", 1.1, 0, 24),
    "05_blush_cheeks": ("Blush Cheeks", "Face", "cheeks", 0.82, 0, 4),
    "06_pink_bow": ("Pink Bow", "Headwear", "head_top", 0.42, 30, 20),
    "07_heart_sparkles": ("Heart Sparkles", "Sparkles", "face", 0.55, 62, -48),
    "08_nose_whiskers": ("Nose Whiskers", "Face", "nose", 1.0, 0, 3),
}

DEFAULT_ASSET_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "accessories")


def png_has_alpha(path):
    """True if a PNG can be transparent (RGBA, grey + alpha, or a palette
    with a transparency chunk). WebP is assumed to be."""
    with open(path, "rb") as file:
        data = file.read()
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return True
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return None
    color_type = data[25]
    return color_type in (4, 6) or (color_type == 3 and b"tRNS" in data[:data.find(b"IDAT")])


@effects_admin.cli.command("import-accessories")
@click.argument("folder", required=False, type=click.Path(exists=True, file_okay=False))
def import_accessories(folder):
    """Add the PNG/WebP files in FOLDER (default: assets/accessories) to the
    Effects Studio accessory library. Known starter files get their name,
    category and position; others are added to fine-tune in the admin.
    Accessories whose name already exists are skipped."""
    folder = folder or DEFAULT_ASSET_FOLDER
    if not os.path.isdir(folder):
        raise click.ClickException(f"No folder {folder}. Put the accessory PNGs there, or pass a folder.")

    uploads = os.path.join(current_app.static_folder, "uploads", "booth")
    os.makedirs(uploads, exist_ok=True)
    categories = {category.name.lower(): category for category in BoothAccessoryCategory.query.all()}
    added = skipped = 0

    for filename in sorted(os.listdir(folder)):
        stem, extension = os.path.splitext(filename)
        extension = extension.lower().lstrip(".")
        if extension not in ("png", "webp"):
            continue
        source = os.path.join(folder, filename)
        alpha = png_has_alpha(source)
        if alpha is None:
            click.echo(f"  skip  {filename}: not a PNG or WebP file")
            skipped += 1
            continue

        name, category_name, anchor, scale, offset_x, offset_y = STARTER_ACCESSORIES.get(
            stem, (stem.replace("_", " ").strip().title()[:NAME_LENGTH], None, "face", 1.0, 0, 0)
        )
        if BoothAccessory.query.filter(func.lower(BoothAccessory.name) == name.lower()).first():
            click.echo(f"  skip  {filename}: '{name}' is already in the library")
            skipped += 1
            continue

        category = None
        if category_name:
            category = categories.get(category_name.lower())
            if category is None:
                category = categories[category_name.lower()] = BoothAccessoryCategory(name=category_name)
                db.session.add(category)

        stored = f"{uuid.uuid4().hex}.{extension}"
        shutil.copyfile(source, os.path.join(uploads, stored))
        db.session.add(BoothAccessory(
            name=name, image=f"booth/{stored}", category=category, anchor=anchor,
            scale=scale, offset_x=offset_x, offset_y=offset_y, active=True,
        ))
        added += 1
        note = "" if stem in STARTER_ACCESSORIES else "  (unknown file: set its anchor in the admin)"
        if alpha is False:
            note += "  WARNING: no transparency, it will show as a box"
        click.echo(f"  add   {filename} -> {name}{note}")

    db.session.commit()
    click.echo(f"Done: {added} added, {skipped} skipped.")
