"""Staff roles for the admin panel.

The owner (the ADMIN_EMAIL account) has full access and is the only one
who can add, change or remove staff. Staff are registered users given a
role; each role opens some sections of the panel. Access is checked on
every /admin request (see app.py), not only by hiding sidebar links.
"""

from datetime import datetime

from models import db, User, StaffRole

# Sections of the panel, in sidebar order: (key, label)
SECTIONS = (
    ("overview", "Overview"),
    ("products", "Products"),
    ("artists", "Artists"),
    ("users", "Users"),
    ("orders", "Orders"),
    ("effects", "Effects Studio"),
    ("security", "Login & security"),
    ("staff", "Staff"),
)

# role: (label, what it's for, sections)
ROLES = {
    "admin": ("Administrator", "Everything except managing staff",
              {"overview", "products", "artists", "users", "orders", "effects", "security"}),
    "orders": ("Order manager", "Ships orders, records cash, handles cancellations and refunds",
               {"overview", "orders"}),
    "catalog": ("Catalog manager", "Reviews and edits products, handles artists and their applications, "
                "manages Effects Studio accessories",
                {"products", "artists", "effects"}),
    "support": ("Customer support", "Helps customers with their accounts and orders",
                {"users", "orders"}),
}

ALL_SECTIONS = {key for key, _ in SECTIONS}

# URL prefixes under /admin and the section each one belongs to. Longest
# prefixes first; anything not listed needs full (owner) access.
PATH_SECTIONS = (
    ("/admin/dashboard", "overview"),
    ("/admin/analytics", "overview"),
    ("/admin/stickers", "products"),
    ("/admin/products", "products"),
    ("/admin/reviews", "products"),
    ("/admin/categories", "products"),
    ("/admin/artists", "artists"),
    ("/admin/applications", "artists"),
    ("/admin/users", "users"),
    ("/admin/orders", "orders"),
    ("/admin/effects", "effects"),
    ("/admin/security", "security"),
    ("/admin/staff", "staff"),
    ("/admin/search", None),  # every staff member; results are filtered by section
)

# Where each section starts, for sending someone to a page they can open
LANDING = {
    "overview": "admin_dashboard",
    "products": "admin_stickers",
    "artists": "admin_artists",
    "users": "admin_users",
    "orders": "payments.admin_orders",
    "effects": "effects_admin.accessories",
    "security": "admin_security",
    "staff": "admin_staff",
}


# Set by app.py from ADMIN_EMAIL
OWNER_EMAIL = ""


def owner_email():
    return OWNER_EMAIL.lower()


def is_owner(user):
    return bool(user and user.email and user.email.lower() == owner_email())


def role_of(user):
    """'owner', a key of ROLES, or None for non-staff. Admin accounts from
    before roles existed count as administrators."""
    if not user or user.role != "admin":
        return None
    if is_owner(user):
        return "owner"
    row = db.session.get(StaffRole, user.id)
    return row.role if row and row.role in ROLES else "admin"


def role_label(user):
    role = role_of(user)
    return "Owner" if role == "owner" else ROLES[role][0] if role else None


def sections_for(user):
    role = role_of(user)
    if role == "owner":
        return set(ALL_SECTIONS)
    return set(ROLES[role][2]) if role else set()


def can(user, section):
    return section in sections_for(user)


def section_for_path(path):
    """(found, section) for an /admin path; section None = any staff."""
    for prefix, section in PATH_SECTIONS:
        if path == prefix or path.startswith(prefix + "/") or path.startswith(prefix + "."):
            return True, section
    return False, None


def allowed_path(user, path):
    found, section = section_for_path(path)
    if not found:
        return role_of(user) == "owner"
    return section is None or can(user, section)


def landing_endpoint(user):
    for key, _ in SECTIONS:
        if can(user, key):
            return LANDING[key]
    return None


# ---------------------------------------------------------------- Changes (owner only)

class StaffError(Exception):
    pass


def grant(user, role, owner):
    """Make `user` staff with `role`, or change their role."""
    import accounts
    if role not in ROLES:
        raise StaffError("Choose a role.")
    if is_owner(user):
        raise StaffError("The owner always has full access.")
    if user.role == "artist" or user.artist:
        raise StaffError("Artist accounts can't be staff. Ask them to register a separate account for staff work.")
    state = user.account_state
    if state and (state.blocked or state.deleted_at):
        raise StaffError("Blocked or deleted accounts can't be staff.")

    row = db.session.get(StaffRole, user.id)
    old = row.role if row else None
    if old == role and user.role == "admin":
        return False
    if row is None:
        row = StaffRole(user_id=user.id)
        db.session.add(row)
    row.role = role
    row.granted_by_id = owner.id
    row.granted_at = datetime.utcnow()
    user.role = "admin"
    accounts.log_event(user, "staff_role", (f"Role changed from {ROLES[old][0]} to " if old in ROLES else "Made staff: ")
                       + ROLES[role][0], actor=owner)
    return True


def revoke(user, owner):
    """Remove staff access; the account becomes a normal customer and is
    signed out of the panel on its next request (access is checked each time)."""
    import accounts
    if is_owner(user):
        raise StaffError("The owner can't be removed.")
    if user.role != "admin":
        raise StaffError("This account isn't staff.")
    row = db.session.get(StaffRole, user.id)
    label = ROLES[row.role][0] if row and row.role in ROLES else "Administrator"
    if row:
        db.session.delete(row)
    user.role = "customer"
    accounts.log_event(user, "staff_removed", f"Was {label}", actor=owner)


def staff_members():
    """Everyone with panel access, owner first."""
    members = User.query.filter(User.role == "admin").order_by(User.name).all()
    members.sort(key=lambda user: (not is_owner(user), user.name.lower()))
    return members
