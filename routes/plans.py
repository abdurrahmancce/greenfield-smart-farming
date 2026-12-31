"""Plans page (Free / Pro), the "I want Pro" request, the payment note, and the admin buttons that switch Pro on or off.

No money moves through the app. The owner is told about a request on the admin page, agrees the details with the person
outside the app, and then switches Pro on for a number of days. SQL is written out in full.
"""
import os
import re

from datetime import date, timedelta

from flask import Blueprint, abort, jsonify

bp = Blueprint("plans", __name__)

import app as _A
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
import sections as fs  # noqa: E402

SEC_KEYS = pl.SECTIONS


def _t(en, bn):
    return bn if session.get("lang") == "bn" else en


def _open_requests(conn, uid):
    """The person's open Pro requests, by section ('' = asked before sections existed)."""
    out = {}
    for r in conn.execute("SELECT id, note, status, created_at, pay_method, pay_ref, pay_amount, section FROM plan_requests "
                          "WHERE user_id=? AND status='open' ORDER BY id DESC", (uid,)).fetchall():
        out.setdefault(r["section"] or "", r)
    return out


def _cards(conn, uid, info, open_reqs):
    """One card per farm section: its own plan, what Free and Pro allow there, and how much is used."""
    pb = conn.execute("SELECT kind FROM poultry_batches WHERE user_id=? AND status='open'", (uid,)).fetchall()
    lg = conn.execute("SELECT kind FROM livestock_groups WHERE user_id=? AND status='open'", (uid,)).fetchall()
    saved_n = conn.execute("SELECT COUNT(*) FROM saved_plans WHERE user_id=?", (uid,)).fetchone()[0]
    enabled = _A.section_state()[0]
    cards = []
    for k in SEC_KEYS:
        sec = info["sec"][k]
        card = {"key": k, "name_en": fs.name(k, False), "name_bn": fs.name(k, True), "icon": fs.icon(k), "pro": sec["pro"],
                "until": sec["until"], "all": sec["all"], "enabled": k in enabled, "req": open_reqs.get(k),
                "home": fs.home_path(k)}
        if k == "crop":
            card.update(kind="crop", used=info["scans_used"], limit_free=pl.FREE["scans_per_day"], limit_pro=pl.PRO["scans_per_day"],
                        limit_now=info["limits"]["scans_per_day"], saved_used=saved_n, saved_now=info["limits"]["saved_plans"],
                        saved_free=pl.FREE["saved_plans"], saved_pro=pl.PRO["saved_plans"])
        elif fs.module_of(k) == "poultry":
            card.update(kind="batches", used=sum(1 for r in pb if fs.section_of_poultry(r["kind"]) == k),
                        limit_free=pl.FREE["poultry_batches"], limit_pro=pl.PRO["poultry_batches"], limit_now=_A.unit_limit(info, k))
        else:
            card.update(kind="groups", used=sum(1 for r in lg if fs.section_of_livestock(r["kind"]) == k),
                        limit_free=pl.FREE["livestock_groups"], limit_pro=pl.PRO["livestock_groups"], limit_now=_A.unit_limit(info, k))
        cards.append(card)
    cards.sort(key=lambda c: (not c["enabled"], SEC_KEYS.index(c["key"])))     # the sections you use come first
    return cards


