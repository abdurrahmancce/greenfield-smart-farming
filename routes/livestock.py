"""Cattle and goat routes (blueprint): groups, daily log, costs & sales, vaccines / health, weights, profit summary, CSV.

Everything is the farmer's own record. The app adds up what was typed; it gives no medical advice, no vaccine
schedule and no "normal" figures. Built the same way as the poultry module: one "saver" per kind of record is used by
the normal forms, the offline queue and the edit page, so every rule is written once. SQL is written out in full
(no string building) so the SQL-safety test can check it.
"""
from datetime import timedelta

from flask import Blueprint, Response, abort, jsonify

bp = Blueprint("livestock", __name__)

from app import (  # noqa: E402
    _claim_cid,
    clip,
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
    unit_limit,
    to_float,
    to_int,
    url_for,
    valid_date,
    section_for_module,
    ensure_section,
    set_section,
    section_state,
)
import sections as fs  # noqa: E402
import exports  # noqa: E402
import livestock_calc as lc  # noqa: E402
import realdata  # noqa: E402

MAX_GROUPS = 100             # per user
MAX_ROWS = 4000              # per table, per group
TABS = ("overview", "daily", "money", "health", "weights")


def _t(en, bn):
    return bn if session.get("lang") == "bn" else en


def _today():
    return realdata.bd_today()


# ── data access ───────────────────────────────────────────────────
def _group(conn, uid, gid):
    g = conn.execute("SELECT * FROM livestock_groups WHERE id=? AND user_id=?", (gid, uid)).fetchone()
    if not g:
        abort(404)
    return g


def _children(conn, uid, gid):
    logs = conn.execute("SELECT * FROM livestock_logs WHERE group_id=? AND user_id=? ORDER BY log_date DESC, id DESC",
                        (gid, uid)).fetchall()
    money = conn.execute("SELECT * FROM livestock_money WHERE group_id=? AND user_id=? ORDER BY rec_date DESC, id DESC",
                         (gid, uid)).fetchall()
    health = conn.execute("SELECT * FROM livestock_health WHERE group_id=? AND user_id=? ORDER BY rec_date DESC, id DESC",
                          (gid, uid)).fetchall()
    weights = conn.execute("SELECT * FROM livestock_weights WHERE group_id=? AND user_id=? ORDER BY rec_date DESC, id DESC",
                           (gid, uid)).fetchall()
    return logs, money, health, weights


def _summary(conn, uid, g):
    logs, money, health, weights = _children(conn, uid, g["id"])
    return lc.summarize(g, logs, health, money, weights, _today())


def _back(gid, tab):
    return redirect(url_for("livestock.group_page", gid=gid, tab=tab if tab in TABS else "overview"))


def _row_count(conn, table, uid, gid):
    sql = {
        "log": "SELECT COUNT(*) FROM livestock_logs WHERE group_id=? AND user_id=?",
        "money": "SELECT COUNT(*) FROM livestock_money WHERE group_id=? AND user_id=?",
        "health": "SELECT COUNT(*) FROM livestock_health WHERE group_id=? AND user_id=?",
        "weight": "SELECT COUNT(*) FROM livestock_weights WHERE group_id=? AND user_id=?",
    }[table]
    return conn.execute(sql, (gid, uid)).fetchone()[0]


def _date_for(group, raw, *, future_ok=False, max_future_days=400, from_start=False):
    """A real date, not in the future (unless allowed). Costs and health work may start up to 30 days before the
    animals arrived (shed, feed, a vet visit); anything about the animals themselves (deaths, births, feed given, milk,
    weights, animals sold) cannot be dated before they arrived (from_start=True)."""
    d = valid_date(raw)
    if not d:
        return None
    today = _today().isoformat()
    first = group["start_date"] if from_start else (lc._d(group["start_date"]) - timedelta(days=30)).isoformat()
    if d < first:
        return None
    if not future_ok and d > today:
        return None
    if future_ok and d > (_today() + timedelta(days=max_future_days)).isoformat():
        return None
    return d


