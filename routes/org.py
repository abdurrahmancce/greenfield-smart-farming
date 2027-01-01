"""Organisation groups: a dealer, cooperative or NGO sees a SUMMARY of the farmers who chose to share it (see orgs.py).

Rules that are never bent:
  * an organisation account exists only when the owner switches it on (ADMIN_EMAILS), and the owner can close it again;
  * a farmer joins with the organisation's code AND an explicit tick, after being told exactly what is shared;
  * the organisation sees name, which sections have money entries, income, expenses and net per section, never notes, photos,
    phone, e-mail, or single entries;
  * the farmer can stop at any time and the organisation loses sight of them at once; the organisation can also remove a farmer;
  * closing an account on either side deletes the links.
SQL is written out in full (no f-string SQL).
"""
from flask import Blueprint, Response, abort

bp = Blueprint("org", __name__)

from app import (  # noqa: E402
    current_user,
    flash,
    get_db,
    is_admin,
    is_demo,
    log_activity,
    login_required,
    redirect,
    render_template,
    request,
    session,
    throttle_blocked,
    throttle_hit,
    url_for,
)
import exports  # noqa: E402
import orgs  # noqa: E402
import realdata  # noqa: E402
import sections as fs  # noqa: E402
import statement as st  # noqa: E402


def _bn():
    return session.get("lang") == "bn"


def _t(en, bn):
    return bn if _bn() else en


def _slow(key, limit, window, msg_en, msg_bn):
    """True (after telling the person) if this key did too much in the window."""
    if throttle_blocked(key, limit, window):
        flash(_t(msg_en, msg_bn), "error")
        return True
    throttle_hit(key)
    return False


@bp.app_context_processor
def _org_context():
    try:
        u = current_user()
        if not u:
            return {"is_org": False}
        conn = get_db()
        r = conn.execute("SELECT 1 FROM org_accounts WHERE user_id=?", (u["id"],)).fetchone()
        conn.close()
        return {"is_org": bool(r)}
    except Exception:
        return {"is_org": False}


# ── the farmer's side ───────────────────────────────────────────────────────
@bp.route("/sharing")
@login_required
def sharing_page():
    uid = current_user()["id"]
    conn = get_db()
    links = conn.execute("SELECT l.id, l.created_at, a.org_name FROM org_links l JOIN org_accounts a ON a.id=l.org_id "
                         "WHERE l.farmer_id=? ORDER BY l.id DESC", (uid,)).fetchall()
    conn.close()
    return render_template("sharing.html", links=links, demo=is_demo())


@bp.route("/sharing/join", methods=["POST"])
@login_required
def sharing_join():
    if is_demo():
        flash(_t("This is switched off in the demo account.", "ডেমো অ্যাকাউন্টে এটি বন্ধ।"), "error")
        return redirect(url_for("org.sharing_page"))
    uid = current_user()["id"]
    if _slow("orgjoin:%s" % uid, 8, 600, "Too many tries. Please wait a few minutes.", "অনেকবার চেষ্টা হয়েছে। কয়েক মিনিট অপেক্ষা করুন।"):
        return redirect(url_for("org.sharing_page"))
    if request.form.get("agree") != "1":
        flash(_t("Please tick the box to confirm you understand what is shared.", "কী শেয়ার হবে তা বুঝেছেন, এই ঘরে টিক দিয়ে নিশ্চিত করুন।"), "error")
        return redirect(url_for("org.sharing_page"))
    code = orgs.clean_code(request.form.get("code"))
    conn = get_db()
    acct = conn.execute("SELECT id, user_id, org_name FROM org_accounts WHERE code=?", (code,)).fetchone() if code else None
    if not acct or acct["user_id"] == uid:                       # one message for a wrong code and for your own code
        conn.close()
        flash(_t("That code was not found. Check it with the organisation.", "এই কোড পাওয়া যায়নি। সংগঠনের কাছ থেকে আবার দেখে নিন।"), "error")
        return redirect(url_for("org.sharing_page"))
    have = conn.execute("SELECT id FROM org_links WHERE org_id=? AND farmer_id=?", (acct["id"], uid)).fetchone()
    n = conn.execute("SELECT COUNT(*) FROM org_links WHERE org_id=?", (acct["id"],)).fetchone()[0]
    if not have and n >= orgs.MAX_FARMERS:
        conn.close()
        flash(_t("This organisation's group is full. Ask them to contact us.", "এই সংগঠনের গ্রুপ পূর্ণ। তাদের আমাদের সাথে যোগাযোগ করতে বলুন।"), "error")
        return redirect(url_for("org.sharing_page"))
    if not have:
        conn.execute("INSERT INTO org_links (org_id, farmer_id) VALUES (?,?)", (acct["id"], uid))
        conn.commit()
    conn.close()
    log_activity("org_join", "", "farmer %s joined organisation %s" % (uid, acct["id"]))
    flash(_t("You now share a summary with %s. You can stop at any time." % acct["org_name"],
             "আপনি এখন %s-এর সাথে একটি সারাংশ শেয়ার করছেন। যেকোনো সময় বন্ধ করতে পারবেন।" % acct["org_name"]), "success")
    return redirect(url_for("org.sharing_page"))


