"""Poultry routes (blueprint): batches, daily log, costs & sales, vaccines / health, weights, profit summary, CSV.

Everything is the farmer's own record. The app adds up what was typed; it gives no medical advice, no
vaccine schedule and no "normal" figures. Shared helpers come from app.py, which registers this blueprint
after defining them. SQL is written out in full (no string building) so it can be checked by the SQL-safety test.
"""
from datetime import timedelta

from flask import Blueprint, Response, abort

bp = Blueprint("poultry", __name__)

from app import (  # noqa: E402
    clip,
    current_user,
    flash,
    get_db,
    login_required,
    redirect,
    render_template,
    request,
    session,
    to_float,
    to_int,
    url_for,
    valid_date,
)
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
                           today=today.isoformat(), kinds=pc.KINDS, kind_label=pc.KIND_LABEL, health_label=pc.HEALTH_LABEL,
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
    conn.execute("INSERT INTO poultry_batches (user_id,name,kind,start_date,initial_count,chick_cost,notes) VALUES (?,?,?,?,?,?,?)",
                 (uid, name, kind, start, count, price, clip(f.get("notes"), 300)))
    conn.commit()
    row = conn.execute("SELECT id FROM poultry_batches WHERE user_id=? ORDER BY id DESC LIMIT 1", (uid,)).fetchone()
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
    conn.execute("UPDATE poultry_batches SET name=?, kind=?, start_date=?, initial_count=?, chick_cost=?, notes=? "
                 "WHERE id=? AND user_id=?", (name, kind, start, count, price, clip(f.get("notes"), 300), bid, uid))
    conn.commit()
    conn.close()
    flash(_t("Batch updated.", "ব্যাচ হালনাগাদ হয়েছে।"), "success")
    return _back(bid, "overview")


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
def _bad_date(from_start=False):
    if from_start:
        flash(_t("Please pick a date from the day the birds arrived up to today.",
                 "পাখি আসার দিন থেকে আজ পর্যন্ত যেকোনো তারিখ দিন।"), "error")
        return
    flash(_t("Please pick a real date: not in the future and not long before the flock arrived.",
             "সঠিক তারিখ দিন: ভবিষ্যতের নয়, আর পাখি আসার অনেক আগেরও নয়।"), "error")


def _full():
    flash(_t("This batch already has the maximum number of records of this kind.",
             "এই ব্যাচে এই ধরনের রেকর্ডের সর্বোচ্চ সংখ্যা হয়ে গেছে।"), "error")


@bp.route("/poultry/<int:bid>/log", methods=["POST"])
@login_required
def add_log(bid):
    uid = current_user()["id"]
    conn = get_db()
    b = _batch(conn, uid, bid)
    f = request.form
    day = _date_for(b, f.get("log_date"), from_start=True)
    deaths = to_int(f.get("deaths"), 0, 1000000, 0)
    feed = to_float(f.get("feed_kg"), 0, 100000, 0.0)
    eggs = to_int(f.get("eggs"), 0, 10000000, 0) if b["kind"] not in pc.NO_EGG_KINDS else 0
    if not day:
        conn.close(); _bad_date(True); return _back(bid, "daily")
    if _row_count(conn, "log", uid, bid) >= MAX_ROWS:
        conn.close(); _full(); return _back(bid, "daily")
    s = _summary(conn, uid, b)
    if deaths > max(s["alive"], 0):
        conn.close()
        flash(_t("You entered more deaths than birds alive (%d alive)." % max(s["alive"], 0),
                 "জীবিত পাখির (%d টি) চেয়ে বেশি মৃত্যু লিখেছেন।" % max(s["alive"], 0)), "error")
        return _back(bid, "daily")
    if not (deaths or feed or eggs or clip(f.get("note"), 200)):
        conn.close()
        flash(_t("Nothing to save: enter deaths, feed, eggs or a note.", "সংরক্ষণের কিছু নেই: মৃত্যু, খাবার, ডিম বা নোট লিখুন।"), "error")
        return _back(bid, "daily")
    conn.execute("INSERT INTO poultry_logs (user_id,batch_id,log_date,deaths,feed_kg,eggs,note) VALUES (?,?,?,?,?,?,?)",
                 (uid, bid, day, deaths, feed, eggs, clip(f.get("note"), 200)))
    conn.commit()
    conn.close()
    flash(_t("Saved.", "সংরক্ষিত।"), "success")
    return _back(bid, "daily")


