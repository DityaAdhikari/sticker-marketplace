"""JSON API used by the React print studio (frontend/).

Designs are stored in MySQL as JSON; uploaded artwork and thumbnails are
saved under static/uploads/studio/ and referenced by URL.
"""

import json
import os
import re
import shutil
import uuid

from flask import (
    Blueprint,
    abort,
    current_app,
    jsonify,
    make_response,
    redirect,
    request,
    send_from_directory,
    session,
    url_for,
)

from models import db, User, Design, StudioFolder, StudioImage, OrderItem, OrderSheet
import staff


studio_api = Blueprint("studio_api", __name__)

FRONTEND_DIST = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "frontend",
    "dist"
)

STUDIO_DEV_SERVER = os.environ.get(
    "STUDIO_DEV_SERVER",
    "http://localhost:5173/studio/"
)

MAX_DESIGN_JSON = 1024 * 1024

# Stickers sent from the studio to the Create Sticker form.
STUDIO_ASSET_PATTERN = re.compile(r"^studio/[0-9a-f]{32}\.png$")

# File signatures, so uploads are checked by content rather than filename.
IMAGE_SIGNATURES = {
    "png": lambda head: head.startswith(b"\x89PNG\r\n\x1a\n"),
    "jpg": lambda head: head.startswith(b"\xff\xd8\xff"),
    "webp": lambda head: head[:4] == b"RIFF" and head[8:12] == b"WEBP",
}


def api_error(message, status=400):
    return jsonify(error=message), status


def fail(message, status=400):
    abort(make_response(jsonify(error=message), status))


def current_user():
    user_id = session.get("user_id")
    return User.query.get(user_id) if user_id else None


@studio_api.before_request
def require_studio_header():
    # Browsers cannot send custom headers cross-site without CORS approval,
    # so this blocks form-based CSRF against the session cookie.
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        if request.headers.get("X-StickerNest-Client") != "studio":
            return api_error("Missing studio client header.", 403)


def image_extension(file):
    head = file.stream.read(12)
    file.stream.seek(0)

    for extension, matches in IMAGE_SIGNATURES.items():
        if matches(head):
            return extension

    return None


def save_upload(file, subfolder, allowed=("png", "jpg", "webp")):
    """Save an uploaded image under static/uploads and return its filename
    relative to the uploads folder, or None if it isn't a valid image."""
    if not file or not file.filename:
        return None

    extension = image_extension(file)
    if extension not in allowed:
        return None

    folder = os.path.join(current_app.static_folder, "uploads", subfolder)
    os.makedirs(folder, exist_ok=True)

    filename = f"{uuid.uuid4().hex}.{extension}"
    file.save(os.path.join(folder, filename))

    return f"{subfolder}/{filename}" if subfolder else filename


def upload_url(relative_path):
    return url_for("static", filename=f"uploads/{relative_path}")


def remove_upload(relative_path):
    if not relative_path:
        return

    path = os.path.join(current_app.static_folder, "uploads", relative_path)
    if os.path.isfile(path):
        os.remove(path)


def studio_asset_exists(relative_path):
    return bool(STUDIO_ASSET_PATTERN.match(relative_path)) and os.path.isfile(
        os.path.join(current_app.static_folder, "uploads", relative_path)
    )


def claim_studio_asset(relative_path):
    """Copy a studio upload into static/uploads/ for a shop listing, so the
    listing keeps its image even if the studio design is deleted. Returns the
    new filename relative to static/uploads/."""
    uploads = os.path.join(current_app.static_folder, "uploads")
    filename = f"{uuid.uuid4().hex}.png"
    shutil.copyfile(
        os.path.join(uploads, relative_path),
        os.path.join(uploads, filename)
    )
    return filename


def design_summary(design):
    return {
        "id": design.id,
        "title": design.title,
        "thumbnail_url": upload_url(design.thumbnail) if design.thumbnail else None,
        "created_at": design.created_at.isoformat() + "Z",
        "updated_at": design.updated_at.isoformat() + "Z",
    }


def read_design_form():
    """Validate title + JSON data from a design form. Returns (title, data_text)
    or raises a 400 with a message."""
    title = (request.form.get("title") or "").strip()[:120] or "Untitled sheet"
    data_text = request.form.get("data") or ""

    if len(data_text) > MAX_DESIGN_JSON:
        fail("Design is too large to save.", 413)

    try:
        data = json.loads(data_text)
    except ValueError:
        fail("Design data is not valid JSON.")

    if not isinstance(data, dict) or not isinstance(data.get("stickers"), list):
        fail("Design data must contain a stickers list.")

    return title, data_text


def get_own_design(design_id):
    user = current_user()
    if not user:
        fail("Please log in.", 401)

    design = Design.query.get_or_404(design_id)
    if design.user_id != user.id:
        fail("Design not found.", 404)

    return design