@bp.route("/sharing/<int:lid>/stop", methods=["POST"])
@login_required
def sharing_stop(lid):
    uid = current_user()["id"]
    conn = get_db()
    conn.execute("DELETE FROM org_links WHERE id=? AND farmer_id=?", (lid, uid))       # only your own link can be removed here
    conn.commit()
    conn.close()
    flash(_t("Sharing stopped. The organisation can no longer see your summary.", "শেয়ার বন্ধ হয়েছে। সংগঠন আর আপনার সারাংশ দেখতে পাবে না।"), "success")
    return redirect(url_for("org.sharing_page"))


# ── the organisation's side ─────────────────────────────────────────────────
def _my_org(conn):
    u = current_user()
    return conn.execute("SELECT id, user_id, org_name, code FROM org_accounts WHERE user_id=?", (u["id"],)).fetchone()


def _panel(conn, acct, preset, start, end):
    """One row per linked farmer with per-section totals for the period. The same sums the farmer's own statement shows."""
    linked = conn.execute("SELECT l.id AS lid, u.id AS uid, u.name AS name FROM org_links l JOIN users u ON u.id=l.farmer_id "
                          "WHERE l.org_id=? AND u.role<>'demo' ORDER BY u.name, l.id LIMIT ?", (acct["id"], orgs.MAX_FARMERS)).fetchall()
    farmers, by_sec, income, expense = [], {}, 0.0, 0.0
    for f in linked:
        entries = st.collect(conn, f["uid"], start, end)
        secs = st.section_totals(entries)
        i = sum(x["income"] for x in secs); e = sum(x["expense"] for x in secs)
        farmers.append({"lid": f["lid"], "name": f["name"], "sections": secs, "income": i, "expense": e, "net": i - e,
                        "entries": sum(x["entries"] for x in secs)})
        income += i; expense += e
        for x in secs:
            t = by_sec.setdefault(x["key"], {"key": x["key"], "income": 0.0, "expense": 0.0, "farmers": 0})
            t["income"] += x["income"]; t["expense"] += x["expense"]; t["farmers"] += 1
    order = list(fs.ORDER) + ["other"]
    totals = [dict(by_sec[k], net=by_sec[k]["income"] - by_sec[k]["expense"]) for k in order if k in by_sec]
    return farmers, totals, income, expense


def _names():
    n = {k: fs.name(k, _bn()) for k in fs.ORDER}
    n["other"] = _t("Removed batches or groups", "রেকর্ড মুছে ফেলা হয়েছে এমন")
    return n


def _gate():
    """(conn, account) for a signed-in organisation; anybody else gets 404 so the page is not revealed."""
    conn = get_db()
    acct = _my_org(conn)
    if not acct:
        conn.close()
        abort(404)
    return conn, acct


@bp.route("/org")
@login_required
def org_page():
    conn, acct = _gate()
    uid = current_user()["id"]
    if throttle_blocked("orgpage:%s" % uid, 40, 600):
        conn.close()
        return render_template("org.html", acct=acct, busy=True, farmers=[], totals=[], income=0, expense=0,
                               preset="12m", start="", end="", names=_names())
    throttle_hit("orgpage:%s" % uid)
    a, b, preset = st.period(request.args.get("p", "12m"), None, None, realdata.bd_today())
    farmers, totals, income, expense = _panel(conn, acct, preset, a, b)
    conn.close()
    return render_template("org.html", acct=acct, busy=False, farmers=farmers, totals=totals, income=income, expense=expense,
                           preset=preset, start=a.isoformat(), end=b.isoformat(), names=_names())


@bp.route("/org/export.csv")
@login_required
def org_csv():
    conn, acct = _gate()
    uid = current_user()["id"]
    if throttle_blocked("orgcsv:%s" % uid, 20, 600):
        conn.close()
        abort(429)
    throttle_hit("orgcsv:%s" % uid)
    a, b, preset = st.period(request.args.get("p", "12m"), None, None, realdata.bd_today())
    farmers, totals, income, expense = _panel(conn, acct, preset, a, b)
    conn.close()
    names = {k: fs.name(k, False) for k in fs.ORDER}; names["other"] = "Removed batches or groups"
    rows = []
    for f in farmers:
        if not f["sections"]:
            rows.append([f["name"], "(no entries in this period)", 0, 0, 0])
        for x in f["sections"]:
            rows.append([f["name"], names[x["key"]], round(x["income"], 2), round(x["expense"], 2), round(x["net"], 2)])
    rows.append(["Total", "", round(income, 2), round(expense, 2), round(income - expense, 2)])
    return Response(exports.make_csv(["Farmer", "Section", "Income (BDT)", "Expenses (BDT)", "Net (BDT)"], rows), mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=greenfield-group-%s-to-%s.csv" % (a.isoformat(), b.isoformat()),
                             "Cache-Control": "no-store"})