@bp.route("/plans")
@login_required
def plans_page():
    uid = current_user()["id"]
    conn = get_db()
    info = plan_info(conn, uid, is_admin(current_user()))
    open_reqs = _open_requests(conn, uid)
    cards = _cards(conn, uid, info, open_reqs)
    notices = conn.execute("SELECT id, kind, detail, created_at FROM notifications WHERE user_id=? AND is_read=0 ORDER BY id DESC LIMIT 5", (uid,)).fetchall()
    shown = []
    for n in notices:                                 # a Pro notice's detail is "end date|section"
        d = (n["detail"] or "").split("|")
        sec = d[1] if len(d) > 1 and d[1] in SEC_KEYS else ""
        shown.append({"kind": n["kind"], "until": d[0], "section": sec,
                      "name_en": fs.name(sec, False) if sec else "", "name_bn": fs.name(sec, True) if sec else ""})
    if notices:                                       # seen now: the dot on the Plans link goes away
        conn.execute("UPDATE notifications SET is_read=1 WHERE user_id=? AND is_read=0", (uid,))
        conn.commit()
    conn.close()
    return render_template("plans.html", info=info, cards=cards, notices=shown, free=pl.FREE, pro=pl.PRO,
                           open_reqs=open_reqs, any_open=bool(open_reqs),
                           req_any=next(iter(open_reqs.values()), None),
                           price_text=(os.environ.get("PRO_PRICE_TEXT") or "").strip()[:200],
                           prices={k: (os.environ.get("PRO_PRICE_" + k.upper()) or "").strip()[:200] for k in SEC_KEYS},
                           pay_info=_pay_info(),
                           contact_text=(os.environ.get("UPGRADE_CONTACT") or "").strip()[:200])


def _want_section():
    """The farm section a form is about: one of the five, or '' for a request made without choosing one."""
    v = (request.form.get("section") or "").strip().lower()
    return v if v in SEC_KEYS else ""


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
    section = _want_section()
    if (info["sec"][section]["pro"] if section else info["pro"]):
        conn.close()
        flash(_t("You already have Pro.", "আপনার Pro চালু আছে।"), "success")
        return redirect(url_for("plans.plans_page"))
    if conn.execute("SELECT 1 FROM plan_requests WHERE user_id=? AND status='open' AND section=?", (uid, section)).fetchone():
        conn.close()
        flash(_t("Your request is already waiting. We will contact you.", "আপনার অনুরোধ আগেই জমা আছে। আমরা যোগাযোগ করব।"), "success")
        return redirect(url_for("plans.plans_page"))
    note = clip(request.form.get("note"), 300)
    conn.execute("INSERT INTO plan_requests (user_id, note, section) VALUES (?, ?, ?)", (uid, note, section))
    conn.commit()
    conn.close()
    tagged = ("[%s] %s" % (fs.name(section, False), note)).strip() if section else note
    _A._run_bg(_A.send_plan_request_email, current_user()["name"], current_user()["email"], tagged)   # owner's inbox, in the background
    flash(_t("Request sent. We will contact you on the e-mail of this account.",
             "অনুরোধ পাঠানো হয়েছে। এই অ্যাকাউন্টের ইমেইলে যোগাযোগ করা হবে।"), "success")
    return redirect(url_for("plans.plans_page"))


def _pay_info():
    """How to pay, written by the owner in the PRO_PAY_INFO environment variable (for example the bKash number). Nothing is
    invented here: when it is not set, the page shows no payment form."""
    return (os.environ.get("PRO_PAY_INFO") or "").strip()[:240]


PAY_METHODS = ("bkash", "nagad", "rocket", "bank", "other")
_REF_RE = re.compile(r"^[A-Z0-9]{6,24}$")