# ── pages ─────────────────────────────────────────────────────────
@bp.route("/livestock")
@login_required
def livestock_page():
    uid = current_user()["id"]
    conn = get_db()
    groups = conn.execute("SELECT * FROM livestock_groups WHERE user_id=? ORDER BY CASE status WHEN 'open' THEN 0 ELSE 1 END, "
                          "start_date DESC, id DESC", (uid,)).fetchall()
    logs = conn.execute("SELECT * FROM livestock_logs WHERE user_id=?", (uid,)).fetchall()
    money = conn.execute("SELECT * FROM livestock_money WHERE user_id=?", (uid,)).fetchall()
    health = conn.execute("SELECT h.*, g.name AS group_name, g.status AS group_status FROM livestock_health h "
                          "JOIN livestock_groups g ON g.id=h.group_id WHERE h.user_id=?", (uid,)).fetchall()
    weights = conn.execute("SELECT * FROM livestock_weights WHERE user_id=?", (uid,)).fetchall()
    conn.close()
    today = _today()
    sec = section_for_module("livestock")
    if sec:
        allowed_kinds = fs.kinds_of(sec)
        groups = [g for g in groups if g["kind"] in allowed_kinds]
        ids = {g["id"] for g in groups}
        health = [h for h in health if h["group_id"] in ids]
    else:
        allowed_kinds = lc.KINDS

    def mine(rows, g):
        return [r for r in rows if r["group_id"] == g["id"]]

    cards, total_profit, open_n = [], 0.0, 0
    for g in groups:
        s = lc.summarize(g, mine(logs, g), mine(health, g), mine(money, g), mine(weights, g), today)
        cards.append({"g": g, "s": s})
        if g["status"] == "open":
            open_n += 1
        total_profit += s["profit"]
    due = lc.reminders([h for h in health if h["group_status"] == "open"], today)
    return render_template("livestock.html", cards=cards, due=due, open_n=open_n, total_profit=round(total_profit, 2),
                           today=today.isoformat(), kinds=allowed_kinds, kind_label=lc.KIND_LABEL, health_label=lc.HEALTH_LABEL,
                           label=lc.label)


@bp.route("/livestock/<int:gid>")
@login_required
def group_page(gid):
    uid = current_user()["id"]
    conn = get_db()
    g = _group(conn, uid, gid)
    logs, money, health, weights = _children(conn, uid, gid)
    conn.close()
    today = _today()
    s = lc.summarize(g, logs, health, money, weights, today)
    own = fs.section_of_livestock(g["kind"])
    if own in section_state()[0]:
        set_section(own)
    tab = request.args.get("tab", "overview")
    if tab not in TABS:
        tab = "overview"
    return render_template(
        "livestock_group.html", g=g, s=s, tab=tab, tabs=TABS, today=today.isoformat(),
        logs=logs[:120], money=money[:200], health=health[:200], weights=weights[:100],
        n_logs=len(logs), n_money=len(money),
        due=lc.reminders(health, today) if g["status"] == "open" else [],
        milk_ok=g["kind"] not in lc.NO_MILK_KINDS, label=lc.label,
        kind_label=lc.KIND_LABEL, exp_cats=lc.EXPENSE_CATS, exp_label=lc.EXPENSE_LABEL,
        inc_cats=lc.INCOME_CATS, inc_label=lc.INCOME_LABEL, health_kinds=lc.HEALTH_KINDS, health_label=lc.HEALTH_LABEL,
        kinds=lc.KINDS)


