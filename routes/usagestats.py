"""Who uses which feature, and for how long: recorded per account, per day, per farm section.

What is stored: a day, the farm section the person was in, a feature name taken from the PAGE ADDRESS (see usage.py) and
two counters: seconds the page was actually in use, and how many times it was opened. Nothing the person types or reads
is stored. Time counts only while the page is visible and the person touched the screen in the last minute. One account
used on several devices adds up under that one e-mail. Only the owner (ADMIN_EMAILS) can open /admin/usage.
"""
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

from flask import Blueprint, abort, jsonify, request

bp = Blueprint("usagestats", __name__)

from app import (  # noqa: E402
    current_user,
    get_db,
    is_admin,
    login_required,
    render_template,
    throttle_blocked,
    throttle_hit,
)
import realdata  # noqa: E402
import sections as fs  # noqa: E402
import usage as us  # noqa: E402

MAX_SECS = 35               # one report covers about 30 seconds; never trust more than this
KEEP_DAYS = 180


@bp.route("/api/usage", methods=["POST"])
@login_required
def api_usage():
    u = current_user()
    if (u["role"] or "") == "demo":
        return jsonify(ok=True)
    key = "usage:%s" % u["id"]
    if throttle_blocked(key, 12, 60):
        return jsonify(ok=False), 429
    throttle_hit(key)
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(ok=False), 400
    section = data.get("section")
    raw = data.get("path")
    if section not in us.SECTIONS or not isinstance(raw, str):
        return jsonify(ok=True)
    parts = urlsplit(raw[:300])
    tab = (parse_qs(parts.query).get("tab") or [""])[0]
    feature = us.classify(parts.path, tab)
    try:
        secs = max(0, min(MAX_SECS, int(data.get("secs") or 0)))
    except (TypeError, ValueError):
        secs = 0
    views = 1 if data.get("view") else 0
    if feature is None or (secs == 0 and not views):
        return jsonify(ok=True)
    conn = get_db()
    conn.execute(
        "INSERT INTO feature_usage (user_id, day, section, feature, seconds, views) VALUES (?,?,?,?,?,?) "
        "ON CONFLICT (user_id, day, section, feature) DO UPDATE SET "
        "seconds = feature_usage.seconds + excluded.seconds, views = feature_usage.views + excluded.views",
        (u["id"], realdata.bd_today().isoformat(), section, feature, secs, views))
    conn.commit()
    conn.close()
    return jsonify(ok=True)


def _range(arg):
    days = int(arg) if arg in ("1", "7", "30") else 7
    today = realdata.bd_today()
    return days, today, today - timedelta(days=days - 1)


def collect(conn, start, q=""):
    """Add up the rows from `start` on. Returns totals, per-section, per-user and per-day figures."""
    rows = conn.execute(
        "SELECT f.user_id, f.day, f.section, f.feature, f.seconds, f.views, u.name, u.email "
        "FROM feature_usage f JOIN users u ON u.id = f.user_id "
        "WHERE f.day >= ? AND u.role <> 'demo' ORDER BY f.day LIMIT 30000", (start.isoformat(),)).fetchall()
    q = (q or "").strip().lower()
    secs_by_sec, users, per_day = {}, {}, {}
    total_secs = total_views = 0
    for r in rows:
        if q and q not in (r["email"] or "").lower() and q not in (r["name"] or "").lower():
            continue
        s, v = int(r["seconds"] or 0), int(r["views"] or 0)
        total_secs += s; total_views += v
        per_day[r["day"]] = per_day.get(r["day"], 0) + s
        sec = secs_by_sec.setdefault(r["section"], {"secs": 0, "views": 0, "users": set(), "features": {}})
        sec["secs"] += s; sec["views"] += v; sec["users"].add(r["user_id"])
        f = sec["features"].setdefault(r["feature"], {"secs": 0, "views": 0, "users": set()})
        f["secs"] += s; f["views"] += v; f["users"].add(r["user_id"])
        u = users.setdefault(r["user_id"], {"name": r["name"], "email": r["email"], "secs": 0, "views": 0, "last": "", "sections": {}})
        u["secs"] += s; u["views"] += v; u["last"] = max(u["last"], r["day"])
        us_sec = u["sections"].setdefault(r["section"], {"secs": 0, "views": 0, "features": {}})
        us_sec["secs"] += s; us_sec["views"] += v
        uf = us_sec["features"].setdefault(r["feature"], {"secs": 0, "views": 0})
        uf["secs"] += s; uf["views"] += v
    return {"rows": len(rows), "secs": total_secs, "views": total_views, "sections": secs_by_sec,
            "users": users, "per_day": per_day}


@bp.route("/admin/usage")
@login_required
def admin_usage():
    if not is_admin(current_user()):
        abort(404)                                    # do not even reveal that the page exists
    days, today, start = _range(request.args.get("days"))
    q = (request.args.get("q") or "")[:80]
    conn = get_db()
    conn.execute("DELETE FROM feature_usage WHERE day < ?", ((today - timedelta(days=KEEP_DAYS)).isoformat(),))
    conn.commit()
    agg = collect(conn, start, q)
    conn.close()
    sec_cards = []
    for key in us.SECTIONS:
        s = agg["sections"].get(key)
        feats = []
        if s:
            top = max([f["secs"] for f in s["features"].values()] + [1])
            for fk, f in sorted(s["features"].items(), key=lambda kv: (-kv[1]["secs"], -kv[1]["views"])):
                feats.append({"name": us.feature_name(fk, key), "secs": f["secs"], "time": us.fmt_secs(f["secs"]),
                              "views": f["views"], "users": len(f["users"]), "pct": round(100.0 * f["secs"] / top)})
        sec_cards.append({"key": key, "name": fs.name(key, False), "icon": fs.icon(key), "users": len(s["users"]) if s else 0,
                          "time": us.fmt_secs(s["secs"] if s else 0), "views": s["views"] if s else 0, "features": feats})
    user_rows = []
    for uid, u in sorted(agg["users"].items(), key=lambda kv: -kv[1]["secs"])[:300]:
        secs = []
        for key in us.SECTIONS:
            s = u["sections"].get(key)
            if not s:
                continue
            feats = [{"name": us.feature_name(fk, key), "time": us.fmt_secs(f["secs"]), "views": f["views"]}
                     for fk, f in sorted(s["features"].items(), key=lambda kv: -kv[1]["secs"])]
            secs.append({"key": key, "name": fs.name(key, False), "icon": fs.icon(key), "time": us.fmt_secs(s["secs"]), "features": feats})
        user_rows.append({"name": u["name"], "email": u["email"], "time": us.fmt_secs(u["secs"]), "views": u["views"],
                          "last": u["last"], "sections": secs})
    day_list = [(start + timedelta(days=i)) for i in range(days)]
    peak = max([agg["per_day"].get(d.isoformat(), 0) for d in day_list] + [1])
    bars = [{"label": d.strftime("%d %b"), "mins": round(agg["per_day"].get(d.isoformat(), 0) / 60.0),
             "pct": round(100.0 * agg["per_day"].get(d.isoformat(), 0) / peak)} for d in day_list]
    return render_template("admin_usage.html", days=days, q=q, start=start.isoformat(), today=today.isoformat(),
                           active_users=len(agg["users"]), total_time=us.fmt_secs(agg["secs"]), total_views=agg["views"],
                           sec_cards=sec_cards, user_rows=user_rows, bars=bars)