@bp.route("/plans/payment", methods=["POST"])
@login_required
def plans_payment():
    """The person says how they paid (method + transaction ID). The owner checks it in the bKash/Nagad/bank app and then
    switches Pro on. One transaction ID can be used only once, by anybody."""
    if is_demo():
        flash(_t("Register a free account first.", "আগে বিনামূল্যে অ্যাকাউন্ট খুলুন।"), "error")
        return redirect(url_for("plans.plans_page"))
    if not _pay_info():
        flash(_t("Payment details are not set up yet. Press I want Pro and we will contact you.",
                 "পেমেন্টের তথ্য এখনো দেওয়া হয়নি। আমি Pro চাই চাপুন, আমরা যোগাযোগ করব।"), "error")
        return redirect(url_for("plans.plans_page"))
    u = current_user()
    uid = u["id"]
    key = "planpay:%s" % uid
    if throttle_blocked(key, 6, 3600):
        flash(_t("Too many tries. Please try again later.", "অনেকবার চেষ্টা হয়েছে। একটু পরে আবার চেষ্টা করুন।"), "error")
        return redirect(url_for("plans.plans_page"))
    throttle_hit(key)
    method = (request.form.get("method") or "").strip().lower()
    ref = re.sub(r"\s+", "", request.form.get("ref") or "").upper()
    from4 = re.sub(r"\D", "", request.form.get("from4") or "")[-4:]
    amount = _A.to_float(request.form.get("amount"), 0, 1000000) if (request.form.get("amount") or "").strip() else 0
    if method not in PAY_METHODS or not _REF_RE.match(ref) or amount is None:
        flash(_t("Please choose how you paid and type the transaction ID (6 to 24 letters or digits, no spaces).",
                 "কীভাবে দিয়েছেন তা বেছে নিন এবং লেনদেন আইডি লিখুন (৬ থেকে ২৪টা অক্ষর বা সংখ্যা, ফাঁকা ছাড়া)।"), "error")
        return redirect(url_for("plans.plans_page"))
    note = clip(request.form.get("note"), 300)
    section = _want_section()
    same = _t("That transaction ID was already submitted. If you think this is a mistake, contact us.",
              "এই লেনদেন আইডি আগেই জমা হয়েছে। ভুল মনে হলে আমাদের জানান।")
    conn = get_db()
    try:
        if conn.execute("SELECT 1 FROM plan_requests WHERE pay_ref=?", (ref,)).fetchone():
            conn.close()
            flash(same, "error")
            return redirect(url_for("plans.plans_page"))
        open_req = conn.execute("SELECT id FROM plan_requests WHERE user_id=? AND status='open' AND section=? ORDER BY id DESC LIMIT 1",
                                (uid, section)).fetchone()
        if open_req:
            conn.execute("UPDATE plan_requests SET pay_method=?, pay_ref=?, pay_amount=?, pay_from4=?, note=? WHERE id=?",
                         (method, ref, float(amount or 0), from4, note or "", open_req["id"]))
        else:
            conn.execute("INSERT INTO plan_requests (user_id, note, pay_method, pay_ref, pay_amount, pay_from4, section) VALUES (?,?,?,?,?,?,?)",
                         (uid, note or "", method, ref, float(amount or 0), from4, section))
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        conn.close()
        flash(same, "error")                       # the database index refused a second use of the same ID
        return redirect(url_for("plans.plans_page"))
    conn.close()
    log_activity("plan_payment", u["email"], "%s ...%s" % (method, ref[-4:]))
    _A._run_bg(_A.send_plan_request_email, u["name"], u["email"],
               "Payment submitted (%s)%s." % (method, (" for the " + fs.name(section, False) + " section") if section else ""))
    flash(_t("Thank you. We will check the payment and switch Pro on. You will see it here.",
             "ধন্যবাদ। আমরা পেমেন্ট যাচাই করে Pro চালু করব। এখানেই দেখতে পাবেন।"), "success")
    return redirect(url_for("plans.plans_page"))


# ── admin ─────────────────────────────────────────────────────────
def admin_data(conn, today):
    """Numbers and the open requests for the admin page (names and e-mail only, no records)."""
    rows = []                                          # one row per running or ended Pro: the all-sections plan and each section's plan
    for r in conn.execute("SELECT id, name, email, plan_until FROM users WHERE plan='pro' AND role<>'demo' "
                          "ORDER BY plan_until DESC, id DESC LIMIT 100").fetchall():
        rows.append({"name": r["name"], "email": r["email"], "section": "all", "label": "All sections", "plan_until": r["plan_until"] or ""})
    for r in conn.execute("SELECT s.section, s.plan_until, u.name, u.email FROM section_plans s JOIN users u ON u.id=s.user_id "
                          "WHERE u.role<>'demo' ORDER BY s.plan_until DESC, s.id DESC LIMIT 200").fetchall():
        rows.append({"name": r["name"], "email": r["email"], "section": r["section"], "label": fs.name(r["section"], False),
                     "plan_until": r["plan_until"] or ""})
    active = [r for r in rows if pl.pro_active("pro", r["plan_until"], today)]
    reqs = conn.execute("SELECT r.id, r.note, r.created_at, r.pay_method, r.pay_ref, r.pay_amount, r.pay_from4, r.section, u.name, u.email "
                        "FROM plan_requests r JOIN users u ON u.id=r.user_id "
                        "WHERE r.status='open' ORDER BY r.id LIMIT 100").fetchall()
    waiting = []
    for r in reqs:
        try:
            days = (date.fromisoformat(today) - date.fromisoformat(str(r["created_at"])[:10])).days
        except ValueError:
            days = 0
        sec = r["section"] if r["section"] in SEC_KEYS else ""
        waiting.append({"id": r["id"], "name": r["name"], "email": r["email"], "note": r["note"],
                        "created_at": r["created_at"], "days": max(days, 0), "pay_method": r["pay_method"] or "",
                        "pay_ref": r["pay_ref"] or "", "pay_amount": float(r["pay_amount"] or 0), "pay_from4": r["pay_from4"] or "",
                        "section": sec, "label": fs.name(sec, False) if sec else "Not chosen"})
    recent = conn.execute("SELECT action, target, detail, created_at FROM activity_log WHERE action IN ('plan_grant','plan_revoke') "
                          "ORDER BY id DESC LIMIT 10").fetchall()
    return {"pro": active, "expired": len(rows) - len(active), "requests": waiting, "choices": pl.GRANT_CHOICES, "recent": recent,
            "sections": [(k, fs.name(k, False)) for k in SEC_KEYS]}


