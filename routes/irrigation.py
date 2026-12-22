"""Irrigation routes (blueprint). Shared helpers are imported from app.py, which registers this blueprint after defining them."""
from flask import Blueprint

bp = Blueprint("irrigation", __name__)

from app import (
    _log,
    USE_POSTGRES,
    current_user,
    datetime,
    flash,
    get_db,
    get_weather,
    jsonify,
    login_required,
    redirect,
    render_template,
    request,
    save_irrigation_entry,
    url_for,
)

# ══════════════════════════════════════════════════════════════════
#  IRRIGATION LOG
# ══════════════════════════════════════════════════════════════════
@bp.route("/irrigation")
@login_required
def irrigation_page():
    uid = current_user()["id"]
    conn = get_db()
    ph = "%s" if USE_POSTGRES else "?"
    farms = conn.execute(
        f"SELECT id, farm_name, crop_type FROM farms WHERE user_id={ph} ORDER BY farm_name", (uid,)
    ).fetchall()
    logs = conn.execute(
        f"""SELECT i.*, f.farm_name FROM irrigation_log i
            JOIN farms f ON i.farm_id=f.id
            WHERE i.user_id={ph} ORDER BY i.date DESC LIMIT 50""", (uid,)
    ).fetchall()
    # Weather hint from the shared cached forecast (no extra call to the weather service on this page)
    weather_tip = ""
    try:
        wx = get_weather("Chittagong")
        if wx.get("source") == "live" and wx.get("forecast"):
            mm = round(sum(d.get("rain", 0) or 0 for d in wx["forecast"][:2]), 1)
            weather_tip = ("\U0001F327\uFE0F Rain in the forecast for today and tomorrow (about %s mm): irrigation may not be needed." % mm
                           if mm >= 1 else "\u2600\uFE0F No significant rain in the forecast for today and tomorrow.")
    except Exception:
        _log.debug("ignored error", exc_info=True)
    conn.close()
    today = datetime.now().strftime("%Y-%m-%d")
    return render_template("irrigation.html", farms=farms, logs=logs, weather_tip=weather_tip, today=today)

@bp.route("/irrigation/add", methods=["POST"])
@login_required
def add_irrigation():
    uid = current_user()["id"]
    conn = get_db()
    ok, msg = save_irrigation_entry(conn, uid, request.form)
    conn.close()
    if request.headers.get("X-GF-Fetch"):
        return jsonify({"ok": ok, "msg": msg}), (200 if ok else 400)
    flash(msg, "success" if ok else "error")
    return redirect(url_for("irrigation.irrigation_page"))

@bp.route("/irrigation/delete/<int:iid>", methods=["POST"])
@login_required
def delete_irrigation(iid):
    uid = current_user()["id"]
    conn = get_db()
    ph = "%s" if USE_POSTGRES else "?"
    conn.execute(f"DELETE FROM irrigation_log WHERE id={ph} AND user_id={ph}", (iid, uid))
    conn.commit()
    conn.close()
    flash("Log deleted.", "success")
    return redirect(url_for("irrigation.irrigation_page"))