# ── groups ────────────────────────────────────────────────────────
@bp.route("/livestock/add", methods=["POST"])
@login_required
def add_group():
    uid = current_user()["id"]
    f = request.form
    name = clip(f.get("name"), 60)
    kind = f.get("kind") if f.get("kind") in lc.KINDS else None
    start = valid_date(f.get("start_date"))
    count = to_int(f.get("count"), 1, 100000)
    price = to_float(f.get("unit_cost"), 0, 10000000, 0.0)
    if not name or not kind or not start or count is None or start > _today().isoformat():
        flash(_t("Please give the group a name, a type, a start date that is not in the future, and the number of animals.",
                 "দলের নাম, ধরন, শুরুর তারিখ (ভবিষ্যতের নয়) আর পশুর সংখ্যা দিন।"), "error")
        return redirect(url_for("livestock.livestock_page"))
    conn = get_db()
    if conn.execute("SELECT COUNT(*) FROM livestock_groups WHERE user_id=?", (uid,)).fetchone()[0] >= MAX_GROUPS:
        conn.close()
        flash(_t("You have reached the limit of 100 groups. Delete an old one first.",
                 "১০০টা দলের সীমায় পৌঁছেছেন। আগে একটা পুরনো দল মুছুন।"), "error")
        return redirect(url_for("livestock.livestock_page"))
    own = fs.section_of_livestock(kind)           # Free and Pro are per section: cattle and goats count separately
    open_kinds = [r["kind"] for r in conn.execute("SELECT kind FROM livestock_groups WHERE user_id=? AND status='open'", (uid,)).fetchall()]
    open_n = sum(1 for k in open_kinds if fs.section_of_livestock(k) == own)
    allowed = unit_limit(plan_info(conn, uid, is_admin(current_user())), own)
    if open_n >= allowed:                         # only NEW groups are stopped; nothing already saved is touched
        conn.close()
        flash(_t("The Free plan of the %s section allows %d open groups. Close a finished group, or see the Plans page for Pro." % (fs.name(own, False), allowed),
                 "%s সেকশনের ফ্রি প্ল্যানে একসাথে %d টি চালু দল রাখা যায়। শেষ হওয়া দল বন্ধ করুন, অথবা Pro-র জন্য Plans পাতা দেখুন।" % (fs.name(own, True), allowed)), "error")
        return redirect(url_for("livestock.livestock_page"))
    conn.execute("INSERT INTO livestock_groups (user_id,name,kind,start_date,initial_count,unit_cost,notes) VALUES (?,?,?,?,?,?,?)",
                 (uid, name, kind, start, count, price, clip(f.get("notes"), 300)))
    conn.commit()
    row = conn.execute("SELECT id FROM livestock_groups WHERE user_id=? ORDER BY id DESC LIMIT 1", (uid,)).fetchone()
    own = fs.section_of_livestock(kind)
    ensure_section(conn, uid, own)
    set_section(own)
    conn.close()
    flash(_t("Group added. Now record what happens each day.", "দল যোগ হয়েছে। এখন প্রতিদিনের হিসাব লিখুন।"), "success")
    return _back(row["id"], "daily")


@bp.route("/livestock/<int:gid>/edit", methods=["POST"])
@login_required
def edit_group(gid):
    uid = current_user()["id"]
    conn = get_db()
    g = _group(conn, uid, gid)
    f = request.form
    name = clip(f.get("name"), 60) or g["name"]
    kind = f.get("kind") if f.get("kind") in lc.KINDS else g["kind"]
    start = valid_date(f.get("start_date")) or g["start_date"]
    count = to_int(f.get("count"), 1, 100000, g["initial_count"])
    price = to_float(f.get("unit_cost"), 0, 10000000, g["unit_cost"])
    problem = _group_conflict(conn, uid, g, start, count)
    if problem:
        conn.close()
        flash(problem, "error")
        return _back(gid, "overview")
    conn.execute("UPDATE livestock_groups SET name=?, kind=?, start_date=?, initial_count=?, unit_cost=?, notes=? "
                 "WHERE id=? AND user_id=?", (name, kind, start, count, price, clip(f.get("notes"), 300), gid, uid))
    conn.commit()
    conn.close()
    flash(_t("Group updated.", "দল হালনাগাদ হয়েছে।"), "success")
    return _back(gid, "overview")


def _group_conflict(conn, uid, g, start, count):
    """Changing the start date or the number of animals must not leave records that no longer make sense."""
    if start > _today().isoformat():
        return _t("The start date cannot be in the future.", "শুরুর তারিখ ভবিষ্যতের হতে পারে না।")
    s = _summary(conn, uid, g)
    used = s["deaths"] + s["sold_animals"] - s["births"]
    if count < used:
        return _t("%d animals are already recorded as dead or sold (after counting births), so the number cannot be less than that."
                  % used, "ইতিমধ্যে %d টি পশু মৃত বা বিক্রি লেখা আছে (জন্ম ধরে), তাই সংখ্যা এর কম হতে পারে না।" % used)
    firsts = [
        conn.execute("SELECT MIN(log_date) FROM livestock_logs WHERE group_id=? AND user_id=?", (g["id"], uid)).fetchone()[0],
        conn.execute("SELECT MIN(rec_date) FROM livestock_weights WHERE group_id=? AND user_id=?", (g["id"], uid)).fetchone()[0],
        conn.execute("SELECT MIN(rec_date) FROM livestock_money WHERE group_id=? AND user_id=? AND type='income' AND category='animals'",
                     (g["id"], uid)).fetchone()[0],
    ]
    firsts = [d for d in firsts if d]
    if firsts and start > min(firsts):
        return _t("A record is dated %s, before this start date. Edit or delete it first." % min(firsts),
                  "%s তারিখের একটা রেকর্ড এই শুরুর তারিখের আগে। আগে সেটা সম্পাদনা বা মুছুন।" % min(firsts))
    early = [
        conn.execute("SELECT MIN(rec_date) FROM livestock_money WHERE group_id=? AND user_id=?", (g["id"], uid)).fetchone()[0],
        conn.execute("SELECT MIN(rec_date) FROM livestock_health WHERE group_id=? AND user_id=?", (g["id"], uid)).fetchone()[0],
    ]
    early = [d for d in early if d]
    limit = (lc._d(start) - timedelta(days=30)).isoformat()
    if early and limit > min(early):
        return _t("A cost or health record is dated %s, more than 30 days before this start date. Edit or delete it first."
                  % min(early), "%s তারিখের একটা খরচ বা স্বাস্থ্য রেকর্ড শুরুর তারিখের ৩০ দিনের বেশি আগে। আগে সেটা সম্পাদনা বা মুছুন।" % min(early))
    return None


