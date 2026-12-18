"""Plans page (Free / Pro), the "I want Pro" request, and the admin buttons that switch Pro on or off.

No payment happens here. The owner is told about a request on the admin page, agrees the details with the person
outside the app, and then switches Pro on for a number of days. SQL is written out in full.
"""
import os

from flask import Blueprint, abort

bp = Blueprint("plans", __name__)

from app import (  # noqa: E402
    clip,
    current_user,
    flash,
    get_db,
    is_admin,
    is_demo,
    log_activity,
    login_required,
    plan_info,
    redirect,
    render_template,
    request,
    session,
    throttle_blocked,
    throttle_hit,
    url_for,
)
import plans as pl  # noqa: E402
import realdata  # noqa: E402


def _t(en, bn):
    return bn if session.get("lang") == "bn" else en


@bp.route("/plans")
@login_required
def plans_page():
    uid = current_user()["id"]
    conn = get_db()
    info = plan_info(conn, uid, is_admin(current_user()))
    req = conn.execute("SELECT id, note, status, created_at FROM plan_requests WHERE user_id=? ORDER BY id DESC LIMIT 1", (uid,)).fetchone()
    conn.close()
    return render_template("plans.html", info=info, req=req, free=pl.FREE, pro=pl.PRO,
                           price_text=(os.environ.get("PRO_PRICE_TEXT") or "").strip()[:200],
                           contact_text=(os.environ.get("UPGRADE_CONTACT") or "").strip()[:200])


@bp.route("/plans/request", methods=["POST"])
@login_required
def plans_request():
    if is_demo():
        flash(_t("Register a free account first; the demo account cannot ask for Pro.",
                 "আগে বিনামূল্যে অ্যাকাউন্ট খুলুন; ডেমো অ্যাকাউন্ট থেকে Pro চাওয়া যায় না।"), "error")
        return redirect(url_for("plans.plans_page"))
    uid = current_user()["id"]
    key = "planreq:%s" % uid
    if throttle_blocked(key, 5, 3600):
        flash(_t("Too many requests. Please try again later.", "অনেক বেশি অনুরোধ। একটু পরে আবার চেষ্টা করুন।"), "error")
        return redirect(url_for("plans.plans_page"))
    throttle_hit(key)
    conn = get_db()
    info = plan_info(conn, uid, is_admin(current_user()))
    if info["pro"]:
        conn.close()
        flash(_t("You already have Pro.", "আপনার Pro চালু আছে।"), "success")
        return redirect(url_for("plans.plans_page"))
    if conn.execute("SELECT 1 FROM plan_requests WHERE user_id=? AND status='open'", (uid,)).fetchone():
        conn.close()
        flash(_t("Your request is already waiting. We will contact you.", "আপনার অনুরোধ আগেই জমা আছে। আমরা যোগাযোগ করব।"), "success")
        return redirect(url_for("plans.plans_page"))
    conn.execute("INSERT INTO plan_requests (user_id, note) VALUES (?, ?)", (uid, clip(request.form.get("note"), 300)))
    conn.commit()
    conn.close()
    flash(_t("Request sent. We will contact you on the e-mail of this account.",
             "অনুরোধ পাঠানো হয়েছে। এই অ্যাকাউন্টের ইমেইলে যোগাযোগ করা হবে।"), "success")
    return redirect(url_for("plans.plans_page"))


# ── admin ─────────────────────────────────────────────────────────
def admin_data(conn, today):
    """Numbers and the open requests for the admin page (names and e-mail only, no records)."""
    pro_rows = conn.execute("SELECT id, name, email, plan_until FROM users WHERE plan='pro' AND role<>'demo' "
                            "ORDER BY plan_until DESC, id DESC LIMIT 100").fetchall()
    active = [r for r in pro_rows if pl.pro_active("pro", r["plan_until"], today)]
    reqs = conn.execute("SELECT r.id, r.note, r.created_at, u.name, u.email FROM plan_requests r JOIN users u ON u.id=r.user_id "
                        "WHERE r.status='open' ORDER BY r.id LIMIT 100").fetchall()
    return {"pro": active, "expired": len(pro_rows) - len(active), "requests": reqs, "choices": pl.GRANT_CHOICES}


def _admin_only():
    if not is_admin(current_user()):
        abort(404)                                    # same as the admin page: do not reveal it


def _back():
    return redirect(url_for("admin_panel") + "#plans")


def _find(conn, email):
    return conn.execute("SELECT id, email, plan, plan_until FROM users WHERE LOWER(email)=? AND role<>'demo'",
                        ((email or "").strip().lower(),)).fetchone()


@bp.route("/admin/plan/grant", methods=["POST"])
@login_required
def admin_grant():
    _admin_only()
    try:
        days = int(request.form.get("days", 0))
    except (TypeError, ValueError):
        days = 0
    conn = get_db()
    u = _find(conn, request.form.get("email"))
    if not u or not (1 <= days <= pl.MAX_GRANT_DAYS):
        conn.close()
        flash("No such user, or the number of days is not between 1 and %d." % pl.MAX_GRANT_DAYS, "error")
        return _back()
    today = realdata.bd_today().isoformat()
    until = pl.extend_until(u["plan_until"] if pl.pro_active(u["plan"], u["plan_until"], today) else "", today, days)
    conn.execute("UPDATE users SET plan='pro', plan_until=? WHERE id=?", (until, u["id"]))
    conn.execute("UPDATE plan_requests SET status='done' WHERE user_id=? AND status='open'", (u["id"],))
    conn.commit()
    conn.close()
    log_activity("plan_grant", u["email"], "pro until %s" % until)
    flash("Pro is on for %s until %s." % (u["email"], until), "success")
    return _back()


@bp.route("/admin/plan/revoke", methods=["POST"])
@login_required
def admin_revoke():
    _admin_only()
    conn = get_db()
    u = _find(conn, request.form.get("email"))
    if not u:
        conn.close()
        flash("No such user.", "error")
        return _back()
    conn.execute("UPDATE users SET plan='free', plan_until='' WHERE id=?", (u["id"],))
    conn.commit()
    conn.close()
    log_activity("plan_revoke", u["email"], "back to free")
    flash("%s is back on the Free plan." % u["email"], "success")
    return _back()


@bp.route("/admin/plan/request/<int:rid>/dismiss", methods=["POST"])
@login_required
def admin_dismiss(rid):
    _admin_only()
    conn = get_db()
    conn.execute("UPDATE plan_requests SET status='dismissed' WHERE id=? AND status='open'", (rid,))
    conn.commit()
    conn.close()
    return _back()
