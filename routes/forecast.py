"""Forecast routes (blueprint). Shared helpers are imported from app.py, which registers this blueprint after defining them."""
from urllib.parse import urlencode

from flask import Blueprint

import forecast as fc

bp = Blueprint("forecast", __name__)

from app import (
    _MARKET_FALLBACK,
    _utcnow_str,
    clip,
    current_user,
    datetime,
    farm_tasks,
    flash,
    get_db,
    is_admin,
    is_demo,
    login_required,
    owned_farm_id,
    plan_info,
    redirect,
    render_template,
    request,
    session,
    throttle_blocked,
    throttle_hit,
    timedelta,
    timezone,
    to_float,
    url_for,
)

# ══════════════════════════════════════════════════════════════════
#  YIELD + PROFIT/LOSS FORECAST  (transparent arithmetic - see forecast.py)
# ══════════════════════════════════════════════════════════════════
def _price_for(conn, uid, ck, override):
    """(price per kg, source tag, note) - the farmer's own number first, then their last recorded price, then a haircut reference."""
    if override and override > 0:
        return override, "yours", ""
    word = fc.PRICE_MATCH.get(ck)
    if word:
        rows = conn.execute("SELECT crop, price, day FROM price_history WHERE user_id=? AND source='manual' ORDER BY day DESC, id DESC",
                            (uid,)).fetchall()
        for r in rows:
            if word in (r["crop"] or "").lower():
                return float(r["price"]), "recorded", r["day"]
    ref = fc.reference_price(ck, _MARKET_FALLBACK)
    if ref:
        return round(ref * fc.FARMGATE_FACTOR, 1), "reference", f"{int(fc.FARMGATE_FACTOR * 100)}% of ৳{ref:g}"
    return None, "", ""

def forecast_rows(uid):
    conn = get_db()
    farms = [dict(r) for r in conn.execute("SELECT id, farm_name, crop_type, area, planting_date, status FROM farms WHERE user_id=? ORDER BY farm_name", (uid,)).fetchall()]
    inputs = {r["farm_id"]: dict(r) for r in conn.execute("SELECT * FROM forecast_inputs WHERE user_id=?", (uid,)).fetchall()}
    rows = []
    for f in farms:
        ck = farm_tasks.crop_key(f["crop_type"])
        t = {r["type"]: float(r["s"] or 0) for r in conn.execute(
            "SELECT type, SUM(amount) AS s FROM expense_log WHERE farm_id=? AND user_id=? GROUP BY type", (f["id"], uid)).fetchall()}
        inp = inputs.get(f["id"], {})
        price, psrc, pnote = _price_for(conn, uid, ck, inp.get("price_per_kg"))
        try:
            area = float(f["area"] or 0)
        except (TypeError, ValueError):
            area = 0.0
        res = fc.forecast_farm(ck, area, price, t.get("expense", 0.0), t.get("income", 0.0),
                               inp.get("yield_per_acre"), inp.get("remaining_cost"))
        g = conn.execute("SELECT harvest_date FROM crop_growth WHERE farm_id=? AND user_id=? ORDER BY id DESC LIMIT 1", (f["id"], uid)).fetchone()
        harvest = (g["harvest_date"] if g and g["harvest_date"] else "")
        if not harvest and f.get("planting_date") and ck in farm_tasks.EXPECTED_DAYS:
            pd_ = farm_tasks._d(f["planting_date"])
            if pd_:
                harvest = (pd_ + timedelta(days=farm_tasks.EXPECTED_DAYS[ck])).isoformat()
        today_bd = (datetime.now(timezone.utc) + timedelta(hours=6)).date().isoformat()
        rows.append({"farm": f, "ck": ck, "fc": res, "price_src": psrc, "price_note": pnote, "inp": inp,
                     "income_so_far": t.get("income", 0.0), "harvest": harvest,
                     "season": fc.season_of(ck, f.get("planting_date")),
                     "check": fc.actual_check(t.get("income", 0.0), (res.get("revenue") or [0, 0])[1] if res.get("ok") else 0, harvest, today_bd)})
    conn.close()
    return rows

@bp.route("/forecast")
@login_required
def forecast_page():
    rows = forecast_rows(session["user_id"])
    ok = [r["fc"] for r in rows if r["fc"]["ok"]]
    tot = None
    if ok:
        tot = {"partial": any(not x["costs_known"] for x in ok),
               "profit": [sum(x["profit"][i] for x in ok) for i in range(3)],
               "income": [sum(x["income_total"][i] for x in ok) for i in range(3)],
               "cost": sum(x["cost"] for x in ok), "n": len(ok)}
    return render_template("forecast.html", rows=rows, tot=tot, seasons=fc.season_summary(rows), factor=int(fc.FARMGATE_FACTOR * 100),
                           spread=int(fc.SPREAD * 100), maund=int(fc.MAUND_KG))