@bp.route("/livestock/<int:gid>/close", methods=["POST"])
@login_required
def close_group(gid):
    uid = current_user()["id"]
    conn = get_db()
    _group(conn, uid, gid)
    day = valid_date(request.form.get("closed_date")) or _today().isoformat()
    conn.execute("UPDATE livestock_groups SET status='closed', closed_date=? WHERE id=? AND user_id=?", (day, gid, uid))
    conn.commit()
    conn.close()
    flash(_t("Group closed. The final profit or loss is on the Overview.", "দল বন্ধ হয়েছে। চূড়ান্ত লাভ-ক্ষতি ওভারভিউতে আছে।"), "success")
    return _back(gid, "overview")


@bp.route("/livestock/<int:gid>/reopen", methods=["POST"])
@login_required
def reopen_group(gid):
    uid = current_user()["id"]
    conn = get_db()
    _group(conn, uid, gid)
    conn.execute("UPDATE livestock_groups SET status='open', closed_date='' WHERE id=? AND user_id=?", (gid, uid))
    conn.commit()
    conn.close()
    return _back(gid, "overview")


@bp.route("/livestock/<int:gid>/delete", methods=["POST"])
@login_required
def delete_group(gid):
    uid = current_user()["id"]
    conn = get_db()
    _group(conn, uid, gid)
    conn.execute("DELETE FROM livestock_logs WHERE group_id=? AND user_id=?", (gid, uid))
    conn.execute("DELETE FROM livestock_money WHERE group_id=? AND user_id=?", (gid, uid))
    conn.execute("DELETE FROM livestock_health WHERE group_id=? AND user_id=?", (gid, uid))
    conn.execute("DELETE FROM livestock_weights WHERE group_id=? AND user_id=?", (gid, uid))
    conn.execute("DELETE FROM livestock_groups WHERE id=? AND user_id=?", (gid, uid))
    conn.commit()
    conn.close()
    flash(_t("Group and all its records deleted.", "দল ও তার সব রেকর্ড মুছে ফেলা হয়েছে।"), "success")
    return redirect(url_for("livestock.livestock_page"))


# ── records ───────────────────────────────────────────────────────
# A saver returns (ok, message); with rid it edits that row, otherwise it adds one (an offline entry carries a random
# "cid" so a retry can never be saved twice). The form field "bid" holds the group id: the offline queue and the
# poultry module use that same name.
def _nf(en, bn):
    return False, _t(en, bn)


def _date_msg(from_start=False):
    if from_start:
        return _t("Please pick a date from the day the animals arrived up to today.",
                  "পশু আসার দিন থেকে আজ পর্যন্ত যেকোনো তারিখ দিন।")
    return _t("Please pick a real date: not in the future and not long before the animals arrived.",
              "সঠিক তারিখ দিন: ভবিষ্যতের নয়, আর পশু আসার অনেক আগেরও নয়।")


def _full_msg():
    return _t("This group already has the maximum number of records of this kind.",
              "এই দলে এই ধরনের রেকর্ডের সর্বোচ্চ সংখ্যা হয়ে গেছে।")


