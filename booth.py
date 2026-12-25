"""Serves the Effects Booth (the effects-studio-lab React app) at /booth/.

Works like the studio route in studio_api.py: the built app in
effects-studio-lab/dist is served when it exists; otherwise requests are
redirected to the booth's Vite dev server.
"""

import os

from flask import Blueprint, jsonify, redirect, send_from_directory, url_for

booth = Blueprint("booth", __name__)

BOOTH_DIST = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "effects-studio-lab",
    "dist",
)

BOOTH_DEV_SERVER = os.environ.get(
    "BOOTH_DEV_SERVER",
    "http://localhost:5174/booth/",
)


@booth.route("/booth/")
@booth.route("/booth/<path:path>")
def booth_app(path="index.html"):
    """Serve the built booth, or point to the Vite dev server."""
    if not os.path.isfile(os.path.join(BOOTH_DIST, "index.html")):
        return redirect(BOOTH_DEV_SERVER)

    if not os.path.isfile(os.path.join(BOOTH_DIST, path)):
        path = "index.html"

    return send_from_directory(BOOTH_DIST, path)


@booth.route("/booth")
def booth_root():
    return redirect(url_for("booth.booth_app"))


@booth.route("/api/booth/config")
def booth_config():
    """What the booth offers, as set under Admin › Effects Studio:
    active accessories, and which built-in filters and templates to show."""
    import effects_admin
    return jsonify(effects_admin.booth_config())
