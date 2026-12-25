"""Privacy Policy and Terms of Use: two public pages (no sign-in needed), English and Bengali."""
import os

from flask import Blueprint

bp = Blueprint("legal", __name__)

from app import render_template  # noqa: E402

UPDATED = "2026-12-24"


def _contact():
    return (os.environ.get("PRIVACY_CONTACT") or os.environ.get("UPGRADE_CONTACT") or "").strip()[:200]


@bp.route("/privacy")
def privacy():
    return render_template("legal.html", page="privacy", updated=UPDATED, contact=_contact())


@bp.route("/terms")
def terms():
    return render_template("legal.html", page="terms", updated=UPDATED, contact=_contact())