_OLD = {
    "log": "SELECT * FROM livestock_logs WHERE id=? AND group_id=? AND user_id=?",
    "money": "SELECT * FROM livestock_money WHERE id=? AND group_id=? AND user_id=?",
    "health": "SELECT * FROM livestock_health WHERE id=? AND group_id=? AND user_id=?",
    "weight": "SELECT * FROM livestock_weights WHERE id=? AND group_id=? AND user_id=?",
}


def _old_row(conn, kind, uid, gid, rid):
    return conn.execute(_OLD[kind], (rid, gid, uid)).fetchone()


def _find_group(conn, uid, raw):
    try:
        gid = int(raw)
    except (TypeError, ValueError):
        return None
    return conn.execute("SELECT * FROM livestock_groups WHERE id=? AND user_id=?", (gid, uid)).fetchone()


def _start(conn, uid, f, kind, rid):
    """Common first step: the group (must be the user's) and, when editing, the old row."""
    g = _find_group(conn, uid, f.get("bid"))
    if not g:
        return None, None, _nf("Group not found.", "দল পাওয়া যায়নি।")
    old = None
    if rid is not None:
        old = _old_row(conn, kind, uid, g["id"], rid)
        if not old:
            return g, None, _nf("Record not found.", "রেকর্ড পাওয়া যায়নি।")
    return g, old, None


def _new_entry(conn, uid, f):
    """None = go ahead and insert; otherwise the (ok, message) to return (a repeated offline entry is not an error)."""
    claim = _claim_cid(conn, uid, f.get("cid"))
    if claim is None:
        return _nf("This entry has a bad id.", "এই এন্ট্রির আইডি ঠিক নেই।")
    if claim is False:
        return True, _t("Already saved.", "আগেই সংরক্ষিত।")
    return None


def _saved():
    return True, _t("Saved.", "সংরক্ষিত।")


def save_log(conn, uid, f, rid=None):
    g, old, err = _start(conn, uid, f, "log", rid)
    if err:
        return err
    gid = g["id"]
    day = _date_for(g, f.get("log_date"), from_start=True)
    deaths = to_int(f.get("deaths"), 0, 100000, 0)
    births = to_int(f.get("births"), 0, 100000, 0)
    feed = to_float(f.get("feed_kg"), 0, 100000, 0.0)
    milk = to_float(f.get("milk_l"), 0, 100000, 0.0) if g["kind"] not in lc.NO_MILK_KINDS else 0.0
    note = clip(f.get("note"), 200)
    if not day:
        return False, _date_msg(True)
    if old is None and _row_count(conn, "log", uid, gid) >= MAX_ROWS:
        return False, _full_msg()
    alive = max(_summary(conn, uid, g)["alive"], 0)
    if old:                                            # take this row's own deaths and births out before checking
        alive += int(old["deaths"] or 0) - int(lc._g(old, "births"))
    alive += births
    if deaths > alive:
        return _nf("You entered more deaths than animals alive (%d alive)." % max(alive - births, 0),
                   "জীবিত পশুর (%d টি) চেয়ে বেশি মৃত্যু লিখেছেন।" % max(alive - births, 0))
    if not (deaths or births or feed or milk or note):
        return _nf("Nothing to save: enter deaths, births, feed, milk or a note.",
                   "সংরক্ষণের কিছু নেই: মৃত্যু, জন্ম, খাবার, দুধ বা নোট লিখুন।")
    if old is None:
        stop = _new_entry(conn, uid, f)
        if stop:
            return stop
        conn.execute("INSERT INTO livestock_logs (user_id,group_id,log_date,deaths,births,feed_kg,milk_l,note) VALUES (?,?,?,?,?,?,?,?)",
                     (uid, gid, day, deaths, births, feed, milk, note))
    else:
        conn.execute("UPDATE livestock_logs SET log_date=?, deaths=?, births=?, feed_kg=?, milk_l=?, note=? "
                     "WHERE id=? AND group_id=? AND user_id=?", (day, deaths, births, feed, milk, note, rid, gid, uid))
    conn.commit()
    return _saved()


