"""The green "New" pills (rules in newtags.py).

  * new_pill('/poultry') / new_pill('plans:statement') in a template show a pill while it is new for this person.
  * Opening a screen that has something new makes the page call /api/new-seen once; that saves "seen up to
    update N" for the screen in a cookie of this browser, so the pill stays gone after a reload on THIS device and still
    shows on a device where the screen has not been opened yet. No database row is written.
"""
from datetime import date

from flask import Blueprint, g, jsonify
from markupsafe import Markup, escape

bp = Blueprint("newpills", __name__)

import app as _A
from app import (  # noqa: E402
    login_required,
    request,
    session,
    throttle_blocked,
    throttle_hit,
)
import changelog  # noqa: E402
import newtags as nt  # noqa: E402


def _state():
    """What is new for the signed-in person on this request (worked out once per request, never raises)."""
    st = g.get("_new_state")
    if st is not None:
        return st
    st = {"screens": set(), "sections": set(), "here": nt.screen_of(request.path)}
    try:
        user = _A.current_user() if session.get("user_id") else None
        if user:
            seen = nt.parse_seen(request.cookies.get(f"gf_new_{user['id']}", ""))
            st["screens"], st["sections"] = nt.pending(changelog.RELEASES, seen, date.today(), user["created_at"])
    except Exception:
        _A._log.warning("could not work out the New pills", exc_info=True)
    g._new_state = st
    return st


@bp.app_context_processor
def _inject():
    def new_pill(key):
        st, k = _state(), str(key or "")
        if ":" in k:                                              # a part of a screen: shown on that screen
            return Markup('<span class="new-pill new-pill-sm">New</span>') if k in st["sections"] else ""
        screen = nt.screen_of(k)                                  # a menu entry: not on the screen you are already on
        if screen and screen in st["screens"] and screen != st["here"]:
            return Markup('<span class="new-pill" data-new-nav="%s">New</span>') % escape(screen)
        return ""

    def new_body_attrs():
        st = _state()
        here = st["here"]
        if here and (here in st["screens"] or any(nt.section_screen(k) == here for k in st["sections"])):
            return Markup(' data-new-screen="%s"') % escape(here)
        return ""

    return {"new_pill": new_pill, "new_body_attrs": new_body_attrs}


@bp.route("/api/new-seen", methods=["POST"])
@login_required
def new_seen():
    uid = session["user_id"]
    key = f"newseen:{uid}"
    if throttle_blocked(key, 90, 600):
        return jsonify({"ok": False, "msg": "slow down"}), 429
    throttle_hit(key)
    data = request.get_json(silent=True)
    screen = nt.screen_of(data.get("screen")) if isinstance(data, dict) else ""
    if not screen or screen not in nt.known_screens(changelog.RELEASES):
        return jsonify({"ok": True, "changed": False})            # nothing is tagged there: store nothing
    known = nt.known_screens(changelog.RELEASES)
    cookie = f"gf_new_{uid}"
    seen = {k: v for k, v in nt.parse_seen(request.cookies.get(cookie, "")).items() if k in known}
    seen[screen] = len(changelog.RELEASES)
    resp = jsonify({"ok": True, "changed": True})
    resp.headers["Cache-Control"] = "no-store"
    return _A.set_device_cookie(resp, cookie, nt.dump_seen(seen))