# ---------- Studio app ----------

@studio_api.route("/studio/")
@studio_api.route("/studio/<path:path>")
def studio(path="index.html"):
    """Serve the built React studio, or point to the Vite dev server."""
    if not os.path.isfile(os.path.join(FRONTEND_DIST, "index.html")):
        return redirect(STUDIO_DEV_SERVER)

    if not os.path.isfile(os.path.join(FRONTEND_DIST, path)):
        path = "index.html"

    return send_from_directory(FRONTEND_DIST, path)


@studio_api.route("/studio")
def studio_root():
    return redirect(url_for("studio_api.studio"))


# ---------- Account ----------

@studio_api.route("/api/me")
def me():
    user = current_user()
    if not user:
        return jsonify(user=None)

    return jsonify(user={
        "id": user.id,
        "name": user.name,
        "role": user.role,
        # For the studio's profile menu
        "email": user.email,
        "avatar": upload_url(user.profile_image) if user.profile_image else None,
    })


# ---------- Assets ----------

@studio_api.route("/api/studio/assets", methods=["POST"])
def upload_asset():
    if not current_user():
        return api_error("Please log in.", 401)

    relative_path = save_upload(request.files.get("file"), "studio")
    if not relative_path:
        return api_error("Upload a PNG, JPG or WebP image.")

    return jsonify(url=upload_url(relative_path)), 201


# ---------- Designs ----------

@studio_api.route("/api/studio/designs")
def list_designs():
    user = current_user()
    if not user:
        return api_error("Please log in.", 401)

    designs = (
        Design.query
        .filter_by(user_id=user.id)
        .order_by(Design.updated_at.desc())
        .all()
    )

    return jsonify(designs=[design_summary(design) for design in designs])


@studio_api.route("/api/studio/designs", methods=["POST"])
def create_design():
    user = current_user()
    if not user:
        return api_error("Please log in.", 401)

    title, data_text = read_design_form()

    design = Design(
        user_id=user.id,
        title=title,
        data=data_text,
        thumbnail=save_upload(request.files.get("thumbnail"), "studio", ("jpg", "png")),
    )

    db.session.add(design)
    db.session.commit()

    return jsonify(design=design_summary(design)), 201


@studio_api.route("/api/studio/designs/<int:design_id>")
def get_design(design_id):
    design = get_own_design(design_id)

    return jsonify(design={
        **design_summary(design),
        "data": json.loads(design.data),
    })


@studio_api.route("/api/studio/designs/<int:design_id>", methods=["PUT"])
def update_design(design_id):
    design = get_own_design(design_id)
    title, data_text = read_design_form()

    design.title = title
    design.data = data_text

    thumbnail = save_upload(request.files.get("thumbnail"), "studio", ("jpg", "png"))
    if thumbnail:
        remove_upload(design.thumbnail)
        design.thumbnail = thumbnail

    db.session.commit()

    return jsonify(design=design_summary(design))


@studio_api.route("/api/studio/order-sheets/<int:item_id>")
def get_order_sheet(item_id):
    """The sheet as it was ordered, for printing. Staff who handle orders,
    and the customer who ordered it, can open it (read only)."""
    user = current_user()
    if not user:
        return api_error("Please log in.", 401)

    sheet = db.session.get(OrderSheet, item_id)
    item = db.session.get(OrderItem, item_id)
    if not sheet or not item:
        return api_error("Order sheet not found.", 404)
    if not (staff.can(user, "orders") or item.order.user_id == user.id):
        return api_error("Order sheet not found.", 404)

    return jsonify(sheet={
        "order_id": item.order_id,
        "title": item.sticker_name,
        "paper_size": sheet.paper_size,
        "quantity": item.quantity,
        "data": json.loads(sheet.data),
    })


@studio_api.route("/api/studio/designs/<int:design_id>", methods=["DELETE"])
def delete_design(design_id):
    design = get_own_design(design_id)

    remove_upload(design.thumbnail)
    db.session.delete(design)
    db.session.commit()

    return jsonify(deleted=design_id)


# ---------- Image library (folders + images) ----------

MAX_LIBRARY_UPLOAD = 20      # images per upload request
MAX_FOLDERS = 100
FOLDER_NAME_LENGTH = 60


def require_user():
    user = current_user()
    if not user:
        fail("Please log in to use your library.", 401)
    return user


def library_image_summary(image):
    return {
        "id": image.id,
        "name": image.name,
        "url": upload_url(image.path),
        "folder_id": image.folder_id,
    }


def folder_summary(folder):
    return {"id": folder.id, "name": folder.name}