@bp.route("/forecast/save", methods=["POST"])
@login_required
def forecast_save():
    uid = session["user_id"]
    conn = get_db()
    fid = owned_farm_id(conn, uid, request.form.get("farm_id"))
    if fid is None:
        conn.close(); flash("Farm not found.", "error"); return redirect(url_for("forecast.forecast_page"))
    def num(name, hi):
        raw = (request.form.get(name) or "").strip()
        return (to_float(raw, 0, hi), bool(raw))
    y, y_given = num("yield_per_acre", 100000)
    p, p_given = num("price_per_kg", 100000)
    c, c_given = num("remaining_cost", 1e9)
    if (y_given and y is None) or (p_given and p is None) or (c_given and c is None):
        conn.close(); flash("Please enter valid positive numbers.", "error"); return redirect(url_for("forecast.forecast_page"))
    # empty field = "use the default"; store NULL
    conn.execute("DELETE FROM forecast_inputs WHERE user_id=? AND farm_id=?", (uid, fid))
    if y or p or c_given:          # "0" is a real answer for costs still to come ("nothing left to spend")
        conn.execute("INSERT INTO forecast_inputs (user_id, farm_id, yield_per_acre, price_per_kg, remaining_cost, updated_at) VALUES (?,?,?,?,?,?)",
                     (uid, fid, y or None, p or None, c if c_given else None, _utcnow_str()))
    conn.commit(); conn.close()
    flash("Forecast inputs saved.", "success")
    return redirect(url_for("forecast.forecast_page") + f"#farm{fid}")


# ══════════════════════════════════════════════════════════════════
#  PLAN BEFORE PLANTING  (same arithmetic, for a field that is not planted yet; read-only, nothing is stored)
# ══════════════════════════════════════════════════════════════════
PLAN_CROPS = {
    "rice": ("Rice (milled)", "ধান (চাল হিসেবে)"), "wheat": ("Wheat", "গম"), "potato": ("Potato", "আলু"),
    "tomato": ("Tomato", "টমেটো"), "maize": ("Maize", "ভুট্টা"), "mustard": ("Mustard", "সরিষা"),
    "onion": ("Onion", "পেঁয়াজ"), "brinjal": ("Brinjal", "বেগুন"), "lentil": ("Lentil", "মসুর"),
    "jute": ("Jute (fibre)", "পাট (আঁশ)"), "garlic": ("Garlic", "রসুন"), "ginger": ("Ginger", "আদা"),
    "chilli": ("Chilli", "মরিচ"),
}
PLAN_COST_LABELS = {
    "seed": ("Seed / seedlings", "বীজ / চারা"), "fertilizer": ("Fertiliser", "সার"), "labour": ("Labour", "শ্রমিক"),
    "irrigation": ("Irrigation / fuel", "সেচ / জ্বালানি"), "pesticide": ("Pesticide", "কীটনাশক"),
    "other": ("Other (land prep, harvest, transport)", "অন্যান্য (জমি তৈরি, ফসল তোলা, পরিবহন)"),
}

def _run_plan(uid, args):
    """Read the plan inputs (from the address bar or a form), check them and do the arithmetic.
    Returns (state, result, error, price_src, price_note)."""
    ck = (args.get("crop") or "").strip().lower()
    state = {"crop": ck, "area": args.get("area", ""), "price": args.get("price", ""), "yield": args.get("yield", ""),
             "costs": {k: args.get(k, "") for k in fc.PLAN_COSTS}}
    result, error, price_src, price_note = None, "", "", ""
    if ck:
        area = to_float(args.get("area"), 0.01, 100000)
        raw_price, raw_yield = (args.get("price") or "").strip(), (args.get("yield") or "").strip()
        price_in = to_float(raw_price, 0, 100000) if raw_price else None
        yield_in = to_float(raw_yield, 0, 100000) if raw_yield else None
        costs, bad_cost = {}, False
        for k in fc.PLAN_COSTS:
            raw = (args.get(k) or "").strip()
            if not raw:
                continue
            v = to_float(raw, 0, 1e9)
            if v is None:
                bad_cost = True
            else:
                costs[k] = v
        if ck not in PLAN_CROPS or ck not in fc.YIELD_KG_PER_ACRE:
            error = "crop"
        elif area is None:
            error = "area"
        elif (raw_price and price_in is None) or (raw_yield and yield_in is None) or bad_cost:
            error = "number"
        else:
            conn = get_db()
            price, price_src, price_note = _price_for(conn, uid, ck, price_in)
            conn.close()
            result = fc.plan_crop(ck, area, price, costs, yield_in)
            if not result["ok"]:
                error, result = result["reason"], None
    return state, result, error, price_src, price_note


