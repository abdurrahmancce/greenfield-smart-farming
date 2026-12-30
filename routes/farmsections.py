"""Farm sections: "See your farm", the section switcher and the "What do you farm?" setting (rules in sections.py).

A section only changes what the screen shows (sidebar, dashboard, lists). It is not a security wall: every record
stays private to its owner either way, and nothing stored is moved or deleted when a section is switched on or off.
"""
from flask import Blueprint

bp = Blueprint("farm_sections", __name__)

import app as _A  # noqa: E402
from app import (  # noqa: E402
    flash,
    get_db,
    login_required,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
import sections as fs  # noqa: E402


def _t(en, bn):
    return bn if session.get("lang") == "bn" else en


def _counts(uid):
    """One short line of real numbers per section, straight from the person's own records."""
    conn = get_db()
    out = {}
    f = conn.execute("SELECT COUNT(*) AS n, COALESCE(SUM(area),0) AS a FROM farms WHERE user_id=?", (uid,)).fetchone()
    out["crop"] = {"units": f["n"], "extra": round(f["a"], 1)}
    pb = conn.execute("SELECT kind, status FROM poultry_batches WHERE user_id=?", (uid,)).fetchall()
    lg = conn.execute("SELECT kind, status FROM livestock_groups WHERE user_id=?", (uid,)).fetchall()
    for sec, rows in (("chicken", pb), ("duck", pb), ("cattle", lg), ("goat", lg)):
        ks = fs.kinds_of(sec)
        mine = [r for r in rows if r["kind"] in ks]
        out[sec] = {"units": len(mine), "open": sum(1 for r in mine if r["status"] == "open")}
    conn.close()
    return out


@bp.route("/farm")
@login_required
def see_your_farm():
    enabled, current, chosen = _A.section_state()
    counts = _counts(session["user_id"])
    bn = session.get("lang") == "bn"
    cards = [{"key": k, "name": fs.name(k, bn), "icon": fs.icon(k), "c": counts[k], "current": k == current} for k in enabled]
    others = [{"key": k, "name": fs.name(k, bn), "icon": fs.icon(k)} for k in fs.ORDER if k not in enabled]
    return render_template("farm_sections.html", cards=cards, others=others, chosen=chosen)


@bp.route("/section/<key>")
@login_required
def switch(key):
    enabled, _cur, _chosen = _A.section_state()
    if key not in enabled:
        flash(_t("That section is switched off. Turn it on here first.", "ওই সেকশনটা বন্ধ আছে। আগে এখানে চালু করুন।"), "error")
        return redirect(url_for("farm_sections.setup"))
    _A.set_section(key)
    if request.args.get("new"):                          # "New farm / batch / group" on See your farm: land on the add form
        return redirect((url_for("farms") if key == "crop" else fs.home_path(key)) + "#new")
    return redirect(fs.home_path(key))


@bp.route("/farm/setup", methods=["GET", "POST"])
@login_required
def setup():
    uid = session["user_id"]
    enabled, _cur, chosen = _A.section_state()
    if request.method == "POST":
        picked = fs.parse(",".join(request.form.getlist("sections")))
        if not picked:
            flash(_t("Tick at least one kind of farm.", "অন্তত একটা খামারের ধরন বেছে নিন।"), "error")
            return redirect(url_for("farm_sections.setup"))
        conn = get_db()
        conn.execute("UPDATE users SET farm_types=? WHERE id=?", (fs.dump(picked), uid))
        conn.commit()
        conn.close()
        _A.g.pop("_sec_state", None)
        _A.set_section(fs.pick_current(picked, session.get("section")))
        flash(_t("Saved. Your records are untouched; only the sections you see changed.",
                 "সংরক্ষিত হয়েছে। আপনার কোনো রেকর্ড বদলায়নি, শুধু কোন সেকশন দেখবেন সেটা বদলেছে।"))
        return redirect(url_for("farm_sections.see_your_farm"))
    bn = session.get("lang") == "bn"
    items = [{"key": k, "name": fs.name(k, bn), "icon": fs.icon(k), "on": k in enabled} for k in fs.ORDER]
    return render_template("farm_setup.html", items=items, chosen=chosen)
