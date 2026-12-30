"""Poultry routes (blueprint): batches, daily log, costs & sales, vaccines / health, weights, profit summary, CSV.

Everything is the farmer's own record. The app adds up what was typed; it gives no medical advice, no
vaccine schedule and no "normal" figures. Shared helpers come from app.py, which registers this blueprint
after defining them. SQL is written out in full (no string building) so it can be checked by the SQL-safety test.
"""
from datetime import timedelta

from flask import Blueprint, Response, abort, jsonify

bp = Blueprint("poultry", __name__)

from app import (  # noqa: E402
    _claim_cid,
    is_admin,
    plan_info,
    clip,
    current_user,
    flash,
    get_db,
    login_required,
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
import poultry_calc as pc  # noqa: E402
import realdata  # noqa: E402

MAX_BATCHES = 100            # per user
MAX_ROWS = 4000              # per table, per batch
TABS = ("overview", "daily", "money", "health", "weights")


def _t(en, bn):
    return bn if session.get("lang") == "bn" else en


def _today():
    return realdata.bd_today()


# ── data access ───────────────────────────────────────────────────
def _batch(conn, uid, bid):
    b = conn.execute("SELECT * FROM poultry_batches WHERE id=? AND user_id=?", (bid, uid)).fetchone()
    if not b:
        abort(404)
    return b


def _children(conn, uid, bid):
    logs = conn.execute("SELECT * FROM poultry_logs WHERE batch_id=? AND user_id=? ORDER BY log_date DESC, id DESC",
                        (bid, uid)).fetchall()
    money = conn.execute("SELECT * FROM poultry_money WHERE batch_id=? AND user_id=? ORDER BY rec_date DESC, id DESC",
                         (bid, uid)).fetchall()
    health = conn.execute("SELECT * FROM poultry_health WHERE batch_id=? AND user_id=? ORDER BY rec_date DESC, id DESC",
                          (bid, uid)).fetchall()
    weights = conn.execute("SELECT * FROM poultry_weights WHERE batch_id=? AND user_id=? ORDER BY rec_date DESC, id DESC",
                           (bid, uid)).fetchall()
    return logs, money, health, weights


def _summary(conn, uid, b):
    logs, money, health, weights = _children(conn, uid, b["id"])
    return pc.summarize(b, logs, health, money, weights, _today())


def _back(bid, tab):
    return redirect(url_for("poultry.batch_page", bid=bid, tab=tab if tab in TABS else "overview"))


def _row_count(conn, table, uid, bid):
    sql = {
        "log": "SELECT COUNT(*) FROM poultry_logs WHERE batch_id=? AND user_id=?",
        "money": "SELECT COUNT(*) FROM poultry_money WHERE batch_id=? AND user_id=?",
        "health": "SELECT COUNT(*) FROM poultry_health WHERE batch_id=? AND user_id=?",
        "weight": "SELECT COUNT(*) FROM poultry_weights WHERE batch_id=? AND user_id=?",
    }[table]
    return conn.execute(sql, (bid, uid)).fetchone()[0]


def _date_for(batch, raw, *, future_ok=False, max_future_days=400, from_start=False):
    """A real date, not in the future (unless allowed). Costs and health work may start up to 30 days before the
    flock arrived (shed, feed, cleaning); anything about the birds themselves (deaths, feed given, eggs, weights,
    birds sold) cannot be dated before they arrived (from_start=True)."""
    d = valid_date(raw)
    if not d:
        return None
    today = _today().isoformat()
    first = batch["start_date"] if from_start else (pc._d(batch["start_date"]) - timedelta(days=30)).isoformat()
    if d < first:
        return None
    if not future_ok and d > today:
        return None
    if future_ok and d > (_today() + timedelta(days=max_future_days)).isoformat():
        return None
    return d


# ── pages ─────────────────────────────────────────────────────────
@bp.route("/poultry")
@login_required
def poultry_page():
    uid = current_user()["id"]
    conn = get_db()
    batches = conn.execute("SELECT * FROM poultry_batches WHERE user_id=? ORDER BY CASE status WHEN 'open' THEN 0 ELSE 1 END, "
                           "start_date DESC, id DESC", (uid,)).fetchall()
    logs = conn.execute("SELECT * FROM poultry_logs WHERE user_id=?", (uid,)).fetchall()
    money = conn.execute("SELECT * FROM poultry_money WHERE user_id=?", (uid,)).fetchall()
    health = conn.execute("SELECT h.*, b.name AS batch_name, b.status AS batch_status FROM poultry_health h "
                          "JOIN poultry_batches b ON b.id=h.batch_id WHERE h.user_id=?", (uid,)).fetchall()
    weights = conn.execute("SELECT * FROM poultry_weights WHERE user_id=?", (uid,)).fetchall()
    conn.close()
    today = _today()
    sec = section_for_module("poultry")
    if sec:                                       # show only the chosen section's birds; nothing is moved or hidden in the data
        allowed_kinds = fs.kinds_of(sec)
        batches = [b for b in batches if b["kind"] in allowed_kinds]
        ids = {b["id"] for b in batches}
        health = [h for h in health if h["batch_id"] in ids]
    else:
        allowed_kinds = pc.KINDS

    def mine(rows, b):
        return [r for r in rows if r["batch_id"] == b["id"]]

    cards, total_profit, open_n = [], 0.0, 0
    for b in batches:
        s = pc.summarize(b, mine(logs, b), mine(health, b), mine(money, b), mine(weights, b), today)
        cards.append({"b": b, "s": s})
        if b["status"] == "open":
            open_n += 1
        total_profit += s["profit"]
    due = [(h, st, d) for (h, st, d) in pc.reminders([h for h in health if h["batch_status"] == "open"], today)]
    return render_template("poultry.html", cards=cards, due=due, open_n=open_n, total_profit=round(total_profit, 2),
                           today=today.isoformat(), kinds=allowed_kinds, kind_label=pc.KIND_LABEL, health_label=pc.HEALTH_LABEL,
                           label=pc.label)


@bp.route("/poultry/<int:bid>")
@login_required
def batch_page(bid):
    uid = current_user()["id"]
    conn = get_db()
    b = _batch(conn, uid, bid)
    logs, money, health, weights = _children(conn, uid, bid)
    conn.close()
    today = _today()
    s = pc.summarize(b, logs, health, money, weights, today)
    own = fs.section_of_poultry(b["kind"])
    if own in section_state()[0]:
        set_section(own)
    tab = request.args.get("tab", "overview")
    if tab not in TABS:
        tab = "overview"
    return render_template(
        "poultry_batch.html", b=b, s=s, tab=tab, tabs=TABS, today=today.isoformat(),
        logs=logs[:120], money=money[:200], health=health[:200], weights=weights[:100],
        n_logs=len(logs), n_money=len(money),
        due=pc.reminders(health, today) if b["status"] == "open" else [],
        egg_ok=b["kind"] not in pc.NO_EGG_KINDS, label=pc.label,
        kind_label=pc.KIND_LABEL, exp_cats=pc.EXPENSE_CATS, exp_label=pc.EXPENSE_LABEL,
        inc_cats=pc.INCOME_CATS, inc_label=pc.INCOME_LABEL, health_kinds=pc.HEALTH_KINDS, health_label=pc.HEALTH_LABEL,
        kinds=pc.KINDS)


# ── batches ───────────────────────────────────────────────────────
@bp.route("/poultry/add", methods=["POST"])
@login_required
def add_batch():
    uid = current_user()["id"]
    f = request.form
    name = clip(f.get("name"), 60)
    kind = f.get("kind") if f.get("kind") in pc.KINDS else None
    start = valid_date(f.get("start_date"))
    count = to_int(f.get("count"), 1, 1000000)
    price = to_float(f.get("chick_price"), 0, 100000, 0.0)
    if not name or not kind or not start or count is None or start > _today().isoformat():
        flash(_t("Please give the batch a name, type, a start date that is not in the future, and the number of birds.",
                 "ব্যাচের নাম, ধরন, শুরুর তারিখ (ভবিষ্যতের নয়) আর পাখির সংখ্যা দিন।"), "error")
        return redirect(url_for("poultry.poultry_page"))
    conn = get_db()
    if conn.execute("SELECT COUNT(*) FROM poultry_batches WHERE user_id=?", (uid,)).fetchone()[0] >= MAX_BATCHES:
        conn.close()
        flash(_t("You have reached the limit of 100 batches. Delete an old one first.",
                 "১০০টা ব্যাচের সীমায় পৌঁছেছেন। আগে একটা পুরনো ব্যাচ মুছুন।"), "error")
        return redirect(url_for("poultry.poultry_page"))
    own = fs.section_of_poultry(kind)             # Free and Pro are per section: chicken and duck count separately
    open_kinds = [r["kind"] for r in conn.execute("SELECT kind FROM poultry_batches WHERE user_id=? AND status='open'", (uid,)).fetchall()]
    open_n = sum(1 for k in open_kinds if fs.section_of_poultry(k) == own)
    allowed = unit_limit(plan_info(conn, uid, is_admin(current_user())), own)
    if open_n >= allowed:                         # only NEW batches are stopped; nothing already saved is touched
        conn.close()
        sname = fs.name(own, False)
        flash(_t("The Free plan of the %s section allows %d open batches. Close a finished batch, or see the Plans page for Pro." % (sname, allowed),
                 "%s সেকশনের ফ্রি প্ল্যানে একসাথে %d টি চালু ব্যাচ রাখা যায়। শেষ হওয়া ব্যাচ বন্ধ করুন, অথবা Pro-র জন্য Plans পাতা দেখুন।" % (fs.name(own, True), allowed)), "error")
        return redirect(url_for("poultry.poultry_page"))
    conn.execute("INSERT INTO poultry_batches (user_id,name,kind,start_date,initial_count,chick_cost,notes) VALUES (?,?,?,?,?,?,?)",
                 (uid, name, kind, start, count, price, clip(f.get("notes"), 300)))
    conn.commit()
    row = conn.execute("SELECT id FROM poultry_batches WHERE user_id=? ORDER BY id DESC LIMIT 1", (uid,)).fetchone()
    own = fs.section_of_poultry(kind)
    ensure_section(conn, uid, own)
    set_section(own)
    conn.close()
    flash(_t("Batch added. Now record what happens each day.", "ব্যাচ যোগ হয়েছে। এখন প্রতিদিনের হিসাব লিখুন।"), "success")
    return _back(row["id"], "daily")


@bp.route("/poultry/<int:bid>/edit", methods=["POST"])
@login_required
def edit_batch(bid):
    uid = current_user()["id"]
    conn = get_db()
    b = _batch(conn, uid, bid)
    f = request.form
    name = clip(f.get("name"), 60) or b["name"]
    kind = f.get("kind") if f.get("kind") in pc.KINDS else b["kind"]
    start = valid_date(f.get("start_date")) or b["start_date"]
    count = to_int(f.get("count"), 1, 1000000, b["initial_count"])
    price = to_float(f.get("chick_price"), 0, 100000, b["chick_cost"])
    problem = _batch_conflict(conn, uid, b, start, count)
    if problem:
        conn.close()
        flash(problem, "error")
        return _back(bid, "overview")
    conn.execute("UPDATE poultry_batches SET name=?, kind=?, start_date=?, initial_count=?, chick_cost=?, notes=? "
                 "WHERE id=? AND user_id=?", (name, kind, start, count, price, clip(f.get("notes"), 300), bid, uid))
    conn.commit()
    conn.close()
    flash(_t("Batch updated.", "ব্যাচ হালনাগাদ হয়েছে।"), "success")
    return _back(bid, "overview")


def _batch_conflict(conn, uid, b, start, count):
    """Changing the start date or the number of birds must not leave records that no longer make sense."""
    if start > _today().isoformat():
        return _t("The start date cannot be in the future.", "শুরুর তারিখ ভবিষ্যতের হতে পারে না।")
    s = _summary(conn, uid, b)
    used = s["deaths"] + s["sold_birds"]
    if count < used:
        return _t("%d birds are already recorded as dead or sold, so the number of birds cannot be less than that."
                  % used, "ইতিমধ্যে %d টি পাখি মৃত বা বিক্রি লেখা আছে, তাই পাখির সংখ্যা এর কম হতে পারে না।" % used)
    firsts = [
        conn.execute("SELECT MIN(log_date) FROM poultry_logs WHERE batch_id=? AND user_id=?", (b["id"], uid)).fetchone()[0],
        conn.execute("SELECT MIN(rec_date) FROM poultry_weights WHERE batch_id=? AND user_id=?", (b["id"], uid)).fetchone()[0],
        conn.execute("SELECT MIN(rec_date) FROM poultry_money WHERE batch_id=? AND user_id=? AND type='income' AND category='birds'",
                     (b["id"], uid)).fetchone()[0],
    ]
    firsts = [d for d in firsts if d]
    if firsts and start > min(firsts):
        return _t("A record is dated %s, before this start date. Edit or delete it first." % min(firsts),
                  "%s তারিখের একটা রেকর্ড এই শুরুর তারিখের আগে। আগে সেটা সম্পাদনা বা মুছুন।" % min(firsts))
    early = [
        conn.execute("SELECT MIN(rec_date) FROM poultry_money WHERE batch_id=? AND user_id=?", (b["id"], uid)).fetchone()[0],
        conn.execute("SELECT MIN(rec_date) FROM poultry_health WHERE batch_id=? AND user_id=?", (b["id"], uid)).fetchone()[0],
    ]
    early = [d for d in early if d]
    limit = (pc._d(start) - timedelta(days=30)).isoformat()
    if early and limit > min(early):
        return _t("A cost or health record is dated %s, more than 30 days before this start date. Edit or delete it first."
                  % min(early), "%s তারিখের একটা খরচ বা স্বাস্থ্য রেকর্ড শুরুর তারিখের ৩০ দিনের বেশি আগে। আগে সেটা সম্পাদনা বা মুছুন।" % min(early))
    return None


@bp.route("/poultry/<int:bid>/close", methods=["POST"])
@login_required
def close_batch(bid):
    uid = current_user()["id"]
    conn = get_db()
    _batch(conn, uid, bid)
    day = valid_date(request.form.get("closed_date")) or _today().isoformat()
    conn.execute("UPDATE poultry_batches SET status='closed', closed_date=? WHERE id=? AND user_id=?", (day, bid, uid))
    conn.commit()
    conn.close()
    flash(_t("Batch closed. The final profit or loss is on the Overview.", "ব্যাচ বন্ধ হয়েছে। চূড়ান্ত লাভ-ক্ষতি ওভারভিউতে আছে।"), "success")
    return _back(bid, "overview")


@bp.route("/poultry/<int:bid>/reopen", methods=["POST"])
@login_required
def reopen_batch(bid):
    uid = current_user()["id"]
    conn = get_db()
    _batch(conn, uid, bid)
    conn.execute("UPDATE poultry_batches SET status='open', closed_date='' WHERE id=? AND user_id=?", (bid, uid))
    conn.commit()
    conn.close()
    return _back(bid, "overview")


@bp.route("/poultry/<int:bid>/delete", methods=["POST"])
@login_required
def delete_batch(bid):
    uid = current_user()["id"]
    conn = get_db()
    _batch(conn, uid, bid)
    conn.execute("DELETE FROM poultry_logs WHERE batch_id=? AND user_id=?", (bid, uid))
    conn.execute("DELETE FROM poultry_money WHERE batch_id=? AND user_id=?", (bid, uid))
    conn.execute("DELETE FROM poultry_health WHERE batch_id=? AND user_id=?", (bid, uid))
    conn.execute("DELETE FROM poultry_weights WHERE batch_id=? AND user_id=?", (bid, uid))
    conn.execute("DELETE FROM poultry_batches WHERE id=? AND user_id=?", (bid, uid))
    conn.commit()
    conn.close()
    flash(_t("Batch and all its records deleted.", "ব্যাচ ও তার সব রেকর্ড মুছে ফেলা হয়েছে।"), "success")
    return redirect(url_for("poultry.poultry_page"))


# ── records ───────────────────────────────────────────────────────
# One "saver" per kind. The normal forms, the offline queue (/api/offline/sync) and the edit page all use the same
# function, so every rule is written once. A saver returns (ok, message); with rid it edits that row, otherwise
# it adds one (an offline entry carries a random "cid" so a retry can never be saved twice).
def _nf(en, bn):
    return False, _t(en, bn)


def _date_msg(from_start=False):
    if from_start:
        return _t("Please pick a date from the day the birds arrived up to today.",
                  "পাখি আসার দিন থেকে আজ পর্যন্ত যেকোনো তারিখ দিন।")
    return _t("Please pick a real date: not in the future and not long before the flock arrived.",
              "সঠিক তারিখ দিন: ভবিষ্যতের নয়, আর পাখি আসার অনেক আগেরও নয়।")


def _full_msg():
    return _t("This batch already has the maximum number of records of this kind.",
              "এই ব্যাচে এই ধরনের রেকর্ডের সর্বোচ্চ সংখ্যা হয়ে গেছে।")


_OLD = {
    "log": "SELECT * FROM poultry_logs WHERE id=? AND batch_id=? AND user_id=?",
    "money": "SELECT * FROM poultry_money WHERE id=? AND batch_id=? AND user_id=?",
    "health": "SELECT * FROM poultry_health WHERE id=? AND batch_id=? AND user_id=?",
    "weight": "SELECT * FROM poultry_weights WHERE id=? AND batch_id=? AND user_id=?",
}


def _old_row(conn, kind, uid, bid, rid):
    return conn.execute(_OLD[kind], (rid, bid, uid)).fetchone()


def _find_batch(conn, uid, raw):
    try:
        bid = int(raw)
    except (TypeError, ValueError):
        return None
    return conn.execute("SELECT * FROM poultry_batches WHERE id=? AND user_id=?", (bid, uid)).fetchone()


def _start(conn, uid, f, kind, rid):
    """Common first step: the batch (must be the user's) and, when editing, the old row."""
    b = _find_batch(conn, uid, f.get("bid"))
    if not b:
        return None, None, _nf("Batch not found.", "ব্যাচ পাওয়া যায়নি।")
    old = None
    if rid is not None:
        old = _old_row(conn, kind, uid, b["id"], rid)
        if not old:
            return b, None, _nf("Record not found.", "রেকর্ড পাওয়া যায়নি।")
    return b, old, None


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
    b, old, err = _start(conn, uid, f, "log", rid)
    if err:
        return err
    bid = b["id"]
    day = _date_for(b, f.get("log_date"), from_start=True)
    deaths = to_int(f.get("deaths"), 0, 1000000, 0)
    feed = to_float(f.get("feed_kg"), 0, 100000, 0.0)
    eggs = to_int(f.get("eggs"), 0, 10000000, 0) if b["kind"] not in pc.NO_EGG_KINDS else 0
    note = clip(f.get("note"), 200)
    if not day:
        return False, _date_msg(True)
    if old is None and _row_count(conn, "log", uid, bid) >= MAX_ROWS:
        return False, _full_msg()
    alive = max(_summary(conn, uid, b)["alive"], 0) + (int(old["deaths"] or 0) if old else 0)
    if deaths > alive:
        return _nf("You entered more deaths than birds alive (%d alive)." % alive,
                   "জীবিত পাখির (%d টি) চেয়ে বেশি মৃত্যু লিখেছেন।" % alive)
    if not (deaths or feed or eggs or note):
        return _nf("Nothing to save: enter deaths, feed, eggs or a note.", "সংরক্ষণের কিছু নেই: মৃত্যু, খাবার, ডিম বা নোট লিখুন।")
    if old is None:
        stop = _new_entry(conn, uid, f)
        if stop:
            return stop
        conn.execute("INSERT INTO poultry_logs (user_id,batch_id,log_date,deaths,feed_kg,eggs,note) VALUES (?,?,?,?,?,?,?)",
                     (uid, bid, day, deaths, feed, eggs, note))
    else:
        conn.execute("UPDATE poultry_logs SET log_date=?, deaths=?, feed_kg=?, eggs=?, note=? WHERE id=? AND batch_id=? AND user_id=?",
                     (day, deaths, feed, eggs, note, rid, bid, uid))
    conn.commit()
    return _saved()


def save_money(conn, uid, f, rid=None):
    b, old, err = _start(conn, uid, f, "money", rid)
    if err:
        return err
    bid = b["id"]
    typ = old["type"] if old else (f.get("type") if f.get("type") in ("expense", "income") else None)
    cats = pc.EXPENSE_CATS if typ == "expense" else pc.INCOME_CATS
    cat = f.get("category") if f.get("category") in cats else None
    bird_sale = typ == "income" and cat == "birds"
    day = _date_for(b, f.get("rec_date"), from_start=bird_sale)
    amount = to_float(f.get("amount"), 0, 1e9)
    qty = to_float(f.get("qty"), 0, 1e9, 0.0)
    weight_kg = to_float(f.get("weight_kg"), 0, 1e6, 0.0) if bird_sale else 0.0
    note = clip(f.get("note"), 200)
    if not typ or not cat or amount is None or amount <= 0:
        return _nf("Choose a category and enter an amount greater than zero.", "ধরন বেছে শূন্যের বেশি টাকার অঙ্ক লিখুন।")
    if not day:
        return False, _date_msg(bird_sale)
    if old is None and _row_count(conn, "money", uid, bid) >= MAX_ROWS:
        return False, _full_msg()
    if bird_sale:
        back = int(pc._f(old["qty"])) if (old and old["type"] == "income" and old["category"] == "birds") else 0
        alive = max(_summary(conn, uid, b)["alive"], 0) + back
        if qty < 1 or int(qty) > alive:
            return _nf("For birds sold, enter how many (no more than the %d alive)." % alive,
                       "পাখি বিক্রির সংখ্যা লিখুন (জীবিত %d টির বেশি নয়)।" % alive)
        qty = float(int(qty))
    if old is None:
        stop = _new_entry(conn, uid, f)
        if stop:
            return stop
        conn.execute("INSERT INTO poultry_money (user_id,batch_id,rec_date,type,category,qty,weight_kg,amount,note) VALUES (?,?,?,?,?,?,?,?,?)",
                     (uid, bid, day, typ, cat, qty, weight_kg, amount, note))
    else:
        conn.execute("UPDATE poultry_money SET rec_date=?, category=?, qty=?, weight_kg=?, amount=?, note=? "
                     "WHERE id=? AND batch_id=? AND user_id=?", (day, cat, qty, weight_kg, amount, note, rid, bid, uid))
    conn.commit()
    return _saved()


def save_health(conn, uid, f, rid=None):
    b, old, err = _start(conn, uid, f, "health", rid)
    if err:
        return err
    bid = b["id"]
    kind = f.get("kind") if f.get("kind") in pc.HEALTH_KINDS else None
    name = clip(f.get("name"), 80)
    day = _date_for(b, f.get("rec_date"))
    cost = to_float(f.get("cost"), 0, 1e9, 0.0)
    raw_due = (f.get("next_due") or "").strip()
    due = _date_for(b, raw_due, future_ok=True) if raw_due else ""
    note = clip(f.get("note"), 200)
    if not kind or not name:
        return _nf("Choose the kind and write the name (for example the vaccine's name from its packet).",
                   "ধরন বেছে নাম লিখুন (যেমন টিকার প্যাকেটে লেখা নাম)।")
    if not day or (raw_due and not due):
        return False, _date_msg()
    if old is None and _row_count(conn, "health", uid, bid) >= MAX_ROWS:
        return False, _full_msg()
    if old is None:
        stop = _new_entry(conn, uid, f)
        if stop:
            return stop
        conn.execute("INSERT INTO poultry_health (user_id,batch_id,rec_date,kind,name,cost,next_due,note) VALUES (?,?,?,?,?,?,?,?)",
                     (uid, bid, day, kind, name, cost, due or "", note))
    else:
        done = old["done"] if (due or "") == (old["next_due"] or "") else 0     # a new due date brings the reminder back
        conn.execute("UPDATE poultry_health SET rec_date=?, kind=?, name=?, cost=?, next_due=?, done=?, note=? "
                     "WHERE id=? AND batch_id=? AND user_id=?", (day, kind, name, cost, due or "", done, note, rid, bid, uid))
    conn.commit()
    return _saved()


def save_weight(conn, uid, f, rid=None):
    b, old, err = _start(conn, uid, f, "weight", rid)
    if err:
        return err
    bid = b["id"]
    day = _date_for(b, f.get("rec_date"), from_start=True)
    n = to_int(f.get("sample_n"), 1, 100000)
    avg = to_float(f.get("avg_g"), 1, 20000)
    if not day:
        return False, _date_msg(True)
    if n is None or avg is None:
        return _nf("Enter how many birds you weighed and their average weight in grams.",
                   "কতটা পাখি ওজন করেছেন আর গড় ওজন (গ্রামে) লিখুন।")
    if old is None and _row_count(conn, "weight", uid, bid) >= MAX_ROWS:
        return False, _full_msg()
    if old is None:
        stop = _new_entry(conn, uid, f)
        if stop:
            return stop
        conn.execute("INSERT INTO poultry_weights (user_id,batch_id,rec_date,sample_n,avg_g) VALUES (?,?,?,?,?)",
                     (uid, bid, day, n, avg))
    else:
        conn.execute("UPDATE poultry_weights SET rec_date=?, sample_n=?, avg_g=? WHERE id=? AND batch_id=? AND user_id=?",
                     (day, n, avg, rid, bid, uid))
    conn.commit()
    return _saved()


SAVERS = {"log": (save_log, "daily"), "money": (save_money, "money"), "health": (save_health, "health"),
          "weight": (save_weight, "weights")}


def _add(bid, kind):
    uid = current_user()["id"]
    saver, tab = SAVERS[kind]
    conn = get_db()
    try:
        _batch(conn, uid, bid)                         # 404 for somebody else's batch
        f = dict(request.form.items())
        f["bid"] = bid                                 # the address decides the batch, never a form field
        ok, msg = saver(conn, uid, f)
    finally:
        conn.close()
    if request.headers.get("X-GF-Fetch"):              # sent by the offline-aware script
        return jsonify({"ok": ok, "msg": msg}), (200 if ok else 400)
    flash(msg, "success" if ok else "error")
    return _back(bid, tab)


@bp.route("/poultry/<int:bid>/log", methods=["POST"])
@login_required
def add_log(bid):
    return _add(bid, "log")


@bp.route("/poultry/<int:bid>/money", methods=["POST"])
@login_required
def add_money(bid):
    return _add(bid, "money")


@bp.route("/poultry/<int:bid>/health", methods=["POST"])
@login_required
def add_health(bid):
    return _add(bid, "health")


@bp.route("/poultry/<int:bid>/weight", methods=["POST"])
@login_required
def add_weight(bid):
    return _add(bid, "weight")


@bp.route("/poultry/<int:bid>/row/<kind>/<int:rid>/edit", methods=["GET", "POST"])
@login_required
def edit_row(bid, kind, rid):
    """Fix a wrong record. Same rules as adding one; internet is needed (it cannot be queued)."""
    if kind not in SAVERS:
        abort(404)
    uid = current_user()["id"]
    saver, tab = SAVERS[kind]
    conn = get_db()
    try:
        b = _batch(conn, uid, bid)
        old = _old_row(conn, kind, uid, bid, rid)
        if not old:
            abort(404)
        if request.method == "POST":
            f = dict(request.form.items())
            f["bid"] = bid
            ok, msg = saver(conn, uid, f, rid)
        else:
            ok = msg = None
    finally:
        conn.close()
    if request.method == "POST":
        if ok:
            flash(_t("Record updated.", "রেকর্ড হালনাগাদ হয়েছে।"), "success")
            return _back(bid, tab)
        flash(msg, "error")
        return redirect(url_for("poultry.edit_row", bid=bid, kind=kind, rid=rid))
    return render_template("poultry_edit.html", b=b, kind=kind, r=old, tab=tab, today=_today().isoformat(),
                           egg_ok=b["kind"] not in pc.NO_EGG_KINDS, label=pc.label, exp_cats=pc.EXPENSE_CATS,
                           exp_label=pc.EXPENSE_LABEL, inc_cats=pc.INCOME_CATS, inc_label=pc.INCOME_LABEL,
                           health_kinds=pc.HEALTH_KINDS, health_label=pc.HEALTH_LABEL)


@bp.route("/poultry/<int:bid>/health/<int:rid>/done", methods=["POST"])
@login_required
def health_done(bid, rid):
    uid = current_user()["id"]
    conn = get_db()
    _batch(conn, uid, bid)
    conn.execute("UPDATE poultry_health SET done=1 WHERE id=? AND batch_id=? AND user_id=?", (rid, bid, uid))
    conn.commit()
    conn.close()
    flash(_t("Marked as done. Add a new record for the date it was actually given.",
             "সম্পন্ন চিহ্নিত হয়েছে। আসলে যেদিন দিয়েছেন সেদিনের নতুন রেকর্ড যোগ করুন।"), "success")
    return _back(bid, request.form.get("tab") or "health")


@bp.route("/poultry/<int:bid>/row/<kind>/<int:rid>/delete", methods=["POST"])
@login_required
def delete_row(bid, kind, rid):
    uid = current_user()["id"]
    conn = get_db()
    _batch(conn, uid, bid)
    if kind == "log":
        conn.execute("DELETE FROM poultry_logs WHERE id=? AND batch_id=? AND user_id=?", (rid, bid, uid)); tab = "daily"
    elif kind == "money":
        conn.execute("DELETE FROM poultry_money WHERE id=? AND batch_id=? AND user_id=?", (rid, bid, uid)); tab = "money"
    elif kind == "health":
        conn.execute("DELETE FROM poultry_health WHERE id=? AND batch_id=? AND user_id=?", (rid, bid, uid)); tab = "health"
    elif kind == "weight":
        conn.execute("DELETE FROM poultry_weights WHERE id=? AND batch_id=? AND user_id=?", (rid, bid, uid)); tab = "weights"
    else:
        conn.close()
        abort(404)
    conn.commit()
    conn.close()
    return _back(bid, tab)


# ── export ────────────────────────────────────────────────────────
@bp.route("/poultry/<int:bid>/export.csv")
@login_required
def export_csv(bid):
    uid = current_user()["id"]
    conn = get_db()
    b = _batch(conn, uid, bid)
    logs, money, health, weights = _children(conn, uid, bid)
    conn.close()
    s = pc.summarize(b, logs, health, money, weights, _today())
    head = ["Section", "Date", "Item / category", "Quantity", "Amount (BDT)", "Deaths", "Feed (kg)", "Eggs", "Next due", "Note", "Weight sold (kg)"]
    rows = [["Batch", b["start_date"], "%s (%s)" % (b["name"], b["kind"]), b["initial_count"], pc._f(b["chick_cost"]) * b["initial_count"],
             "", "", "", "", "chicks: total price", ""]]
    for r in sorted(logs, key=lambda r: r["log_date"]):
        rows.append(["Daily log", r["log_date"], "", "", "", r["deaths"], r["feed_kg"], r["eggs"], "", r["note"], ""])
    for r in sorted(money, key=lambda r: r["rec_date"]):
        rows.append(["Expense" if r["type"] == "expense" else "Income", r["rec_date"], r["category"], r["qty"], r["amount"],
                     "", "", "", "", r["note"], pc._g(r, "weight_kg") or ""])
    for r in sorted(health, key=lambda r: r["rec_date"]):
        rows.append(["Health", r["rec_date"], "%s: %s" % (r["kind"], r["name"]), "", r["cost"], "", "", "",
                     r["next_due"], ("done; " if r["done"] else "") + (r["note"] or ""), ""])
    for r in sorted(weights, key=lambda r: r["rec_date"]):
        rows.append(["Weight sample", r["rec_date"], "average grams", r["sample_n"], "", "", "", "", "", r["avg_g"], ""])
    for k, v in (("Total cost", s["total_cost"]), ("Income", s["revenue"]), ("Profit / loss", s["profit"])):
        rows.append(["Summary", "", k, "", v, "", "", "", "", "", ""])
    body = exports.make_csv(head, rows)
    return Response(body, mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=poultry-batch-%d.csv" % bid})


@bp.route("/poultry/<int:bid>/report")
@login_required
def report_page(bid):
    """A clean, printable summary of one batch (for a bank, an NGO, or the farmer's own file)."""
    uid = current_user()["id"]
    conn = get_db()
    b = _batch(conn, uid, bid)
    logs, money, health, weights = _children(conn, uid, bid)
    conn.close()
    s = pc.summarize(b, logs, health, money, weights, _today())
    return render_template("poultry_report.html", b=b, s=s, money=sorted(money, key=lambda r: r["rec_date"]),
                           health=sorted(health, key=lambda r: r["rec_date"]), weights=sorted(weights, key=lambda r: r["rec_date"]),
                           label=pc.label, kind_label=pc.KIND_LABEL, exp_cats=pc.EXPENSE_CATS, exp_label=pc.EXPENSE_LABEL,
                           inc_label=pc.INCOME_LABEL, health_label=pc.HEALTH_LABEL, egg_ok=b["kind"] not in pc.NO_EGG_KINDS,
                           user=current_user(), today=_today().isoformat())