def save_money(conn, uid, f, rid=None):
    g, old, err = _start(conn, uid, f, "money", rid)
    if err:
        return err
    gid = g["id"]
    typ = old["type"] if old else (f.get("type") if f.get("type") in ("expense", "income") else None)
    cats = lc.EXPENSE_CATS if typ == "expense" else lc.INCOME_CATS
    cat = f.get("category") if f.get("category") in cats else None
    if cat == "milk" and g["kind"] in lc.NO_MILK_KINDS:
        cat = None
    animal_sale = typ == "income" and cat == "animals"
    day = _date_for(g, f.get("rec_date"), from_start=animal_sale)
    amount = to_float(f.get("amount"), 0, 1e10)
    qty = to_float(f.get("qty"), 0, 1e9, 0.0)
    weight_kg = to_float(f.get("weight_kg"), 0, 1e7, 0.0) if animal_sale else 0.0
    note = clip(f.get("note"), 200)
    if not typ or not cat or amount is None or amount <= 0:
        return _nf("Choose a category and enter an amount greater than zero.", "ধরন বেছে শূন্যের বেশি টাকার অঙ্ক লিখুন।")
    if not day:
        return False, _date_msg(animal_sale)
    if old is None and _row_count(conn, "money", uid, gid) >= MAX_ROWS:
        return False, _full_msg()
    if animal_sale:
        back = int(lc._f(old["qty"])) if (old and old["type"] == "income" and old["category"] == "animals") else 0
        alive = max(_summary(conn, uid, g)["alive"], 0) + back
        if qty < 1 or int(qty) > alive:
            return _nf("For animals sold, enter how many (no more than the %d alive)." % alive,
                       "পশু বিক্রির সংখ্যা লিখুন (জীবিত %d টির বেশি নয়)।" % alive)
        qty = float(int(qty))
    if old is None:
        stop = _new_entry(conn, uid, f)
        if stop:
            return stop
        conn.execute("INSERT INTO livestock_money (user_id,group_id,rec_date,type,category,qty,weight_kg,amount,note) VALUES (?,?,?,?,?,?,?,?,?)",
                     (uid, gid, day, typ, cat, qty, weight_kg, amount, note))
    else:
        conn.execute("UPDATE livestock_money SET rec_date=?, category=?, qty=?, weight_kg=?, amount=?, note=? "
                     "WHERE id=? AND group_id=? AND user_id=?", (day, cat, qty, weight_kg, amount, note, rid, gid, uid))
    conn.commit()
    return _saved()


def save_health(conn, uid, f, rid=None):
    g, old, err = _start(conn, uid, f, "health", rid)
    if err:
        return err
    gid = g["id"]
    kind = f.get("kind") if f.get("kind") in lc.HEALTH_KINDS else None
    name = clip(f.get("name"), 80)
    day = _date_for(g, f.get("rec_date"))
    cost = to_float(f.get("cost"), 0, 1e10, 0.0)
    raw_due = (f.get("next_due") or "").strip()
    due = _date_for(g, raw_due, future_ok=True) if raw_due else ""
    note = clip(f.get("note"), 200)
    if not kind or not name:
        return _nf("Choose the kind and write the name (for example the vaccine's name from its packet).",
                   "ধরন বেছে নাম লিখুন (যেমন টিকার প্যাকেটে লেখা নাম)।")
    if not day or (raw_due and not due):
        return False, _date_msg()
    if old is None and _row_count(conn, "health", uid, gid) >= MAX_ROWS:
        return False, _full_msg()
    if old is None:
        stop = _new_entry(conn, uid, f)
        if stop:
            return stop
        conn.execute("INSERT INTO livestock_health (user_id,group_id,rec_date,kind,name,cost,next_due,note) VALUES (?,?,?,?,?,?,?,?)",
                     (uid, gid, day, kind, name, cost, due or "", note))
    else:
        done = old["done"] if (due or "") == (old["next_due"] or "") else 0     # a new due date brings the reminder back
        conn.execute("UPDATE livestock_health SET rec_date=?, kind=?, name=?, cost=?, next_due=?, done=?, note=? "
                     "WHERE id=? AND group_id=? AND user_id=?", (day, kind, name, cost, due or "", done, note, rid, gid, uid))
    conn.commit()
    return _saved()