def _admin_only():
    if not is_admin(current_user()):
        abort(404)                                    # same as the admin page: do not reveal it
    key = "planadmin:%s" % session.get("user_id")
    if throttle_blocked(key, 60, 600):                # a stuck button or a stolen session cannot flip plans in bulk
        abort(429)
    throttle_hit(key)


def _back():
    return redirect(url_for("admin_panel") + "#plans")


def _find(conn, email):
    return conn.execute("SELECT id, name, email, email_verified, role, plan, plan_until FROM users WHERE LOWER(email)=? AND role<>'demo'",
                        ((email or "").strip().lower(),)).fetchone()


def _grant_target():
    """'all' (the all-sections plan) or one of the five sections. Missing means 'all', as before sections existed."""
    v = (request.form.get("section") or "all").strip().lower()
    return v if v == "all" or v in SEC_KEYS else None


@bp.route("/admin/plan/grant", methods=["POST"])
@login_required
def admin_grant():
    _admin_only()
    try:
        days = int(request.form.get("days", 0))
    except (TypeError, ValueError):
        days = 0
    target = _grant_target()
    conn = get_db()
    u = _find(conn, request.form.get("email"))
    if not u or target is None or not (1 <= days <= pl.MAX_GRANT_DAYS):
        conn.close()
        flash("No such user, no such section, or the number of days is not between 1 and %d." % pl.MAX_GRANT_DAYS, "error")
        return _back()
    today = realdata.bd_today().isoformat()
    if target == "all":
        until = pl.extend_until(u["plan_until"] if pl.pro_active(u["plan"], u["plan_until"], today) else "", today, days)
        conn.execute("UPDATE users SET plan='pro', plan_until=? WHERE id=?", (until, u["id"]))
        conn.execute("UPDATE plan_requests SET status='done' WHERE user_id=? AND status='open'", (u["id"],))
        label, tag = "all sections", ""
    else:
        row = conn.execute("SELECT plan_until FROM section_plans WHERE user_id=? AND section=?", (u["id"], target)).fetchone()
        cur = row["plan_until"] if row and pl.pro_active("pro", row["plan_until"], today) else ""
        until = pl.extend_until(cur, today, days)
        if row:
            conn.execute("UPDATE section_plans SET plan_until=? WHERE user_id=? AND section=?", (until, u["id"], target))
        else:
            conn.execute("INSERT INTO section_plans (user_id, section, plan_until) VALUES (?,?,?)", (u["id"], target, until))
        conn.execute("UPDATE plan_requests SET status='done' WHERE user_id=? AND status='open' AND (section=? OR section='')", (u["id"], target))
        label, tag = fs.name(target, False), target
    old_day = (date.fromisoformat(today) - timedelta(days=30)).isoformat()
    conn.execute("DELETE FROM notifications WHERE user_id=? AND is_read=1 AND substr(created_at,1,10)<?", (u["id"], old_day))
    conn.execute("INSERT INTO notifications (user_id, kind, detail) VALUES (?, 'pro_on', ?)", (u["id"], "%s|%s" % (until, tag)))
    conn.commit()
    conn.close()
    log_activity("plan_grant", u["email"], "pro (%s) until %s" % (label, until))
    if not _A.needs_verification(u):                    # an address nobody confirmed gets no mail
        _A._run_bg(_A.send_pro_on_email, u["id"], u["email"], u["name"], until, "" if target == "all" else fs.name(target, False))
    flash("Pro (%s) is on for %s until %s." % (_A._esc(label), _A._esc(u["email"]), until), "success")
    return _back()


