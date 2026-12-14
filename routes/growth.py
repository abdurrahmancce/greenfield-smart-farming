"""Growth routes (blueprint). Shared helpers are imported from app.py, which registers this blueprint after defining them."""
from flask import Blueprint, jsonify

bp = Blueprint("growth", __name__)

from app import (
    USE_POSTGRES,
    clip,
    current_user,
    datetime,
    flash,
    get_db,
    login_required,
    owned_farm_id,
    redirect,
    render_template,
    request,
    to_int,
    url_for,
    valid_date,
)

# ══════════════════════════════════════════════════════════════════
#  CROP GROWTH TRACKER
# ══════════════════════════════════════════════════════════════════
@bp.route("/growth")
@login_required
def growth_page():
    uid = current_user()["id"]
    conn = get_db()
    ph = "%s" if USE_POSTGRES else "?"
    farms = conn.execute(
        f"SELECT id, farm_name, crop_type, planting_date FROM farms WHERE user_id={ph} ORDER BY farm_name", (uid,)
    ).fetchall()
    growth_records = conn.execute(
        f"""SELECT g.*, f.farm_name, f.crop_type FROM crop_growth g
            JOIN farms f ON g.farm_id=f.id
            WHERE g.user_id={ph} ORDER BY g.created_at DESC""", (uid,)
    ).fetchall()
    conn.close()
    import realdata
    today = realdata.bd_today().isoformat()
    farm_days = {f["id"]: realdata.expected_days(f["crop_type"], f["planting_date"]) for f in farms}
    return render_template("growth.html", farms=farms, records=growth_records, today=today, farm_days=farm_days)

@bp.route("/growth/add", methods=["POST"])
@login_required
def add_growth():
    from app import save_growth_entry
    conn = get_db()
    ok, msg = save_growth_entry(conn, current_user()["id"], request.form)
    conn.close()
    if request.headers.get("X-GF-Fetch"):
        return jsonify({"ok": ok, "msg": msg}), (200 if ok else 400)
    flash(msg, "success" if ok else "error")
    return redirect(url_for("growth.growth_page"))

@bp.route("/growth/update/<int:gid>", methods=["POST"])
@login_required
def update_growth(gid):
    uid = current_user()["id"]
    growth_stage = request.form.get("growth_stage","")
    notes        = request.form.get("notes","")
    conn = get_db()
    ph = "%s" if USE_POSTGRES else "?"
    conn.execute(
        f"UPDATE crop_growth SET growth_stage={ph}, notes={ph} WHERE id={ph} AND user_id={ph}",
        (growth_stage, notes, gid, uid)
    )
    conn.commit()
    conn.close()
    flash("✅ Growth stage updated.", "success")
    return redirect(url_for("growth.growth_page"))

@bp.route("/growth/delete/<int:gid>", methods=["POST"])
@login_required
def delete_growth(gid):
    uid = current_user()["id"]
    conn = get_db()
    ph = "%s" if USE_POSTGRES else "?"
    conn.execute(f"DELETE FROM crop_growth WHERE id={ph} AND user_id={ph}", (gid, uid))
    conn.commit()
    conn.close()
    flash("Growth record deleted.", "success")
    return redirect(url_for("growth.growth_page"))