@bp.route("/org/code/new", methods=["POST"])
@login_required
def org_new_code():
    conn, acct = _gate()
    for _ in range(5):
        code = orgs.new_code()
        if not conn.execute("SELECT 1 FROM org_accounts WHERE code=?", (code,)).fetchone():
            break
    conn.execute("UPDATE org_accounts SET code=? WHERE id=?", (code, acct["id"]))
    conn.commit()
    conn.close()
    flash(_t("A new join code is ready. The old code no longer works. Farmers already in the group stay.", "নতুন কোড তৈরি হয়েছে। পুরনো কোড আর কাজ করবে না। যারা আগে থেকে গ্রুপে আছেন তারা থাকবেন।"), "success")
    return redirect(url_for("org.org_page"))


@bp.route("/org/remove/<int:lid>", methods=["POST"])
@login_required
def org_remove(lid):
    conn, acct = _gate()
    conn.execute("DELETE FROM org_links WHERE id=? AND org_id=?", (lid, acct["id"]))      # only a farmer of THIS organisation
    conn.commit()
    conn.close()
    flash(_t("Removed from the group.", "গ্রুপ থেকে সরানো হয়েছে।"), "success")
    return redirect(url_for("org.org_page"))


# ── the owner's side: switch an organisation account on or off ──────────────
def _admin_only():
    if not is_admin(current_user()):
        abort(404)
    key = "orgadmin:%s" % session.get("user_id")
    if throttle_blocked(key, 60, 600):
        abort(429)
    throttle_hit(key)


@bp.route("/admin/orgs")
@login_required
def admin_orgs():
    if not is_admin(current_user()):
        abort(404)
    conn = get_db()
    rows = conn.execute("SELECT a.id, a.org_name, a.created_at, u.email, u.name, "
                        "(SELECT COUNT(*) FROM org_links l WHERE l.org_id=a.id) AS farmers "
                        "FROM org_accounts a JOIN users u ON u.id=a.user_id ORDER BY a.id DESC LIMIT 200").fetchall()
    conn.close()
    return render_template("admin_orgs.html", rows=rows)


@bp.route("/admin/orgs/enable", methods=["POST"])
@login_required
def admin_org_enable():
    _admin_only()
    name = orgs.clean_name(request.form.get("org_name"))
    email = (request.form.get("email") or "").strip().lower()
    conn = get_db()
    u = conn.execute("SELECT id, email, email_verified, role FROM users WHERE LOWER(email)=? AND role<>'demo'", (email,)).fetchone()
    if not u or not name:
        conn.close()
        flash("No such user, or the organisation name is empty.", "error")
        return redirect(url_for("org.admin_orgs"))
    if conn.execute("SELECT 1 FROM org_accounts WHERE user_id=?", (u["id"],)).fetchone():
        conn.execute("UPDATE org_accounts SET org_name=? WHERE user_id=?", (name, u["id"]))
    else:
        for _ in range(5):
            code = orgs.new_code()
            if not conn.execute("SELECT 1 FROM org_accounts WHERE code=?", (code,)).fetchone():
                break
        conn.execute("INSERT INTO org_accounts (user_id, org_name, code) VALUES (?,?,?)", (u["id"], name, code))
    conn.commit()
    conn.close()
    log_activity("org_enable", u["email"], "organisation account on")
    flash("Organisation account is on for the user.", "success")
    return redirect(url_for("org.admin_orgs"))


@bp.route("/admin/orgs/disable", methods=["POST"])
@login_required
def admin_org_disable():
    _admin_only()
    try:
        oid = int(request.form.get("id", 0))
    except (TypeError, ValueError):
        oid = 0
    conn = get_db()
    acct = conn.execute("SELECT id, user_id FROM org_accounts WHERE id=?", (oid,)).fetchone()
    if acct:
        conn.execute("DELETE FROM org_links WHERE org_id=?", (acct["id"],))      # nobody keeps sharing with a closed account
        conn.execute("DELETE FROM org_accounts WHERE id=?", (acct["id"],))
        conn.commit()
        log_activity("org_disable", "", "organisation %s closed" % acct["id"])
        flash("Organisation account closed and its links removed.", "success")
    conn.close()
    return redirect(url_for("org.admin_orgs"))