@bp.route("/admin/plan/revoke", methods=["POST"])
@login_required
def admin_revoke():
    _admin_only()
    target = _grant_target()
    conn = get_db()
    u = _find(conn, request.form.get("email"))
    if not u or target is None:
        conn.close()
        flash("No such user or section.", "error")
        return _back()
    if target == "all":                                  # everything: the all-sections plan and every section's plan
        conn.execute("UPDATE users SET plan='free', plan_until='' WHERE id=?", (u["id"],))
        conn.execute("DELETE FROM section_plans WHERE user_id=?", (u["id"],))
        detail, msg = "back to free", "%s is back on the Free plan in every section." % u["email"]
    else:
        conn.execute("DELETE FROM section_plans WHERE user_id=? AND section=?", (u["id"], target))
        detail, msg = "%s back to free" % target, "%s is back on Free in the %s section." % (u["email"], fs.name(target, False))
        if pl.pro_active(u["plan"], u["plan_until"], realdata.bd_today().isoformat()):
            msg += " They still have the all-sections plan; switch that off to end it."
    conn.commit()
    conn.close()
    log_activity("plan_revoke", u["email"], detail)
    flash(msg, "success")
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


# ── bell: tiny JSON the page asks for every minute while it is open ──
@bp.route("/api/notify")
@login_required
def api_notify():
    """Only counts about the signed-in person: unread notices for them and, for the owner, open Pro requests.
    No names, no e-mails, no text from other people."""
    u = current_user()
    key = "notify:%s" % u["id"]
    if throttle_blocked(key, 240, 600):
        r = jsonify({"error": "slow down"}); r.status_code = 429
        r.headers["Retry-After"] = "60"
        return r
    throttle_hit(key)
    conn = get_db()
    unread = conn.execute("SELECT COUNT(*) FROM notifications WHERE user_id=? AND is_read=0", (u["id"],)).fetchone()[0]
    me = conn.execute("SELECT plan, plan_until FROM users WHERE id=?", (u["id"],)).fetchone()
    req = conn.execute("SELECT id, status FROM plan_requests WHERE user_id=? ORDER BY id DESC LIMIT 1", (u["id"],)).fetchone()
    # sig changes whenever something on the Plans page would look different (plan, end date, request state)
    secs = ",".join("%s=%s" % (r["section"], r["plan_until"] or "") for r in
                    conn.execute("SELECT section, plan_until FROM section_plans WHERE user_id=? ORDER BY section", (u["id"],)).fetchall())
    sig = "u:%s:%s:%s:%s:%s" % ((me["plan"] if me else "") or "", (me["plan_until"] if me else "") or "",
                                req["id"] if req else 0, req["status"] if req else "", secs)
    admin = None
    if is_admin(u):
        admin = conn.execute("SELECT COUNT(*) FROM plan_requests WHERE status='open'").fetchone()[0]
        last_req = conn.execute("SELECT COALESCE(MAX(id),0) FROM plan_requests").fetchone()[0]
        last_act = conn.execute("SELECT COALESCE(MAX(id),0) FROM activity_log WHERE action IN ('plan_grant','plan_revoke')").fetchone()[0]
        sig += "|a:%s:%s:%s" % (admin, last_req, last_act)
    conn.close()
    r = jsonify({"admin": admin, "unread": int(unread), "sig": sig})
    r.headers["Cache-Control"] = "no-store"
    return r