@bp.route("/poultry/<int:bid>/money", methods=["POST"])
@login_required
def add_money(bid):
    uid = current_user()["id"]
    conn = get_db()
    b = _batch(conn, uid, bid)
    f = request.form
    typ = f.get("type") if f.get("type") in ("expense", "income") else None
    cats = pc.EXPENSE_CATS if typ == "expense" else pc.INCOME_CATS
    cat = f.get("category") if f.get("category") in cats else None
    bird_sale = typ == "income" and f.get("category") == "birds"
    day = _date_for(b, f.get("rec_date"), from_start=bird_sale)
    amount = to_float(f.get("amount"), 0, 1e9)
    qty = to_float(f.get("qty"), 0, 1e9, 0.0)
    weight_kg = to_float(f.get("weight_kg"), 0, 1e6, 0.0) if bird_sale else 0.0
    tab = "money"
    if not typ or not cat or amount is None or amount <= 0:
        conn.close()
        flash(_t("Choose a category and enter an amount greater than zero.", "ধরন বেছে শূন্যের বেশি টাকার অঙ্ক লিখুন।"), "error")
        return _back(bid, tab)
    if not day:
        conn.close(); _bad_date(bird_sale); return _back(bid, tab)
    if _row_count(conn, "money", uid, bid) >= MAX_ROWS:
        conn.close(); _full(); return _back(bid, tab)
    if typ == "income" and cat == "birds":
        s = _summary(conn, uid, b)
        if qty < 1 or int(qty) > max(s["alive"], 0):
            conn.close()
            flash(_t("For birds sold, enter how many (no more than the %d alive)." % max(s["alive"], 0),
                     "পাখি বিক্রির সংখ্যা লিখুন (জীবিত %d টির বেশি নয়)।" % max(s["alive"], 0)), "error")
            return _back(bid, tab)
        qty = float(int(qty))
    conn.execute("INSERT INTO poultry_money (user_id,batch_id,rec_date,type,category,qty,weight_kg,amount,note) VALUES (?,?,?,?,?,?,?,?,?)",
                 (uid, bid, day, typ, cat, qty, weight_kg, amount, clip(f.get("note"), 200)))
    conn.commit()
    conn.close()
    flash(_t("Saved.", "সংরক্ষিত।"), "success")
    return _back(bid, tab)


@bp.route("/poultry/<int:bid>/health", methods=["POST"])
@login_required
def add_health(bid):
    uid = current_user()["id"]
    conn = get_db()
    b = _batch(conn, uid, bid)
    f = request.form
    kind = f.get("kind") if f.get("kind") in pc.HEALTH_KINDS else None
    name = clip(f.get("name"), 80)
    day = _date_for(b, f.get("rec_date"))
    cost = to_float(f.get("cost"), 0, 1e9, 0.0)
    raw_due = (f.get("next_due") or "").strip()
    due = _date_for(b, raw_due, future_ok=True) if raw_due else ""
    if not kind or not name:
        conn.close()
        flash(_t("Choose the kind and write the name (for example the vaccine's name from its packet).",
                 "ধরন বেছে নাম লিখুন (যেমন টিকার প্যাকেটে লেখা নাম)।"), "error")
        return _back(bid, "health")
    if not day or (raw_due and not due):
        conn.close(); _bad_date(); return _back(bid, "health")
    if _row_count(conn, "health", uid, bid) >= MAX_ROWS:
        conn.close(); _full(); return _back(bid, "health")
    conn.execute("INSERT INTO poultry_health (user_id,batch_id,rec_date,kind,name,cost,next_due,note) VALUES (?,?,?,?,?,?,?,?)",
                 (uid, bid, day, kind, name, cost, due or "", clip(f.get("note"), 200)))
    conn.commit()
    conn.close()
    flash(_t("Saved.", "সংরক্ষিত।"), "success")
    return _back(bid, "health")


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


@bp.route("/poultry/<int:bid>/weight", methods=["POST"])
@login_required
def add_weight(bid):
    uid = current_user()["id"]
    conn = get_db()
    b = _batch(conn, uid, bid)
    f = request.form
    day = _date_for(b, f.get("rec_date"), from_start=True)
    n = to_int(f.get("sample_n"), 1, 100000)
    avg = to_float(f.get("avg_g"), 1, 20000)
    if not day:
        conn.close(); _bad_date(True); return _back(bid, "weights")
    if n is None or avg is None:
        conn.close()
        flash(_t("Enter how many birds you weighed and their average weight in grams.",
                 "কতটা পাখি ওজন করেছেন আর গড় ওজন (গ্রামে) লিখুন।"), "error")
        return _back(bid, "weights")
    if _row_count(conn, "weight", uid, bid) >= MAX_ROWS:
        conn.close(); _full(); return _back(bid, "weights")
    conn.execute("INSERT INTO poultry_weights (user_id,batch_id,rec_date,sample_n,avg_g) VALUES (?,?,?,?,?)",
                 (uid, bid, day, n, avg))
    conn.commit()
    conn.close()
    flash(_t("Saved.", "সংরক্ষিত।"), "success")
    return _back(bid, "weights")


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