def _plan_query(state):
    """The inputs as a short address-bar query, built only from what was already checked."""
    q = {"crop": state["crop"], "area": state["area"], "price": state["price"], "yield": state["yield"]}
    q.update(state["costs"])
    return urlencode({k: str(v).strip()[:20] for k, v in q.items() if str(v).strip()})


@bp.route("/planner")
@login_required
def planner_page():
    uid = session["user_id"]
    state, result, error, price_src, price_note = _run_plan(uid, request.args)
    conn = get_db()
    info = plan_info(conn, uid, is_admin(current_user()))
    saved = conn.execute("SELECT id, name, crop, query, area, revenue, cost, profit_low, profit_typ, profit_high, created_at "
                         "FROM saved_plans WHERE user_id=? ORDER BY id DESC LIMIT 100", (uid,)).fetchall()
    conn.close()
    best = None
    for r in saved:                                   # the plan that earns most per acre, for the star in the comparison
        if (r["area"] or 0) > 0 and (best is None or (r["profit_typ"] / r["area"]) > best[0]):
            best = ((r["profit_typ"] / r["area"]), r["id"])
    return render_template("planner.html", crops=PLAN_CROPS, cost_labels=PLAN_COST_LABELS, cost_keys=fc.PLAN_COSTS,
                           s=state, r=result, error=error, price_src=price_src, price_note=price_note,
                           compare=fc.compare_crops(_MARKET_FALLBACK), factor=int(fc.FARMGATE_FACTOR * 100),
                           spread=int(fc.SPREAD * 100), maund=int(fc.MAUND_KG), unverified=fc.UNVERIFIED,
                           saved=saved, saved_limit=info["limits"]["saved_plans"], is_pro=info["pro"],
                           best_id=(best[1] if best and len(saved) > 1 else None), can_save=not is_demo())


@bp.route("/planner/save", methods=["POST"])
@login_required
def planner_save():
    if is_demo():
        flash("Register a free account first; the demo account cannot save plans.", "error")
        return redirect(url_for("forecast.planner_page"))
    uid = session["user_id"]
    key = "plansave:%s" % uid
    if throttle_blocked(key, 30, 3600):
        flash("Too many saves. Please try again later.", "error")
        return redirect(url_for("forecast.planner_page"))
    throttle_hit(key)
    state, result, error, _src, _note = _run_plan(uid, request.form)
    if not result:
        flash("This plan could not be saved: please check the crop, land size and numbers.", "error")
        return redirect(url_for("forecast.planner_page"))
    query = _plan_query(state)
    back = url_for("forecast.planner_page") + ("?" + query if query else "")
    conn = get_db()
    info = plan_info(conn, uid, is_admin(current_user()))
    n = conn.execute("SELECT COUNT(*) FROM saved_plans WHERE user_id=?", (uid,)).fetchone()[0]
    limit = info["limits"]["saved_plans"]
    if n >= limit:
        conn.close()
        flash("You have %d saved plans, the most your plan allows. Delete one first%s." %
              (n, "" if info["pro"] else ", or ask for Pro on the Plans page for more"), "error")
        return redirect(back)
    ck = state["crop"]
    name = clip(request.form.get("name"), 60) or ("%s · %g ac" % (PLAN_CROPS[ck][0], result["area"]))
    conn.execute("INSERT INTO saved_plans (user_id, name, crop, query, area, revenue, cost, profit_low, profit_typ, profit_high) "
                 "VALUES (?,?,?,?,?,?,?,?,?,?)",
                 (uid, name, ck, query, float(result["area"]), float(result["revenue"][1]), float(result["cost"] or 0),
                  float(result["profit"][0]), float(result["profit"][1]), float(result["profit"][2])))
    conn.commit()
    conn.close()
    flash("Plan saved.", "success")
    return redirect(back)


@bp.route("/planner/saved/<int:pid>/delete", methods=["POST"])
@login_required
def planner_saved_delete(pid):
    conn = get_db()
    conn.execute("DELETE FROM saved_plans WHERE id=? AND user_id=?", (pid, session["user_id"]))
    conn.commit()
    conn.close()
    flash("Saved plan deleted.", "success")
    return redirect(url_for("forecast.planner_page"))
