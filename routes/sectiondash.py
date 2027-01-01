"""Dashboards for the animal farm sections (chicken, duck, cattle, goat).

One page per section that adds up only that section's own records: animals now, deaths, feed, eggs or milk, money,
today's to-do, vaccine reminders, a 30-day chart and one row per batch / group. Nothing is estimated: every number is
a sum of what the farmer typed, worked out by the same functions the batch and group pages use. No medical advice,
no "normal" figures. SQL is written out in full.
"""
from flask import Blueprint, abort

bp = Blueprint("section_dash", __name__)

from app import (  # noqa: E402
    current_user,
    get_db,
    login_required,
    render_template,
    section_state,
    set_section,
    session,
    url_for,
)
import livestock_calc as lc  # noqa: E402
import poultry_calc as pc  # noqa: E402
import realdata  # noqa: E402
import sections as fs  # noqa: E402
import statement as st  # noqa: E402

ANIMAL = ("chicken", "duck", "cattle", "goat")


def _load(conn, uid, module, kinds):
    """Rows of this person's batches / groups of the given kinds, with every child row (one query per table)."""
    if module == "poultry":
        units = conn.execute("SELECT * FROM poultry_batches WHERE user_id=? ORDER BY CASE status WHEN 'open' THEN 0 ELSE 1 END, "
                             "start_date DESC, id DESC", (uid,)).fetchall()
        logs = conn.execute("SELECT * FROM poultry_logs WHERE user_id=?", (uid,)).fetchall()
        money = conn.execute("SELECT * FROM poultry_money WHERE user_id=?", (uid,)).fetchall()
        health = conn.execute("SELECT h.*, b.name AS unit_name, b.status AS unit_status FROM poultry_health h "
                              "JOIN poultry_batches b ON b.id=h.batch_id WHERE h.user_id=?", (uid,)).fetchall()
        weights = conn.execute("SELECT * FROM poultry_weights WHERE user_id=?", (uid,)).fetchall()
        fk = "batch_id"
    else:
        units = conn.execute("SELECT * FROM livestock_groups WHERE user_id=? ORDER BY CASE status WHEN 'open' THEN 0 ELSE 1 END, "
                             "start_date DESC, id DESC", (uid,)).fetchall()
        logs = conn.execute("SELECT * FROM livestock_logs WHERE user_id=?", (uid,)).fetchall()
        money = conn.execute("SELECT * FROM livestock_money WHERE user_id=?", (uid,)).fetchall()
        health = conn.execute("SELECT h.*, g.name AS unit_name, g.status AS unit_status FROM livestock_health h "
                              "JOIN livestock_groups g ON g.id=h.group_id WHERE h.user_id=?", (uid,)).fetchall()
        weights = conn.execute("SELECT * FROM livestock_weights WHERE user_id=?", (uid,)).fetchall()
        fk = "group_id"
    units = [u for u in units if u["kind"] in kinds]
    ids = {u["id"] for u in units}
    pick = lambda rows: [r for r in rows if r[fk] in ids]
    return units, pick(logs), pick(money), pick(health), pick(weights), fk


@bp.route("/section/<key>/dashboard")
@login_required
def section_dashboard(key):
    if key not in ANIMAL:
        abort(404)
    enabled, _cur, _chosen = section_state()
    if key not in enabled:
        abort(404)                                    # a section the person switched off has no dashboard to show
    set_section(key)
    uid = current_user()["id"]
    module = fs.module_of(key)
    poultry = module == "poultry"
    calc = pc if poultry else lc
    kinds = fs.kinds_of(key)
    today = realdata.bd_today()
    conn = get_db()
    units, logs, money, health, weights, fk = _load(conn, uid, module, kinds)
    money_card = st.card_data(conn, uid, key, today, session.get("lang") == "bn")
    conn.close()

    rows, tot = [], {"alive": 0, "initial": 0, "deaths": 0, "feed": 0.0, "eggs": 0, "milk": 0.0, "revenue": 0.0, "cost": 0.0,
                     "profit": 0.0, "feed_left": 0.0, "eggs_left": 0, "milk_left": 0.0, "open": 0, "counts_off": False}
    have_feed_left = have_eggs_left = have_milk_left = False
    for u in units:
        mine = lambda xs: [x for x in xs if x[fk] == u["id"]]
        s = calc.summarize(u, mine(logs), mine(health), mine(money), mine(weights), today)
        is_open = u["status"] == "open"
        tot["initial"] += s["initial"] + (s.get("births") or 0)
        tot["deaths"] += s["deaths"]
        tot["feed"] += s["feed_kg"]
        tot["revenue"] += s["revenue"]; tot["cost"] += s["total_cost"]; tot["profit"] += s["profit"]
        tot["counts_off"] = tot["counts_off"] or s["counts_off"]
        if poultry:
            tot["eggs"] += s["eggs"]
            if s["eggs_left"] is not None:
                tot["eggs_left"] += s["eggs_left"]; have_eggs_left = True
        else:
            tot["milk"] += s["milk_l"]
            if s.get("milk_left_l") is not None:
                tot["milk_left"] += s["milk_left_l"]; have_milk_left = True
        if is_open:
            tot["open"] += 1
            tot["alive"] += max(s["alive"], 0)
            if s["feed_left_kg"] is not None:
                tot["feed_left"] += s["feed_left_kg"]; have_feed_left = True
        has_today = any(str(r["log_date"])[:10] == today.isoformat() for r in mine(logs))
        rows.append({"u": u, "s": s, "open": is_open, "no_record_today": is_open and not has_today,
                     "kind_name": calc.label(calc.KIND_LABEL, u["kind"], False), "kind_name_bn": calc.label(calc.KIND_LABEL, u["kind"], True)})
    for k in ("feed", "revenue", "cost", "profit", "milk", "feed_left", "milk_left"):
        tot[k] = round(tot[k], 2)
    mortality = round(tot["deaths"] * 100.0 / tot["initial"], 1) if tot["initial"] else None

    open_ids = {r["u"]["id"] for r in rows if r["open"]}
    open_health = [h for h in health if h[fk] in open_ids]
    due = calc.reminders(open_health, today)
    milk_kind = any(r["s"].get("milk_kind") for r in rows) if not poultry else False
    egg_kind = poultry and any(r["u"]["kind"] not in pc.NO_EGG_KINDS for r in rows)
    if poultry:
        series = pc.daily_series(logs, today)
    else:
        series = lc.daily_series(logs, today, milk_kind)
    first_open = next((r["u"]["id"] for r in rows if r["open"]), rows[0]["u"]["id"] if rows else None)
    detail = "poultry.batch_page" if poultry else "livestock.group_page"
    return render_template(
        "section_dashboard.html", key=key, poultry=poultry, rows=rows, tot=tot, mortality=mortality, due=due,
        series=series, milk_kind=milk_kind, egg_kind=egg_kind, first_open=first_open, detail_endpoint=detail, unit_key=("bid" if poultry else "gid"),
        have_feed_left=have_feed_left, have_eggs_left=have_eggs_left, have_milk_left=have_milk_left,
        list_url=fs.list_path(key), health_label=calc.HEALTH_LABEL, label=calc.label,
        no_record=[r for r in rows if r["no_record_today"]], today=today.isoformat(),
        money=money_card, money_section=key, money_title=fs.name(key, session.get("lang") == "bn"))