def save_weight(conn, uid, f, rid=None):
    g, old, err = _start(conn, uid, f, "weight", rid)
    if err:
        return err
    gid = g["id"]
    day = _date_for(g, f.get("rec_date"), from_start=True)
    n = to_int(f.get("sample_n"), 1, 100000)
    avg = to_float(f.get("avg_kg"), 0.1, 3000)
    if not day:
        return False, _date_msg(True)
    if n is None or avg is None:
        return _nf("Enter how many animals you weighed and their average weight in kg.",
                   "কতটা পশু ওজন করেছেন আর গড় ওজন (কেজিতে) লিখুন।")
    if old is None and _row_count(conn, "weight", uid, gid) >= MAX_ROWS:
        return False, _full_msg()
    if old is None:
        stop = _new_entry(conn, uid, f)
        if stop:
            return stop
        conn.execute("INSERT INTO livestock_weights (user_id,group_id,rec_date,sample_n,avg_kg) VALUES (?,?,?,?,?)",
                     (uid, gid, day, n, avg))
    else:
        conn.execute("UPDATE livestock_weights SET rec_date=?, sample_n=?, avg_kg=? WHERE id=? AND group_id=? AND user_id=?",
                     (day, n, avg, rid, gid, uid))
    conn.commit()
    return _saved()


SAVERS = {"log": (save_log, "daily"), "money": (save_money, "money"), "health": (save_health, "health"),
          "weight": (save_weight, "weights")}


def _add(gid, kind):
    uid = current_user()["id"]
    saver, tab = SAVERS[kind]
    conn = get_db()
    try:
        _group(conn, uid, gid)                         # 404 for somebody else's group
        f = dict(request.form.items())
        f["bid"] = gid                                 # the address decides the group, never a form field
        ok, msg = saver(conn, uid, f)
    finally:
        conn.close()
    if request.headers.get("X-GF-Fetch"):              # sent by the offline-aware script
        return jsonify({"ok": ok, "msg": msg}), (200 if ok else 400)
    flash(msg, "success" if ok else "error")
    return _back(gid, tab)


@bp.route("/livestock/<int:gid>/log", methods=["POST"])
@login_required
def add_log(gid):
    return _add(gid, "log")


@bp.route("/livestock/<int:gid>/money", methods=["POST"])
@login_required
def add_money(gid):
    return _add(gid, "money")


@bp.route("/livestock/<int:gid>/health", methods=["POST"])
@login_required
def add_health(gid):
    return _add(gid, "health")


@bp.route("/livestock/<int:gid>/weight", methods=["POST"])
@login_required
def add_weight(gid):
    return _add(gid, "weight")


@bp.route("/livestock/<int:gid>/row/<kind>/<int:rid>/edit", methods=["GET", "POST"])
@login_required
def edit_row(gid, kind, rid):
    """Fix a wrong record. Same rules as adding one; internet is needed (it cannot be queued)."""
    if kind not in SAVERS:
        abort(404)
    uid = current_user()["id"]
    saver, tab = SAVERS[kind]
    conn = get_db()
    try:
        g = _group(conn, uid, gid)
        old = _old_row(conn, kind, uid, gid, rid)
        if not old:
            abort(404)
        if request.method == "POST":
            f = dict(request.form.items())
            f["bid"] = gid
            ok, msg = saver(conn, uid, f, rid)
        else:
            ok = msg = None
    finally:
        conn.close()
    if request.method == "POST":
        if ok:
            flash(_t("Record updated.", "রেকর্ড হালনাগাদ হয়েছে।"), "success")
            return _back(gid, tab)
        flash(msg, "error")
        return redirect(url_for("livestock.edit_row", gid=gid, kind=kind, rid=rid))
    return render_template("livestock_edit.html", g=g, kind=kind, r=old, tab=tab, today=_today().isoformat(),
                           milk_ok=g["kind"] not in lc.NO_MILK_KINDS, label=lc.label, exp_cats=lc.EXPENSE_CATS,
                           exp_label=lc.EXPENSE_LABEL, inc_cats=lc.INCOME_CATS, inc_label=lc.INCOME_LABEL,
                           health_kinds=lc.HEALTH_KINDS, health_label=lc.HEALTH_LABEL)


@bp.route("/livestock/<int:gid>/health/<int:rid>/done", methods=["POST"])
@login_required
def health_done(gid, rid):
    uid = current_user()["id"]
    conn = get_db()
    _group(conn, uid, gid)
    conn.execute("UPDATE livestock_health SET done=1 WHERE id=? AND group_id=? AND user_id=?", (rid, gid, uid))
    conn.commit()
    conn.close()
    flash(_t("Marked as done. Add a new record for the date it was actually given.",
             "সম্পন্ন চিহ্নিত হয়েছে। আসলে যেদিন দিয়েছেন সেদিনের নতুন রেকর্ড যোগ করুন।"), "success")
    return _back(gid, request.form.get("tab") or "health")


