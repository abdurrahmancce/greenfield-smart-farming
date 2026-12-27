"""Financial statement (a Pro feature): crop, poultry and cattle & goat money entries added up over a period, to print or download."""
from flask import Blueprint, Response

bp = Blueprint("statement", __name__)

import app as _A
from app import (  # noqa: E402
    current_user,
    flash,
    get_db,
    is_admin,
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
import exports  # noqa: E402
import realdata  # noqa: E402
import statement as st  # noqa: E402


def _bn():
    return session.get("lang") == "bn"


def _build(uid):
    today = realdata.bd_today()
    a, b, preset = st.period(request.args.get("p", "12m"), request.args.get("from"), request.args.get("to"), today)
    conn = get_db()
    entries = st.collect(conn, uid, a, b)
    areas = {}
    for f in conn.execute("SELECT farm_name, area FROM farms WHERE user_id=?", (uid,)).fetchall():
        areas[f["farm_name"]] = areas.get(f["farm_name"], 0) + float(f["area"] or 0)
    conn.close()
    return entries, st.summarize(entries, a, b, _bn(), areas), preset, today


def _is_pro(uid):
    conn = get_db()
    info = plan_info(conn, uid, is_admin(current_user()))
    conn.close()
    return bool(info["pro"])


def _locked():
    flash(("আর্থিক বিবরণী Pro প্ল্যানে পাওয়া যায়।" if _bn() else "The financial statement is part of the Pro plan."), "info")
    return redirect(url_for("statement.statement_page"))


def _busy(uid):
    key = "stmt:%s" % uid
    if throttle_blocked(key, 40, 600):
        flash(("অনেক বেশি অনুরোধ। একটু পরে আবার চেষ্টা করুন।" if _bn() else "Too many requests. Please try again in a few minutes."), "error")
        return True
    throttle_hit(key)
    return False


@bp.route("/statement")
@login_required
def statement_page():
    user = current_user()
    if not _is_pro(user["id"]):
        return render_template("statement.html", locked=True, s=None, preset="12m", p_from="", p_to="")
    if _busy(user["id"]):
        return redirect(url_for("plans.plans_page"))
    entries, s, preset, today = _build(user["id"])
    return render_template("statement.html", locked=False, s=s, preset=preset, p_from=s["start"], p_to=s["end"], today=today.isoformat())


@bp.route("/statement/print")
@login_required
def statement_print():
    user = current_user()
    if not _is_pro(user["id"]):
        return _locked()
    if _busy(user["id"]):
        return redirect(url_for("statement.statement_page"))
    entries, s, preset, today = _build(user["id"])
    return render_template("statement_print.html", s=s, user=user, today=today.isoformat())


@bp.route("/statement/export.csv")
@login_required
def statement_csv():
    user = current_user()
    if not _is_pro(user["id"]):
        return _locked()
    if _busy(user["id"]):
        return redirect(url_for("statement.statement_page"))
    entries, s, preset, today = _build(user["id"])
    head = ["Date", "Source", "Type", "Category", "Farm / batch / group", "Amount (BDT)", "Note"]
    rows = [[e["date"], {"crop": "Crops", "poultry": "Poultry", "livestock": "Cattle & goats"}[e["source"]], e["kind"], st.cat_label(e, False), e["ref"], round(e["amount"], 2), e["note"]]
            for e in sorted(entries, key=lambda e: e["date"])]
    for k, v in (("Total income", s["income"]), ("Total expenses", s["expense"]), ("Net (income minus expenses)", s["net"])):
        rows.append([s["end"], "Summary", "", k, "%s to %s" % (s["start"], s["end"]), round(v, 2), ""])
    return Response(exports.make_csv(head, rows), mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=greenfield-statement-%s-to-%s.csv" % (s["start"], s["end"]),
                             "Cache-Control": "no-store"})