def own_folder_id(user, value):
    """A folder id from the request that belongs to this user, or None
    for "Unfiled". Anything else is an error."""
    if value in (None, "", "null", "unfiled"):
        return None
    try:
        folder_id = int(value)
    except (TypeError, ValueError):
        fail("Unknown folder.")
    if not StudioFolder.query.filter_by(id=folder_id, user_id=user.id).first():
        fail("Unknown folder.", 404)
    return folder_id


def folder_name_from(data):
    name = " ".join(str(data.get("name") or "").split())[:FOLDER_NAME_LENGTH]
    if not name:
        fail("Give the folder a name.")
    return name


def own_images(user, ids):
    """The user's images for a list of ids from the request."""
    if not isinstance(ids, list) or not ids:
        fail("Choose at least one image.")
    try:
        ids = [int(i) for i in ids][:500]
    except (TypeError, ValueError):
        fail("Unknown image.")
    return StudioImage.query.filter(
        StudioImage.user_id == user.id, StudioImage.id.in_(ids)
    ).all()


@studio_api.route("/api/studio/library")
def get_library():
    user = require_user()

    folders = (
        StudioFolder.query.filter_by(user_id=user.id)
        .order_by(StudioFolder.name)
        .all()
    )
    images = (
        StudioImage.query.filter_by(user_id=user.id)
        .order_by(StudioImage.id.desc())
        .all()
    )
    return jsonify(
        folders=[folder_summary(folder) for folder in folders],
        images=[library_image_summary(image) for image in images],
    )


@studio_api.route("/api/studio/library/images", methods=["POST"])
def upload_library_images():
    """Upload several images into one folder (or Unfiled)."""
    user = require_user()
    folder_id = own_folder_id(user, request.form.get("folder_id"))

    files = request.files.getlist("files")[:MAX_LIBRARY_UPLOAD]
    if not files:
        return api_error("Choose images to upload.")

    saved, skipped = [], 0
    for file in files:
        path = save_upload(file, "studio")
        if not path:
            skipped += 1
            continue
        name = os.path.splitext(os.path.basename(file.filename or "image"))[0][:120] or "image"
        image = StudioImage(user_id=user.id, folder_id=folder_id, path=path, name=name)
        db.session.add(image)
        saved.append(image)

    db.session.commit()
    return jsonify(
        images=[library_image_summary(image) for image in saved],
        skipped=skipped,
    ), 201


@studio_api.route("/api/studio/library/images/move", methods=["POST"])
def move_library_images():
    user = require_user()
    data = request.get_json(silent=True) or {}
    folder_id = own_folder_id(user, data.get("folder_id"))

    images = own_images(user, data.get("ids"))
    for image in images:
        image.folder_id = folder_id
    db.session.commit()

    return jsonify(moved=[image.id for image in images], folder_id=folder_id)


@studio_api.route("/api/studio/library/images/delete", methods=["POST"])
def delete_library_images():
    user = require_user()
    data = request.get_json(silent=True) or {}

    images = own_images(user, data.get("ids"))
    deleted = []
    for image in images:
        # Keep the file if a saved or ordered sheet still uses it, so it still opens
        in_use = (
            Design.query.filter(Design.data.contains(image.path)).first()
            or OrderSheet.query.filter(OrderSheet.data.contains(image.path)).first()
        )
        if not in_use:
            remove_upload(image.path)
        deleted.append(image.id)
        db.session.delete(image)
    db.session.commit()

    return jsonify(deleted=deleted)


@studio_api.route("/api/studio/library/folders", methods=["POST"])
def create_library_folder():
    user = require_user()
    if StudioFolder.query.filter_by(user_id=user.id).count() >= MAX_FOLDERS:
        return api_error(f"You can have up to {MAX_FOLDERS} folders.")

    folder = StudioFolder(user_id=user.id, name=folder_name_from(request.get_json(silent=True) or {}))
    db.session.add(folder)
    db.session.commit()
    return jsonify(folder=folder_summary(folder)), 201


@studio_api.route("/api/studio/library/folders/<int:folder_id>", methods=["PATCH"])
def rename_library_folder(folder_id):
    user = require_user()
    folder = StudioFolder.query.filter_by(id=folder_id, user_id=user.id).first_or_404()

    folder.name = folder_name_from(request.get_json(silent=True) or {})
    db.session.commit()
    return jsonify(folder=folder_summary(folder))


@studio_api.route("/api/studio/library/folders/<int:folder_id>", methods=["DELETE"])
def delete_library_folder(folder_id):
    """Delete a folder; its images move to Unfiled rather than being lost."""
    user = require_user()
    folder = StudioFolder.query.filter_by(id=folder_id, user_id=user.id).first_or_404()

    StudioImage.query.filter_by(user_id=user.id, folder_id=folder.id).update({"folder_id": None})
    db.session.delete(folder)
    db.session.commit()
    return jsonify(deleted=folder_id)