@bp.route("/livestock/<int:gid>/row/<kind>/<int:rid>/delete", methods=["POST"])
@login_required
def delete_row(gid, kind, rid):
    uid = current_user()["id"]
    conn = get_db()
    _group(conn, uid, gid)
    if kind == "log":
        conn.execute("DELETE FROM livestock_logs WHERE id=? AND group_id=? AND user_id=?", (rid, gid, uid)); tab = "daily"
    elif kind == "money":
        conn.execute("DELETE FROM livestock_money WHERE id=? AND group_id=? AND user_id=?", (rid, gid, uid)); tab = "money"
    elif kind == "health":
        conn.execute("DELETE FROM livestock_health WHERE id=? AND group_id=? AND user_id=?", (rid, gid, uid)); tab = "health"
    elif kind == "weight":
        conn.execute("DELETE FROM livestock_weights WHERE id=? AND group_id=? AND user_id=?", (rid, gid, uid)); tab = "weights"
    else:
        conn.close()
        abort(404)
    conn.commit()
    conn.close()
    return _back(gid, tab)


# ── export ────────────────────────────────────────────────────────
@bp.route("/livestock/<int:gid>/export.csv")
@login_required
def export_csv(gid):
    uid = current_user()["id"]
    conn = get_db()
    g = _group(conn, uid, gid)
    logs, money, health, weights = _children(conn, uid, gid)
    conn.close()
    s = lc.summarize(g, logs, health, money, weights, _today())
    head = ["Section", "Date", "Item / category", "Quantity", "Amount (BDT)", "Deaths", "Births", "Feed (kg)", "Milk (L)",
            "Next due", "Note", "Weight sold (kg)"]
    rows = [["Group", g["start_date"], "%s (%s)" % (g["name"], g["kind"]), g["initial_count"],
             lc._f(g["unit_cost"]) * g["initial_count"], "", "", "", "", "", "animals: total purchase price", ""]]
    for r in sorted(logs, key=lambda r: r["log_date"]):
        rows.append(["Daily log", r["log_date"], "", "", "", r["deaths"], lc._g(r, "births"), r["feed_kg"], lc._g(r, "milk_l"),
                     "", r["note"], ""])
    for r in sorted(money, key=lambda r: r["rec_date"]):
        rows.append(["Expense" if r["type"] == "expense" else "Income", r["rec_date"], r["category"], r["qty"], r["amount"],
                     "", "", "", "", "", r["note"], lc._g(r, "weight_kg") or ""])
    for r in sorted(health, key=lambda r: r["rec_date"]):
        rows.append(["Health", r["rec_date"], "%s: %s" % (r["kind"], r["name"]), "", r["cost"], "", "", "", "",
                     r["next_due"], ("done; " if r["done"] else "") + (r["note"] or ""), ""])
    for r in sorted(weights, key=lambda r: r["rec_date"]):
        rows.append(["Weight sample", r["rec_date"], "average kg", r["sample_n"], "", "", "", "", "", "", lc._g(r, "avg_kg"), ""])
    for k, v in (("Total cost", s["total_cost"]), ("Income", s["revenue"]), ("Profit / loss", s["profit"])):
        rows.append(["Summary", "", k, "", v, "", "", "", "", "", "", ""])
    body = exports.make_csv(head, rows)
    return Response(body, mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=livestock-group-%d.csv" % gid})


@bp.route("/livestock/<int:gid>/report")
@login_required
def report_page(gid):
    """A clean, printable summary of one group (for a bank, an NGO, or the farmer's own file)."""
    uid = current_user()["id"]
    conn = get_db()
    g = _group(conn, uid, gid)
    logs, money, health, weights = _children(conn, uid, gid)
    conn.close()
    s = lc.summarize(g, logs, health, money, weights, _today())
    return render_template("livestock_report.html", g=g, s=s, money=sorted(money, key=lambda r: r["rec_date"]),
                           health=sorted(health, key=lambda r: r["rec_date"]), weights=sorted(weights, key=lambda r: r["rec_date"]),
                           label=lc.label, kind_label=lc.KIND_LABEL, exp_cats=lc.EXPENSE_CATS, exp_label=lc.EXPENSE_LABEL,
                           inc_label=lc.INCOME_LABEL, health_label=lc.HEALTH_LABEL, milk_ok=g["kind"] not in lc.NO_MILK_KINDS,
                           user=current_user(), today=_today().isoformat())
