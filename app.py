"""
GreenField Smart Farming App — app.py v7
Flask 3 | SQLite (local) / PostgreSQL (production) | Auth | Google OAuth | Profile Photo | Full CRUD
"""
import os
import logging
import ipaddress
import re
import requests, sqlite3, json, hashlib, hmac, secrets, base64, string
from datetime import datetime, timedelta, timezone
from functools import wraps
from calendar import month_abbr
from werkzeug.security import generate_password_hash, check_password_hash
from flask import (Flask, render_template, request, redirect,
                   url_for, jsonify, flash, session, Response, abort,
                   g, has_request_context, send_from_directory, make_response)
import i18n
import vision
import farm_tasks
import realdata
import changelog
import time
from itsdangerous import URLSafeTimedSerializer

# ── Google OAuth ──────────────────────────────────────────────────
GOOGLE_CLIENT_ID     = os.environ.get("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.environ.get("GOOGLE_CLIENT_SECRET", "")
GOOGLE_OAUTH_ENABLED = bool(GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET)

if GOOGLE_OAUTH_ENABLED:
    from authlib.integrations.flask_client import OAuth

# ── OpenWeather ───────────────────────────────────────────────────
OPENWEATHER_KEY = os.environ.get("OPENWEATHER_KEY", "")

# ── Email (for password reset) ─────────────────────────────────────
# If these env vars are not set, reset links are printed to the server
# log instead of emailed — useful for local development/testing.
MAIL_SERVER   = os.environ.get("MAIL_SERVER", "")
MAIL_PORT     = int(os.environ.get("MAIL_PORT", "587"))
MAIL_USERNAME = os.environ.get("MAIL_USERNAME", "")
MAIL_PASSWORD = os.environ.get("MAIL_PASSWORD", "")
# Render's free plan blocks SMTP ports (25/465/587), so the recommended way is an HTTPS mail API (Brevo).
BREVO_API_KEY = os.environ.get("BREVO_API_KEY", "")
MAIL_FROM     = os.environ.get("MAIL_FROM", "") or MAIL_USERNAME      # must be a sender verified at Brevo
MAIL_ENABLED  = bool(BREVO_API_KEY and MAIL_FROM) or bool(MAIL_SERVER and MAIL_USERNAME and MAIL_PASSWORD)
APP_BASE_URL  = os.environ.get("APP_BASE_URL", "http://127.0.0.1:5000")

_log = logging.getLogger("greenfield")
app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 8 * 1024 * 1024    # photo uploads (profile photo / disease photo)
_sk = os.environ.get("SECRET_KEY", "")
if not _sk:
    # No SECRET_KEY configured: never fall back to a key that is public in the source code.
    _seed = os.environ.get("DATABASE_URL", "")
    if _seed:
        _sk = hashlib.sha256(("gf-session-v1|" + _seed).encode()).hexdigest()   # stable, not guessable
    else:
        _sk = secrets.token_hex(32)                                              # local dev: fresh per start
    print("[security] SECRET_KEY not set - derived a private key. Set SECRET_KEY in the environment.")
app.secret_key = _sk
_IS_HTTPS = os.environ.get("APP_BASE_URL", "").startswith("https://") or bool(os.environ.get("RENDER"))
_IS_PROD  = _IS_HTTPS or os.environ.get("FLASK_ENV") == "production"
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=_IS_HTTPS,
    PERMANENT_SESSION_LIFETIME=timedelta(days=14),
)

# ── Google OAuth setup ─────────────────────────────────────────────
if GOOGLE_OAUTH_ENABLED:
    oauth = OAuth(app)
    google = oauth.register(
        name="google",
        client_id=GOOGLE_CLIENT_ID,
        client_secret=GOOGLE_CLIENT_SECRET,
        server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
        client_kwargs={"scope": "openid email profile"},
    )

# ── Database backend selection ─────────────────────────────────────
# Render provides DATABASE_URL when a PostgreSQL instance is attached.
# This is persistent storage — data survives redeploys and sleep cycles,
# unlike the free-tier filesystem which resets on every deploy.
DATABASE_URL = os.environ.get("DATABASE_URL", "")
USE_POSTGRES = bool(DATABASE_URL)

if USE_POSTGRES:
    import psycopg2
    import psycopg2.extras
    # Render's DATABASE_URL sometimes starts with postgres:// — psycopg2 needs postgresql://
    if DATABASE_URL.startswith("postgres://"):
        DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)
else:
    # Local development fallback — SQLite file on disk
    _render_disk = "/data"
    if os.path.isdir(_render_disk):
        DB_PATH = os.path.join(_render_disk, "farming.db")
    else:
        DB_PATH = os.path.join(os.path.dirname(__file__), "database", "farming.db")

# ══════════════════════════════════════════════════════════════════
#  DATABASE — dual backend (SQLite local / PostgreSQL production)
# ══════════════════════════════════════════════════════════════════
class _DictRow(dict):
    """Makes psycopg2 rows behave like sqlite3.Row: supports both
    dict-style access (row['col']), attribute access (row.col), AND
    positional integer access (row[0]) — the same as sqlite3.Row.
    RealDictCursor only gives plain dicts (string keys only), so
    without this override any `row[0]` in the codebase (e.g. reading
    a bare COUNT(*) result) raises KeyError: 0 on PostgreSQL."""
    def __getattr__(self, key):
        try:
            return self[key]
        except KeyError:
            raise AttributeError(key)

    def __getitem__(self, key):
        if isinstance(key, int):
            # Python dicts preserve insertion order (3.7+), and
            # RealDictCursor preserves column order, so this matches
            # sqlite3.Row's positional indexing behaviour.
            return list(self.values())[key]
        return super().__getitem__(key)

class PGConnWrapper:
    """Wraps a psycopg2 connection so the rest of the app can call
    conn.execute(...) exactly like it does with sqlite3, without
    rewriting every single query in the codebase."""
    def __init__(self, raw_conn, pool=None):
        self._conn = raw_conn
        self._pool = pool            # when set, close() hands the connection back instead of closing it

    def execute(self, query, params=()):
        # SQLite uses "?" placeholders, PostgreSQL uses "%s"
        pg_query = query.replace("?", "%s")
        # SQLite's AUTOINCREMENT / datetime('now') need PG equivalents
        pg_query = pg_query.replace("AUTOINCREMENT", "")
        pg_query = pg_query.replace("datetime('now')", "NOW()::text")
        pg_query = pg_query.replace("INTEGER PRIMARY KEY", "SERIAL PRIMARY KEY")
        cur = self._conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute(pg_query, params)
        return _CursorWrapper(cur, self._conn)

    def executescript(self, script):
        cur = self._conn.cursor()
        # Split on ; but keep statements intact — PostgreSQL runs one at a time via psycopg2.
        # Each statement gets a savepoint, so one that fails (or hits the lock timeout) undoes only itself.
        for stmt in script.replace("AUTOINCREMENT", "").split(";"):
            stmt = stmt.strip()
            if not stmt or stmt.startswith("--"):
                continue
            stmt = stmt.replace("INTEGER PRIMARY KEY", "SERIAL PRIMARY KEY")
            stmt = stmt.replace("datetime('now')", "NOW()::text")
            try:
                cur.execute("SAVEPOINT gf_stmt")
                cur.execute(stmt)
                cur.execute("RELEASE SAVEPOINT gf_stmt")
            except Exception as exc:
                _log.warning("start-up statement skipped (%s): %.80s", " ".join(str(exc).split())[:120], " ".join(stmt.split()))
                try:
                    cur.execute("ROLLBACK TO SAVEPOINT gf_stmt")
                except Exception:
                    self._conn.rollback()
        self._conn.commit()

    def commit(self):
        self._conn.commit()

    def rollback(self):
        if self._conn is not None:   # after close() the connection may already belong to another request
            self._conn.rollback()

    def close(self):
        conn, self._conn = self._conn, None      # idempotent: a second close() must never return it twice
        if conn is None:
            return
        if self._pool is not None:
            self._pool.put(conn)
        else:
            conn.close()

class _CursorWrapper:
    """Wraps a psycopg2 cursor so .fetchone()/.fetchall() return
    sqlite3.Row-like objects and lastrowid works like sqlite3."""
    def __init__(self, cur, conn):
        self._cur = cur
        self._conn = conn

    def fetchone(self):
        row = self._cur.fetchone()
        return _DictRow(row) if row is not None else None

    def fetchall(self):
        return [_DictRow(r) for r in self._cur.fetchall()]

    @property
    def lastrowid(self):
        # psycopg2 doesn't support .lastrowid natively.
        # Routes that need the new row's id should use "... RETURNING id"
        # and read it via fetchone() instead (see save_fertilizer for example).
        try:
            row = self._cur.fetchone()
            return row["id"] if row else None
        except Exception:
            return None


def _pg_connect(dsn):
    """Open a PostgreSQL connection that gives up after 15 s instead of waiting forever (a stuck start-up must fail loudly)."""
    import psycopg2 as _pg
    return _pg.connect(dsn, connect_timeout=15)


_PG_POOL = None
def _get_pg_pool():
    """One small pool per worker process (created lazily, after gunicorn has forked). None = pooling off."""
    global _PG_POOL
    if not USE_POSTGRES:
        return None
    if _PG_POOL is None:
        import dbpool
        if not dbpool.enabled():
            return None
        _PG_POOL = dbpool.PgPool(DATABASE_URL, _pg_connect)
    return _PG_POOL


def get_db():
    """Returns a connection object. Same .execute()/.commit()/.close()
    interface regardless of which database backend is active.
    Every connection opened during a web request is closed again when the request ends,
    even if the view crashed (otherwise errors would leak connections / keep DB locks)."""
    if USE_POSTGRES:
        pool = _get_pg_pool()
        try:
            raw = pool.get() if pool else _pg_connect(DATABASE_URL)
        except Exception:
            if not pool:
                raise
            _log.warning("connection pool failed, opening a direct connection", exc_info=True)
            pool, raw = None, _pg_connect(DATABASE_URL)
        conn = PGConnWrapper(raw, pool)
    else:
        conn = sqlite3.connect(DB_PATH, timeout=10)
        conn.execute("PRAGMA foreign_keys = ON")
        conn.row_factory = sqlite3.Row
    try:
        if has_request_context():
            g.setdefault("_gf_conns", []).append(conn)
    except Exception:
        _log.debug("ignored error", exc_info=True)
    return conn

@app.teardown_request
def _close_leaked_connections(exc):
    for c in g.pop("_gf_conns", []):
        try:
            c.rollback() if exc else None
        except Exception:
            _log.debug("ignored error", exc_info=True)
        try:
            c.close()
        except Exception:
            _log.debug("ignored error", exc_info=True)


def migrate_db(conn):
    """Safely add new columns to existing databases — works on both backends."""
    new_cols = [
        ("users", "phone",        "TEXT DEFAULT ''"),
        ("users", "bio",          "TEXT DEFAULT ''"),
        ("users", "location",     "TEXT DEFAULT ''"),
        ("users", "farm_name",    "TEXT DEFAULT ''"),
        ("users", "avatar_color", "TEXT DEFAULT '#2E7D32'"),
        ("users", "avatar_photo", "TEXT DEFAULT ''"),
        ("users", "google_id",    "TEXT DEFAULT ''"),
        ("users", "account_id",   "TEXT"),
        ("disease_scans", "photo_key", "TEXT DEFAULT ''"),
        ("users", "sess_ver", "INTEGER DEFAULT 0"),
        ("users", "email_verified", "INTEGER DEFAULT 0"),     # 1 = the owner of this inbox clicked our link (or Google verified it)
        ("users", "verify_token",   "TEXT"),                   # SHA-256 of the e-mail link token (never the token itself)
        ("users", "verify_expires", "TEXT"),
        ("users", "verify_pending", "INTEGER DEFAULT 0"),     # 1 = sign-up still waiting for the link (may be cleaned up)
        ("users", "pending_email",  "TEXT"),
        ("users", "seen_release",   "TEXT"),                   # last "What's new" update this person has seen (changelog.py)                   # new address waiting to be confirmed (e-mail change)
        ("poultry_money", "weight_kg", "REAL DEFAULT 0"),
        ("users", "farm_types", "TEXT DEFAULT ''"),          # sections the person turned on: crop,chicken,duck,cattle,goat (sections.py); empty = worked out from their records
        ("users", "plan", "TEXT DEFAULT 'free'"),            # 'free' or 'pro' (plans.py)
        ("users", "plan_until", "TEXT DEFAULT ''"),            # last day Pro runs (YYYY-MM-DD); empty = until switched off
        ("price_history", "user_id", "INTEGER"),
        ("price_history", "source", "TEXT DEFAULT 'live'"),
        ("plan_requests", "pay_method", "TEXT DEFAULT ''"),   # how the person paid: bkash / nagad / rocket / bank / other
        ("plan_requests", "pay_ref",    "TEXT DEFAULT ''"),   # transaction ID they typed; one ID can only ever be used once
        ("plan_requests", "pay_amount", "REAL DEFAULT 0"),
        ("plan_requests", "pay_from4",  "TEXT DEFAULT ''"),   # last 4 digits of the sending number
        ("plan_requests", "section",    "TEXT DEFAULT ''"),   # which farm section the Pro request is for ('' = asked before sections existed)
    ]
    have = set()
    if USE_POSTGRES:
        # ALTER TABLE needs the strictest lock on the table EVEN when the column already exists, so on a busy database it can
        # wait for a long time (and made a deploy time out). Look first, without any lock, and only alter what is really missing.
        try:
            have = {(r["table_name"], r["column_name"]) for r in
                    conn.execute("SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = 'public'").fetchall()}
            conn.rollback()
        except Exception:
            have = set()
            try:
                conn.rollback()
            except Exception:
                _log.debug("ignored error", exc_info=True)
    for table, col, definition in new_cols:
        if (table, col) in have:
            continue
        try:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {definition}")
            conn.commit()
        except Exception:
            try:
                conn.rollback()
            except Exception:
                _log.debug("ignored error", exc_info=True)


_ACCOUNT_ALPHABET = "".join(c for c in string.ascii_uppercase + string.digits if c not in "01OIL")

def _new_account_id(conn):
    """Random, human-friendly, unique ID such as GF-7K4Q9XMA."""
    for _ in range(20):
        code = "GF-" + "".join(secrets.choice(_ACCOUNT_ALPHABET) for _ in range(8))
        if not conn.execute("SELECT 1 FROM users WHERE account_id=?", (code,)).fetchone():
            return code
    return "GF-" + secrets.token_hex(6).upper()

def ensure_account_id(conn, uid):
    """Give a user an Account ID if they do not have one yet; return it."""
    row = conn.execute("SELECT account_id FROM users WHERE id=?", (uid,)).fetchone()
    if row and row["account_id"]:
        return row["account_id"]
    code = _new_account_id(conn)
    conn.execute("UPDATE users SET account_id=? WHERE id=?", (code, uid))
    conn.commit()
    return code

def backfill_account_ids(conn):
    """Assign IDs to every existing account that has none, then enforce uniqueness."""
    try:
        rows = conn.execute("SELECT id FROM users WHERE account_id IS NULL OR account_id=''").fetchall()
        for r in rows:
            ensure_account_id(conn, r["id"])
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_account_id ON users(account_id)")
        conn.commit()
    except Exception as e:
        print("[account_id backfill]", e)
        try: conn.rollback()
        except Exception: _log.debug("ignored error", exc_info=True)


def init_db():
    if not USE_POSTGRES:
        os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = get_db()
    _pg_start_guard(conn)
    migrate_db(conn)
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            name         TEXT    NOT NULL,
            email        TEXT    NOT NULL UNIQUE,
            password     TEXT    NOT NULL,
            role         TEXT    NOT NULL DEFAULT 'farmer',
            phone        TEXT    DEFAULT '',
            bio          TEXT    DEFAULT '',
            location     TEXT    DEFAULT '',
            farm_name    TEXT    DEFAULT '',
            avatar_color TEXT    DEFAULT '#2E7D32',
            avatar_photo TEXT    DEFAULT '',
            google_id    TEXT    DEFAULT '',
            account_id   TEXT,
            created_at   TEXT    DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS password_resets (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id    INTEGER NOT NULL,
            token      TEXT    NOT NULL UNIQUE,
            expires_at TEXT    NOT NULL,
            used       INTEGER NOT NULL DEFAULT 0,
            created_at TEXT    DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS farms (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id       INTEGER NOT NULL,
            farm_name     TEXT    NOT NULL,
            crop_type     TEXT    NOT NULL,
            location      TEXT    NOT NULL,
            area          REAL    NOT NULL,
            planting_date TEXT    NOT NULL,
            status        TEXT    NOT NULL DEFAULT 'Active',
            created_at    TEXT    DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS crop_notes (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            farm_id    INTEGER NOT NULL,
            user_id    INTEGER NOT NULL,
            title      TEXT    NOT NULL DEFAULT 'Observation',
            note       TEXT    NOT NULL,
            category   TEXT    NOT NULL DEFAULT 'General',
            created_at TEXT    DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS fertilizer_history (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id    INTEGER NOT NULL,
            crop_type  TEXT    NOT NULL,
            area       REAL    NOT NULL,
            n_kg       REAL    NOT NULL,
            p_kg       REAL    NOT NULL,
            k_kg       REAL    NOT NULL,
            total_kg   REAL    NOT NULL,
            urea_kg    REAL    NOT NULL,
            label      TEXT    DEFAULT '',
            created_at TEXT    DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS usage_daily (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id    INTEGER NOT NULL,
            day        TEXT    NOT NULL,
            feature    TEXT    NOT NULL,
            UNIQUE (user_id, day, feature)
        );
        CREATE TABLE IF NOT EXISTS feature_usage (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id    INTEGER NOT NULL,
            day        TEXT    NOT NULL,
            section    TEXT    NOT NULL,
            feature    TEXT    NOT NULL,
            seconds    INTEGER NOT NULL DEFAULT 0,
            views      INTEGER NOT NULL DEFAULT 0,
            UNIQUE (user_id, day, section, feature)
        );
        CREATE INDEX IF NOT EXISTS idx_feature_usage_day ON feature_usage (day);
        CREATE TABLE IF NOT EXISTS org_accounts (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id     INTEGER NOT NULL UNIQUE,
            org_name    TEXT    NOT NULL,
            code        TEXT    NOT NULL UNIQUE,
            created_at  TEXT    DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS org_links (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            org_id      INTEGER NOT NULL,
            farmer_id   INTEGER NOT NULL,
            created_at  TEXT    DEFAULT (datetime('now')),
            UNIQUE (org_id, farmer_id)
        );
        CREATE INDEX IF NOT EXISTS idx_org_links_farmer ON org_links (farmer_id);
        CREATE TABLE IF NOT EXISTS quota_daily (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id    INTEGER NOT NULL,
            day        TEXT    NOT NULL,
            kind       TEXT    NOT NULL,
            n          INTEGER NOT NULL DEFAULT 0,
            UNIQUE (user_id, day, kind)
        );
        CREATE TABLE IF NOT EXISTS notifications (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id    INTEGER NOT NULL,
            kind       TEXT    NOT NULL,
            detail     TEXT    DEFAULT '',
            is_read    INTEGER NOT NULL DEFAULT 0,
            created_at TEXT    DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS new_seen (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id    INTEGER NOT NULL,
            screen     TEXT    NOT NULL,
            seen_n     INTEGER NOT NULL DEFAULT 0,
            UNIQUE (user_id, screen)
        );
        CREATE TABLE IF NOT EXISTS saved_plans (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id     INTEGER NOT NULL,
            name        TEXT    DEFAULT '',
            crop        TEXT    DEFAULT '',
            query       TEXT    DEFAULT '',
            area        REAL    DEFAULT 0,
            revenue     REAL    DEFAULT 0,
            cost        REAL    DEFAULT 0,
            profit_low  REAL    DEFAULT 0,
            profit_typ  REAL    DEFAULT 0,
            profit_high REAL    DEFAULT 0,
            created_at  TEXT    DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_saved_plans_user ON saved_plans (user_id, id);
        CREATE TABLE IF NOT EXISTS plan_requests (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id    INTEGER NOT NULL,
            note       TEXT    DEFAULT '',
            status     TEXT    NOT NULL DEFAULT 'open',
            created_at TEXT    DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS section_plans (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id    INTEGER NOT NULL,
            section    TEXT    NOT NULL,
            plan_until TEXT    DEFAULT '',
            UNIQUE (user_id, section)
        );
        CREATE TABLE IF NOT EXISTS poultry_batches (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id       INTEGER NOT NULL,
            name          TEXT    NOT NULL,
            kind          TEXT    NOT NULL DEFAULT 'broiler',
            start_date    TEXT    NOT NULL,
            initial_count INTEGER NOT NULL DEFAULT 0,
            chick_cost    REAL    NOT NULL DEFAULT 0,
            status        TEXT    NOT NULL DEFAULT 'open',
            closed_date   TEXT    DEFAULT '',
            notes         TEXT    DEFAULT '',
            created_at    TEXT    DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS poultry_logs (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id    INTEGER NOT NULL,
            batch_id   INTEGER NOT NULL,
            log_date   TEXT    NOT NULL,
            deaths     INTEGER NOT NULL DEFAULT 0,
            feed_kg    REAL    NOT NULL DEFAULT 0,
            eggs       INTEGER NOT NULL DEFAULT 0,
            note       TEXT    DEFAULT '',
            created_at TEXT    DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS poultry_health (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id    INTEGER NOT NULL,
            batch_id   INTEGER NOT NULL,
            rec_date   TEXT    NOT NULL,
            kind       TEXT    NOT NULL DEFAULT 'vaccine',
            name       TEXT    NOT NULL DEFAULT '',
            cost       REAL    NOT NULL DEFAULT 0,
            next_due   TEXT    DEFAULT '',
            done       INTEGER NOT NULL DEFAULT 0,
            note       TEXT    DEFAULT '',
            created_at TEXT    DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS poultry_weights (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id    INTEGER NOT NULL,
            batch_id   INTEGER NOT NULL,
            rec_date   TEXT    NOT NULL,
            sample_n   INTEGER NOT NULL DEFAULT 0,
            avg_g      REAL    NOT NULL DEFAULT 0,
            created_at TEXT    DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS poultry_money (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id    INTEGER NOT NULL,
            batch_id   INTEGER NOT NULL,
            rec_date   TEXT    NOT NULL,
            type       TEXT    NOT NULL DEFAULT 'expense',
            category   TEXT    NOT NULL DEFAULT 'other',
            qty        REAL    NOT NULL DEFAULT 0,
            weight_kg  REAL    NOT NULL DEFAULT 0,
            amount     REAL    NOT NULL DEFAULT 0,
            note       TEXT    DEFAULT '',
            created_at TEXT    DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS livestock_groups (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id       INTEGER NOT NULL,
            name          TEXT    NOT NULL,
            kind          TEXT    NOT NULL DEFAULT 'dairy_cow',
            start_date    TEXT    NOT NULL,
            initial_count INTEGER NOT NULL DEFAULT 0,
            unit_cost     REAL    NOT NULL DEFAULT 0,
            status        TEXT    NOT NULL DEFAULT 'open',
            closed_date   TEXT    DEFAULT '',
            notes         TEXT    DEFAULT '',
            created_at    TEXT    DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS livestock_logs (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id    INTEGER NOT NULL,
            group_id   INTEGER NOT NULL,
            log_date   TEXT    NOT NULL,
            deaths     INTEGER NOT NULL DEFAULT 0,
            births     INTEGER NOT NULL DEFAULT 0,
            feed_kg    REAL    NOT NULL DEFAULT 0,
            milk_l     REAL    NOT NULL DEFAULT 0,
            note       TEXT    DEFAULT '',
            created_at TEXT    DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS livestock_health (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id    INTEGER NOT NULL,
            group_id   INTEGER NOT NULL,
            rec_date   TEXT    NOT NULL,
            kind       TEXT    NOT NULL DEFAULT 'vaccine',
            name       TEXT    NOT NULL DEFAULT '',
            cost       REAL    NOT NULL DEFAULT 0,
            next_due   TEXT    DEFAULT '',
            done       INTEGER NOT NULL DEFAULT 0,
            note       TEXT    DEFAULT '',
            created_at TEXT    DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS livestock_weights (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id    INTEGER NOT NULL,
            group_id   INTEGER NOT NULL,
            rec_date   TEXT    NOT NULL,
            sample_n   INTEGER NOT NULL DEFAULT 0,
            avg_kg     REAL    NOT NULL DEFAULT 0,
            created_at TEXT    DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS livestock_money (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id    INTEGER NOT NULL,
            group_id   INTEGER NOT NULL,
            rec_date   TEXT    NOT NULL,
            type       TEXT    NOT NULL DEFAULT 'expense',
            category   TEXT    NOT NULL DEFAULT 'other',
            qty        REAL    NOT NULL DEFAULT 0,
            weight_kg  REAL    NOT NULL DEFAULT 0,
            amount     REAL    NOT NULL DEFAULT 0,
            note       TEXT    DEFAULT '',
            created_at TEXT    DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS activity_log (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            action     TEXT    NOT NULL,
            target     TEXT    NOT NULL,
            detail     TEXT    DEFAULT '',
            created_at TEXT    DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS crop_growth (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            farm_id        INTEGER NOT NULL,
            user_id        INTEGER NOT NULL,
            planting_date  TEXT    NOT NULL,
            expected_days  INTEGER NOT NULL DEFAULT 90,
            harvest_date   TEXT    DEFAULT '',
            growth_stage   TEXT    NOT NULL DEFAULT 'Seedling',
            notes          TEXT    DEFAULT '',
            created_at     TEXT    DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS irrigation_log (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            farm_id      INTEGER NOT NULL,
            user_id      INTEGER NOT NULL,
            date         TEXT    NOT NULL,
            water_liters REAL    NOT NULL DEFAULT 0,
            method       TEXT    NOT NULL DEFAULT 'Manual',
            duration_min INTEGER NOT NULL DEFAULT 0,
            notes        TEXT    DEFAULT '',
            created_at   TEXT    DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS disease_scans (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id       INTEGER NOT NULL,
            farm_id       INTEGER NOT NULL DEFAULT 0,
            crop          TEXT    DEFAULT '',
            diagnosis     TEXT    DEFAULT '',
            health_status TEXT    DEFAULT '',
            confidence    INTEGER DEFAULT 0,
            severity      TEXT    DEFAULT '',
            result_json   TEXT    NOT NULL,
            thumb         TEXT    DEFAULT '',
            lang          TEXT    DEFAULT 'en',
            photo_key     TEXT    DEFAULT '',
            created_at    TEXT    DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS price_history (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            crop       TEXT    NOT NULL,
            price      REAL    NOT NULL,
            unit       TEXT    DEFAULT 'kg',
            day        TEXT    NOT NULL,
            created_at TEXT    DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS push_subs (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id    INTEGER NOT NULL,
            endpoint   TEXT    NOT NULL UNIQUE,
            p256dh     TEXT    NOT NULL,
            auth       TEXT    NOT NULL,
            lang       TEXT    DEFAULT 'en',
            created_at TEXT    DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS offline_sync (
            id      INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            cid     TEXT    NOT NULL,
            UNIQUE (user_id, cid)
        );
        CREATE TABLE IF NOT EXISTS login_events (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id    INTEGER NOT NULL,
            method     TEXT    NOT NULL,
            device     TEXT    NOT NULL,
            device_id  TEXT    NOT NULL,
            net        TEXT    DEFAULT '',
            created_at TEXT    DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS push_log (
            id      INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            task_id TEXT    NOT NULL,
            day     TEXT    NOT NULL
        );
        CREATE TABLE IF NOT EXISTS expense_log (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            farm_id     INTEGER NOT NULL,
            user_id     INTEGER NOT NULL,
            type        TEXT    NOT NULL DEFAULT 'expense',
            category    TEXT    NOT NULL DEFAULT 'Other',
            amount      REAL    NOT NULL,
            description TEXT    DEFAULT '',
            date        TEXT    NOT NULL,
            created_at  TEXT    DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS sensor_devices (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id    INTEGER NOT NULL,
            farm_id    INTEGER NOT NULL,
            name       TEXT    NOT NULL,
            token_hash TEXT    NOT NULL UNIQUE,
            token_hint TEXT    DEFAULT '',
            created_at TEXT    DEFAULT '',
            last_seen  TEXT    DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS sensor_readings (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            device_id  INTEGER NOT NULL,
            farm_id    INTEGER NOT NULL,
            user_id    INTEGER NOT NULL,
            moisture   REAL    NOT NULL,
            temp       REAL,
            source     TEXT    DEFAULT 'device',
            created_at TEXT    NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_sensor_readings_farm ON sensor_readings (farm_id, id);
        CREATE INDEX IF NOT EXISTS idx_sensor_readings_dev ON sensor_readings (device_id, id);
        CREATE TABLE IF NOT EXISTS forecast_inputs (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id        INTEGER NOT NULL,
            farm_id        INTEGER NOT NULL,
            yield_per_acre REAL,
            price_per_kg   REAL,
            remaining_cost REAL,
            updated_at     TEXT DEFAULT '',
            UNIQUE (user_id, farm_id)
        );
    """)
    migrate_db(conn)          # re-run: adds any column a pre-existing table is missing
    enable_rls(conn)            # Supabase: keep every table closed to its public Data API (the app connects directly)
    backfill_account_ids(conn)  # every account gets a unique Account ID
    try:                        # one transaction ID can pay for Pro only once, even if two people send it at the same moment
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_plan_requests_payref ON plan_requests (pay_ref) WHERE pay_ref <> ''")
        conn.commit()
    except Exception:
        _log.warning("payment reference index skipped", exc_info=True)
        try:
            conn.rollback()
        except Exception:
            _log.debug("ignored error", exc_info=True)
    # Google already verified these inboxes, and demo accounts have no real mailbox: they never need our e-mail link.
    conn.execute("UPDATE users SET email_verified=1 WHERE COALESCE(email_verified,0)=0 AND (COALESCE(google_id,'')<>'' OR role='demo')")
    conn.commit()
    _pg_start_guard_end(conn)
    conn.close()


def enable_rls(conn):
    """Postgres only. Turns on row-level security for every table in the public schema that does not have it yet, so
    Supabase's public Data API can not read them with the anon key. The app itself connects as the table owner, which is
    not affected. Runs on every start, so a table added later is covered too. Tables that already have it are not touched
    (no lock needed), and a table that stays locked for 4 s is skipped until the next start. Never stops the app from starting."""
    if not USE_POSTGRES:
        return
    try:
        conn.execute("DO $$ DECLARE r record; BEGIN SET LOCAL lock_timeout = '4s'; "
                     "FOR r IN SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                     "WHERE n.nspname = 'public' AND c.relkind = 'r' AND NOT c.relrowsecurity LOOP "
                     "BEGIN EXECUTE 'ALTER TABLE public.' || quote_ident(r.relname) || ' ENABLE ROW LEVEL SECURITY'; "
                     "EXCEPTION WHEN lock_not_available THEN RAISE NOTICE 'row-level security skipped for a busy table'; END; "
                     "END LOOP; END $$")   # no percent character here: the driver would read it as a placeholder
        conn.commit()
    except Exception:
        _log.warning("could not enable row-level security", exc_info=True)
        try:
            conn.rollback()
        except Exception:
            pass


def _pg_start_guard(conn):
    """Postgres only, start-up only. (1) Gives every start-up statement a time limit, so a lock held by another session makes
    one statement skip with a log line instead of hanging the whole deploy. (2) Ends sessions of this app's own database user
    that have sat inside an unfinished transaction for over a minute (a leaked one would hold its locks forever)."""
    if not USE_POSTGRES:
        return
    for q in ("SET lock_timeout = '20s'", "SET statement_timeout = '120s'",
              "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = current_database() AND usename = current_user "
              "AND pid <> pg_backend_pid() AND state IN ('idle in transaction', 'idle in transaction (aborted)') "
              "AND state_change < now() - interval '60 seconds'"):
        try:
            conn.execute(q)
            conn.commit()
        except Exception:
            _log.warning("start-up guard step skipped", exc_info=True)
            try:
                conn.rollback()
            except Exception:
                pass


def _pg_start_guard_end(conn):
    if not USE_POSTGRES:
        return
    try:
        conn.execute("RESET lock_timeout")
        conn.execute("RESET statement_timeout")
        conn.commit()
    except Exception:
        _log.debug("ignored error", exc_info=True)


def log_activity(action, target, detail=""):
    try:
        conn = get_db()
        conn.execute("INSERT INTO activity_log (action,target,detail) VALUES (?,?,?)",
                     (action, target, detail))
        conn.commit()
        conn.close()
    except Exception:
        _log.debug("ignored error", exc_info=True)


def _mail_page(name, title, lead, button, link, foot):
    """One simple, safe HTML e-mail body (every value that came from a user is escaped)."""
    import html as _html
    name = _html.escape(str(name or ""))[:80]
    p = urlparse(str(link or ""))
    logo = (f'<p style="text-align:center;margin:0 0 6px"><img src="{_html.escape(p.scheme)}://{_html.escape(p.netloc)}/static/img/logo-mark-128.png" '
            f'width="64" height="64" alt="GreenField" style="display:inline-block"></p>') if p.scheme == "https" and p.netloc else ""
    return f"""
        <div style="font-family:Arial,sans-serif;max-width:480px;margin:auto">
          {logo}
          <h2 style="color:#2E7D32">{"" if logo else "🌱 "}{_html.escape(title)}</h2>
          <p>Hi {name},</p>
          <p>{_html.escape(lead)}</p>
          <p style="text-align:center;margin:28px 0">
            <a href="{_html.escape(link)}" style="background:#2E7D32;color:#fff;
              padding:12px 28px;border-radius:8px;text-decoration:none;
              font-weight:bold">{_html.escape(button)}</a>
          </p>
          <p style="color:#777;font-size:13px">{_html.escape(foot)}</p>
        </div>
        """

def _deliver_mail(to_email, subject, text_body, html_body, tag, link):
    """Send one e-mail (Brevo HTTPS API, else SMTP). Without mail settings the link is printed in dev
    and NEVER written to a production log (a link is as good as a password)."""
    if not MAIL_ENABLED:
        if _IS_PROD:
            print(f"[{tag}] Email is not configured - no link was sent (set BREVO_API_KEY + MAIL_FROM).")
            return False
        print("=" * 60)
        print(f"[{tag}] Email not configured (dev mode) - link for {to_email}:")
        print(link)
        print("=" * 60)
        return True
    import smtplib
    from email.mime.text import MIMEText
    from email.mime.multipart import MIMEMultipart
    try:
        if BREVO_API_KEY and MAIL_FROM:
            r = requests.post(
                "https://api.brevo.com/v3/smtp/email",
                headers={"api-key": BREVO_API_KEY, "accept": "application/json"},
                json={"sender": {"name": "GreenField", "email": MAIL_FROM},
                      "to": [{"email": to_email}], "subject": subject,
                      "htmlContent": html_body, "textContent": text_body},
                timeout=10)
            if r.status_code in (200, 201, 202):
                return True
            try:                                   # Brevo explains the refusal ("unauthorized", "invalid_parameter"...); no secrets in it
                why = str((r.json() or {}).get("message", ""))[:160]
            except Exception:
                why = ""
            print(f"[{tag}] Mail API refused the message: HTTP {r.status_code} {why}")
            return False
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = MAIL_FROM or MAIL_USERNAME
        msg["To"] = to_email
        msg.attach(MIMEText(text_body, "plain"))
        msg.attach(MIMEText(html_body, "html"))
        with smtplib.SMTP(MAIL_SERVER, MAIL_PORT, timeout=10) as server:
            server.starttls()
            server.login(MAIL_USERNAME, MAIL_PASSWORD)
            server.sendmail(MAIL_USERNAME, to_email, msg.as_string())
        return True
    except Exception as e:
        print(f"[{tag}] Email send failed: {type(e).__name__}")
        if not _IS_PROD:
            print(f"[{tag}] Fallback link for {to_email}: {link}")
        return False

def send_reset_email(to_email, name, reset_link):
    """Password-reset link (valid 1 hour)."""
    text_body = f"""Hi {name},

We received a request to reset your GreenField password.
Click the link below to set a new password (valid for 1 hour):

{reset_link}

If you didn't request this, you can safely ignore this email.

— GreenField Smart Farming
"""
    html_body = _mail_page(name, "Reset your password",
                           "We received a request to reset your GreenField password. Click the button below (valid for 1 hour):",
                           "Reset Password", reset_link,
                           "If you didn't request this, you can safely ignore this email.")
    return _deliver_mail(to_email, "Reset your GreenField password", text_body, html_body, "PASSWORD RESET", reset_link)

def send_verify_email(to_email, name, link):
    """Proof-of-inbox link for sign-up / new e-mail address (valid 24 hours)."""
    text_body = f"""Hi {name},

Please confirm that this e-mail address is yours, to finish setting up GreenField.
Open the link below and enter the password you chose (valid for 24 hours):

{link}

If you did not sign up, ignore this e-mail - nobody can use the account without this step.

— GreenField Smart Farming
"""
    html_body = _mail_page(name, "Confirm your email",
                           "Please confirm that this e-mail address is yours. The next page asks for the password you chose (valid for 24 hours).",
                           "Confirm email", link,
                           "If you did not sign up, ignore this e-mail - nobody can use the account without this step.")
    return _deliver_mail(to_email, "Confirm your GreenField email", text_body, html_body, "EMAIL VERIFY", link)

# ══════════════════════════════════════════════════════════════════
#  AUTH HELPERS
# ══════════════════════════════════════════════════════════════════

# ══════════════════════════════════════════════════════════════════
#  SECURITY HELPERS
# ══════════════════════════════════════════════════════════════════
from markupsafe import escape as _esc
import threading
from urllib.parse import urlparse

_throttle_lock = threading.Lock()
_throttle_hits = {}          # key -> [timestamps]

# Cloudflare's published edge ranges (https://www.cloudflare.com/ips). Render's traffic arrives through Cloudflare,
# which appends the visitor's address to X-Forwarded-For - after it, the entries are Cloudflare's own and Render's.
_PROXY_NETS = [ipaddress.ip_network(n) for n in (
    "173.245.48.0/20", "103.21.244.0/22", "103.22.200.0/22", "103.31.4.0/22", "141.101.64.0/18", "108.162.192.0/18",
    "190.93.240.0/20", "188.114.96.0/20", "197.234.240.0/22", "198.41.128.0/17", "162.158.0.0/15", "104.16.0.0/13",
    "104.24.0.0/14", "172.64.0.0/13", "131.0.72.0/22",
    "2400:cb00::/32", "2606:4700::/32", "2803:f800::/32", "2405:b500::/32", "2405:8100::/32", "2a06:98c0::/29", "2c0f:f248::/32")]

def _is_proxy_addr(ip):
    return ip.is_private or any(ip in n for n in _PROXY_NETS)

def client_ip():
    """The visitor's address behind Render + Cloudflare.
    Walk X-Forwarded-For from the RIGHT, skipping our own hosting network and Cloudflare's edge servers; the first
    other address was added by Cloudflare itself, so it is the real visitor. Anything a visitor forges sits further
    LEFT and is never reached. (Taking the last entry blindly made everybody look like one internal address,
    which also shared one rate-limit bucket between all visitors.)"""
    xff = request.headers.get("X-Forwarded-For", "")
    if xff:
        parts = [x.strip() for x in xff.split(",") if x.strip()]
        for cand in reversed(parts):
            try:
                if not _is_proxy_addr(ipaddress.ip_address(cand)):
                    return cand[:64]
            except ValueError:
                continue
        if parts:
            return parts[-1][:64]
    return (request.remote_addr or "?")[:64]

def throttle_blocked(key, limit, window):
    """True if `key` already has `limit` hits within `window` seconds (read-only check)."""
    now = time.time()
    with _throttle_lock:
        hits = [t for t in _throttle_hits.get(key, []) if now - t < window]
        _throttle_hits[key] = hits
        return len(hits) >= limit

def throttle_hit(key):
    with _throttle_lock:
        _throttle_hits.setdefault(key, []).append(time.time())
        if len(_throttle_hits) > 5000:                      # keep memory bounded
            cutoff = time.time() - 3600
            for k in [k for k, v in _throttle_hits.items() if not v or v[-1] < cutoff]:
                _throttle_hits.pop(k, None)

def throttle_clear(key):
    with _throttle_lock:
        _throttle_hits.pop(key, None)

# ── Bot / robot protection ───────────────────────────────────────
# Forms carry (1) a hidden "honeypot" box that people never see but bots fill in, (2) a signed time stamp
# (a form sent back within a second is a script, not a person), and (3) optionally a Cloudflare Turnstile
# check (free "I am not a robot" - set TURNSTILE_SITE_KEY and TURNSTILE_SECRET_KEY in Render to switch it on).
TURNSTILE_SITE   = os.environ.get("TURNSTILE_SITE_KEY", "")
TURNSTILE_SECRET = os.environ.get("TURNSTILE_SECRET_KEY", "")
TURNSTILE_ON     = bool(TURNSTILE_SITE and TURNSTILE_SECRET)
BOT_MIN_SECONDS  = 1.0          # faster than this = a script
BOT_MAX_SECONDS  = 13 * 3600    # the offline cache keeps a page up to 12 h; an older form must be reloaded
_form_signer = URLSafeTimedSerializer(app.secret_key, salt="gf-form-v1")
# a real browser never says it is one of these; scanners and scripts do
_BOT_UA = ("sqlmap", "nikto", "nmap", "masscan", "zgrab", "acunetix", "nessus", "wpscan", "dirbuster", "gobuster",
           "nuclei", "havij", "netsparker", "hydra", "python-requests", "python-urllib", "aiohttp", "httpx", "go-http-client",
           "curl/", "wget/", "libwww", "scrapy", "okhttp", "java/", "node-fetch", "axios", "headlesschrome", "phantomjs")
_DISPOSABLE = {"mailinator.com", "guerrillamail.com", "guerrillamail.net", "sharklasers.com", "10minutemail.com",
               "tempmail.com", "temp-mail.org", "yopmail.com", "trashmail.com", "getnada.com", "dispostable.com",
               "maildrop.cc", "throwawaymail.com", "fakeinbox.com", "mintemail.com", "mohmal.com", "emailondeck.com"}

def bot_widget():
    """Values the hidden form fields need (used by templates/_botguard.html)."""
    first = not g.get("_ts_script", False)
    g._ts_script = True
    return {"ft": _form_signer.dumps(int(time.time())),
            "site": TURNSTILE_SITE if TURNSTILE_ON else "", "script": first}

@app.context_processor
def _inject_bot():
    return {"bot": bot_widget}

def _turnstile_ok(token, ip):
    if not token or len(token) > 2048:
        return False
    try:
        r = requests.post("https://challenges.cloudflare.com/turnstile/v0/siteverify",
                          data={"secret": TURNSTILE_SECRET, "response": token, "remoteip": ip}, timeout=5)
        j = r.json() if r.ok else {}
        if j.get("success") is True:
            return True
        # Cloudflare's own reason codes ("invalid-input-secret", "timeout-or-duplicate", ...): no secrets in them, handy in Render logs
        print("[bot] Turnstile refused the check:", ",".join(str(c) for c in (j.get("error-codes") or ["http-%s" % r.status_code]))[:120])
        return False
    except Exception as e:
        print("[bot] Turnstile could not be reached:", type(e).__name__)
        return False                                  # cannot reach Cloudflare: refuse (fail closed) rather than let bots in

def bot_check(form, strict=True):
    """None if the request looks human, else a short reason (never shown to the visitor)."""
    if not app.config.get("BOT_CHECK", True):
        return None
    ua = (request.headers.get("User-Agent") or "").lower()
    if len(ua) < 8 or any(b in ua for b in _BOT_UA):
        return "user-agent"
    if (form.get("homepage_url") or "").strip():
        return "honeypot"
    try:
        age = time.time() - int(_form_signer.loads(form.get("ft", ""), max_age=BOT_MAX_SECONDS))
    except Exception:
        return "form-token"
    if age < BOT_MIN_SECONDS:
        return "too-fast"
    if strict and TURNSTILE_ON:
        token = form.get("cf-turnstile-response", "")
        if not token:
            return "captcha-missing"                  # sent before the check finished (or the script was blocked)
        if not _turnstile_ok(token, client_ip()):
            return "captcha-failed"
    return None

def bot_refused(reason, what):
    log_activity("blocked", what, f"bot check: {reason}")
    print(f"[bot] {what} refused: {reason}")             # the reason is for the owner's log, never for the visitor of a bot
    if reason in ("captcha-missing", "captcha-failed"):
        flash("The security check did not finish. Wait a moment and press the button again. If it keeps happening, "
              "turn off ad-blockers for this site and reload the page.", "error")
    elif reason == "form-token":
        flash("This page was open for too long. Please reload it and try again.", "error")
    else:
        flash("We could not confirm you are a person. Please reload the page and try again.", "error")

def email_verification_on():
    """Sign-up proof of inbox needs a working mailer; without one (local development) accounts are trusted at once."""
    return MAIL_ENABLED

def needs_verification(user):
    try:
        return email_verification_on() and not user["email_verified"] and user["role"] != "demo"
    except Exception:
        return False

def issue_verify_token(conn, uid, pending_email=None):
    tok = secrets.token_urlsafe(32)
    conn.execute("UPDATE users SET verify_token=?, verify_expires=?, pending_email=? WHERE id=?",
                 (hash_token(tok), (datetime.now() + timedelta(hours=24)).isoformat(), pending_email, uid))
    return tok

def send_verification(conn, user, to_email=None):
    """New link (the old one stops working). Sent to the address being confirmed."""
    tok = issue_verify_token(conn, user["id"], to_email if to_email and to_email != user["email"] else None)
    conn.commit()
    return send_verify_email(to_email or user["email"], user["name"], f"{APP_BASE_URL}/verify-email/{tok}")

def purge_unverified(conn):
    """A sign-up that never confirmed its e-mail within 3 days and has no data is removed, so nobody can
    keep somebody else's address 'reserved'."""
    cutoff = (datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=3)).strftime("%Y-%m-%d %H:%M:%S")
    rows = conn.execute("SELECT id FROM users WHERE verify_pending=1 AND COALESCE(email_verified,0)=0 AND created_at<? "
                        "AND id NOT IN (SELECT user_id FROM farms)", (cutoff,)).fetchall()
    for r in rows:
        delete_user_data(conn, r["id"])

@app.route("/robots.txt")
def robots_txt():
    body = ("User-agent: *\nAllow: /$\nDisallow: /admin\nDisallow: /api/\nDisallow: /login\nDisallow: /register\n"
            "Disallow: /reset-password/\nDisallow: /verify-email/\nDisallow: /profile\nDisallow: /account/\n")
    return Response(body, mimetype="text/plain")

def safe_next(url):
    """Only allow redirects to a path on this same site (blocks open-redirect via ?next=)."""
    if not url or not isinstance(url, str):
        return None
    if not url.startswith("/") or url.startswith("//") or "\\" in url:
        return None
    p = urlparse(url)
    return url if not p.netloc and not p.scheme else None

def hash_token(t):
    return hashlib.sha256(t.encode()).hexdigest()

MIN_PASSWORD = 8
_COMMON_PASSWORDS = {
    "password", "password1", "password12", "password123", "passw0rd", "12345678", "123456789", "1234567890",
    "123123123", "11111111", "00000000", "987654321", "qwertyui", "qwerty123", "qwertyuiop", "1q2w3e4r",
    "iloveyou", "admin123", "welcome1", "letmein1", "abc12345", "abcd1234", "bangladesh", "bangladesh1",
    "greenfield", "greenfield1", "greenfield123", "farmer123", "01700000000", "dhaka1234", "chittagong",
}

def weak_password_reason(password, email="", name=""):
    """Return an English message if the password is too easy to guess, else None."""
    pw = (password or "").strip().lower()
    base = pw.rstrip("0123456789!@#$._-")
    if pw in _COMMON_PASSWORDS or len(set(pw)) <= 2 or (base in _COMMON_PASSWORDS and len(pw) - len(base) <= 4):
        return "That password is too common - choose something less guessable."
    local = (email or "").split("@")[0].strip().lower()
    if (local and len(local) >= 4 and pw == local) or (name and len(name) >= 4 and pw == name.strip().lower()):
        return "The password must not be the same as your name or e-mail."
    return None
_DUMMY_HASH = generate_password_hash("gf-dummy-password-for-timing")

# ── Sign-in history and "new device" e-mail ─────────────────────────
SESSION_MAX_DAYS = 30            # even a busy session must sign in again after this long

def device_label(ua):
    """'Chrome on Android' from a User-Agent string. Coarse on purpose: it is shown to the user and
    used to recognise a device, not to track anyone."""
    ua = ua or ""
    os_ = ("Android" if "Android" in ua else "iPhone/iPad" if ("iPhone" in ua or "iPad" in ua) else "Windows" if "Windows" in ua
           else "Mac" if "Mac OS" in ua else "Linux" if "Linux" in ua else "Unknown system")
    br = ("Edge" if ("Edg/" in ua or "EdgA/" in ua) else "Opera" if ("OPR/" in ua or "Opera" in ua) else "Firefox" if "Firefox/" in ua
          else "Chrome" if ("Chrome/" in ua or "CriOS" in ua) else "Safari" if "Safari/" in ua else "Unknown browser")
    return f"{br} on {os_}"

def coarse_net(ip):
    """Partly hidden network address (203.0.113.x / 2001:db8:1:2::) - enough to recognise, not to locate a person."""
    ip = (ip or "").strip()
    if ":" in ip:
        return ":".join(ip.split(":")[:4]) + "::"
    parts = ip.split(".")
    return ".".join(parts[:3]) + ".x" if len(parts) == 4 else ""

def record_sign_in(uid, method, name, email):
    """Remember this sign-in; e-mail the owner when it comes from a device not seen before.
    Never blocks or breaks signing in. The very first sign-in of an account is not 'new'."""
    if session.get("demo"):
        return
    try:
        label = device_label(request.headers.get("User-Agent", ""))
        dev = hashlib.sha256((app.secret_key + "|dev|" + str(uid) + "|" + label).encode("utf-8")).hexdigest()[:20]
        conn = get_db()
        had_any = conn.execute("SELECT id FROM login_events WHERE user_id=? LIMIT 1", (uid,)).fetchone()
        known = conn.execute("SELECT id FROM login_events WHERE user_id=? AND device_id=? LIMIT 1", (uid, dev)).fetchone()
        conn.execute("INSERT INTO login_events (user_id,method,device,device_id,net,created_at) VALUES (?,?,?,?,?,?)",
                     (uid, method, label, dev, coarse_net(client_ip()), _utcnow_str()))
        conn.execute("DELETE FROM login_events WHERE user_id=? AND id NOT IN "
                     "(SELECT id FROM login_events WHERE user_id=? ORDER BY id DESC LIMIT 30)", (uid, uid))
        conn.commit(); conn.close()
        if had_any and not known and email:
            send_new_device_email(email, name, label, coarse_net(client_ip()))
    except Exception:
        _log.debug("sign-in record failed", exc_info=True)

def send_new_device_email(to_email, name, label, net):
    link = (APP_BASE_URL or "").rstrip("/") + "/profile"
    text_body = f"""Hi {name},

Your GreenField account was just signed in from a device we have not seen before:

  Device: {label}
  Network: {net or "unknown"}
  Time: {datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")} UTC

If this was you, nothing to do. If it was not, change your password now (this signs out every other device):
{link}

— GreenField Smart Farming
"""
    html_body = _mail_page(name, "New sign-in to your account",
                           f"Your account was just signed in from a new device: {label} ({net or 'unknown network'}). If this was you, nothing to do. "
                           "If not, change your password now - it signs out every other device.",
                           "Review my account", link, "GreenField never asks for your password by e-mail.")
    return _deliver_mail(to_email, "New sign-in to your GreenField account", text_body, html_body, "NEW DEVICE", link)

@app.before_request
def check_session_version():
    """Password change/reset bumps users.sess_ver - every older login is signed out."""
    if "user_id" not in session or request.path.startswith("/static") or request.path in ("/healthz", "/sw.js", "/offline"):
        return None
    try:
        conn = get_db()
        row = conn.execute("SELECT sess_ver,email_verified,role FROM users WHERE id=?", (session["user_id"],)).fetchone()
        conn.close()
    except Exception:
        return None                                   # never lock people out because of a DB hiccup
    if not row:
        session.clear()
        return None
    if needs_verification(row):                       # belt and braces: no session without a confirmed inbox
        session.clear()
        if request.path.startswith("/api/"):
            return jsonify({"error": "Please confirm your email address first."}), 401
        flash("Please confirm your email address first - we sent you a link.", "error")
        return redirect(url_for("login"))
    t0 = session.get("t0")
    if t0 is None:
        session["t0"] = int(time.time())              # older sessions start counting from now
    elif time.time() - int(t0) > SESSION_MAX_DAYS * 86400 and not session.get("demo"):
        session.clear()
        if request.path.startswith("/api/"):
            return jsonify({"error": "Session expired. Please log in again."}), 401
        flash("For your safety, please sign in again.", "error")
        return redirect(url_for("login"))
    cur = int(row["sess_ver"] or 0)
    if "sv" not in session:
        session["sv"] = cur                           # sessions that pre-date this feature adopt the current version
    elif session["sv"] != cur:
        session.clear()
        if request.path.startswith("/api/"):
            return jsonify({"error": "Session expired. Please log in again."}), 401
        flash("Your password was changed - please log in again.", "error")
        return redirect(url_for("login"))
    return None

def sniff_image(b):
    """Look at the real file bytes (not the client's claim). Returns a MIME type or None."""
    if b[:3] == b"\xff\xd8\xff": return "image/jpeg"
    if b[:8] == b"\x89PNG\r\n\x1a\n": return "image/png"
    if b[:6] in (b"GIF87a", b"GIF89a"): return "image/gif"
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP": return "image/webp"
    return None

def bump_sessions(conn, uid):
    conn.execute("UPDATE users SET sess_ver=COALESCE(sess_ver,0)+1 WHERE id=?", (uid,))
    r = conn.execute("SELECT sess_ver FROM users WHERE id=?", (uid,)).fetchone()
    return int(r["sess_ver"] or 0)

# ── input validation helpers ──────────────────────────────────────
import math
def clip(v, n):
    """Trim a text input to at most n characters."""
    return (v or "").strip()[:n] if isinstance(v, str) or v is None else str(v)[:n]

def to_float(v, lo=None, hi=None, default=None):
    """Parse a finite number inside [lo, hi]; anything else -> default."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(x) or (lo is not None and x < lo) or (hi is not None and x > hi):
        return default
    return x

def to_int(v, lo=None, hi=None, default=None):
    x = to_float(v, lo, hi, None)
    return default if x is None else int(x)

def valid_date(v):
    """Return the date as YYYY-MM-DD if it is a real date in a sensible range, else None."""
    try:
        d = datetime.strptime((v or "").strip(), "%Y-%m-%d")
    except ValueError:
        return None
    return d.strftime("%Y-%m-%d") if 1990 <= d.year <= 2100 else None

def owned_farm_id(conn, uid, raw):
    """The farm id as int - but only if it belongs to this user (blocks IDOR), else None."""
    fid = to_int(raw, 1, 2**31 - 1)
    if fid is None:
        return None
    row = conn.execute("SELECT id FROM farms WHERE id=? AND user_id=?", (fid, uid)).fetchone()
    return fid if row else None

def livestock_tasks(uid, lang="en", kinds=None):
    """Dashboard nudges from the cattle and goat page: vaccines/treatments the farmer planned, and a missing record for today.
    Never fails the dashboard."""
    try:
        import livestock_calc as lc
        bn = lang == "bn"
        today = realdata.bd_today()
        conn = get_db()
        try:
            hs = conn.execute("SELECT h.*, g.name AS group_name, g.kind AS unit_kind FROM livestock_health h JOIN livestock_groups g ON g.id=h.group_id "
                              "WHERE h.user_id=? AND g.status='open'", (uid,)).fetchall()
            groups = conn.execute("SELECT id, name, start_date, kind FROM livestock_groups WHERE user_id=? AND status='open'", (uid,)).fetchall()
            if kinds:
                hs = [h for h in hs if h["unit_kind"] in kinds]
                groups = [x for x in groups if x["kind"] in kinds]
            logged = {r["group_id"] for r in conn.execute(
                "SELECT DISTINCT group_id FROM livestock_logs WHERE user_id=? AND log_date=?", (uid, today.isoformat())).fetchall()}
        finally:
            conn.close()
        out = []
        for h, st, d in lc.reminders(hs, today):
            when = ((f"{-d} দিন দেরি" if bn else f"overdue by {-d} day(s)") if st == "overdue"
                    else ("আজ" if bn else "due today") if st == "today" else (f"{d} দিন পরে" if bn else f"due in {d} day(s)"))
            out.append({"id": f"l{h['group_id']}:due{h['id']}", "kind": "livestock_due", "icon": "💉", "priority": 0 if d <= 0 else 1,
                        "title": ("গরু/ছাগল: " if bn else "Cattle & goats: ") + f"{h['name']}",
                        "detail": (f"{when}। তারিখটা আপনারই লেখা। পশুচিকিৎসকের পরামর্শ ও লেবেল মেনে চলুন।" if bn
                                   else f"{when}. This is the date you entered. Follow your vet's advice and the label."),
                        "farm_id": 0, "farm": h["group_name"], "link": f"/livestock/{h['group_id']}?tab=health"})
        for g in groups:
            if g["id"] not in logged and (lc._d(g["start_date"]) or today) <= today:
                out.append({"id": f"l{g['id']}:log", "kind": "livestock_log", "icon": "🐄", "priority": 2,
                            "title": "আজকের গরু-ছাগলের হিসাব লিখুন" if bn else "Write today's cattle & goat record",
                            "detail": "খাবার, দুধ ও মৃত্যু আজ এখনো লেখা হয়নি।" if bn else "Feed, milk and deaths are not recorded for today yet.",
                            "farm_id": 0, "farm": g["name"], "link": f"/livestock/{g['id']}?tab=daily"})
        return out
    except Exception:
        _log.warning("livestock tasks skipped", exc_info=True)
        return []


def delete_user_data(conn, uid):
    """Remove EVERYTHING that belongs to a user (used by 'delete account')."""
    u = conn.execute("SELECT email FROM users WHERE id=?", (uid,)).fetchone()
    for t in ("expense_log", "irrigation_log", "crop_growth", "crop_notes", "disease_scans",
              "fertilizer_history", "push_log", "push_subs", "password_resets", "price_history", "offline_sync",
              "sensor_readings", "sensor_devices", "forecast_inputs", "login_events", "usage_daily",
              "poultry_logs", "poultry_health", "poultry_money", "poultry_weights", "poultry_batches",
              "livestock_logs", "livestock_health", "livestock_money", "livestock_weights", "livestock_groups",
              "quota_daily", "plan_requests", "section_plans", "notifications", "new_seen", "saved_plans", "feature_usage"):
        conn.execute(f"DELETE FROM {t} WHERE user_id=?", (uid,))
    conn.execute("DELETE FROM org_links WHERE farmer_id=? OR org_id=?", (uid, uid))      # stop sharing, and close an organisation account
    conn.execute("DELETE FROM org_accounts WHERE user_id=?", (uid,))
    if u and u["email"]:                              # the activity log mentions the e-mail address
        conn.execute("DELETE FROM activity_log WHERE detail LIKE ?", ("%" + u["email"] + "%",))
    conn.execute("DELETE FROM farms WHERE user_id=?", (uid,))
    conn.execute("DELETE FROM users WHERE id=?", (uid,))

# machine endpoints: no cookie/session, they check their own secret token (device token / cron token)
_TOKEN_ENDPOINTS = {"/api/sensor/ingest", "/api/cron/alerts"}

@app.before_request
def csrf_origin_check():
    """CSRF defence: a state-changing browser request must come from this same site."""
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        src = request.headers.get("Origin") or request.headers.get("Referer")
        if src:
            if urlparse(src).netloc.lower() != request.host.lower():
                return jsonify({"error": "Blocked: cross-site request."}), 403
        elif request.headers.get("Sec-Fetch-Site") == "cross-site":
            return jsonify({"error": "Blocked: cross-site request."}), 403
        elif not request.headers.get("Sec-Fetch-Site") and request.path not in _TOKEN_ENDPOINTS:
            # Real browsers always send Origin (or Referer / Sec-Fetch-Site) on a POST. A request with none of
            # them is not a browser form, so it may only use the endpoints that authenticate with their own secret token.
            return jsonify({"error": "Blocked: missing Origin header."}), 403
    return None

# ── Static files: versioned URLs, long cache, gzip ──────────────────────────
@app.url_defaults
def _version_static_urls(endpoint, values):
    """/static/css/style.css -> /static/css/style.css?v=<file change time>. A changed file gets a new URL,
    so browsers can keep unchanged files for a year without ever showing an old copy."""
    if endpoint != "static" or "v" in values or not values.get("filename"):
        return
    try:
        fp = os.path.normpath(os.path.join(app.static_folder, values["filename"]))
        if fp.startswith(app.static_folder + os.sep):
            values["v"] = int(os.stat(fp).st_mtime)
    except OSError:
        pass

_GZ_TYPES = {"text/css", "application/javascript", "text/javascript", "application/json", "image/svg+xml", "text/plain"}
_GZ_CACHE = {}

@app.after_request
def static_speed(resp):
    if not request.path.startswith("/static/") or request.method not in ("GET", "HEAD") or resp.status_code != 200:
        return resp
    if request.args.get("v"):
        resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    else:
        resp.headers["Cache-Control"] = "public, max-age=300, must-revalidate"
    if (resp.mimetype in _GZ_TYPES and "gzip" in request.headers.get("Accept-Encoding", "").lower()
            and "Content-Encoding" not in resp.headers and resp.content_length and resp.content_length > 800):
        import gzip as _gz
        key = (request.path, resp.headers.get("ETag", ""), resp.content_length)
        data = _GZ_CACHE.get(key)
        if data is None:
            resp.direct_passthrough = False
            data = _gz.compress(resp.get_data(), 6, mtime=0)
            if len(_GZ_CACHE) > 200:
                _GZ_CACHE.clear()
            _GZ_CACHE[key] = data
        resp.direct_passthrough = False
        resp.set_data(data)
        resp.headers["Content-Encoding"] = "gzip"
        resp.headers["Content-Length"] = str(len(data))
    resp.headers.add("Vary", "Accept-Encoding")
    return resp

@app.after_request
def security_headers(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    resp.headers.setdefault("Permissions-Policy", "camera=(self), microphone=(), geolocation=(self)")
    resp.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")      # isolate this site from pop-up windows of other sites
    resp.headers.setdefault("Cross-Origin-Resource-Policy", "same-site")      # other sites may not embed our files/data
    nonce = g.get("csp_nonce")
    script_src = "script-src 'self'" + (f" 'nonce-{nonce}'" if nonce else "") + (" https://challenges.cloudflare.com" if TURNSTILE_ON else "")
    resp.headers.setdefault("Content-Security-Policy", "; ".join([
        "default-src 'self'",
        script_src,                                   # no CDN scripts, no inline handlers, no eval
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
        "font-src 'self' https://fonts.gstatic.com",
        "img-src 'self' data: blob: https:",          # OpenStreetMap tiles, Google profile photos
        "connect-src 'self' https://nominatim.openstreetmap.org" + (" https://challenges.cloudflare.com" if TURNSTILE_ON else ""),
        "frame-src " + ("https://challenges.cloudflare.com" if TURNSTILE_ON else "'none'"),
        "worker-src 'self'", "manifest-src 'self'", "media-src 'self' blob:",
        "base-uri 'self'", "object-src 'none'", "frame-ancestors 'self'", "form-action 'self'"]))
    resp.headers.setdefault("X-Permitted-Cross-Domain-Policies", "none")
    if request.path.startswith(("/account/", "/profile", "/login", "/register", "/forgot", "/reset", "/verify", "/resend")) or "attachment" in resp.headers.get("Content-Disposition", ""):
        resp.headers["Cache-Control"] = "no-store"
    elif ("user_id" in session and not request.path.startswith(("/static/", "/avatar/"))
          and resp.mimetype in ("text/html", "application/json") and "Cache-Control" not in resp.headers):
        # Private pages must not be kept by the browser: on a shared computer the Back button after
        # logging out would otherwise show the previous person's dashboard.
        resp.headers["Cache-Control"] = "no-store"
    if _IS_HTTPS:
        resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return resp

def login_required(f):
    """Decorator — redirects to /login if not logged in."""
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user_id" not in session:
            if request.headers.get("X-GF-Fetch"):          # called by our own JavaScript, not a page visit
                return jsonify({"ok": False, "msg": "login"}), 401
            flash("Please log in to continue.", "error")
            return redirect(url_for("login", next=request.path))
        return f(*args, **kwargs)
    return decorated

# The profile photo is a base64 picture of up to 2 MB. It used to come back with every signed-in request (including the
# poll that runs every few seconds on each open tab) and used up the database's free download allowance. Only its
# length and last 200 characters are read here: enough to know "has a photo" and to version its URL. /avatar/<id> reads
# the picture itself, once, and the browser keeps it.
_USER_COLS = ("SELECT id, name, email, role, created_at, avatar_color, account_id, seen_release, "
              "LENGTH(avatar_photo) AS avatar_len, "
              "CASE WHEN LENGTH(avatar_photo) > 200 THEN SUBSTR(avatar_photo, LENGTH(avatar_photo) - 199) ELSE avatar_photo END AS avatar_photo "
              "FROM users WHERE id=?")


def current_user():
    """Return the logged-in user row, or None."""
    if "user_id" not in session:
        return None
    conn = get_db()
    user = conn.execute(
        _USER_COLS,
        (session["user_id"],)
    ).fetchone()
    if user and not user["account_id"]:
        ensure_account_id(conn, user["id"])
        user = conn.execute(
            _USER_COLS,
            (session["user_id"],)
        ).fetchone()
    conn.close()
    return user

# Inject user into every template automatically
def _csp_nonce():
    """One random nonce per request; templates put it on their inline <script> tags."""
    if "csp_nonce" not in g:
        g.csp_nonce = secrets.token_urlsafe(16)
    return g.csp_nonce

# "Seen" marks for the What's-new pop-up and the green New pills are kept PER DEVICE (a cookie in that browser), not per
# account: opening them on the laptop must not hide them on the phone. The cookie holds only a release number (or screen
# names with update numbers), nothing personal, and is named after the account so two people sharing a browser stay apart.
DEVICE_COOKIE_DAYS = 400

def set_device_cookie(resp, name, value):
    resp.set_cookie(name, value, max_age=DEVICE_COOKIE_DAYS * 86400, path="/", httponly=True, samesite="Lax",
                    secure=bool(app.config.get("SESSION_COOKIE_SECURE")))
    return resp

def device_seen_release(uid):
    """The last update this browser has been shown for this account, or None (never, or an unknown value)."""
    v = request.cookies.get(f"gf_wn_{uid}", "")
    return v if v in changelog.VERSIONS else None

def whats_new_for(user):
    """The "What's new" pop-up for this person: every update newer than the last one they saw (None = nothing to show).
    Demo visitors get no pop-up (they can still open the Updates page)."""
    if not user or user["role"] == "demo":
        return None
    seen = device_seen_release(user["id"])             # this device first ...
    if seen is None:                                   # ... a device that has not shown it yet starts from the account's old marker
        try:
            seen = user["seen_release"]
        except (IndexError, KeyError):
            seen = None
    fresh = changelog.unseen_after(seen)
    if not fresh:
        return None
    days = []                                                  # newest day first, newest update first inside a day
    for r in fresh:
        if days and days[-1]["date"] == r["date"]:
            days[-1]["items"].append(r)
        else:
            days.append({"date": r["date"], "items": [r]})
    return {"latest": fresh[0], "days": days, "count": len(fresh)}

# ── Farm sections (rules in sections.py) ─────────────────────────
import sections as farm_sections


def section_state():
    """(enabled, current, chosen) for the signed-in person, worked out once per request; never raises.
    enabled = sections switched on; current = the one being shown; chosen = they picked their sections themselves.
    Until they pick, sections come from the records they already have, so nobody loses sight of their data."""
    st = g.get("_sec_state")
    if st is not None:
        return st
    enabled, chosen = ["crop"], True
    try:
        uid = session.get("user_id")
        if uid:
            conn = get_db()
            row = conn.execute("SELECT farm_types FROM users WHERE id=?", (uid,)).fetchone()
            enabled = farm_sections.parse(row["farm_types"] if row else "")
            chosen = bool(enabled)
            if not enabled:
                has_farms = conn.execute("SELECT 1 FROM farms WHERE user_id=? LIMIT 1", (uid,)).fetchone() is not None
                pk = [r["kind"] for r in conn.execute("SELECT DISTINCT kind FROM poultry_batches WHERE user_id=?", (uid,)).fetchall()]
                lk = [r["kind"] for r in conn.execute("SELECT DISTINCT kind FROM livestock_groups WHERE user_id=?", (uid,)).fetchall()]
                enabled = farm_sections.detect(has_farms, pk, lk) or ["crop"]
    except Exception:
        _log.warning("sections skipped", exc_info=True)
        enabled, chosen = ["crop"], True
    st = (enabled, farm_sections.pick_current(enabled, session.get("section")), chosen)
    g._sec_state = st
    return st


def set_section(key):
    """Remember which section this person is looking at (a screen preference, nothing private)."""
    session["section"] = key
    g.pop("_sec_state", None)


def ensure_section(conn, uid, key):
    """Switch a section on when the person starts using it. Only matters once they chose their sections themselves."""
    if not key:
        return
    row = conn.execute("SELECT farm_types FROM users WHERE id=?", (uid,)).fetchone()
    have = farm_sections.parse(row["farm_types"] if row else "")
    if have and key not in have:
        conn.execute("UPDATE users SET farm_types=? WHERE id=?", (farm_sections.dump(have + [key]), uid))
        conn.commit()
    g.pop("_sec_state", None)


def section_for_module(module):
    """The section a poultry/livestock page should show: the current one if it belongs to this module, else the first
    switched-on one that does (and the page moves there), else None, meaning show every record (old links keep working)."""
    enabled, current, _c = section_state()
    if farm_sections.module_of(current) == module:
        return current
    for s in enabled:
        if farm_sections.module_of(s) == module:
            set_section(s)
            return s
    return None


def _section_unit(uid, section):
    """The batch / group the animal-section menu opens its Daily, Money, Health and Weights links on: the newest open
    one in this section, else the newest closed one. None when the section has no record yet. Never raises."""
    module = farm_sections.module_of(section)
    if module not in ("poultry", "livestock"):
        return None
    try:
        conn = get_db()
        if module == "poultry":
            rows = conn.execute("SELECT id, kind FROM poultry_batches WHERE user_id=? ORDER BY CASE status WHEN 'open' THEN 0 ELSE 1 END, "
                                "start_date DESC, id DESC", (uid,)).fetchall()
        else:
            rows = conn.execute("SELECT id, kind FROM livestock_groups WHERE user_id=? ORDER BY CASE status WHEN 'open' THEN 0 ELSE 1 END, "
                                "start_date DESC, id DESC", (uid,)).fetchall()
        conn.close()
        kinds = farm_sections.kinds_of(section)
        for r in rows:
            if r["kind"] in kinds:
                return r["id"]
    except Exception:
        _log.warning("section unit skipped", exc_info=True)
    return None


def _section_context(user, bn):
    if not user:
        return {"section": "crop", "section_name": "", "sections_enabled": [], "needs_setup": False}
    enabled, current, chosen = section_state()
    return {
        "section_unit": _section_unit(user["id"], current),
        "sections_all": len(enabled) >= len(farm_sections.ORDER),
        "section": current,
        "section_name": farm_sections.name(current, bn),
        "section_icon": farm_sections.icon(current),
        "sections_enabled": [{"key": k, "name": farm_sections.name(k, bn), "icon": farm_sections.icon(k),
                              "url": url_for("farm_sections.switch", key=k)} for k in enabled],
        "needs_setup": not chosen,
    }


@app.context_processor
def inject_user():
    lang = session.get("lang", "en")
    user = current_user()
    avatar_url = ""
    if user and user["avatar_photo"]:
        photo = user["avatar_photo"]
        ver = hashlib.md5((str(user["avatar_len"]) + photo[-200:]).encode(), usedforsecurity=False).hexdigest()[:8]
        avatar_url = url_for("avatar", uid=user["id"], v=ver)
    return {"csp_nonce": _csp_nonce(), 
        "current_user": user,
        "lang": lang,
        "is_bn": lang == "bn",
        "avatar_url": avatar_url,
        "whats_new": whats_new_for(user),
        "changelog_tags": changelog.TAGS,
        "is_admin": is_admin(user),
        **_section_context(user, lang == "bn"),
        "storage_label": "Secure Cloud Database (PostgreSQL)" if USE_POSTGRES else "Local SQLite Database",
    }


# ── Updates: project history + "What's new" ──────────────────────────
def _fmt_date(iso, long=False):
    d = datetime.strptime(iso, "%Y-%m-%d")
    return f"{d.day} {d.strftime('%B' if long else '%b')} {d.year}"

app.jinja_env.filters["nicedate"] = _fmt_date
app.jinja_env.filters["nicedate_long"] = lambda iso: _fmt_date(iso, True)

@app.route("/updates")
def updates_page():
    """Everything done since the project started (public: it is the project's progress log) and what is planned."""
    tag_counts = {}
    for r in changelog.RELEASES:
        tag_counts[r["tag"]] = tag_counts.get(r["tag"], 0) + 1
    resp = make_response(render_template("updates.html" if "user_id" in session else "updates_public.html",
                                         releases=changelog.RELEASES, future=changelog.FUTURE, tags=changelog.TAGS,
                                         tag_counts=tag_counts, first_date=changelog.RELEASES[0]["date"]))
    if "user_id" in session:                      # reading the whole list = caught up, on THIS device
        set_device_cookie(resp, f"gf_wn_{session['user_id']}", changelog.CURRENT)
    return resp

@app.route("/api/updates/seen", methods=["POST"])
@login_required
def updates_seen():
    resp = jsonify({"ok": True, "current": changelog.CURRENT})
    resp.headers["Cache-Control"] = "no-store"
    return set_device_cookie(resp, f"gf_wn_{session['user_id']}", changelog.CURRENT)

# ── Language layer: every page is authored in English, translated on the way out ──
@app.after_request
def apply_language(resp):
    try:
        if (resp.status_code == 200 and resp.mimetype == "text/html"
                and not resp.direct_passthrough and request.endpoint not in (None, "static")):
            body = resp.get_data(as_text=True)
            if session.get("lang") == "bn":
                body = i18n.translate_html(body).replace('<html lang="en"', '<html lang="bn"', 1)
            else:
                body = i18n.polish_html(body)
            resp.set_data(body)
    except Exception as e:
        print("[language layer]", e)
    return resp

# ── Profile photo, served as a cacheable image instead of inlined base64 ──
@app.route("/avatar/<int:uid>")
def avatar(uid):
    if session.get("user_id") != uid:
        abort(404)
    conn = get_db()
    row = conn.execute("SELECT avatar_photo FROM users WHERE id=?", (uid,)).fetchone()
    conn.close()
    data = (row["avatar_photo"] if row else "") or ""
    if not data.startswith("data:") or ";base64," not in data:
        abort(404)
    head, b64 = data.split(",", 1)
    mime = head[5:].split(";")[0] or "image/jpeg"
    full = request.args.get("s") == "full"          # the full-screen preview asks for the big picture
    body, mime = _small_avatar(base64.b64decode(b64), mime, 1600 if full else 320, 400_000 if full else 120_000)
    resp = Response(body, mimetype=mime)
    resp.headers["Cache-Control"] = "private, max-age=2592000, immutable"
    resp.add_etag()
    return resp.make_conditional(request)       # a repeat visit gets a tiny 304 instead of the picture again


_AVATAR_SMALL = {}


def _small_avatar(raw, mime, limit=320, keep_under=120_000):
    """The photo is shown at 40-120 px, but people upload phone pictures of 1-2 MB, and that was downloaded on
    page loads. Pictures over `keep_under` bytes are shrunk to at most `limit` px (kept in memory, so this runs once
    per picture). The full-screen preview asks for 1600 px."""
    if len(raw) <= keep_under or mime not in ("image/jpeg", "image/png", "image/webp"):
        return raw, mime
    key = (len(raw), hashlib.sha256(raw).hexdigest()[:20], limit)
    hit = _AVATAR_SMALL.get(key)
    if hit:
        return hit
    try:
        import io
        from PIL import Image, ImageOps
        im = ImageOps.exif_transpose(Image.open(io.BytesIO(raw)))
        im.thumbnail((limit, limit))
        out = io.BytesIO()
        if "A" in im.getbands() and im.getchannel("A").getextrema()[0] < 255:       # really see-through: keep PNG
            im.save(out, "PNG", optimize=True); out_mime = "image/png"
        else:                                                                         # a photo: JPEG is far smaller
            im.convert("RGB").save(out, "JPEG", quality=85 if limit <= 400 else 88, optimize=True); out_mime = "image/jpeg"
        result = (out.getvalue(), out_mime) if len(out.getvalue()) < len(raw) else (raw, mime)
    except Exception:                          # damaged or odd file: serve it as it was stored
        result = (raw, mime)
    if len(_AVATAR_SMALL) >= 32:
        _AVATAR_SMALL.clear()
    _AVATAR_SMALL[key] = result
    return result

# ══════════════════════════════════════════════════════════════════
#  DOMAIN HELPERS
# ══════════════════════════════════════════════════════════════════
N_TOOLS = 16   # Dashboard, Farms, Notes, Growth, Irrigation, Expenses, Sensors, Market, Calendar, Forecast, Planner, Report, Weather, Analytics, Fertilizer, Disease
CROP_ICONS = {"rice":"seedling","wheat":"wheat-awn","maize":"leaf",
              "tomato":"apple-alt","potato":"circle","jute":"spa",
              "mustard":"sun","other":"leaf"}
def crop_icon(c): return CROP_ICONS.get(c.lower(),"leaf")
app.jinja_env.globals["crop_icon"] = crop_icon

CROP_WATER    = {"rice":"35–40 mm/wk","wheat":"20–25 mm/wk","maize":"25–30 mm/wk",
                 "tomato":"30–35 mm/wk","potato":"28–32 mm/wk",
                 "jute":"15–20 mm/wk","mustard":"18–22 mm/wk"}

# kg of nutrient per acre. Only "rice" is sourced: HYV Boro, BRRI 2010 (as cited in the Unnayan Onneshan
# report "Fertilizer Requirement for Boro Rice Production in Bangladesh"): N 110-130, P 50-55, K 79-82 kg/ha
# (averages 120 / 52.5 / 80.5) divided by 2.471 ha/acre. The other crops are NOT verified against BARC FRG.
CROP_NPK_SOURCED = {"rice"}
CROP_NPK = {
    "rice":{"N":49,"P":21,"K":33},    "wheat":{"N":80,"P":40,"K":30},
    "maize":{"N":100,"P":50,"K":40},  "tomato":{"N":120,"P":60,"K":80},
    "potato":{"N":90,"P":70,"K":100}, "jute":{"N":50,"P":20,"K":15},
    "mustard":{"N":40,"P":20,"K":15}, "default":{"N":60,"P":30,"K":30},
}
def calc_fertilizer(crop, area):
    r = CROP_NPK.get(crop.lower(), CROP_NPK["default"])
    return {"N":round(r["N"]*area,1),"P":round(r["P"]*area,1),"K":round(r["K"]*area,1),
            "total":round((r["N"]+r["P"]+r["K"])*area,1),
            "urea":round(r["N"]*area/0.46,1),"dap":round(r["P"]*area/0.46,1)}

# ══════════════════════════════════════════════════════════════════
#  WEATHER
# ══════════════════════════════════════════════════════════════════
def _owm_icon(code):
    if code.startswith("01"): return "sun"
    if code.startswith("02"): return "cloud-sun"
    if code.startswith(("03","04")): return "cloud"
    if code.startswith(("09","10")): return "cloud-rain"
    if code.startswith("11"): return "bolt"
    if code.startswith("13"): return "snowflake"
    if code.startswith("50"): return "smog"
    return "cloud-sun"

def _owm_tip(d):
    t,h,w = d["temperature"],d["humidity"],d["wind_speed"]
    if d.get("icon") in ("bolt",):  return "Thunderstorm now — stay out of open fields and do not spray."
    if d.get("icon") == "cloud-rain": return "It is raining now — avoid spraying and heavy field work until it clears."
    if t>=35:  return "Extreme heat — water at dawn and dusk only."
    if t<=10:  return "Cold stress risk — protect seedlings tonight."
    if h>=85:  return "High humidity — watch for fungal disease."
    if h<=35:  return "Low humidity — increase irrigation frequency."
    if w>=40:  return "Strong winds — delay spraying and secure tall crops."
    return "Conditions look good for field operations today."

_wx_cache = {}
_wx_refreshing = set()
_WX_FRESH, _WX_STALE_OK = 600, 3600


def _wx_refresh(k, city):
    """Background refresh of one city. A failed refresh keeps the older real reading instead of replacing it with a mock."""
    try:
        data = _get_weather_uncached(city)
        if data.get("source") == "live":
            _wx_cache[k] = (time.time(), data)
    except Exception:
        _log.debug("weather refresh failed", exc_info=True)
    finally:
        _wx_refreshing.discard(k)


def get_weather(city="Chittagong"):
    """Cached for 10 minutes. After that, a real reading up to an hour old is still shown at once while a background
    thread fetches a new one, so no page ever waits on the weather service except the very first load."""
    city = clip(city, 60) or "Chittagong"
    k = city.lower()
    hit = _wx_cache.get(k)
    age = time.time() - hit[0] if hit else None
    if hit and age < _WX_FRESH:
        return dict(hit[1])
    if hit and age < _WX_STALE_OK and hit[1].get("source") == "live":
        if k not in _wx_refreshing:
            _wx_refreshing.add(k)
            threading.Thread(target=_wx_refresh, args=(k, city), daemon=True).start()
        return dict(hit[1])
    data = _get_weather_uncached(city)
    if len(_wx_cache) > 300:
        _wx_cache.clear()
    _wx_cache[k] = (time.time(), data)
    return dict(data)

def _local_hm(ts, tz_offset):
    """HH:MM at the city's own clock (OpenWeather gives UTC timestamps plus the city's offset in seconds)."""
    return datetime.fromtimestamp(ts, timezone(timedelta(seconds=int(tz_offset or 0)))).strftime("%H:%M")

def _get_weather_uncached(city="Chittagong"):
    import urllib.request, urllib.parse
    # the city only ever goes into the query string of a fixed https host; still keep it to plain place-name characters
    if not re.fullmatch(r"[\w\s,.'\-]{1,80}", city or "", re.U):
        city = "Chittagong"
    if OPENWEATHER_KEY:
        try:
            q = urllib.parse.quote(city)
            with urllib.request.urlopen(
                f"https://api.openweathermap.org/data/2.5/weather"
                f"?q={q}&appid={OPENWEATHER_KEY}&units=metric", timeout=5) as r:
                raw = json.loads(r.read())
            with urllib.request.urlopen(
                f"https://api.openweathermap.org/data/2.5/forecast"
                f"?q={q}&appid={OPENWEATHER_KEY}&units=metric&cnt=40", timeout=5) as r:
                fr = json.loads(r.read())

            # UV Index requires lat/lon via the free "uvi" endpoint —
            # falls back to "—" only if this specific call fails,
            # not the whole weather fetch.
            uv_index = "—"
            try:
                lat, lon = raw["coord"]["lat"], raw["coord"]["lon"]
                with urllib.request.urlopen(
                    f"https://api.openweathermap.org/data/2.5/uvi"
                    f"?lat={lat}&lon={lon}&appid={OPENWEATHER_KEY}", timeout=4) as r2:
                    uv_data = json.loads(r2.read())
                    uv_index = round(uv_data.get("value", 0), 1)
            except Exception:
                _log.debug("ignored error", exc_info=True)  # UV endpoint unavailable on some free-tier keys — keep dash rather than fail the whole request

            # OpenWeather's free plan gives 3-hourly data for ~5 days: group it by calendar day.
            days_map, order = {}, []
            for item in fr.get("list", []):
                d = item["dt_txt"][:10]
                if d not in days_map:
                    days_map[d] = []; order.append(d)
                days_map[d].append(item)
            forecast = []
            for d in order[:6]:
                its = days_map[d]
                pick = min(its, key=lambda x: abs(int(x["dt_txt"][11:13]) - 12))      # slot closest to midday
                rain = sum((x.get("rain") or {}).get("3h", 0) or 0 for x in its)
                forecast.append({"day": datetime.strptime(d, "%Y-%m-%d").strftime("%a"),
                                 "temp": round(max(x["main"]["temp_max"] for x in its)),
                                 "lo": round(min(x["main"]["temp_min"] for x in its)),
                                 "rain": round(rain, 1),
                                 "icon": _owm_icon(pick["weather"][0]["icon"]),
                                 "desc": pick["weather"][0]["main"]})
            data = {"city":raw.get("name",city),"country":raw["sys"].get("country",""),
                    "temperature":round(raw["main"]["temp"]),"feels_like":round(raw["main"]["feels_like"]),
                    "temp_min":round(raw["main"]["temp_min"]),"temp_max":round(raw["main"]["temp_max"]),
                    "humidity":raw["main"]["humidity"],"wind_speed":round(raw["wind"]["speed"]*3.6),
                    "condition":raw["weather"][0]["main"],"description":raw["weather"][0]["description"].capitalize(),
                    "icon":_owm_icon(raw["weather"][0]["icon"]),
                    "visibility":round(raw.get("visibility",10000)/1000,1),
                    "pressure":raw["main"]["pressure"],"uv_index":uv_index,"clouds":raw.get("clouds",{}).get("all",0),
                    "sunrise":_local_hm(raw["sys"]["sunrise"], raw.get("timezone")),
                    "sunset":_local_hm(raw["sys"]["sunset"], raw.get("timezone")),
                    "forecast":forecast,"source":"live","fetched_at":realdata.bd_now().strftime("%H:%M:%S")}
            data["tip"] = _owm_tip(data)
            return data
        except Exception as e:
            print("[weather] live fetch failed:", type(e).__name__); m = _mock_weather(city); m["api_error"] = True; return m
    return _mock_weather(city)

def _mock_weather(city="Chittagong"):
    seed = int(hashlib.md5(city.lower().encode(), usedforsecurity=False).hexdigest()[:4],16) % 20
    cond = ["Partly Cloudy","Sunny","Overcast","Light Rain"][seed%4]
    imap = {"Partly Cloudy":"cloud-sun","Sunny":"sun","Overcast":"cloud","Light Rain":"cloud-rain"}
    t    = 27+seed%8
    days = ["Mon","Tue","Wed","Thu","Fri","Sat","Sun"]
    ic   = ["cloud-sun","sun","cloud","cloud-rain","sun","sun","cloud-sun"]
    forecast = [{"day":days[i],"temp":t+(i%3)-1,"icon":ic[i],"desc":cond,"lo":t-5,"rain":0} for i in range(5)]
    data = {"city":city,"country":"BD","temperature":t,"feels_like":t+2,"temp_min":t-2,"temp_max":t+4,
            "humidity":62+seed%20,"wind_speed":10+seed%14,"condition":cond,
            "description":"Good conditions for farming today.","icon":imap[cond],
            "visibility":8+seed%5,"pressure":1010+seed%8,"uv_index":4+seed%5,"clouds":seed*3,
            "sunrise":"—","sunset":"—","forecast":forecast,
            "source":"mock","fetched_at":realdata.bd_now().strftime("%H:%M:%S")}
    data["tip"] = _owm_tip(data)
    return data

# ══════════════════════════════════════════════════════════════════
#  AUTH ROUTES
# ══════════════════════════════════════════════════════════════════
@app.route("/register", methods=["GET","POST"])
def register():
    if "user_id" in session:
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        why = bot_check(request.form)
        if why:
            bot_refused(why, "register")
            return render_template("register.html"), 400
        name     = request.form.get("name","").strip()[:120]
        email    = request.form.get("email","").strip().lower()[:200]
        password = request.form.get("password","")[:1000]
        confirm  = request.form.get("confirm","")[:1000]
        errors   = []
        if not name:              errors.append("Full name is required.")
        if not email:             errors.append("Email is required.")
        elif not re.fullmatch(r"[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s.]{2,}", email):
            errors.append("Enter a valid email address.")
        elif email.rsplit("@", 1)[-1] in _DISPOSABLE:
            errors.append("Please use your own permanent email address (temporary inboxes are not accepted).")
        if len(password) < MIN_PASSWORD: errors.append(f"Password must be at least {MIN_PASSWORD} characters.")
        elif weak_password_reason(password, email, name): errors.append(weak_password_reason(password, email, name))
        if throttle_blocked("reg:" + client_ip(), 10, 3600):
            errors.append("Too many sign-up attempts from this network. Please try again later.")
        if password != confirm:   errors.append("Passwords do not match.")
        if not errors:
            throttle_hit("reg:" + client_ip())
            conn = get_db()
            purge_unverified(conn)
            if conn.execute("SELECT id FROM users WHERE email=?",(email,)).fetchone():
                errors.append("An account with this email already exists. If it is yours, use “Forgot password”.")
            else:
                verify = email_verification_on()
                conn.execute(
                    "INSERT INTO users (name,email,password,email_verified,verify_pending,seen_release) VALUES (?,?,?,?,?,?)",
                    (name, email, generate_password_hash(password), 0 if verify else 1, 1 if verify else 0,
                     changelog.CURRENT)               # a brand-new account has nothing "new" to catch up on
                )
                conn.commit()
                user = conn.execute("SELECT id,name,email FROM users WHERE email=?",(email,)).fetchone()
                ensure_account_id(conn, user["id"])
                if verify:
                    # No sign-in yet: the owner of this inbox must click the link first (so nobody can open
                    # an account with somebody else's e-mail address).
                    sent = send_verification(conn, user)
                    conn.close()
                    if sent:
                        flash(f"📧 Almost done! We sent a confirmation link to <strong>{_esc(email)}</strong>. "
                              "Open it (check Spam too) and enter your password to activate the account.", "success")
                    else:
                        flash("Your account was created, but we could not send the confirmation e-mail right now. "
                              "Use “Resend confirmation e-mail” below in a few minutes.", "error")
                    return redirect(url_for("login"))
                session["user_id"]   = user["id"]
                session["user_name"] = user["name"]
                session["sv"]        = 0                  # brand-new account: session version 0
                session["t0"]        = int(time.time())
                conn.close()
                session.permanent = True
                flash(f"🌱 Welcome to GreenField, <strong>{_esc(name)}</strong>! Your account is ready.", "success")
                return redirect(url_for("dashboard"))
            conn.close()
        for e in errors: flash(e, "error")
    return render_template("register.html")

@app.route("/login", methods=["GET","POST"])
def login():
    if "user_id" in session:
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        why = bot_check(request.form)
        if why:
            bot_refused(why, "login")
            return render_template("login.html", google_enabled=GOOGLE_OAUTH_ENABLED), 400
        email    = request.form.get("email","").strip().lower()[:200]
        password = request.form.get("password","")[:1000]
        ip       = client_ip()
        k_ip, k_em = "login-ip:" + ip, "login-em:" + email
        if throttle_blocked(k_ip, 25, 900) or throttle_blocked(k_em, 6, 900):
            log_activity("blocked", "login", f"throttled {email}")
            flash("Too many failed sign-in attempts. Please wait 15 minutes and try again, "
                  "or use “Forgot password”.", "error")
            return render_template("login.html", google_enabled=GOOGLE_OAUTH_ENABLED), 429
        conn     = get_db()
        user     = conn.execute("SELECT * FROM users WHERE email=?",(email,)).fetchone()
        conn.close()
        # Always run one password hash check so timing does not reveal whether the email exists.
        ok = check_password_hash(user["password"] if user else _DUMMY_HASH, password) and bool(user)
        if ok and needs_verification(user):
            # Right password, but nobody has proved they own this inbox: no session. Send a fresh link (at most 3 an hour).
            k_send = "verify-send:" + email
            if not throttle_blocked(k_send, 3, 3600):
                throttle_hit(k_send)
                c2 = get_db(); send_verification(c2, user); c2.close()
            flash("Please confirm your email first. We sent a new confirmation link to your inbox "
                  "(check Spam too), open it and enter your password. "
                  "<a href='/resend-verification'>Send it again</a>", "error")
            return render_template("login.html", google_enabled=GOOGLE_OAUTH_ENABLED), 403
        if ok:
            throttle_clear(k_em)
            _lang = session.get("lang")
            session.clear()
            if _lang: session["lang"] = _lang
            session.permanent = True
            session["user_id"]   = user["id"]
            session["user_name"] = user["name"]
            try: session["sv"] = int(user["sess_ver"] or 0)
            except Exception: _log.debug("ignored error", exc_info=True)
            session["t0"] = int(time.time())
            record_sign_in(user["id"], "password", user["name"], user["email"])
            flash(f"👋 Welcome back, <strong>{_esc(user['name'])}</strong>!", "success")
            return redirect(safe_next(request.args.get("next")) or url_for("dashboard"))
        throttle_hit(k_ip); throttle_hit(k_em)
        flash("Invalid email or password. Please try again.", "error")
    return render_template("login.html", google_enabled=GOOGLE_OAUTH_ENABLED)

@app.route("/logout")
def logout():
    _lang = session.get("lang")
    session.clear()
    if _lang: session["lang"] = _lang
    flash("You have been logged out.", "success")
    return redirect(url_for("login"))


# ── Try-demo accounts ───────────────────────────────────────────────
# Every click makes its OWN short-lived account filled with sample data, so visitors can look around without
# registering, nobody shares a password, and nobody sees anyone else's edits. Demo accounts are deleted after
# DEMO_TTL_HOURS, cannot change e-mail/password, and cannot use the paid AI photo scan or push alerts.
DEMO_TTL_HOURS = 24
DEMO_MAX_USERS = 150          # hard cap so the demo can never fill the free database
DEMO_PER_IP    = 6            # new demo accounts per network per hour

def is_demo():
    return bool(session.get("demo"))

def demo_block_json():
    return jsonify({"error": "This feature is switched off in the demo account. Register a free account to use it."}), 403

def purge_old_demos(conn):
    cutoff = (datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=DEMO_TTL_HOURS)).strftime("%Y-%m-%d %H:%M:%S")
    for r in conn.execute("SELECT id FROM users WHERE role='demo' AND created_at<?", (cutoff,)).fetchall():
        delete_user_data(conn, r["id"])

def seed_demo_data(conn, uid):
    """Sample farms, costs, logs and a dry-soil sensor so every page has something real-looking to show."""
    today = datetime.now(timezone.utc).replace(tzinfo=None).date()
    def d(days_ago): return (today - timedelta(days=days_ago)).isoformat()
    farms = [("Hurricane Plot", "Rice",   "Chittagong", 8.0, 70, "Active"),
             ("Cactus Field",   "Tomato", "Sylhet",     5.5, 35, "Planted"),
             ("North Block",    "Wheat",  "Barishal",   4.0, 20, "Planted")]
    ids = []
    for name, crop, loc, area, age, status in farms:
        conn.execute("INSERT INTO farms (user_id,farm_name,crop_type,location,area,planting_date,status) VALUES (?,?,?,?,?,?,?)",
                     (uid, name, crop, loc, area, d(age), status))
        ids.append(conn.execute("SELECT id FROM farms WHERE user_id=? AND farm_name=?", (uid, name)).fetchone()["id"])
    rice, tomato, wheat = ids
    for fid, typ, cat, amt, desc, ago in [
            (rice, "expense", "Seeds", 6500, "Seed paddy", 68), (rice, "expense", "Fertilizer", 14200, "Urea + TSP", 40),
            (rice, "expense", "Labour", 18000, "Transplanting crew", 62),
            (tomato, "expense", "Seeds", 4200, "Seedlings", 33), (tomato, "expense", "Pesticide", 3100, "Fungicide spray", 12),
            (wheat, "expense", "Fertilizer", 7600, "Basal dose", 15), (wheat, "income", "Sale", 5000, "Early green sale", 3)]:
        conn.execute("INSERT INTO expense_log (farm_id,user_id,type,category,amount,description,date) VALUES (?,?,?,?,?,?,?)",
                     (fid, uid, typ, cat, amt, desc, d(ago)))
    for fid, ago, liters, method, mins in [(rice, 9, 9000, "Flood", 120), (rice, 14, 8500, "Flood", 110),
                                           (tomato, 4, 1800, "Drip", 45), (tomato, 8, 1700, "Drip", 45)]:
        conn.execute("INSERT INTO irrigation_log (farm_id,user_id,date,water_liters,method,duration_min,notes) VALUES (?,?,?,?,?,?,?)",
                     (fid, uid, d(ago), liters, method, mins, "Demo entry"))
    for fid, ago, days, stage in [(rice, 70, 120, "Vegetative"), (tomato, 35, 90, "Flowering"), (wheat, 20, 110, "Seedling")]:
        conn.execute("INSERT INTO crop_growth (farm_id,user_id,planting_date,expected_days,harvest_date,growth_stage,notes) VALUES (?,?,?,?,?,?,?)",
                     (fid, uid, d(ago), days, (today + timedelta(days=days - ago)).isoformat(), stage, "Demo entry"))
    conn.execute("INSERT INTO crop_notes (farm_id,user_id,title,note,category) VALUES (?,?,?,?,?)",
                 (rice, uid, "Water level", "Field was drying at the edges; top up this week.", "Irrigation"))
    # a soil sensor whose last reading is dry -> shows the "Soil is dry" task and the chart
    conn.execute("INSERT INTO sensor_devices (user_id,farm_id,name,token_hash,token_hint,created_at,last_seen) VALUES (?,?,?,?,?,?,?)",
                 (uid, tomato, "Demo probe", hash_token(secrets.token_urlsafe(32)), "demo", _utcnow_str(), _utcnow_str()))
    dev = conn.execute("SELECT id FROM sensor_devices WHERE user_id=?", (uid,)).fetchone()["id"]
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    for i, (m, t) in enumerate([(46, 27.5), (42, 28.4), (39, 29.6), (35, 30.1), (31, 29.2), (27, 28.0), (24, 26.8), (22, 26.1)]):
        ts = (now - timedelta(minutes=(7 - i) * 30)).strftime("%Y-%m-%d %H:%M:%S")
        conn.execute("INSERT INTO sensor_readings (device_id,farm_id,user_id,moisture,temp,source,created_at) VALUES (?,?,?,?,?,?,?)",
                     (dev, tomato, uid, m, t, "device", ts))
    # sample forecast inputs (illustrative numbers, shown as the farmer's own)
    for fid, y, price, rem in [(rice, 1700, 34, 22000), (tomato, 6000, 22, 12000), (wheat, 1100, 45, 6000)]:
        conn.execute("INSERT INTO forecast_inputs (user_id,farm_id,yield_per_acre,price_per_kg,remaining_cost,updated_at) VALUES (?,?,?,?,?,?)",
                     (uid, fid, y, price, rem, _utcnow_str()))

@app.route("/demo", methods=["POST"])
def start_demo():
    why = bot_check(request.form)
    if why:
        bot_refused(why, "demo")
        return redirect(url_for("login"))
    ip = client_ip()
    if throttle_blocked("demo:" + ip, DEMO_PER_IP, 3600):
        flash("Too many demo sessions from this network. Please try again in a while.", "error")
        return redirect(url_for("login"))
    conn = get_db()
    purge_old_demos(conn)
    if conn.execute("SELECT COUNT(*) FROM users WHERE role='demo'").fetchone()[0] >= DEMO_MAX_USERS:
        conn.commit(); conn.close()
        flash("The demo is very busy right now. Please try again shortly, or register a free account.", "error")
        return redirect(url_for("login"))
    throttle_hit("demo:" + ip)
    tag = secrets.token_hex(5)
    conn.execute("INSERT INTO users (name,email,password,role,seen_release) VALUES (?,?,?,?,?)",
                 ("Demo Farmer", f"demo-{tag}@demo.invalid", generate_password_hash(secrets.token_urlsafe(32)), "demo", changelog.CURRENT))
    uid = conn.execute("SELECT id FROM users WHERE email=?", (f"demo-{tag}@demo.invalid",)).fetchone()["id"]
    ensure_account_id(conn, uid)
    seed_demo_data(conn, uid)
    conn.commit(); conn.close()
    _lang = session.get("lang")
    session.clear()
    if _lang: session["lang"] = _lang
    session["user_id"] = uid; session["user_name"] = "Demo Farmer"; session["sv"] = 0; session["demo"] = True
    session.permanent = False                       # ends when the browser closes
    flash("👋 You are in a demo account with sample data. It is deleted after 24 hours. "
          "<a href='/register'>Register</a> to keep your own farms.", "success")
    return redirect(url_for("dashboard"))


# ── Google OAuth Routes ─────────────────────────────────────────────
@app.route("/login/google")
def google_login():
    if not GOOGLE_OAUTH_ENABLED:
        flash("Google login is not configured.", "error")
        return redirect(url_for("login"))
    # Built from the configured public address on HTTPS, so a forged Host header cannot change where Google sends the user.
    redirect_uri = (APP_BASE_URL.rstrip("/") + url_for("google_callback")) if APP_BASE_URL.startswith("https://") \
        else url_for("google_callback", _external=True)
    return google.authorize_redirect(redirect_uri)

@app.route("/login/google/callback")
def google_callback():
    if not GOOGLE_OAUTH_ENABLED:
        return redirect(url_for("login"))
    try:
        token = google.authorize_access_token()
        user_info = token.get("userinfo")
        if not user_info:
            flash("Could not get user info from Google.", "error")
            return redirect(url_for("login"))
        google_id = user_info.get("sub", "")
        email     = user_info.get("email", "").lower()
        if not google_id or not email or user_info.get("email_verified") is not True:
            flash("Your Google email is not verified, so we cannot sign you in with it.", "error")
            return redirect(url_for("login"))
        name      = user_info.get("name", "Google User")

        conn = get_db()
        # Check if user exists by google_id or email
        existing = conn.execute("SELECT * FROM users WHERE google_id=?", (google_id,)).fetchone()
        if not existing:
            existing = conn.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
            if existing and existing["google_id"]:
                conn.close()                       # that email belongs to a different Google account
                flash("This email is already linked to another Google account.", "error")
                return redirect(url_for("login"))

        if existing:
            # First Google sign-in on an account that was created with email + password.
            # Anyone could have registered this address earlier (nothing verified it), so the
            # old password is thrown away: the verified Google owner now owns the account.
            if not existing["google_id"]:
                conn.execute("UPDATE users SET google_id=?, password=?, email_verified=1, verify_token=NULL, "
                             "verify_expires=NULL, pending_email=NULL WHERE id=?",
                             (google_id, generate_password_hash(secrets.token_hex(32)), existing["id"]))
                bump_sessions(conn, existing["id"])
                conn.commit()
            elif not existing["email_verified"]:
                conn.execute("UPDATE users SET email_verified=1 WHERE id=?", (existing["id"],))
                conn.commit()
            uid  = existing["id"]
            uname = existing["name"]
        else:
            # Register new user via Google
            fake_pw = generate_password_hash(secrets.token_hex(32))
            conn.execute(
                "INSERT INTO users (name, email, password, google_id, email_verified, seen_release) VALUES (?,?,?,?,1,?)",
                (name, email, fake_pw, google_id, changelog.CURRENT)
            )
            conn.commit()
            new_user = conn.execute("SELECT id, name FROM users WHERE email=?", (email,)).fetchone()
            ensure_account_id(conn, new_user["id"])
            uid   = new_user["id"]
            uname = new_user["name"]

        sv_row = conn.execute("SELECT sess_ver FROM users WHERE id=?", (uid,)).fetchone()
        conn.close()
        session.clear()                            # fresh session (no fixation)
        session["sv"] = int((sv_row["sess_ver"] if sv_row else 0) or 0)
        session["user_id"]   = uid
        session["user_name"] = uname
        session["user_email"]= email
        session["t0"]        = int(time.time())
        session.permanent = True
        record_sign_in(uid, "google", uname, email)
        flash(f"✅ Logged in with Google as {_esc(uname)}.", "success")
        return redirect(url_for("dashboard"))
    except Exception:
        flash("Google login failed. Please try again.", "error")
        return redirect(url_for("login"))


# ── Confirm e-mail ──────────────────────────────────────────────────
@app.route("/verify-email/<token>", methods=["GET", "POST"])
def verify_email(token):
    """The link alone is not enough: the page also asks for the account password. Without that, somebody who signed
    up with YOUR address and their own password could get you to click the link and so activate THEIR account."""
    conn = get_db()
    row = conn.execute("SELECT id,name,email,password,verify_expires,pending_email FROM users WHERE verify_token=?",
                       (hash_token(token),)).fetchone()
    live = False
    if row:
        try: live = datetime.now() < datetime.fromisoformat(row["verify_expires"])
        except Exception: live = False
    if not live:
        conn.close()
        flash("This confirmation link is invalid or has expired. Enter your email to get a new one.", "error")
        return redirect(url_for("resend_verification"))
    if request.method == "POST":
        why = bot_check(request.form, strict=False)
        k_ip, k_u = "verify-ip:" + client_ip(), f"verify-u:{row['id']}"
        if why:
            conn.close(); bot_refused(why, "verify-email")
            return render_template("verify_email.html", token=token), 400
        if throttle_blocked(k_ip, 10, 900) or throttle_blocked(k_u, 8, 3600):
            conn.close()
            flash("Too many attempts. Please wait a while and try again.", "error")
            return render_template("verify_email.html", token=token), 429
        if not check_password_hash(row["password"], request.form.get("password", "")[:1000]):
            throttle_hit(k_ip); throttle_hit(k_u); conn.close()
            flash("That is not the password chosen for this account. If this is your email but not your sign-up, "
                  "just ignore the message.", "error")
            return render_template("verify_email.html", token=token), 403
        if row["pending_email"]:
            if conn.execute("SELECT 1 FROM users WHERE email=? AND id!=?", (row["pending_email"], row["id"])).fetchone():
                conn.close()
                flash("That email is already in use by another account.", "error")
                return redirect(url_for("login"))
            conn.execute("UPDATE users SET email=?, pending_email=NULL WHERE id=?", (row["pending_email"], row["id"]))
        conn.execute("UPDATE users SET email_verified=1, verify_pending=0, verify_token=NULL, verify_expires=NULL WHERE id=?",
                     (row["id"],))
        if row["pending_email"]:
            bump_sessions(conn, row["id"])                # a changed e-mail address signs out the other devices
        conn.commit(); conn.close()
        throttle_clear(k_u)
        flash("✅ Email confirmed. You can sign in now.", "success")
        return redirect(url_for("login"))
    conn.close()
    return render_template("verify_email.html", token=token)


@app.route("/resend-verification", methods=["GET", "POST"])
def resend_verification():
    if "user_id" in session:
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        why = bot_check(request.form)
        if why:
            bot_refused(why, "resend-verification")
            return render_template("resend_verification.html"), 400
        email = request.form.get("email", "").strip().lower()[:200]
        if throttle_blocked("verify-send-ip:" + client_ip(), 6, 3600):
            flash("Too many requests. Please try again in an hour.", "error")
            return render_template("resend_verification.html"), 429
        throttle_hit("verify-send-ip:" + client_ip())
        if email_verification_on() and not throttle_blocked("verify-send:" + email, 3, 3600):
            throttle_hit("verify-send:" + email)
            conn = get_db()
            u = conn.execute("SELECT id,name,email,email_verified,role FROM users WHERE email=?", (email,)).fetchone()
            if u and needs_verification(u):
                send_verification(conn, u)
            conn.close()
        # Same answer whether or not the address exists.
        flash("If that address has an unconfirmed account, a new confirmation link has been sent. Check your inbox and Spam.", "success")
        return redirect(url_for("login"))
    return render_template("resend_verification.html")


# ── Forgot / Reset Password ─────────────────────────────────────────
@app.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if "user_id" in session:
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        why = bot_check(request.form)
        if why:
            bot_refused(why, "forgot-password")
            return render_template("forgot_password.html"), 400
        email = request.form.get("email", "").strip().lower()[:200]
        k = "forgot:" + client_ip()
        if throttle_blocked(k, 6, 3600):
            flash("Too many reset requests. Please try again in an hour.", "error")
            return render_template("forgot_password.html"), 429
        throttle_hit(k)
        conn  = get_db()
        user  = conn.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()

        # Always show the same message whether or not the email exists —
        # this prevents attackers from discovering which emails are registered.
        if user:
            token      = secrets.token_urlsafe(32)
            expires_at = (datetime.now() + timedelta(hours=1)).isoformat()
            conn.execute("UPDATE password_resets SET used=1 WHERE user_id=? AND used=0", (user["id"],))  # old links die
            conn.execute(
                "INSERT INTO password_resets (user_id, token, expires_at, used) VALUES (?,?,?,0)",
                (user["id"], hash_token(token), expires_at)          # only a hash is stored
            )
            conn.commit()
            reset_link = f"{APP_BASE_URL}/reset-password/{token}"
            send_reset_email(user["email"], user["name"], reset_link)
            log_activity("requested", "password_reset", f"For {email}")

        conn.close()
        flash("If that email is registered, a reset link has been sent. Check your inbox.", "success")
        return redirect(url_for("login"))

    return render_template("forgot_password.html")


@app.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token):
    if "user_id" in session:
        return redirect(url_for("dashboard"))

    conn = get_db()
    reset_row = conn.execute(
        "SELECT * FROM password_resets WHERE token=?", (hash_token(token),)
    ).fetchone()

    valid = False
    if reset_row and not reset_row["used"]:
        try:
            expires = datetime.fromisoformat(reset_row["expires_at"])
            valid = datetime.now() < expires
        except Exception:
            valid = False

    if not valid:
        conn.close()
        flash("This reset link is invalid or has expired. Please request a new one.", "error")
        return redirect(url_for("forgot_password"))

    if request.method == "POST":
        new_pw  = request.form.get("new_password", "")
        confirm = request.form.get("confirm_password", "")

        if len(new_pw) < MIN_PASSWORD:
            flash(f"Password must be at least {MIN_PASSWORD} characters.", "error")
        elif weak_password_reason(new_pw):
            flash(weak_password_reason(new_pw), "error")
        elif new_pw != confirm:
            flash("Passwords do not match.", "error")
        else:
            conn.execute(
                "UPDATE users SET password=?, email_verified=1, verify_token=NULL, verify_expires=NULL WHERE id=?",
                (generate_password_hash(new_pw), reset_row["user_id"])      # the link came to the inbox: that proves it is theirs
            )
            conn.execute(
                "UPDATE password_resets SET used=1 WHERE user_id=?", (reset_row["user_id"],)
            )
            bump_sessions(conn, reset_row["user_id"])
            conn.commit()
            conn.close()
            log_activity("reset", "password", f"user_id={reset_row['user_id']}")
            flash("✅ Password reset successfully. Please sign in.", "success")
            return redirect(url_for("login"))

    conn.close()
    return render_template("reset_password.html", token=token)

# ── Profile — full CRUD ───────────────────────────────────────────
@app.route("/profile", methods=["GET","POST"])
@login_required
def profile():
    user = current_user()
    uid  = user["id"]
    if request.method == "POST":
        action = request.form.get("action","")
        if is_demo() and action in ("change_email", "change_password", "delete_account", "upload_photo"):
            flash("That option is switched off in the demo account. Register a free account to use it.", "error")
            return redirect(url_for("profile"))
        conn   = get_db()

        if action == "signout_all":
            if is_demo():
                flash("That option is switched off in the demo account.", "error")
            else:
                session["sv"] = bump_sessions(conn, uid)      # every other device is signed out, this one stays
                conn.commit()
                flash("✅ Every other device was signed out.", "success")
            conn.close()
            return redirect(url_for("profile"))

        if action == "update_info":
            name      = request.form.get("name","").strip()
            phone     = request.form.get("phone","").strip()
            bio       = request.form.get("bio","").strip()
            location  = request.form.get("location","").strip()
            farm_name = request.form.get("farm_name","").strip()
            color     = request.form.get("avatar_color","#2E7D32").strip()
            if not name:
                flash("Name cannot be empty.", "error")
            else:
                conn.execute(
                    "UPDATE users SET name=?,phone=?,bio=?,location=?,farm_name=?,avatar_color=? WHERE id=?",
                    (name, phone, bio, location, farm_name, color, uid)
                )
                conn.commit()
                session["user_name"] = name
                log_activity("updated","profile", f"{name} updated profile info")
                flash("✅ Profile updated successfully.", "success")

        elif action == "change_email":
            new_email = request.form.get("new_email","").strip().lower()
            password  = request.form.get("password_confirm","")
            db_user   = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
            if not check_password_hash(db_user["password"], password):
                flash("Incorrect password — email not changed.", "error")
            elif not new_email or "@" not in new_email:
                flash("Enter a valid email address.", "error")
            elif conn.execute("SELECT id FROM users WHERE email=? AND id!=?", (new_email, uid)).fetchone():
                flash("That email is already in use.", "error")
            elif email_verification_on():
                # The address changes only after the owner of the NEW inbox clicks the link we send there.
                if throttle_blocked(f"emailchg:{uid}", 3, 3600):
                    flash("Too many requests. Please try again in an hour.", "error")
                else:
                    throttle_hit(f"emailchg:{uid}")
                    ok_mail = send_verification(conn, db_user, new_email)
                    flash("📧 We sent a confirmation link to the new address. Your email changes after you open it."
                          if ok_mail else "We could not send the confirmation e-mail right now. Please try again later.",
                          "success" if ok_mail else "error")
            else:
                conn.execute("UPDATE users SET email=? WHERE id=?", (new_email, uid))
                conn.commit()
                session["user_email"] = new_email
                flash("✅ Email updated.", "success")

        elif action == "change_password":
            current_pw = request.form.get("current_password","")
            new_pw     = request.form.get("new_password","")
            confirm_pw = request.form.get("confirm_password","")
            db_user    = conn.execute("SELECT password FROM users WHERE id=?", (uid,)).fetchone()
            if not check_password_hash(db_user["password"], current_pw):
                flash("Current password is incorrect.", "error")
            elif len(new_pw) < MIN_PASSWORD:
                flash(f"New password must be at least {MIN_PASSWORD} characters.", "error")
            elif weak_password_reason(new_pw):
                flash(weak_password_reason(new_pw), "error")
            elif new_pw != confirm_pw:
                flash("Passwords do not match.", "error")
            else:
                conn.execute("UPDATE users SET password=? WHERE id=?",
                             (generate_password_hash(new_pw), uid))
                session["sv"] = bump_sessions(conn, uid)      # other devices are signed out, this one stays
                conn.commit()
                log_activity("updated","profile","Password changed")
                flash("✅ Password changed.", "success")

        elif action == "upload_photo":
            photo = request.files.get("profile_photo")
            if photo and photo.filename:
                allowed = {"image/jpeg", "image/png", "image/gif", "image/webp"}
                if photo.content_type not in allowed:
                    flash("Only JPG, PNG, GIF or WebP images allowed.", "error")
                else:
                    photo_bytes = photo.read(2 * 1024 * 1024)  # max 2MB (checked below)
                    real = sniff_image(photo_bytes)
                    if len(photo_bytes) >= 2 * 1024 * 1024:
                        flash("Image too large. Maximum size is 2 MB.", "error")
                    elif not real:
                        flash("That file is not a real JPG, PNG, GIF or WebP image.", "error")
                    else:
                        b64 = base64.b64encode(vision.strip_metadata(photo_bytes)).decode("utf-8")   # no GPS/EXIF kept
                        data_url = f"data:{real};base64,{b64}"
                        conn.execute("UPDATE users SET avatar_photo=? WHERE id=?", (data_url, uid))
                        conn.commit()
                        flash("✅ Profile photo updated.", "success")
            else:
                flash("No photo selected.", "error")

        elif action == "remove_photo":
            conn.execute("UPDATE users SET avatar_photo='' WHERE id=?", (uid,))
            conn.commit()
            flash("✅ Profile photo removed.", "success")

        elif action == "delete_account":
            confirm_pw = request.form.get("delete_password","")
            confirm_txt= request.form.get("delete_confirm","")
            db_user    = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
            if not check_password_hash(db_user["password"], confirm_pw):
                flash("Incorrect password — account not deleted.", "error")
            elif confirm_txt.strip().upper() != "DELETE":
                flash("Type DELETE to confirm account deletion.", "error")
            else:
                # Manually cascade — remove all data linked to this account first
                delete_user_data(conn, uid)
                conn.commit()
                conn.close()
                session.clear()
                flash("Your account has been permanently deleted.", "success")
                return redirect(url_for("register"))

        conn.close()
        return redirect(url_for("profile"))

    # GET — load full profile + stats
    conn = get_db()
    full_user = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    stats = {
        "farms":    conn.execute("SELECT COUNT(*) FROM farms WHERE user_id=?",(uid,)).fetchone()[0],
        "notes":    conn.execute("SELECT COUNT(*) FROM crop_notes WHERE user_id=?",(uid,)).fetchone()[0],
        "area":     round(conn.execute("SELECT COALESCE(SUM(area),0) FROM farms WHERE user_id=?",(uid,)).fetchone()[0],1),
        "calcs":    conn.execute("SELECT COUNT(*) FROM fertilizer_history WHERE user_id=?",(uid,)).fetchone()[0],
        "recent_farms": conn.execute(
            "SELECT farm_name,crop_type,area,status FROM farms WHERE user_id=? ORDER BY created_at DESC LIMIT 3",(uid,)
        ).fetchall(),
    }
    conn.close()
    try:
        cn = get_db()
        sign_ins = [dict(r) for r in cn.execute(
            "SELECT method, device, net, created_at FROM login_events WHERE user_id=? ORDER BY id DESC LIMIT 8", (uid,)).fetchall()]
        cn.close()
    except Exception:
        sign_ins = []
    return render_template("profile.html", user=full_user, stats=stats, sign_ins=sign_ins)

# ══════════════════════════════════════════════════════════════════
#  PAGE ROUTES  (all protected)
# ══════════════════════════════════════════════════════════════════
@app.route("/")
def index():
    """Public landing page — always visible, logged-in users see extra CTA."""
    import forecast as _fc
    return render_template("index.html", n_tools=N_TOOLS, n_crops=len(_fc.YIELD_KG_PER_ACRE))

@app.route("/dashboard")
@login_required
def dashboard():
    uid  = session["user_id"]
    cur = section_state()[1]
    if farm_sections.module_of(cur) != "crop":          # poultry / livestock sections have their own dashboard
        return redirect(farm_sections.home_path(cur))
    conn = get_db()
    total_farms = conn.execute("SELECT COUNT(*) FROM farms WHERE user_id=?",(uid,)).fetchone()[0]
    total_crops = conn.execute("SELECT COUNT(DISTINCT crop_type) FROM farms WHERE user_id=?",(uid,)).fetchone()[0]
    total_area  = round(conn.execute("SELECT COALESCE(SUM(area),0) FROM farms WHERE user_id=?",(uid,)).fetchone()[0],1)
    total_notes = conn.execute("SELECT COUNT(*) FROM crop_notes WHERE user_id=?",(uid,)).fetchone()[0]
    recent_farms = conn.execute(
        "SELECT * FROM farms WHERE user_id=? ORDER BY created_at DESC LIMIT 5",(uid,)).fetchall()
    recent_notes = conn.execute("""
        SELECT cn.title,cn.note,cn.category,cn.created_at,f.farm_name
        FROM crop_notes cn JOIN farms f ON cn.farm_id=f.id
        WHERE cn.user_id=? ORDER BY cn.created_at DESC LIMIT 5""",(uid,)).fetchall()
    crop_dist = conn.execute(
        "SELECT crop_type,COUNT(*) as cnt FROM farms WHERE user_id=? GROUP BY crop_type",(uid,)).fetchall()
    import statement as _st
    money_card = _st.card_data(conn, uid, "crop", realdata.bd_today(), session.get("lang") == "bn")
    conn.close()
    return render_template("dashboard.html", money=money_card, money_section="crop", money_title=farm_sections.name("crop", session.get("lang") == "bn"),
        total_farms=total_farms, total_crops=total_crops,
        total_area=total_area,   total_notes=total_notes,
        recent_farms=recent_farms, recent_notes=recent_notes,
        crop_dist=crop_dist,     weather=get_weather(), push_enabled=PUSH_ENABLED)

@app.route("/farms")
@login_required
def farms():
    uid  = session["user_id"]
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM farms WHERE user_id=? ORDER BY created_at DESC",(uid,)).fetchall()
    last_irr = {r["farm_id"]: r["d"] for r in conn.execute(
        "SELECT farm_id, MAX(date) AS d FROM irrigation_log WHERE user_id=? GROUP BY farm_id", (uid,)).fetchall()}
    sensors = {}
    for r in conn.execute(
            "SELECT s.farm_id, s.moisture, s.created_at FROM sensor_readings s "
            "JOIN (SELECT farm_id, MAX(id) AS mid FROM sensor_readings WHERE user_id=? GROUP BY farm_id) m ON s.id=m.mid",
            (uid,)).fetchall():
        sensors[r["farm_id"]] = realdata.sensor_state(r["moisture"], r["created_at"])
    conn.close()
    today = realdata.bd_today()
    monitor = []
    for f in rows:
        monitor.append({"f": f,
                        "growth": realdata.growth_progress(f["crop_type"], f["planting_date"], today),
                        "irr": realdata.irrigation_status(f["crop_type"], last_irr.get(f["id"]), today),
                        "sensor": sensors.get(f["id"]),
                        "water": CROP_WATER.get(farm_tasks.crop_key(f["crop_type"]))})
    return render_template("farms.html", farms=rows, monitor=monitor)

# ── Farm CRUD ─────────────────────────────────────────────────────
@app.route("/farms/add", methods=["POST"])
@login_required
def add_farm():
    uid=session["user_id"]; d=request.form
    name=clip(d.get("farm_name"),100); crop=clip(d.get("crop_type"),60)
    loc=clip(d.get("location"),120);   pdate=valid_date(d.get("planting_date"))
    status=clip(d.get("status","Active"),20) or "Active"
    errors=[]
    if not name:  errors.append("Farm name is required.")
    if not crop:  errors.append("Crop type is required.")
    if not loc:   errors.append("Location is required.")
    if not pdate: errors.append("Planting date is required (a real date).")
    area_f=to_float(d.get("area","0"),0.0001,1e6)
    if area_f is None:
        errors.append("Area must be a positive number.")
    if errors:
        for e in errors: flash(e,"error")
        return redirect(url_for("farms"))
    conn=get_db()
    conn.execute(
        "INSERT INTO farms (user_id,farm_name,crop_type,location,area,planting_date,status) VALUES (?,?,?,?,?,?,?)",
        (uid,name,crop,loc,area_f,pdate,status))
    conn.commit(); conn.close()
    flash(f"🌱 Farm <strong>{_esc(name)}</strong> added!", "success")
    return redirect(url_for("farms"))

@app.route("/farms/edit/<int:fid>", methods=["POST"])
@login_required
def edit_farm(fid):
    uid=session["user_id"]; conn=get_db()
    if not conn.execute("SELECT id FROM farms WHERE id=? AND user_id=?",(fid,uid)).fetchone():
        conn.close(); flash("Farm not found or access denied.","error")
        return redirect(url_for("farms"))
    d=request.form
    name=clip(d.get("farm_name"),100); crop=clip(d.get("crop_type"),60)
    loc=clip(d.get("location"),120);   pdate=valid_date(d.get("planting_date"))
    status=clip(d.get("status","Active"),20) or "Active"
    area_f=to_float(d.get("area","1"),0.0001,1e6,1.0)
    if not (name and crop and loc and pdate):
        conn.close(); flash("Name, crop, location and a real planting date are required.","error")
        return redirect(url_for("farms"))
    conn.execute(
        "UPDATE farms SET farm_name=?,crop_type=?,location=?,area=?,planting_date=?,status=? WHERE id=? AND user_id=?",
        (name,crop,loc,area_f,pdate,status,fid,uid))
    conn.commit(); conn.close()
    flash(f"✅ Farm <strong>{_esc(name)}</strong> updated.", "success")
    return redirect(url_for("farms"))

@app.route("/farms/delete/<int:fid>", methods=["POST"])
@login_required
def delete_farm(fid):
    uid=session["user_id"]; conn=get_db()
    row=conn.execute("SELECT farm_name FROM farms WHERE id=? AND user_id=?",(fid,uid)).fetchone()
    if not row:
        conn.close(); flash("Farm not found or access denied.","error")
        return redirect(url_for("farms"))
    # Manually cascade — remove everything attached to this farm, then the farm itself
    for t in ("crop_notes","crop_growth","irrigation_log","expense_log","sensor_readings","sensor_devices","forecast_inputs"):
        conn.execute(f"DELETE FROM {t} WHERE farm_id=? AND user_id=?",(fid,uid))
    conn.execute("DELETE FROM farms WHERE id=? AND user_id=?",(fid,uid))
    conn.commit(); conn.close()
    flash(f"🗑️ Farm <strong>{_esc(row['farm_name'])}</strong> deleted.", "success")
    return redirect(url_for("farms"))

# ── Notes CRUD ────────────────────────────────────────────────────
@app.route("/notes")
@login_required
def notes():
    uid=session["user_id"]; conn=get_db()
    farm_list=conn.execute(
        "SELECT id,farm_name FROM farms WHERE user_id=? ORDER BY farm_name",(uid,)).fetchall()
    rows=conn.execute("""
        SELECT cn.id,cn.title,cn.note,cn.category,cn.created_at,f.farm_name,f.id as farm_id
        FROM crop_notes cn JOIN farms f ON cn.farm_id=f.id
        WHERE cn.user_id=? ORDER BY cn.created_at DESC""",(uid,)).fetchall()
    conn.close()
    return render_template("notes.html", notes=rows, farms=farm_list)

@app.route("/notes/add", methods=["POST"])
@login_required
def add_note():
    conn = get_db()
    ok, msg = save_note_entry(conn, session["user_id"], request.form)
    conn.close()
    if request.headers.get("X-GF-Fetch"):
        return jsonify({"ok": ok, "msg": msg}), (200 if ok else 400)
    flash(msg, "success" if ok else "error")
    return redirect(url_for("notes"))

@app.route("/notes/edit/<int:nid>", methods=["POST"])
@login_required
def edit_note(nid):
    uid=session["user_id"]
    title=request.form.get("title","Observation").strip() or "Observation"
    note=request.form.get("note","").strip()
    category=request.form.get("category","General").strip()
    conn=get_db()
    conn.execute(
        "UPDATE crop_notes SET title=?,note=?,category=? WHERE id=? AND user_id=?",
        (title,note,category,nid,uid))
    conn.commit(); conn.close()
    flash("✅ Note updated.", "success")
    return redirect(url_for("notes"))

@app.route("/notes/delete/<int:nid>", methods=["POST"])
@login_required
def delete_note(nid):
    uid=session["user_id"]; conn=get_db()
    conn.execute("DELETE FROM crop_notes WHERE id=? AND user_id=?",(nid,uid))
    conn.commit(); conn.close()
    flash("🗑️ Note deleted.", "success")
    return redirect(url_for("notes"))

# ── Fertilizer History CRUD ───────────────────────────────────────
@app.route("/fertilizer")
@login_required
def fertilizer():
    uid  = session["user_id"]
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM fertilizer_history WHERE user_id=? ORDER BY created_at DESC",
        (uid,)
    ).fetchall()
    conn.close()
    return render_template("fertilizer.html", history=rows)

@app.route("/fertilizer/save", methods=["POST"])
@login_required
def save_fertilizer():
    uid  = session["user_id"]
    d    = request.get_json(silent=True) or {}
    crop = clip(d.get("crop_type",""), 40)
    area = to_float(d.get("area", 1), 0.0001, 1e6)
    label= clip(d.get("label",""), 100)
    if not crop or area is None:
        return jsonify({"error": "Invalid data"}), 400
    result = calc_fertilizer(crop, area)
    conn = get_db()
    if USE_POSTGRES:
        cur = conn.execute(
            """INSERT INTO fertilizer_history
               (user_id,crop_type,area,n_kg,p_kg,k_kg,total_kg,urea_kg,label)
               VALUES (?,?,?,?,?,?,?,?,?) RETURNING id""",
            (uid, crop, area, result["N"], result["P"], result["K"],
             result["total"], result["urea"], label)
        )
        row = cur.fetchone()
        rid = row["id"] if row else None
    else:
        cur = conn.execute(
            """INSERT INTO fertilizer_history
               (user_id,crop_type,area,n_kg,p_kg,k_kg,total_kg,urea_kg,label)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (uid, crop, area, result["N"], result["P"], result["K"],
             result["total"], result["urea"], label)
        )
        rid = cur.lastrowid
    conn.commit(); conn.close()
    return jsonify({"id": rid, "message": "Saved!", **result})

@app.route("/fertilizer/edit/<int:rid>", methods=["POST"])
@login_required
def edit_fertilizer(rid):
    uid  = session["user_id"]
    d    = request.form
    crop = d.get("crop_type","").strip()
    label= d.get("label","").strip()
    try:   area = float(d.get("area","1"))
    except (ValueError, TypeError): area = 1.0
    result = calc_fertilizer(crop, area)
    conn = get_db()
    conn.execute(
        """UPDATE fertilizer_history
           SET crop_type=?,area=?,n_kg=?,p_kg=?,k_kg=?,total_kg=?,urea_kg=?,label=?
           WHERE id=? AND user_id=?""",
        (crop, area, result["N"], result["P"], result["K"],
         result["total"], result["urea"], label, rid, uid)
    )
    conn.commit(); conn.close()
    flash("✅ Calculation updated.", "success")
    return redirect(url_for("fertilizer"))

@app.route("/fertilizer/delete/<int:rid>", methods=["POST"])
@login_required
def delete_fertilizer(rid):
    uid  = session["user_id"]
    conn = get_db()
    conn.execute(
        "DELETE FROM fertilizer_history WHERE id=? AND user_id=?", (rid, uid)
    )
    conn.commit(); conn.close()
    flash("🗑️ Record deleted.", "success")
    return redirect(url_for("fertilizer"))

@app.route("/api/fertilizer/history")
@login_required
def api_fertilizer_history():
    uid  = session["user_id"]
    conn = get_db()
    rows = [dict(r) for r in conn.execute(
        "SELECT * FROM fertilizer_history WHERE user_id=? ORDER BY created_at DESC LIMIT 20",
        (uid,)
    ).fetchall()]
    conn.close()
    return jsonify(rows)

@app.route("/api/fertilizer/record/<int:rid>")
@login_required
def api_fertilizer_record(rid):
    uid  = session["user_id"]
    conn = get_db()
    row  = conn.execute(
        "SELECT * FROM fertilizer_history WHERE id=? AND user_id=?", (rid, uid)
    ).fetchone()
    conn.close()
    return (jsonify(dict(row)), 200) if row else (jsonify({"error":"not found"}), 404)

@app.route("/weather")
@login_required
def weather():
    city=request.args.get("city","Chittagong").strip() or "Chittagong"
    return render_template("weather.html", weather=get_weather(city), city=city)

@app.route("/analytics")
@login_required
def analytics():
    uid=session["user_id"]; conn=get_db()
    ph = "%s" if USE_POSTGRES else "?"
    farms_data =conn.execute(f"SELECT farm_name,crop_type,area FROM farms WHERE user_id={ph}",(uid,)).fetchall()
    status_data=conn.execute(f"SELECT status,COUNT(*) as cnt FROM farms WHERE user_id={ph} GROUP BY status",(uid,)).fetchall()

    # ── Real irrigation data: monthly water usage (last 7 months) ──
    from datetime import date, timedelta
    today_d = date.today()
    month_labels, water_real = [], []
    for i in range(6, -1, -1):
        # First day of each month going back
        yr  = (today_d.replace(day=1) - timedelta(days=i*30)).year
        mo  = (today_d.replace(day=1) - timedelta(days=i*30)).month
        lbl = date(yr, mo, 1).strftime("%b")
        month_labels.append(lbl)
        mo_str = f"{yr}-{mo:02d}"
        row = conn.execute(
            f"SELECT COALESCE(SUM(water_liters),0) as total FROM irrigation_log "
            f"WHERE user_id={ph} AND date LIKE {ph}",
            (uid, mo_str + "%")
        ).fetchone()
        water_real.append(int(row["total"]))

    # ── Real expense data: monthly spend (last 7 months) ──
    expense_real = []
    for lbl in month_labels:
        # find year/month from label
        abbr_list = list(month_abbr)  # ['', 'Jan', 'Feb', ...]
        mo_num = abbr_list.index(lbl)
        yr_now = today_d.year if mo_num <= today_d.month else today_d.year - 1
        mo_str2 = f"{yr_now}-{mo_num:02d}"
        row = conn.execute(
            f"SELECT COALESCE(SUM(amount),0) as total FROM expense_log "
            f"WHERE user_id={ph} AND type='expense' AND date LIKE {ph}",
            (uid, mo_str2 + "%")
        ).fetchone()
        expense_real.append(int(row["total"]))

    # ── Real income data ──
    income_real = []
    for lbl in month_labels:
        abbr_list = list(month_abbr)
        mo_num = abbr_list.index(lbl)
        yr_now = today_d.year if mo_num <= today_d.month else today_d.year - 1
        mo_str3 = f"{yr_now}-{mo_num:02d}"
        row = conn.execute(
            f"SELECT COALESCE(SUM(amount),0) as total FROM expense_log "
            f"WHERE user_id={ph} AND type='income' AND date LIKE {ph}",
            (uid, mo_str3 + "%")
        ).fetchone()
        income_real.append(int(row["total"]))

    # Total stats
    total_water  = conn.execute(f"SELECT COALESCE(SUM(water_liters),0) as t FROM irrigation_log WHERE user_id={ph}",(uid,)).fetchone()["t"]
    total_income = conn.execute(f"SELECT COALESCE(SUM(amount),0) as t FROM expense_log WHERE user_id={ph} AND type='income'",(uid,)).fetchone()["t"]
    total_expense= conn.execute(f"SELECT COALESCE(SUM(amount),0) as t FROM expense_log WHERE user_id={ph} AND type='expense'",(uid,)).fetchone()["t"]
    last_harvest = conn.execute(
        f"SELECT harvest_date FROM crop_growth WHERE user_id={ph} AND growth_stage='Harvested' ORDER BY harvest_date DESC LIMIT 1",(uid,)
    ).fetchone()

    conn.close()
    labels=[f["farm_name"] for f in farms_data]
    areas =[f["area"]      for f in farms_data]
    crops =[f["crop_type"] for f in farms_data]
    totals = realdata.crop_totals(farms_data)
    est_yield = [realdata.typical_yield_tonnes(c, a) for c, a in zip(crops, areas)]
    water_week = [realdata.weekly_water_litres(c, a) for c, a in zip(crops, areas)]
    return render_template("analytics.html",
        labels=labels, areas=areas, crops=crops,
        crop_labels=[t[0] for t in totals], crop_areas=[t[1] for t in totals],
        est_yield=est_yield, water_week=water_week, fert_npk=CROP_NPK,
        months=month_labels,
        water=water_real,
        expense_monthly=expense_real,
        income_monthly=income_real,
        total_water=int(total_water),
        total_income=int(total_income),
        total_expense=int(total_expense),
        last_harvest=last_harvest["harvest_date"] if last_harvest else "—",
        status_data=status_data)

# ── JSON API (auth-protected) ─────────────────────────────────────
@app.route("/api/farm/<int:fid>")
@login_required
def api_farm(fid):
    uid=session["user_id"]; conn=get_db()
    row=conn.execute("SELECT * FROM farms WHERE id=? AND user_id=?",(fid,uid)).fetchone()
    conn.close()
    return (jsonify(dict(row)),200) if row else (jsonify({"error":"not found"}),404)

@app.route("/api/note/<int:nid>")
@login_required
def api_note(nid):
    uid=session["user_id"]; conn=get_db()
    row=conn.execute("SELECT * FROM crop_notes WHERE id=? AND user_id=?",(nid,uid)).fetchone()
    conn.close()
    return (jsonify(dict(row)),200) if row else (jsonify({"error":"not found"}),404)

@app.route("/api/farms")
@login_required
def api_farms():
    uid=session["user_id"]; conn=get_db()
    rows=[dict(r) for r in conn.execute("SELECT * FROM farms WHERE user_id=?",(uid,)).fetchall()]
    conn.close()
    return jsonify(rows)

@app.route("/api/weather")
@login_required
def api_weather():
    k = "wx:%s" % session["user_id"]
    if throttle_blocked(k, 60, 600):
        return jsonify({"error": "Too many requests. Please slow down."}), 429
    throttle_hit(k)
    return jsonify(get_weather(request.args.get("city","Chittagong")))

@app.route("/api/fertilizer", methods=["POST"])
@login_required
def api_fertilizer():
    d = request.get_json(silent=True) or {}
    area = to_float(d.get("area", 1), 0.0001, 1e6)
    if area is None:
        return jsonify({"error": "Area must be a positive number."}), 400
    return jsonify(calc_fertilizer(clip(d.get("crop_type", "rice"), 40) or "rice", area))

# ── Disease Detection ─────────────────────────────────────────────
DISEASE_DB = {
    "rice": [
        {"name":"Rice Blast","symptoms":["brown spots","gray center","diamond shaped lesion","white lesion","blast"],"severity":"High","treatment":"Apply Tricyclazole or Carbendazim fungicide. Remove infected leaves. Ensure proper spacing.","prevention":"Use resistant varieties. Avoid excess nitrogen. Maintain proper water level.","emoji":"🍚"},
        {"name":"Brown Spot","symptoms":["brown circular spots","yellow halo","dark brown","circular brown","brown spot"],"severity":"Medium","treatment":"Apply Mancozeb or Iprobenfos. Improve soil nutrition with potassium.","prevention":"Use certified seeds. Balanced fertilization. Proper water management.","emoji":"🟤"},
        {"name":"Bacterial Leaf Blight","symptoms":["water soaked","yellow stripe","wilting","yellow edge","leaf edge yellow","blight"],"severity":"High","treatment":"No effective chemical. Remove infected plants. Use copper-based bactericide.","prevention":"Use resistant varieties. Avoid flood irrigation. Balanced nitrogen.","emoji":"⚡"},
        {"name":"Sheath Blight","symptoms":["oval lesion","water soaked sheath","white center sheath","gray lesion sheath","sheath"],"severity":"Medium","treatment":"Apply Hexaconazole or Validamycin. Reduce plant density.","prevention":"Avoid dense planting. Reduce nitrogen. Drain fields periodically.","emoji":"🌾"},
    ],
    "wheat": [
        {"name":"Wheat Rust","symptoms":["rust colored pustules","orange powder","rust","pustules","orange spots"],"severity":"High","treatment":"Apply Propiconazole or Tebuconazole fungicide immediately.","prevention":"Use rust-resistant varieties. Early planting. Remove volunteer plants.","emoji":"🟠"},
        {"name":"Powdery Mildew","symptoms":["white powder","powdery coating","white fungus","powdery","white coat"],"severity":"Medium","treatment":"Apply sulfur-based fungicide or Triadimefon.","prevention":"Avoid dense planting. Reduce humidity. Use resistant varieties.","emoji":"⬜"},
        {"name":"Loose Smut","symptoms":["black powder","smut","black dust","black spores","dark powder"],"severity":"High","treatment":"Use carboxin or thiram seed treatment.","prevention":"Plant certified disease-free seeds. Hot water seed treatment.","emoji":"⬛"},
    ],
    "tomato": [
        {"name":"Early Blight","symptoms":["dark spots","concentric rings","target spot","brown lesion","early blight"],"severity":"Medium","treatment":"Apply Chlorothalonil or Mancozeb. Remove infected lower leaves.","prevention":"Crop rotation. Mulching. Avoid overhead irrigation.","emoji":"🍅"},
        {"name":"Late Blight","symptoms":["water soaked","dark brown","white mold underside","late blight","greasy spots"],"severity":"High","treatment":"Apply Metalaxyl or Cymoxanil immediately. Destroy infected plants.","prevention":"Avoid overhead watering. Good air circulation. Use resistant varieties.","emoji":"💧"},
        {"name":"Leaf Curl","symptoms":["curling leaves","leaf curl","upward curl","twisted leaves","curled"],"severity":"Medium","treatment":"Control whitefly vectors with imidacloprid. Remove infected plants.","prevention":"Use virus-free seedlings. Control insect vectors. Reflective mulch.","emoji":"🌀"},
        {"name":"Fusarium Wilt","symptoms":["wilting","yellowing","brown stem","vascular discoloration","wilt"],"severity":"High","treatment":"No chemical cure. Remove infected plants. Soil solarization.","prevention":"Use resistant varieties. Crop rotation. Sterilize tools.","emoji":"🥀"},
    ],
    "potato": [
        {"name":"Late Blight","symptoms":["water soaked","dark lesion","white mold","brown patch","late blight"],"severity":"High","treatment":"Apply Metalaxyl or Mancozeb. Destroy infected tubers.","prevention":"Use certified seed potato. Avoid overhead irrigation. Good drainage.","emoji":"🥔"},
        {"name":"Early Blight","symptoms":["dark brown spots","concentric rings","yellow halo","angular spots","early blight"],"severity":"Medium","treatment":"Apply Chlorothalonil or Iprodione fungicide.","prevention":"Crop rotation. Remove plant debris. Balanced fertilization.","emoji":"🟫"},
        {"name":"Blackleg","symptoms":["black stem base","soft rot","wilting","black leg","stem rot"],"severity":"High","treatment":"No effective treatment. Remove and destroy infected plants.","prevention":"Use certified seed. Good drainage. Avoid injuring stems.","emoji":"🖤"},
    ],
    "maize": [
        {"name":"Northern Corn Leaf Blight","symptoms":["long gray lesion","cigar shaped","long lesion","gray streak","leaf blight"],"severity":"Medium","treatment":"Apply Propiconazole. Remove infected debris after harvest.","prevention":"Use resistant hybrids. Crop rotation. Proper spacing.","emoji":"🌽"},
        {"name":"Common Rust","symptoms":["rust","orange pustules","brick red","rust colored","powdery orange"],"severity":"Medium","treatment":"Apply Mancozeb or Trifloxystrobin fungicide.","prevention":"Use resistant varieties. Early planting. Proper plant nutrition.","emoji":"🟤"},
        {"name":"Stalk Rot","symptoms":["stalk rot","soft stalk","lodging","stalk discoloration","stem rot"],"severity":"High","treatment":"No effective chemical. Harvest early to prevent loss.","prevention":"Balanced fertilization. Avoid stress. Control insects.","emoji":"🌿"},
    ],
    "general": [
        {"name":"Nutrient Deficiency","symptoms":["yellowing","pale leaves","yellow","chlorosis","light green","pale"],"severity":"Low","treatment":"Apply balanced NPK fertilizer. Soil test to identify specific deficiency.","prevention":"Regular soil testing. Balanced fertilization. Proper pH management.","emoji":"🌱"},
        {"name":"Overwatering / Root Rot","symptoms":["wilting","yellow","soggy soil","root rot","overwater","drooping"],"severity":"Medium","treatment":"Reduce watering. Improve drainage. Apply fungicide to roots.","prevention":"Well-draining soil. Avoid waterlogging. Monitor soil moisture.","emoji":"💧"},
        {"name":"Fungal Infection","symptoms":["mold","fungus","white growth","black growth","fuzzy","spores"],"severity":"Medium","treatment":"Apply broad-spectrum fungicide (Mancozeb or Copper oxychloride).","prevention":"Good air circulation. Avoid overhead irrigation. Remove debris.","emoji":"🍄"},
    ],
}

def detect_disease(crop_type, symptoms_text, additional_info=""):
    text = (symptoms_text + " " + additional_info).lower()
    crop = crop_type.lower()
    candidates = DISEASE_DB.get(crop, []) + DISEASE_DB["general"]
    matches = []
    for disease in candidates:
        score = 0
        matched_symptoms = []
        for symptom in disease["symptoms"]:
            if any(word in text for word in symptom.split()):
                score += 1
                matched_symptoms.append(symptom)
        if score > 0:
            matches.append({**disease, "score": score, "matched": matched_symptoms})
    matches.sort(key=lambda x: x["score"], reverse=True)
    if not matches:
        return {"detected": False, "message": "No specific disease matched. Try describing symptoms in more detail."}
    top = matches[0]
    confidence = min(int((top["score"] / max(len(top["symptoms"]), 1)) * 100), 95)
    return {
        "detected": True,
        "disease": top["name"],
        "severity": top["severity"],
        "confidence": confidence,
        "emoji": top["emoji"],
        "treatment": top["treatment"],
        "prevention": top["prevention"],
        "matched_symptoms": top["matched"],
        "other_possible": [m["name"] for m in matches[1:3]] if len(matches) > 1 else []
    }

@app.route("/disease", methods=["GET"])
@login_required
def disease_page():
    farms = []
    try:
        conn = get_db()
        farms = conn.execute("SELECT id, farm_name, crop_type FROM farms WHERE user_id=? ORDER BY farm_name",
                             (session["user_id"],)).fetchall()
        quota = plan_info(conn, session["user_id"], is_admin(current_user()))
        conn.close()
    except Exception:
        quota = None
        _log.warning("disease page: could not load the farm list", exc_info=True)   # was silent, which hid the cause
    return render_template("disease.html", farms=farms, quota=quota)

@app.route("/api/disease-detect", methods=["POST"])
@login_required
def api_disease_detect():
    if is_demo():
        return demo_block_json()
    d = request.get_json(force=True) or {}
    crop_type = d.get("crop_type", "general")
    symptoms = d.get("symptoms", "")
    additional = d.get("additional_info", "")
    if not symptoms.strip():
        return jsonify({"error": "Please describe the symptoms"}), 400
    result = detect_disease(crop_type, symptoms, additional)
    return jsonify(result)

# ══════════════════════════════════════════════════════════════════
#  FARM EXPENSE TRACKER
# ══════════════════════════════════════════════════════════════════
def finance_summary(uid):
    """Profit & loss per farm, expense by category and the last 6 months (all from the user's own entries)."""
    conn = get_db()
    farms = conn.execute("SELECT id, farm_name, crop_type, area FROM farms WHERE user_id=? ORDER BY farm_name", (uid,)).fetchall()
    rows = conn.execute("SELECT farm_id, type, category, amount, date FROM expense_log WHERE user_id=?", (uid,)).fetchall()
    conn.close()
    per = {f["id"]: {"farm": f["farm_name"], "crop": f["crop_type"], "area": f["area"] or 0, "income": 0.0, "expense": 0.0} for f in farms}
    cats, months = {}, {}
    for r in rows:
        amt = float(r["amount"] or 0)
        p = per.get(r["farm_id"])
        if p is not None:
            p["income" if r["type"] == "income" else "expense"] += amt
        if r["type"] != "income":
            cats[r["category"] or "Other"] = cats.get(r["category"] or "Other", 0) + amt
        m = (r["date"] or "")[:7]
        if m:
            b = months.setdefault(m, {"income": 0.0, "expense": 0.0})
            b["income" if r["type"] == "income" else "expense"] += amt
    farm_rows = []
    for p in per.values():
        if p["income"] or p["expense"]:
            p["profit"] = p["income"] - p["expense"]
            p["per_acre"] = round(p["profit"] / p["area"]) if p["area"] else None
            farm_rows.append(p)
    farm_rows.sort(key=lambda x: x["profit"], reverse=True)
    keys = sorted(months)[-6:]
    monthly = [{"m": k, "label": datetime.strptime(k, "%Y-%m").strftime("%b %y"),
                "income": months[k]["income"], "expense": months[k]["expense"],
                "profit": months[k]["income"] - months[k]["expense"]} for k in keys]
    tot_exp = sum(cats.values())
    cat_rows = [{"cat": c, "amount": a, "pct": round(a / tot_exp * 100) if tot_exp else 0}
                for c, a in sorted(cats.items(), key=lambda x: -x[1])]
    return {"farms": farm_rows, "cats": cat_rows, "monthly": monthly,
            "max_month": max([max(m["income"], m["expense"]) for m in monthly] or [1]) or 1}

@app.route("/expenses")
@login_required
def expenses_page():
    uid = current_user()["id"]
    conn = get_db()
    ph = "%s" if USE_POSTGRES else "?"
    farms = conn.execute(
        f"SELECT id, farm_name, crop_type FROM farms WHERE user_id={ph} ORDER BY farm_name", (uid,)
    ).fetchall()
    farm_id_filter = request.args.get("farm_id", "")
    if farm_id_filter:
        logs = conn.execute(
            f"""SELECT e.*, f.farm_name FROM expense_log e JOIN farms f ON e.farm_id=f.id
                WHERE e.user_id={ph} AND e.farm_id={ph} ORDER BY e.date DESC""", (uid, farm_id_filter)
        ).fetchall()
    else:
        logs = conn.execute(
            f"""SELECT e.*, f.farm_name FROM expense_log e JOIN farms f ON e.farm_id=f.id
                WHERE e.user_id={ph} ORDER BY e.date DESC LIMIT 100""", (uid,)
        ).fetchall()
    # Summary
    total_income  = sum(r["amount"] for r in logs if r["type"] == "income")
    total_expense = sum(r["amount"] for r in logs if r["type"] == "expense")
    profit = total_income - total_expense
    conn.close()
    today = datetime.now().strftime("%Y-%m-%d")
    return render_template("expenses.html", farms=farms, logs=logs,
                           total_income=total_income, total_expense=total_expense,
                           profit=profit, today=today, farm_id_filter=farm_id_filter,
                           fin=finance_summary(uid))

# ── entries that may also arrive later from the offline queue ───────
import re as _re
def _claim_cid(conn, uid, cid):
    """Each offline entry has a random id so a retry can never be saved twice.
    True = new, False = already saved earlier (not an error), None = malformed id."""
    if not cid:
        return True
    if not _re.fullmatch(r"[A-Za-z0-9_-]{8,64}", str(cid)):
        return None
    ph = "%s" if USE_POSTGRES else "?"
    if conn.execute(f"SELECT 1 FROM offline_sync WHERE user_id={ph} AND cid={ph}", (uid, cid)).fetchone():
        return False
    try:
        conn.execute(f"INSERT INTO offline_sync (user_id,cid) VALUES ({ph},{ph})", (uid, cid))
    except Exception:                                   # two requests raced: the other one won
        try: conn.rollback()
        except Exception: _log.debug("ignored error", exc_info=True)
        return False
    return True

def save_expense_entry(conn, uid, f):
    etype    = "income" if f.get("type") == "income" else "expense"
    category = clip(f.get("category", "Other"), 40)
    amount   = to_float(f.get("amount", 0) or 0, 0.0001, 1e10, None)
    desc     = clip(f.get("description", ""), 300)
    date     = valid_date(f.get("date"))
    farm_id  = owned_farm_id(conn, uid, f.get("farm_id"))
    if not farm_id or not date or amount is None:
        return False, "Choose one of your farms, a valid date and a positive amount."
    claim = _claim_cid(conn, uid, f.get("cid"))
    if claim is None:
        return False, "Invalid entry id."
    if claim is False:
        return True, "✅ Entry already saved."
    ph = "%s" if USE_POSTGRES else "?"
    conn.execute(
        f"INSERT INTO expense_log (farm_id,user_id,type,category,amount,description,date) VALUES ({ph},{ph},{ph},{ph},{ph},{ph},{ph})",
        (farm_id, uid, etype, category, amount, desc, date))
    conn.commit()
    return True, "✅ Entry saved."

def save_irrigation_entry(conn, uid, f):
    date         = valid_date(f.get("date"))
    water_liters = to_float(f.get("water_liters", 0) or 0, 0, 1e9, None)
    method       = clip(f.get("method", "Manual"), 40)
    duration_min = to_int(f.get("duration_min", 0) or 0, 0, 100000, None)
    notes        = clip(f.get("notes", ""), 1000)
    farm_id      = owned_farm_id(conn, uid, f.get("farm_id"))
    if not farm_id or not date or water_liters is None or duration_min is None:
        return False, "Choose one of your farms, a valid date and valid numbers."
    claim = _claim_cid(conn, uid, f.get("cid"))
    if claim is None:
        return False, "Invalid entry id."
    if claim is False:
        return True, "✅ Irrigation already logged."
    ph = "%s" if USE_POSTGRES else "?"
    conn.execute(
        f"INSERT INTO irrigation_log (farm_id,user_id,date,water_liters,method,duration_min,notes) VALUES ({ph},{ph},{ph},{ph},{ph},{ph},{ph})",
        (farm_id, uid, date, water_liters, method, duration_min, notes))
    conn.commit()
    return True, "✅ Irrigation logged."

def save_note_entry(conn, uid, f):
    title    = clip(f.get("title", "") or "Observation", 120) or "Observation"
    note     = clip(f.get("note", ""), 5000).strip()
    category = clip(f.get("category", "General"), 40) or "General"
    farm_id  = owned_farm_id(conn, uid, f.get("farm_id"))
    if not farm_id or not note:
        return False, "Farm and note text are required."
    claim = _claim_cid(conn, uid, f.get("cid"))
    if claim is None:
        return False, "Invalid entry id."
    if claim is False:
        return True, "📝 Note already saved."
    ph = "%s" if USE_POSTGRES else "?"
    conn.execute(f"INSERT INTO crop_notes (farm_id,user_id,title,note,category) VALUES ({ph},{ph},{ph},{ph},{ph})",
                 (farm_id, uid, title, note, category))
    conn.commit()
    return True, "📝 Note saved!"

def save_growth_entry(conn, uid, f):
    planting_date = valid_date(f.get("planting_date"))
    expected_days = to_int(f.get("expected_days", 90) or 90, 1, 1500, 90)
    growth_stage  = clip(f.get("growth_stage", "Seedling"), 40)
    notes         = clip(f.get("notes", ""), 1000)
    farm_id       = owned_farm_id(conn, uid, f.get("farm_id"))
    if not farm_id or not planting_date:
        return False, "Choose one of your farms and a valid planting date."
    claim = _claim_cid(conn, uid, f.get("cid"))
    if claim is None:
        return False, "Invalid entry id."
    if claim is False:
        return True, "✅ Growth record already saved."
    from datetime import timedelta
    harvest = (datetime.strptime(planting_date, "%Y-%m-%d") + timedelta(days=expected_days)).strftime("%Y-%m-%d")
    ph = "%s" if USE_POSTGRES else "?"
    conn.execute(f"INSERT INTO crop_growth (farm_id,user_id,planting_date,expected_days,harvest_date,growth_stage,notes) VALUES ({ph},{ph},{ph},{ph},{ph},{ph},{ph})",
                 (farm_id, uid, planting_date, expected_days, harvest, growth_stage, notes))
    conn.commit()
    return True, "✅ Growth record added."

OFFLINE_SAVERS = {"expense": save_expense_entry, "irrigation": save_irrigation_entry,
                  "note": save_note_entry, "growth": save_growth_entry}

@app.route("/api/offline/sync", methods=["POST"])
@login_required
def api_offline_sync():
    """Receives entries that were written while the phone had no network."""
    uid = session["user_id"]
    k = "sync:%s" % uid
    if throttle_blocked(k, 40, 600):
        return jsonify({"error": "Too many sync requests."}), 429
    throttle_hit(k)
    body = request.get_json(silent=True) or {}
    entries = body.get("entries")
    if not isinstance(entries, list) or len(entries) > 50:
        return jsonify({"error": "Send between 1 and 50 entries."}), 400
    done, rejected = [], []
    conn = get_db()
    for e in entries:
        if not isinstance(e, dict) or not isinstance(e.get("f"), dict):
            continue
        cid = str(e.get("cid") or "")
        f = {kk: (vv if isinstance(vv, (str, int, float)) else "") for kk, vv in e["f"].items()}
        f["cid"] = cid
        if not cid:
            rejected.append({"cid": cid, "reason": "missing id"}); continue
        try:
            fn = OFFLINE_SAVERS.get(e.get("kind"))
            if fn is None:
                rejected.append({"cid": cid, "reason": "unknown kind"}); continue
            ok, msg = fn(conn, uid, f)
        except Exception as ex:
            print("[offline-sync]", type(ex).__name__)
            try: conn.rollback()
            except Exception: _log.debug("ignored error", exc_info=True)
            ok, msg = False, "could not save"
        (done if ok else rejected).append(cid if ok else {"cid": cid, "reason": msg})
    conn.close()
    return jsonify({"done": done, "rejected": rejected})

@app.route("/expenses/add", methods=["POST"])
@login_required
def add_expense():
    uid = current_user()["id"]
    conn = get_db()
    ok, msg = save_expense_entry(conn, uid, request.form)
    conn.close()
    if request.headers.get("X-GF-Fetch"):
        return jsonify({"ok": ok, "msg": msg}), (200 if ok else 400)
    flash(msg, "success" if ok else "error")
    return redirect(url_for("expenses_page"))

@app.route("/expenses/delete/<int:eid>", methods=["POST"])
@login_required
def delete_expense(eid):
    uid = current_user()["id"]
    conn = get_db()
    ph = "%s" if USE_POSTGRES else "?"
    conn.execute(f"DELETE FROM expense_log WHERE id={ph} AND user_id={ph}", (eid, uid))
    conn.commit()
    conn.close()
    flash("Entry deleted.", "success")
    return redirect(url_for("expenses_page"))


# ══════════════════════════════════════════════════════════════════
#  MARKET PRICE TRACKER  (real scrape → cache → fallback)
# ══════════════════════════════════════════════════════════════════

# Reference prices built into the app (Nov 2026 baseline). They are NOT from a live feed and have NOT been checked
# against a published price list, so the page shows them as "reference, unverified" and never as today's market price.
_MARKET_FALLBACK = {
    "Rice (Boro)":    {"price": 32,  "unit": "kg", "trend": "up",    "tip": "Good time to sell — Boro prices rising after harvest season."},
    "Rice (Aman)":    {"price": 28,  "unit": "kg", "trend": "stable","tip": "Prices stable. Store 2–3 weeks for better return."},
    "Wheat":          {"price": 38,  "unit": "kg", "trend": "up",    "tip": "Wheat prices rising due to import costs. Sell now."},
    "Potato":         {"price": 22,  "unit": "kg", "trend": "down",  "tip": "Prices dropping. Consider cold storage if possible."},
    "Tomato":         {"price": 45,  "unit": "kg", "trend": "up",    "tip": "High demand in Dhaka markets. Good time to sell."},
    "Brinjal":        {"price": 30,  "unit": "kg", "trend": "stable","tip": "Stable demand. Local market preferred."},
    "Onion":          {"price": 55,  "unit": "kg", "trend": "up",    "tip": "Onion prices surging. Excellent selling opportunity."},
    "Garlic":         {"price": 120, "unit": "kg", "trend": "up",    "tip": "High value crop. Dhaka wholesale recommended."},
    "Mustard":        {"price": 65,  "unit": "kg", "trend": "stable","tip": "Steady demand from oil mills."},
    "Jute":           {"price": 42,  "unit": "kg", "trend": "up",    "tip": "Export demand increasing. Consider bulk selling."},
    "Maize":          {"price": 25,  "unit": "kg", "trend": "stable","tip": "Poultry feed demand is consistent. Fair price now."},
    "Lentil (Masur)": {"price": 95,  "unit": "kg", "trend": "up",    "tip": "High price due to low local production. Good return."},
    "Chilli (dry)":   {"price": 180, "unit": "kg", "trend": "up",    "tip": "Best selling crop this season. Act fast."},
    "Ginger":         {"price": 90,  "unit": "kg", "trend": "stable","tip": "Consistent spice market demand."},
    "Turmeric":       {"price": 75,  "unit": "kg", "trend": "stable","tip": "Pharma and food industry demand is steady."},
}

# In-memory cache: {"prices": {...}, "fetched_at": datetime, "source": "live"/"fallback"}
_price_cache = {"prices": None, "fetched_at": None, "source": "fallback"}
_CACHE_TTL_HOURS = 6  # re-fetch every 6 hours

def _fetch_dam_prices():
    """Live prices are intentionally NOT fetched.

    Checked 2026-11-15: dam.gov.bd publishes its daily retail prices only as per-division downloadable files
    (a table of dates with 'Download' links), not as an HTML table or a public JSON feed, so there is nothing
    reliable to scrape. The market page therefore shows labelled reference values plus the user's own recorded
    prices. (An earlier version retried the site without certificate verification; that was removed.)"""
    return None


def get_market_prices():
    """Return prices from cache or re-fetch, falling back to hardcoded values."""
    global _price_cache
    now = datetime.now()
    cache_valid = (
        _price_cache["prices"] is not None and
        _price_cache["fetched_at"] is not None and
        (now - _price_cache["fetched_at"]) < timedelta(hours=_CACHE_TTL_HOURS)
    )
    if cache_valid:
        return _price_cache["prices"], _price_cache["source"], _price_cache["fetched_at"]

    # Try live scrape
    live = _fetch_dam_prices()
    if live:
        # Merge: live prices override fallback; fallback fills missing crops
        merged = dict(_MARKET_FALLBACK)
        merged.update(live)
        _price_cache = {"prices": merged, "fetched_at": now, "source": "live"}
        return merged, "live", now
    else:
        # Use fallback
        _price_cache = {"prices": _MARKET_FALLBACK, "fetched_at": now, "source": "fallback"}
        return _MARKET_FALLBACK, "fallback", now


def _record_prices(prices, source):
    """Keep a daily price history - only REAL (live) quotes are stored, never the sample values."""
    if source != "live":
        return
    day = datetime.now().strftime("%Y-%m-%d")
    try:
        conn = get_db()
        for crop, d in prices.items():
            if conn.execute("SELECT id FROM price_history WHERE crop=? AND day=? AND source='live'", (crop, day)).fetchone():
                conn.execute("UPDATE price_history SET price=? WHERE crop=? AND day=? AND source='live'", (float(d["price"]), crop, day))
            else:
                conn.execute("INSERT INTO price_history (crop,price,unit,day,source) VALUES (?,?,?,?,'live')",
                             (crop, float(d["price"]), d.get("unit", "kg"), day))
        conn.commit(); conn.close()
    except Exception as e:
        print("[market] could not record prices:", type(e).__name__)

def _calendar_for(crop):
    n = crop.lower()
    for k, v in CROP_CALENDAR.items():
        base = k.lower().split(" (")[0]
        if base in n or n.split(" (")[0] in k.lower():
            return v
    return None

_MON = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"]

def market_view(prices, source, lang="en", uid=None):
    """Trend/advice from REAL data only: stored live quotes + the prices this user recorded themselves."""
    bn = lang == "bn"
    live, mine = {}, {}
    try:
        conn = get_db()
        since = (datetime.now() - timedelta(days=90)).strftime("%Y-%m-%d")
        for r in conn.execute("SELECT crop, price, day, source, user_id FROM price_history WHERE day>=? ORDER BY day", (since,)).fetchall():
            if (r["source"] or "live") == "manual":
                if uid is not None and r["user_id"] == uid:
                    mine.setdefault(r["crop"], []).append((r["day"], float(r["price"])))
            else:
                live.setdefault(r["crop"], []).append((r["day"], float(r["price"])))
        conn.close()
    except Exception:
        _log.debug("ignored error", exc_info=True)
    mon = datetime.now().strftime("%b")
    out = []
    for crop, d in prices.items():
        pts = sorted(live.get(crop, []) + mine.get(crop, []))
        trend, tip, kind = "unknown", "", "seasonal"
        if len(pts) >= 3:
            vals = [v for _, v in pts]
            cur, prev = vals[-1], vals[:-1]
            avg = sum(prev) / len(prev)
            chg = (cur - avg) / avg * 100 if avg else 0
            trend = "up" if chg >= 3 else "down" if chg <= -3 else "stable"
            hi, lo = max(vals), min(vals)
            n = len(pts)
            if hi > lo and cur >= lo + 0.75 * (hi - lo):
                tip = (f"দাম রেকর্ড করা {n}টির মধ্যে সর্বোচ্চের কাছাকাছি — বিক্রির ভালো সময়।" if bn else
                       f"Price is near the top of your {n} recorded prices — a good moment to sell if your crop is ready.")
            elif hi > lo and cur <= lo + 0.25 * (hi - lo):
                tip = (f"দাম রেকর্ড করা {n}টির মধ্যে সর্বনিম্নের কাছাকাছি — সম্ভব হলে সংরক্ষণ করে অপেক্ষা করুন।" if bn else
                       f"Price is near the bottom of your {n} recorded prices — hold and store if you can.")
            else:
                tip = (f"দাম রেকর্ড করা {n}টির মাঝামাঝি।" if bn else f"Price is mid-range across {n} recorded prices.")
            kind = "history"
        else:
            cal = _calendar_for(crop)
            if cal and mon in cal["harvest"]:
                tip = ("এখন ফসল তোলার মৌসুম — সরবরাহ বেশি থাকায় দাম সাধারণত কম থাকে। পারলে সংরক্ষণ করুন।" if bn else
                       "Harvest season now — supply is high, so prices are usually lowest. Store if you can.")
            elif cal:
                i = _MON.index(mon)
                after = any(_MON[(i - k) % 12] in cal["harvest"] for k in (1, 2, 3))
                tip = ("ফসল তোলার কয়েক মাস পর — দাম সাধারণত বাড়তে থাকে।" if bn and after else
                       "বিক্রির জন্য নির্দিষ্ট মৌসুমি পরামর্শ নেই।" if bn else
                       "A few months after harvest — prices usually recover." if after else
                       "No seasonal pattern to flag right now.")
            else:
                tip = "এই ফসলের জন্য মৌসুমি তথ্য নেই।" if bn else "No seasonal data for this crop."
        last_mine = mine[crop][-1] if mine.get(crop) else None
        out.append({"crop": crop, "price": d["price"], "unit": d["unit"], "trend": trend, "tip": tip,
                    "kind": kind, "spark": [v for _, v in pts][-30:], "samples": len(pts),
                    "mine": {"price": last_mine[1], "day": last_mine[0]} if last_mine else None})
    return out

@app.route("/market/record", methods=["POST"])
@login_required
def market_record():
    """The user records a price they actually saw at their local market (BDT per unit)."""
    crop = (request.form.get("crop") or "").strip()
    prices, _, _ = get_market_prices()
    if crop not in prices:
        flash("Unknown crop.", "error"); return redirect(url_for("market_page"))
    try:
        price = float(request.form.get("price", ""))
    except ValueError:
        price = -1
    if not (0 < price < 100000):
        flash("Enter a valid price in ৳.", "error"); return redirect(url_for("market_page"))
    day = datetime.now().strftime("%Y-%m-%d")
    uid = session["user_id"]
    conn = get_db()
    row = conn.execute("SELECT id FROM price_history WHERE crop=? AND day=? AND source='manual' AND user_id=?", (crop, day, uid)).fetchone()
    if row:
        conn.execute("UPDATE price_history SET price=? WHERE id=?", (price, row["id"]))
    else:
        conn.execute("INSERT INTO price_history (crop,price,unit,day,source,user_id) VALUES (?,?,?,?,'manual',?)",
                     (crop, price, prices[crop].get("unit", "kg"), day, uid))
    conn.commit(); conn.close()
    flash(f"Saved: {crop} ৳{price:g} today.", "success")
    return redirect(url_for("market_page"))

def _community_prices(days=14, min_farmers=3):
    """Median of the prices app users recorded for each crop in the last `days` days.
    Shown only when at least `min_farmers` different users reported it, so no single person's price is exposed."""
    since = (realdata.bd_today() - timedelta(days=days)).isoformat()
    out = {}
    try:
        conn = get_db()
        rows = conn.execute("SELECT crop, price, user_id FROM price_history WHERE source='manual' AND day>=?", (since,)).fetchall()
        conn.close()
    except Exception:
        _log.debug("ignored error", exc_info=True)
        return out
    by = {}
    for r in rows:
        by.setdefault(r["crop"], []).append((r["user_id"], float(r["price"])))
    for crop, lst in by.items():
        users = {u for u, _ in lst}
        if len(users) >= min_farmers:
            out[crop] = {"median": realdata.median([p for _, p in lst]), "farmers": len(users), "days": days}
    return out

@app.route("/market")
@login_required
def market_page():
    prices, source, fetched_at = get_market_prices()
    _record_prices(prices, source)
    # "updated" is only meaningful for a live feed; the built-in reference table has no update time to show
    updated_str = (fetched_at.astimezone(realdata.BD_TZ) if fetched_at.tzinfo else fetched_at).strftime("%d %b %Y, %I:%M %p") if (source == "live" and fetched_at) else ""
    return render_template("market.html", prices=prices,
                           view=market_view(prices, source, session.get("lang", "en"), session["user_id"]),
                           updated=updated_str, community=_community_prices(),
                           price_source=source)


# ══════════════════════════════════════════════════════════════════
#  CROP CALENDAR
# ══════════════════════════════════════════════════════════════════
CROP_CALENDAR = {
    "Rice (Boro)":    {"sow":["Nov","Dec","Jan"],  "harvest":["Apr","May"],      "region":"All Bangladesh", "days":130, "emoji":"🌾"},
    "Rice (Aman)":    {"sow":["Jun","Jul","Aug"],  "harvest":["Nov","Dec"],      "region":"All Bangladesh", "days":140, "emoji":"🌾"},
    "Rice (Aus)":     {"sow":["Mar","Apr"],         "harvest":["Jul","Aug"],      "region":"All Bangladesh", "days":110, "emoji":"🌾"},
    "Wheat":          {"sow":["Nov","Dec"],          "harvest":["Mar","Apr"],      "region":"North Bangladesh","days":110, "emoji":"🌿"},
    "Potato":         {"sow":["Oct","Nov"],          "harvest":["Jan","Feb"],      "region":"North & Central", "days":90,  "emoji":"🥔"},
    "Tomato":         {"sow":["Sep","Oct"],          "harvest":["Dec","Jan","Feb"],"region":"All Bangladesh", "days":90,  "emoji":"🍅"},
    "Onion":          {"sow":["Oct","Nov"],          "harvest":["Feb","Mar"],      "region":"South Bangladesh","days":100, "emoji":"🧅"},
    "Mustard":        {"sow":["Oct","Nov"],          "harvest":["Feb","Mar"],      "region":"North Bangladesh","days":100, "emoji":"🌼"},
    "Jute":           {"sow":["Mar","Apr","May"],    "harvest":["Jul","Aug"],      "region":"All Bangladesh", "days":120, "emoji":"🌿"},
    "Maize":          {"sow":["Oct","Nov"],          "harvest":["Feb","Mar"],      "region":"North Bangladesh","days":120, "emoji":"🌽"},
    "Brinjal":        {"sow":["Aug","Sep"],          "harvest":["Nov","Dec","Jan"],"region":"All Bangladesh", "days":80,  "emoji":"🍆"},
    "Chilli":         {"sow":["Sep","Oct"],          "harvest":["Jan","Feb","Mar"],"region":"South Bangladesh","days":120, "emoji":"🌶️"},
    "Garlic":         {"sow":["Oct","Nov"],          "harvest":["Feb","Mar"],      "region":"North Bangladesh","days":100, "emoji":"🧄"},
    "Ginger":         {"sow":["Mar","Apr"],          "harvest":["Nov","Dec"],      "region":"Hilly regions",   "days":240, "emoji":"🌱"},
    "Lentil":         {"sow":["Oct","Nov"],          "harvest":["Feb","Mar"],      "region":"North Bangladesh","days":100, "emoji":"🫘"},
}

@app.route("/calendar")
@login_required
def calendar_page():
    current_month = datetime.now().strftime("%b")
    # Mark which crops can be sown or harvested this month
    for crop, data in CROP_CALENDAR.items():
        data["sow_now"]     = current_month in data["sow"]
        data["harvest_now"] = current_month in data["harvest"]
    return render_template("calendar.html", crops=CROP_CALENDAR,
                           current_month=current_month, months=["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"])


# ══════════════════════════════════════════════════════════════════
#  LANGUAGE TOGGLE
# ══════════════════════════════════════════════════════════════════
@app.route("/set-language/<lang>")
def set_language(lang):
    if lang in ("en", "bn"):
        session["lang"] = lang
    ref = urlparse(request.referrer or "")
    if ref.netloc == request.host:                      # same site only; redirect to the path, never to a full URL
        back = safe_next(ref.path + ("?" + ref.query if ref.query else ""))
        if back:
            return redirect(back)
    return redirect(url_for("dashboard") if "user_id" in session else url_for("index"))


# ══════════════════════════════════════════════════════════════════
#  PDF FARM REPORT
# ══════════════════════════════════════════════════════════════════
def _report_tasks(uid):
    try:
        return tasks_for_user(uid, session.get("lang", "en"))[0][:8]
    except Exception as e:
        print("[report] tasks failed:", repr(e)); return []

def _report_weather(farms):
    try:
        city = next((f["location"] for f in farms if f["location"]), "Chittagong")
        w = get_weather(city)
        return w if w.get("source") == "live" else None      # never print mock weather in a report
    except Exception:
        return None

@app.route("/report")
@login_required
def report_page():
    uid = current_user()["id"]
    conn = get_db()
    ph = "%s" if USE_POSTGRES else "?"
    farms = conn.execute(
        f"SELECT * FROM farms WHERE user_id={ph} ORDER BY farm_name", (uid,)
    ).fetchall()
    growth = conn.execute(
        f"""SELECT g.*, f.farm_name, f.crop_type FROM crop_growth g JOIN farms f ON g.farm_id=f.id
            WHERE g.user_id={ph} ORDER BY g.created_at DESC LIMIT 20""", (uid,)
    ).fetchall()
    irrigations = conn.execute(
        f"""SELECT i.*, f.farm_name FROM irrigation_log i JOIN farms f ON i.farm_id=f.id
            WHERE i.user_id={ph} ORDER BY i.date DESC LIMIT 20""", (uid,)
    ).fetchall()
    expenses = conn.execute(
        f"""SELECT e.*, f.farm_name FROM expense_log e JOIN farms f ON e.farm_id=f.id
            WHERE e.user_id={ph} ORDER BY e.date DESC LIMIT 50""", (uid,)
    ).fetchall()
    # Totals must cover ALL entries - the list above is only the latest 50 rows.
    tot = {r["type"]: float(r["s"] or 0) for r in conn.execute(
        f"SELECT type, SUM(amount) AS s FROM expense_log WHERE user_id={ph} GROUP BY type", (uid,)).fetchall()}
    total_income, total_expense = tot.get("income", 0.0), tot.get("expense", 0.0)
    profit = total_income - total_expense

    user = current_user()
    conn.close()
    today = datetime.now().strftime("%d %B %Y")
    return render_template("report.html",
        user=user, farms=farms, growth=growth,
        irrigations=irrigations, expenses=expenses,
        total_income=total_income, total_expense=total_expense,
        profit=profit, today=today, fin=finance_summary(uid),
        tasks=_report_tasks(uid), wx=_report_weather(farms))


# ══════════════════════════════════════════════════════════════════
#  ADMIN PANEL  (numbers only - never other people's records)
# ══════════════════════════════════════════════════════════════════
ADMIN_EMAILS = {e.strip().lower() for e in os.environ.get("ADMIN_EMAILS", "").split(",") if e.strip()}

def _run_bg(fn, *args):
    """Run a slow job (an e-mail can take up to 10 s) after the page has already been answered."""
    def go():
        try:
            fn(*args)
        except Exception:
            _log.debug("background job failed", exc_info=True)
    threading.Thread(target=go, daemon=True).start()


_run_bg_real = _run_bg                      # tests swap _run_bg for a synchronous version; this stays the real one


def send_pro_on_email(uid, to_email, name, until, section_name=""):
    """Tell a person their Pro plan was switched on, so they learn it even when the app is closed. Fixed subject; only the
    name (escaped) and the end date appear. One mail per person per hour at most, nothing for demo or unconfirmed addresses."""
    if not to_email or throttle_blocked("proon:%s" % uid, 1, 3600):
        return False
    throttle_hit("proon:%s" % uid)
    until = " ".join(str(until or "").split())[:10]
    link = (APP_BASE_URL or "").rstrip("/") + "/plans"
    section_name = " ".join(str(section_name or "").split())[:40]
    lead = ("Your Pro plan" + (f" for the {section_name} section" if section_name else "") + " is now on"
            + (f" and runs until {until}" if until else "") + ". "
            "It raises the limits of that part of the app. Nothing you saved before has changed.")
    text_body = f"Hi {name},\n\n{lead}\n\nSee your plan:\n{link}\n\nIf you did not ask for Pro, you can ignore this e-mail.\n\n- GreenField Smart Farming\n"
    html_body = _mail_page(name, "Your Pro plan is on", lead, "See my plan", link,
                           "If you did not ask for Pro, you can ignore this e-mail.")
    return _deliver_mail(to_email, "Your GreenField Pro plan is on", text_body, html_body, "PRO ON", link)


def send_plan_request_email(name, email, note):
    """Tell the owner(s) in ADMIN_EMAILS that somebody asked for Pro, so they learn it even when the site is closed.
    The subject is fixed text (nothing a visitor typed); the name, address and note appear only in the body, escaped.
    At most 20 such e-mails an hour in total, so a flood of fake requests cannot become a flood of mail."""
    to = sorted(ADMIN_EMAILS)[:5]
    if not to or throttle_blocked("planmail", 20, 3600):
        return False
    throttle_hit("planmail")
    one = lambda v, n: " ".join(str(v or "").split())[:n]            # one line, no control characters
    name, email, note = one(name, 80), one(email, 120), one(note, 300)
    link = (APP_BASE_URL or "").rstrip("/") + "/admin#plans"
    lead = f"{name} ({email}) asked for the Pro plan." + (f" Note: {note}" if note else "")
    text_body = (f"Hi,\n\n{lead}\n\nOpen the admin page to agree the details and switch Pro on:\n{link}\n\n"
                 "Nothing is switched on until you do it.\n\n- GreenField Smart Farming\n")
    html_body = _mail_page("owner", "New Pro request", lead, "Open the admin page", link,
                           "Nothing is switched on until you do it.")
    ok = False
    for addr in to:
        ok = _deliver_mail(addr, "New Pro request on GreenField", text_body, html_body, "PRO REQUEST", link) or ok
    return ok


def is_admin(user):
    """Set ADMIN_EMAILS (comma separated) in the environment to enable the panel."""
    try:
        return bool(user and ADMIN_EMAILS and (user["email"] or "").lower() in ADMIN_EMAILS
                    and not needs_verification(user))      # an admin address nobody has proven they own gives no powers
    except Exception:
        return False

# ── Plans (Free / Pro): see plans.py. No money is handled here; the owner switches Pro on from the admin page. ──
import plans as _plans

def plan_info(conn, uid, admin=False):
    """What this person's plans allow today. There is one Pro plan per farm section (crop, chicken, duck, cattle, goat), plus
    the older all-sections Pro (users.plan), which counts for every section.
      sec[key]  = {"pro": bool, "until": "YYYY-MM-DD" or "", "all": True when it comes from the all-sections plan}
      pro       = Pro in ANY section (what the financial statement needs); crop_pro = Pro in the crop section
      limits    = the crop section's limits (AI photo checks per day, saved plans); batch / group limits are per section:
                  use unit_limit(info, section)."""
    today = realdata.bd_today().isoformat()
    u = conn.execute("SELECT plan, plan_until FROM users WHERE id=?", (uid,)).fetchone()
    legacy = _plans.pro_active(u["plan"] if u else "", u["plan_until"] if u else "", today)
    legacy_until = ((u["plan_until"] if u else "") or "") if legacy else ""
    rows = {r["section"]: (r["plan_until"] or "") for r in
            conn.execute("SELECT section, plan_until FROM section_plans WHERE user_id=?", (uid,)).fetchall()}
    sec = {}
    for k in _plans.SECTIONS:
        own = k in rows and _plans.pro_active("pro", rows[k], today)
        if own and legacy:                       # both are running: the later end counts, and "no end date" beats any date
            until = "" if (not rows[k] or not legacy_until) else max(rows[k], legacy_until)
        else:
            until = rows[k] if own else legacy_until
        sec[k] = {"pro": bool(admin) or own or legacy, "until": until, "all": bool(legacy and not own)}
    crop_pro = sec["crop"]["pro"]
    lim = _plans.limits_for(crop_pro)
    used = quota_used(conn, uid, "scan", today)
    any_pro = any(v["pro"] for v in sec.values())
    return {"pro": any_pro, "crop_pro": crop_pro, "sec": sec, "admin": bool(admin),
            "until": legacy_until or next((v["until"] for v in sec.values() if v["pro"] and v["until"]), ""),
            "limits": lim, "today": today, "scans_used": used, "scans_left": max(lim["scans_per_day"] - used, 0)}


def unit_limit(info, section):
    """Open batches / groups the person may keep in ONE section (None for the crop section)."""
    return _plans.unit_limit(info["sec"][section]["pro"], section)

def quota_used(conn, uid, kind, day):
    r = conn.execute("SELECT n FROM quota_daily WHERE user_id=? AND day=? AND kind=?", (uid, day, kind)).fetchone()
    return int(r["n"] or 0) if r else 0

def quota_add(conn, uid, kind, day):
    """Count one use. Never raises: counting must not break the feature it counts."""
    try:
        if conn.execute("SELECT 1 FROM quota_daily WHERE user_id=? AND day=? AND kind=?", (uid, day, kind)).fetchone():
            conn.execute("UPDATE quota_daily SET n=n+1 WHERE user_id=? AND day=? AND kind=?", (uid, day, kind))
        else:
            try:
                conn.execute("INSERT INTO quota_daily (user_id,day,kind,n) VALUES (?,?,?,1)", (uid, day, kind))
                old = (datetime.strptime(day, "%Y-%m-%d") - timedelta(days=45)).strftime("%Y-%m-%d")
                conn.execute("DELETE FROM quota_daily WHERE day<?", (old,))          # keep the table small
            except Exception:                                                        # two requests raced: the other one inserted
                try: conn.rollback()
                except Exception: _log.debug("ignored error", exc_info=True)
                conn.execute("UPDATE quota_daily SET n=n+1 WHERE user_id=? AND day=? AND kind=?", (uid, day, kind))
        conn.commit()
    except Exception:
        _log.warning("quota count skipped", exc_info=True)

# ── Usage counting ──────────────────────────────────────────────────────────
# One row per signed-in user, per day, per page they really opened: (user id, day, page name). No content, no
# IP, no timing. Background downloads (the offline "save pages" step) and the demo account are never counted.
USAGE_PAGES = {
    "/dashboard": "Dashboard", "/farms": "Farm management", "/notes": "Farm notes", "/growth": "Growth tracker",
    "/irrigation": "Irrigation log", "/expenses": "Expense tracker", "/sensors": "Soil sensors", "/market": "Market prices",
    "/calendar": "Crop calendar", "/forecast": "Forecast", "/planner": "Plan before planting", "/weather": "Weather",
    "/analytics": "Analytics", "/fertilizer": "Fertilizer calculator", "/disease": "Disease detector",
    "/report": "Farm report", "/statement": "Financial statement", "/updates": "What's new", "/poultry": "Poultry", "/livestock": "Cattle & goats",
}
_USAGE_SEEN = set()          # (user, day, page) already stored by this worker, so a page view costs no database write


@app.after_request
def count_usage(resp):
    try:
        if (request.method != "GET" or resp.status_code != 200 or "user_id" not in session or is_demo()
                or request.path not in USAGE_PAGES or request.headers.get("Sec-Fetch-Mode") != "navigate"):
            return resp                                   # only a real page opening, not a background fetch
        day, uid, page = realdata.bd_today().isoformat(), session["user_id"], USAGE_PAGES[request.path]
        key = (uid, day, page)
        if key in _USAGE_SEEN:
            return resp
        if len(_USAGE_SEEN) > 20000:
            _USAGE_SEEN.clear()
        conn = get_db()
        try:
            have = conn.execute("SELECT 1 FROM usage_daily WHERE user_id=? AND day=? AND feature=?", (uid, day, page)).fetchone()
            if not have:
                conn.execute("INSERT INTO usage_daily (user_id,day,feature) VALUES (?,?,?)", (uid, day, page))
                conn.commit()
        finally:
            conn.close()
        _USAGE_SEEN.add(key)
    except Exception:
        _log.debug("usage counting skipped", exc_info=True)   # counting must never break a page
    return resp


def usage_stats(conn, today):
    """Active-user numbers for the admin page. Counts people, never shows who. Demo accounts are left out."""
    def one(q, a=()):
        r = conn.execute(q, a).fetchone()
        return int(list(dict(r).values())[0] or 0)
    d = lambda n: (today - timedelta(days=n)).isoformat()
    since = conn.execute("SELECT MIN(day) AS d FROM usage_daily").fetchone()
    stats = {
        "since": (dict(since).get("d") if since else None),
        "dau": one("SELECT COUNT(DISTINCT user_id) FROM usage_daily WHERE day=? "
                   "AND user_id IN (SELECT id FROM users WHERE role<>'demo')", (today.isoformat(),)),
        "wau": one("SELECT COUNT(DISTINCT user_id) FROM usage_daily WHERE day>? "
                   "AND user_id IN (SELECT id FROM users WHERE role<>'demo')", (d(7),)),
        "mau": one("SELECT COUNT(DISTINCT user_id) FROM usage_daily WHERE day>? "
                   "AND user_id IN (SELECT id FROM users WHERE role<>'demo')", (d(30),)),
        # people who opened the app on 2 or more different days this week: the number that says "they came back"
        "returning7": one("SELECT COUNT(*) FROM (SELECT user_id FROM usage_daily WHERE day>? "
                          "AND user_id IN (SELECT id FROM users WHERE role<>'demo') "
                          "GROUP BY user_id HAVING COUNT(DISTINCT day)>=2) t", (d(7),)),
    }
    days = {r["day"]: r["n"] for r in conn.execute(
        "SELECT day, COUNT(DISTINCT user_id) AS n FROM usage_daily WHERE day>? "
        "AND user_id IN (SELECT id FROM users WHERE role<>'demo') GROUP BY day", (d(14),)).fetchall()}
    stats["series"] = [{"day": d(i), "n": int(days.get(d(i), 0))} for i in range(13, -1, -1)]
    stats["pages"] = [dict(r) for r in conn.execute(
        "SELECT feature, COUNT(DISTINCT user_id) AS users, COUNT(DISTINCT CAST(user_id AS TEXT) || '|' || day) AS visits "
        "FROM usage_daily WHERE day>? AND user_id IN (SELECT id FROM users WHERE role<>'demo') "
        "GROUP BY feature ORDER BY users DESC, visits DESC", (d(30),)).fetchall()]
    return stats


@app.route("/admin")
@login_required
def admin_panel():
    if not is_admin(current_user()):
        abort(404)                                    # do not even reveal that the page exists
    conn = get_db()
    def one(q, a=()):
        r = conn.execute(q, a).fetchone()
        return int(list(dict(r).values())[0] or 0)
    now = datetime.now()
    d7  = (now - timedelta(days=7)).strftime("%Y-%m-%d")
    d30 = (now - timedelta(days=30)).strftime("%Y-%m-%d")
    users = {
        "total": one("SELECT COUNT(*) FROM users WHERE role<>'demo'"),
        "new7": one("SELECT COUNT(*) FROM users WHERE role<>'demo' AND substr(created_at,1,10)>=?", (d7,)),
        "new30": one("SELECT COUNT(*) FROM users WHERE role<>'demo' AND substr(created_at,1,10)>=?", (d30,)),
        "google": one("SELECT COUNT(*) FROM users WHERE role<>'demo' AND google_id IS NOT NULL AND google_id<>''"),
        "with_farm": one("SELECT COUNT(DISTINCT user_id) FROM farms WHERE user_id IN (SELECT id FROM users WHERE role<>'demo')"),
        "push": one("SELECT COUNT(DISTINCT user_id) FROM push_subs"),
    }
    users["password"] = users["total"] - users["google"]
    feats = []
    for label, table, datecol in (("Farms", "farms", "created_at"), ("Income & expenses", "expense_log", "date"),
                                  ("Irrigation logs", "irrigation_log", "date"), ("Growth tracking", "crop_growth", "created_at"),
                                  ("Farm notes", "crop_notes", "created_at"), ("Fertilizer saved", "fertilizer_history", "created_at"),
                                  ("Disease photo scans", "disease_scans", "created_at"), ("Offline-synced entries", "offline_sync", None)):
        feats.append({"label": label,
                      "rows": one(f"SELECT COUNT(*) FROM {table}"),
                      "users": one(f"SELECT COUNT(DISTINCT user_id) FROM {table}"),
                      "last30": one(f"SELECT COUNT(*) FROM {table} WHERE substr({datecol},1,10)>=?", (d30,)) if datecol else None})
    signups = [dict(r) for r in conn.execute(
        "SELECT substr(created_at,1,10) AS day, COUNT(*) AS n FROM users WHERE role<>'demo' AND substr(created_at,1,10)>=? GROUP BY day ORDER BY day",
        ((now - timedelta(days=13)).strftime("%Y-%m-%d"),)).fetchall()]
    crops = [dict(r) for r in conn.execute(
        "SELECT LOWER(crop_type) AS crop, COUNT(*) AS n FROM farms GROUP BY LOWER(crop_type) ORDER BY n DESC LIMIT 8").fetchall()]
    area = one("SELECT COALESCE(CAST(SUM(area) AS INTEGER),0) FROM farms")
    usage = usage_stats(conn, realdata.bd_today())
    from routes.plans import admin_data
    plan_data = admin_data(conn, realdata.bd_today().isoformat())
    conn.close()
    mx = max([s["n"] for s in signups] or [1])
    umx = max([x["n"] for x in usage["series"]] or [1]) or 1
    return render_template("admin.html", users=users, feats=feats, signups=signups, crops=crops, mx=mx, area=area, usage=usage, umx=umx, plan_data=plan_data,
                           push_on=PUSH_ENABLED, mail_on=MAIL_ENABLED,
                           mail_how=("Brevo API (HTTPS)" if (BREVO_API_KEY and MAIL_FROM) else
                                     "SMTP - blocked on Render's free plan, use BREVO_API_KEY + MAIL_FROM" if MAIL_ENABLED else ""),
                           brevo_half=bool(BREVO_API_KEY) != bool(MAIL_FROM) and not (BREVO_API_KEY and MAIL_FROM), gem=bool(os.environ.get("GEMINI_API_KEY")),
                           wx=bool(OPENWEATHER_KEY), when=now.strftime("%d %b %Y %H:%M"))


# ══════════════════════════════════════════════════════════════════
#  DOWNLOADS  (CSV for Excel / PDF report - own data only)
# ══════════════════════════════════════════════════════════════════
import exports

def _export_rows(uid, year=None):
    conn = get_db()
    ph = "%s" if USE_POSTGRES else "?"
    yr = f" AND substr({{c}}.date,1,4)={ph}" if year else ""
    args = (uid, year) if year else (uid,)
    farms = [dict(r) for r in conn.execute(f"SELECT * FROM farms WHERE user_id={ph} ORDER BY farm_name", (uid,)).fetchall()]
    exp = [dict(r) for r in conn.execute(
        f"SELECT e.*, f.farm_name FROM expense_log e JOIN farms f ON e.farm_id=f.id WHERE e.user_id={ph}{yr.format(c='e')} ORDER BY e.date DESC LIMIT 5000", args).fetchall()]
    irr = [dict(r) for r in conn.execute(
        f"SELECT i.*, f.farm_name FROM irrigation_log i JOIN farms f ON i.farm_id=f.id WHERE i.user_id={ph}{yr.format(c='i')} ORDER BY i.date DESC LIMIT 5000", args).fetchall()]
    tot = {r["type"]: float(r["s"] or 0) for r in conn.execute(
        f"SELECT type, SUM(amount) AS s FROM expense_log WHERE user_id={ph} GROUP BY type", (uid,)).fetchall()}
    conn.close()
    return farms, exp, irr, (tot.get("income", 0.0), tot.get("expense", 0.0))

@app.route("/export/<kind>.<fmt>")
@login_required
def export_download(kind, fmt):
    uid = session["user_id"]
    if kind not in ("farms", "expenses", "irrigation", "report") or fmt not in ("csv", "pdf") or (kind == "report") != (fmt == "pdf"):
        abort(404)
    if throttle_blocked("dl:%s" % uid, 20, 600):
        return Response("Too many downloads, please wait a few minutes.", 429)
    throttle_hit("dl:%s" % uid)
    year = request.args.get("year", "")
    year = year if year.isdigit() and len(year) == 4 else None
    farms, exp, irr, totals = _export_rows(uid, year)
    stamp = datetime.now().strftime("%Y-%m-%d")
    if kind == "farms":
        body = exports.make_csv(["Farm", "Crop", "Location", "Area (acre)", "Planting date", "Status"],
                                [[f["farm_name"], f["crop_type"], f["location"], f["area"], f["planting_date"], f["status"]] for f in farms])
    elif kind == "expenses":
        body = exports.make_csv(["Date", "Farm", "Type", "Category", "Amount", "Description"],
                                [[e["date"], e["farm_name"], e["type"], e["category"], e["amount"], e["description"]] for e in exp])
    elif kind == "irrigation":
        body = exports.make_csv(["Date", "Farm", "Method", "Water (litres)", "Duration (min)", "Notes"],
                                [[i["date"], i["farm_name"], i["method"], i["water_liters"], i["duration_min"], i["notes"]] for i in irr])
    else:
        body = exports.make_pdf(current_user()["name"], stamp, farms, exp[:200], irr[:200], totals)
    mime = "application/pdf" if fmt == "pdf" else "text/csv; charset=utf-8"
    resp = Response(body, mimetype=mime)
    resp.headers["Content-Disposition"] = f'attachment; filename="greenfield-{kind}-{year or stamp}.{fmt}"'
    resp.headers["Cache-Control"] = "no-store"
    return resp


# ══════════════════════════════════════════════════════════════════
#  PWA / uptime helpers
# ══════════════════════════════════════════════════════════════════
@app.route("/.well-known/security.txt")
@app.route("/security.txt")
def security_txt():
    """RFC 9116 contact file so researchers know how to report a problem privately."""
    exp = (datetime.now(timezone.utc) + timedelta(days=365)).strftime("%Y-%m-%dT00:00:00Z")
    body = ("Contact: https://github.com/abdurrahmancce/greenfield-smart-farming/security/advisories/new\n"
            f"Expires: {exp}\n"
            "Preferred-Languages: en, bn\n"
            "Policy: https://github.com/abdurrahmancce/greenfield-smart-farming/blob/main/SECURITY.md\n")
    r = Response(body, mimetype="text/plain")
    r.headers["Cache-Control"] = "public, max-age=86400"
    return r

@app.route("/healthz")
def healthz():
    """Tiny, DB-free endpoint for uptime monitors (keeps the free instance awake)."""
    r = Response("ok", mimetype="text/plain")
    r.headers["Cache-Control"] = "no-store"
    return r

@app.route("/favicon.ico")
def favicon():
    r = send_from_directory(app.static_folder, "favicon.ico", mimetype="image/x-icon")
    r.headers["Cache-Control"] = "public, max-age=86400"
    return r


def _logo_data_uri():
    """The small logo as a data: address, so printed reports and saved pages show it with no extra request."""
    try:
        with open(os.path.join(app.static_folder, "img", "logo-mark-128.png"), "rb") as fh:
            return "data:image/png;base64," + base64.b64encode(fh.read()).decode()
    except OSError:
        return ""


app.jinja_env.globals["LOGO_MARK_URI"] = _logo_data_uri()


@app.route("/sw.js")
def service_worker():
    """Served from the site root so the worker controls every page (scope '/')."""
    path = os.path.join(app.static_folder, "sw.js")
    with open(path, encoding="utf-8") as fh:
        r = Response(fh.read(), mimetype="application/javascript")
    r.headers["Cache-Control"] = "no-cache"
    r.headers["Service-Worker-Allowed"] = "/"
    return r

@app.errorhandler(413)
def too_large(e):
    return jsonify({"error": "The photo is too large. Please choose a smaller one."}), 413

@app.errorhandler(Exception)
def api_errors_as_json(e):
    """Make /api/* failures come back as JSON (never an HTML error page)."""
    from werkzeug.exceptions import HTTPException
    if request.path.startswith("/api/"):
        code = e.code if isinstance(e, HTTPException) else 500
        if not isinstance(e, HTTPException):
            print("[api error]", type(e).__name__)
        return jsonify({"error": f"Server error ({code}). Please try again."}), code
    if isinstance(e, HTTPException):
        return e
    raise e

@app.route("/offline")
def offline_page():
    return render_template("offline.html")


# ══════════════════════════════════════════════════════════════════
#  PHOTO-BASED DISEASE ANALYSIS (vision AI)
# ══════════════════════════════════════════════════════════════════
_vision_hits = {}          # user_id -> [timestamps]; simple per-user rate limit
VISION_LIMIT, VISION_WINDOW = 12, 3600

@app.route("/api/disease-image", methods=["POST"])
@login_required
def api_disease_image():
    if is_demo():
        return demo_block_json()
    uid = session["user_id"]
    now = time.time()
    hits = [t for t in _vision_hits.get(uid, []) if now - t < VISION_WINDOW]
    if len(hits) >= VISION_LIMIT:
        return jsonify({"error": "You have reached the hourly photo-analysis limit. Please try again later."}), 429
    files = [f for f in request.files.getlist("image") if f][:3]
    if not files:
        return jsonify({"error": "Please choose or take a photo first."}), 400
    qconn = get_db()
    try:
        plan = plan_info(qconn, uid, is_admin(current_user()))
    finally:
        qconn.close()
    if plan["scans_left"] <= 0:
        bn = session.get("lang") == "bn"
        lim = plan["limits"]["scans_per_day"]
        msg = ("আজকের %d টি AI ছবি-পরীক্ষা শেষ (%s প্ল্যান)। বাংলাদেশ সময় মধ্যরাতে আবার পাবেন। নিচের লক্ষণ-পরীক্ষা বিনামূল্যে চলবে। বেশি দরকার হলে Plans পাতা দেখুন।"
               % (lim, "Pro" if plan["crop_pro"] else "Free")) if bn else \
              ("You have used all %d AI photo checks for today (%s plan). It resets at midnight, Bangladesh time. The symptom checker below is still free. See the Plans page if you need more."
               % (lim, "Pro" if plan["crop_pro"] else "Free"))
        return jsonify({"error": msg, "limit_reached": True}), 429
    data = [f.read(vision.MAX_BYTES + 1) for f in files]
    photo_key = hashlib.sha256("".join(sorted(hashlib.sha256(d).hexdigest() for d in data)).encode()).hexdigest()
    crop = (request.form.get("crop_type") or "")[:40]
    notes = (request.form.get("notes") or "")[:600]
    lang = "bn" if session.get("lang") == "bn" else "en"
    if not vision.provider():
        return jsonify({"error": "Photo analysis is not enabled on this server yet (AI key missing).",
                        "not_configured": True}), 503
    try:
        hits.append(now); _vision_hits[uid] = hits
        result = vision.analyze(data, crop, notes, lang)
    except vision.VisionError as e:
        return jsonify({"error": str(e)}), 422
    except Exception as e:
        print("[vision]", type(e).__name__)
        return jsonify({"error": "Something went wrong while analysing the photo."}), 500
    result["scan_id"] = _save_scan(uid, result, crop, request.form.get("farm_id"),
                                   request.form.get("thumb", ""), lang, photo_key)
    qconn = get_db()
    try:
        quota_add(qconn, uid, "scan", plan["today"])          # only a photo that was really analysed uses up the day's allowance
    finally:
        qconn.close()
    return jsonify(result)


def _save_scan(uid, result, crop, farm_id, thumb, lang, photo_key=""):
    """Keep every successful analysis (small thumbnail only, never the full photo). Never fails the request."""
    try:
        conn = get_db()
        fid = 0
        try:
            fid = int(farm_id or 0)
        except ValueError:
            fid = 0
        if fid and not conn.execute("SELECT id FROM farms WHERE id=? AND user_id=?", (fid, uid)).fetchone():
            fid = 0
        if not (isinstance(thumb, str) and thumb.startswith("data:image/jpeg;base64,") and len(thumb) < 90000):
            thumb = ""
        # Same photo analysed again -> the newest result replaces the older one (keeps its farm link).
        old = conn.execute(
            "SELECT id, farm_id FROM disease_scans WHERE user_id=? AND ((?<>'' AND photo_key=?) OR (photo_key='' AND ?<>'' AND thumb=?))",
            (uid, photo_key, photo_key, thumb, thumb)).fetchall()
        if old:
            if not fid:
                fid = next((o["farm_id"] for o in old if o["farm_id"]), 0)
            for o in old:
                conn.execute("DELETE FROM disease_scans WHERE id=? AND user_id=?", (o["id"], uid))
        row = conn.execute(
            """INSERT INTO disease_scans (user_id,farm_id,crop,diagnosis,health_status,confidence,severity,result_json,thumb,lang,photo_key)
               VALUES (?,?,?,?,?,?,?,?,?,?,?) RETURNING id""",
            (uid, fid, crop, result.get("primary_diagnosis", ""), result.get("health_status", ""),
             int(result.get("confidence", 0)), result.get("severity", ""), json.dumps(result, ensure_ascii=False),
             thumb, lang, photo_key)).fetchone()
        conn.commit()
        sid = row[0] if row else None
        conn.close()
        return sid
    except Exception as e:
        print("[save_scan]", type(e).__name__)
        return None


@app.route("/api/disease-history")
@login_required
def api_disease_history():
    conn = get_db()
    uid = session["user_id"]
    # Tidy older duplicates (same photo scanned several times, keep the newest). Done once per sign-in, and it reads only a short
    # fingerprint of each picture (length + two small pieces), never the pictures themselves - they are big and cost download allowance.
    if not session.get("hist_tidied"):
        seen = {}
        for r in conn.execute("SELECT id, photo_key, LENGTH(thumb) AS n, SUBSTR(thumb, 2000, 60) AS mid, "
                              "CASE WHEN LENGTH(thumb) > 60 THEN SUBSTR(thumb, LENGTH(thumb) - 59) ELSE thumb END AS tail "
                              "FROM disease_scans WHERE user_id=? ORDER BY id DESC", (uid,)).fetchall():
            key = r["photo_key"] or ("%s|%s|%s" % (r["n"], r["mid"], r["tail"]) if r["n"] else "")
            if not key:
                continue
            if key in seen:
                conn.execute("DELETE FROM disease_scans WHERE id=? AND user_id=?", (r["id"], uid))
            else:
                seen[key] = r["id"]
        conn.commit()
        session["hist_tidied"] = True
    rows = conn.execute(
        """SELECT d.id, d.crop, d.diagnosis, d.health_status, d.confidence, d.severity, LENGTH(d.thumb) AS tlen, d.created_at,
                  d.farm_id, f.farm_name
           FROM disease_scans d LEFT JOIN farms f ON f.id=d.farm_id
           WHERE d.user_id=? ORDER BY d.id DESC LIMIT 30""", (uid,)).fetchall()
    conn.close()
    out = []
    for r in rows:
        d = {k: r[k] for k in ("id", "crop", "diagnosis", "health_status", "confidence", "severity", "created_at", "farm_id", "farm_name")}
        # The small picture is fetched separately, so the browser can keep it instead of downloading it on every visit.
        d["thumb_url"] = url_for("api_disease_thumb", sid=r["id"], v=r["tlen"]) if r["tlen"] else ""
        out.append(d)
    return jsonify(out)


@app.route("/api/disease-history/<int:sid>/thumb")
@login_required
def api_disease_thumb(sid):
    conn = get_db()
    r = conn.execute("SELECT thumb FROM disease_scans WHERE id=? AND user_id=?", (sid, session["user_id"])).fetchone()
    conn.close()
    t = (r["thumb"] if r else "") or ""
    prefix = "data:image/jpeg;base64,"
    if not t.startswith(prefix):
        return ("", 404)
    try:
        raw = base64.b64decode(t[len(prefix):], validate=True)
    except Exception:
        return ("", 404)
    tag = '"%s"' % hashlib.md5(raw, usedforsecurity=False).hexdigest()
    if request.headers.get("If-None-Match") == tag:
        resp = Response(status=304)
    else:
        resp = Response(raw, mimetype="image/jpeg")
    resp.headers["ETag"] = tag
    resp.headers["Cache-Control"] = "private, max-age=86400"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


def _own_scan(conn, sid):
    return conn.execute("SELECT * FROM disease_scans WHERE id=? AND user_id=?", (sid, session["user_id"])).fetchone()


@app.route("/api/disease-history/<int:sid>")
@login_required
def api_disease_scan(sid):
    conn = get_db(); r = _own_scan(conn, sid); conn.close()
    if not r:
        return jsonify({"error": "Not found"}), 404
    data = json.loads(r["result_json"])
    data.update({"scan_id": r["id"], "farm_id": r["farm_id"], "created_at": r["created_at"], "crop": r["crop"]})
    return jsonify(data)


@app.route("/api/disease-history/<int:sid>/delete", methods=["POST"])
@login_required
def api_disease_scan_delete(sid):
    conn = get_db()
    conn.execute("DELETE FROM disease_scans WHERE id=? AND user_id=?", (sid, session["user_id"]))
    conn.commit(); conn.close()
    return jsonify({"ok": True})


def _scan_text(r, data):
    """Plain-text summary of a scan, in the language it was analysed in."""
    bn = r["lang"] == "bn"
    L = (lambda en, bn_: bn_ if bn else en)
    t = data.get("treatment", {})
    lines = []
    if data.get("summary"):
        lines.append(data["summary"])
    lines.append(L("AI certainty: ", "AI-এর নিশ্চয়তা: ") + _certainty_label(data.get('confidence', 0), bn)
                 + (L(" · Severity: ", " · তীব্রতা: ") + data["severity"] if data.get("severity") not in (None, "", "None") else ""))
    for label, key in ((L("Do first", "প্রথমে করণীয়"), "immediate_steps"),
                       (L("Organic options", "জৈব উপায়"), "organic_options"),
                       (L("Chemical options", "রাসায়নিক উপায়"), "chemical_options")):
        items = t.get(key) or []
        if items:
            lines.append(label + ": " + "; ".join(items))
    if data.get("prevention"):
        lines.append(L("Prevention", "প্রতিরোধ") + ": " + "; ".join(data["prevention"]))
    lines.append(L("(From AI photo diagnosis, ", "(AI ছবি-নির্ণয় থেকে, ") + (r["created_at"] or "")[:10] + ")")
    return "\n".join(lines)


def _certainty_label(c, bn=False):
    """Level only: a model's own percentage looks precise but is not."""
    c = int(c or 0)
    en, b = ("High", "উচ্চ") if c >= 70 else ("Medium", "মাঝারি") if c >= 55 else ("Low", "কম")
    return b if bn else en


def _scan_title(r):
    bn = r["lang"] == "bn"
    name = r["diagnosis"] or ("সুস্থ গাছ" if bn else "Healthy plant" if r["health_status"] == "healthy" else "Plant check")
    if r["health_status"] == "healthy" and not r["diagnosis"]:
        name = "সুস্থ গাছ" if bn else "Healthy plant"
    return (("রোগ নির্ণয়: " if bn else "Diagnosis: ") + name)[:120]


@app.route("/api/disease-history/<int:sid>/to-note", methods=["POST"])
@login_required
def api_scan_to_note(sid):
    uid = session["user_id"]
    body = request.get_json(silent=True) or {}
    conn = get_db(); r = _own_scan(conn, sid)
    if not r:
        conn.close(); return jsonify({"error": "Not found"}), 404
    try:
        fid = int(body.get("farm_id") or r["farm_id"] or 0)
    except ValueError:
        fid = 0
    if not fid or not conn.execute("SELECT id FROM farms WHERE id=? AND user_id=?", (fid, uid)).fetchone():
        conn.close(); return jsonify({"error": "Please choose a farm first.", "need_farm": True}), 400
    data = json.loads(r["result_json"])
    cat = "Nutrition" if r["health_status"] == "nutrient_deficiency" else "Pest Control"
    conn.execute("INSERT INTO crop_notes (farm_id,user_id,title,note,category) VALUES (?,?,?,?,?)",
                 (fid, uid, _scan_title(r), _scan_text(r, data), cat))
    conn.execute("UPDATE disease_scans SET farm_id=? WHERE id=? AND user_id=?", (fid, sid, uid))
    conn.commit(); conn.close()
    return jsonify({"ok": True})


@app.route("/api/disease-history/<int:sid>/to-growth", methods=["POST"])
@login_required
def api_scan_to_growth(sid):
    uid = session["user_id"]
    body = request.get_json(silent=True) or {}
    conn = get_db(); r = _own_scan(conn, sid)
    if not r:
        conn.close(); return jsonify({"error": "Not found"}), 404
    try:
        fid = int(body.get("farm_id") or r["farm_id"] or 0)
    except ValueError:
        fid = 0
    if not fid or not conn.execute("SELECT id FROM farms WHERE id=? AND user_id=?", (fid, uid)).fetchone():
        conn.close(); return jsonify({"error": "Please choose a farm first.", "need_farm": True}), 400
    g = conn.execute("SELECT id, notes FROM crop_growth WHERE farm_id=? AND user_id=? ORDER BY id DESC LIMIT 1",
                     (fid, uid)).fetchone()
    if not g:
        conn.close()
        return jsonify({"error": "This farm has no growth record yet. Add one in Growth Tracker first, or use Farm Notes.",
                        "no_growth": True}), 400
    line = f"[{(r['created_at'] or '')[:10]}] {_scan_title(r)} ({_certainty_label(r['confidence'], r['lang'] == 'bn')})"
    new_notes = ((g["notes"] or "").rstrip() + "\n" + line).strip()[:2000]
    conn.execute("UPDATE crop_growth SET notes=? WHERE id=? AND user_id=?", (new_notes, g["id"], uid))
    conn.execute("UPDATE disease_scans SET farm_id=? WHERE id=? AND user_id=?", (fid, sid, uid))
    conn.commit(); conn.close()
    return jsonify({"ok": True})



# ══════════════════════════════════════════════════════════════════
#  TODAY'S TASKS  (rule-based: crop age + last irrigation + 24 h forecast)
# ══════════════════════════════════════════════════════════════════
def poultry_tasks(uid, lang="en", kinds=None):
    """Dashboard nudges from the poultry page: vaccines/treatments the farmer planned, and a missing record for today.
    Never fails the dashboard."""
    try:
        import poultry_calc as pc
        bn = lang == "bn"
        today = realdata.bd_today()
        conn = get_db()
        try:
            hs = conn.execute("SELECT h.*, b.name AS batch_name, b.kind AS unit_kind FROM poultry_health h JOIN poultry_batches b ON b.id=h.batch_id "
                              "WHERE h.user_id=? AND b.status='open'", (uid,)).fetchall()
            batches = conn.execute("SELECT id, name, start_date, kind FROM poultry_batches WHERE user_id=? AND status='open'", (uid,)).fetchall()
            if kinds:
                hs = [h for h in hs if h["unit_kind"] in kinds]
                batches = [b for b in batches if b["kind"] in kinds]
            logged = {r["batch_id"] for r in conn.execute(
                "SELECT DISTINCT batch_id FROM poultry_logs WHERE user_id=? AND log_date=?", (uid, today.isoformat())).fetchall()}
        finally:
            conn.close()
        out = []
        for h, st, d in pc.reminders(hs, today):
            when = ((f"{-d} দিন দেরি" if bn else f"overdue by {-d} day(s)") if st == "overdue"
                    else ("আজ" if bn else "due today") if st == "today" else (f"{d} দিন পরে" if bn else f"due in {d} day(s)"))
            out.append({"id": f"p{h['batch_id']}:due{h['id']}", "kind": "poultry_due", "icon": "💉", "priority": 0 if d <= 0 else 1,
                        "title": ("মুরগি/হাঁস: " if bn else "Poultry: ") + f"{h['name']}",
                        "detail": (f"{when}। তারিখটা আপনারই লেখা। পশুচিকিৎসকের পরামর্শ ও লেবেল মেনে চলুন।" if bn
                                   else f"{when}. This is the date you entered. Follow your vet's advice and the label."),
                        "farm_id": 0, "farm": h["batch_name"], "link": f"/poultry/{h['batch_id']}?tab=health"})
        for b in batches:
            if b["id"] not in logged and (pc._d(b["start_date"]) or today) <= today:
                out.append({"id": f"p{b['id']}:log", "kind": "poultry_log", "icon": "🐔", "priority": 2,
                            "title": "আজকের হাঁস-মুরগির হিসাব লিখুন" if bn else "Write today's poultry record",
                            "detail": "মৃত্যু, খাবার ও ডিম আজ এখনো লেখা হয়নি।" if bn else "Deaths, feed and eggs are not recorded for today yet.",
                            "farm_id": 0, "farm": b["name"], "link": f"/poultry/{b['id']}?tab=daily"})
        return out
    except Exception:
        _log.warning("poultry tasks skipped", exc_info=True)
        return []


def tasks_for_user(uid, lang="en", scope=None):
    """scope None = everything (alerts, reminders); 'crop' = crop-farm tasks only; or a poultry/livestock section key."""
    if scope and farm_sections.module_of(scope) != "crop":
        ks = farm_sections.kinds_of(scope)
        t = poultry_tasks(uid, lang, ks) if farm_sections.module_of(scope) == "poultry" else livestock_tasks(uid, lang, ks)
        return farm_tasks.sort_tasks(t), False, 0
    from concurrent.futures import ThreadPoolExecutor
    import requests as _rq
    conn = get_db()
    farms = [dict(r) for r in conn.execute(
        "SELECT id, farm_name, crop_type, location, planting_date, status FROM farms WHERE user_id=? ORDER BY farm_name LIMIT 12",
        (uid,)).fetchall()]
    info, soil = {}, {}
    for f in farms:
        g = conn.execute("SELECT expected_days, growth_stage FROM crop_growth WHERE farm_id=? AND user_id=? ORDER BY id DESC LIMIT 1",
                         (f["id"], uid)).fetchone()
        i = conn.execute("SELECT date FROM irrigation_log WHERE farm_id=? AND user_id=? ORDER BY date DESC LIMIT 1",
                         (f["id"], uid)).fetchone()
        sc = conn.execute("""SELECT diagnosis, health_status, severity, created_at FROM disease_scans
                             WHERE farm_id=? AND user_id=? ORDER BY id DESC LIMIT 1""", (f["id"], uid)).fetchone()
        sr = conn.execute("SELECT moisture, created_at FROM sensor_readings WHERE farm_id=? AND user_id=? ORDER BY id DESC LIMIT 1",
                          (f["id"], uid)).fetchone()
        soil[f["id"]] = {"moisture": float(sr["moisture"]), "age_hours": _age_hours(sr["created_at"])} if sr else None
        info[f["id"]] = (dict(g) if g else None, i["date"] if i else None, dict(sc) if sc else None)
    conn.close()
    active = [f for f in farms if (f.get("status") or "").lower() not in ("harvested", "inactive", "closed")]
    cities = sorted({(f["location"] or "").strip() for f in active if f.get("location")})
    wx = {}
    if OPENWEATHER_KEY and cities:
        with ThreadPoolExecutor(max_workers=4) as ex:
            res = list(ex.map(lambda c: farm_tasks.fetch_forecast(c, OPENWEATHER_KEY, _rq), cities[:6]))
        wx = dict(zip(cities[:6], res))
    tasks = []
    for f in active:
        g, li, sc = info[f["id"]]
        tasks += farm_tasks.build_tasks(f, g, li, sc, wx.get((f["location"] or "").strip()), lang=lang, soil=soil.get(f["id"]))
    if scope != "crop":
        tasks += poultry_tasks(uid, lang)
        tasks += livestock_tasks(uid, lang)
    return farm_tasks.sort_tasks(tasks), bool(wx and any(wx.values())), len(active)

@app.route("/api/today-tasks")
@login_required
def api_today_tasks():
    tasks, has_weather, n_farms = tasks_for_user(session["user_id"], session.get("lang", "en"), section_state()[1])
    return jsonify({"tasks": tasks, "weather": has_weather, "farms": n_farms,
                    "alerts": farm_tasks.weather_alerts(tasks),
                    "date": datetime.now().strftime("%Y-%m-%d")})


# ══════════════════════════════════════════════════════════════════
#  DOWNLOAD MY DATA  (own data only, JSON)
# ══════════════════════════════════════════════════════════════════
@app.route("/account/export")
@login_required
def export_my_data():
    uid = session["user_id"]
    conn = get_db()
    def rows(sql):
        return [dict(r) for r in conn.execute(sql, (uid,)).fetchall()]
    data = {
        "exported_at": datetime.now().isoformat(timespec="seconds"),
        "profile": rows("SELECT id, name, email, account_id, created_at FROM users WHERE id=?"),
        "farms": rows("SELECT * FROM farms WHERE user_id=?"),
        "farm_notes": rows("SELECT * FROM crop_notes WHERE user_id=?"),
        "growth": rows("SELECT * FROM crop_growth WHERE user_id=?"),
        "irrigation": rows("SELECT * FROM irrigation_log WHERE user_id=?"),
        "expenses": rows("SELECT * FROM expense_log WHERE user_id=?"),
        "fertilizer_history": rows("SELECT * FROM fertilizer_history WHERE user_id=?"),
        "disease_scans": rows("SELECT id, farm_id, crop, diagnosis, health_status, confidence, severity, created_at FROM disease_scans WHERE user_id=?"),
        "sensor_devices": rows("SELECT id, farm_id, name, created_at, last_seen FROM sensor_devices WHERE user_id=?"),   # never the token
        "sensor_readings": rows("SELECT id, device_id, farm_id, moisture, temp, source, created_at FROM sensor_readings WHERE user_id=? ORDER BY id DESC LIMIT 5000"),
        "forecast_inputs": rows("SELECT farm_id, yield_per_acre, price_per_kg, remaining_cost FROM forecast_inputs WHERE user_id=?"),
        "poultry_batches": rows("SELECT * FROM poultry_batches WHERE user_id=?"),
        "poultry_daily_logs": rows("SELECT * FROM poultry_logs WHERE user_id=?"),
        "poultry_costs_and_sales": rows("SELECT * FROM poultry_money WHERE user_id=?"),
        "poultry_health": rows("SELECT * FROM poultry_health WHERE user_id=?"),
        "poultry_weights": rows("SELECT * FROM poultry_weights WHERE user_id=?"),
        "livestock_groups": rows("SELECT * FROM livestock_groups WHERE user_id=?"),
        "livestock_daily_logs": rows("SELECT * FROM livestock_logs WHERE user_id=?"),
        "livestock_costs_and_sales": rows("SELECT * FROM livestock_money WHERE user_id=?"),
        "livestock_health": rows("SELECT * FROM livestock_health WHERE user_id=?"),
        "livestock_weights": rows("SELECT * FROM livestock_weights WHERE user_id=?"),
        "plan_requests": rows("SELECT id, note, status, section, created_at FROM plan_requests WHERE user_id=?"),
        "section_plans": rows("SELECT section, plan_until FROM section_plans WHERE user_id=?"),
        "notifications": rows("SELECT kind, detail, is_read, created_at FROM notifications WHERE user_id=?"),
        "new_tags_seen": rows("SELECT screen, seen_n FROM new_seen WHERE user_id=?"),
        "feature_usage": rows("SELECT day, section, feature, seconds, views FROM feature_usage WHERE user_id=?"),
        "organisations_you_share_with": rows("SELECT a.org_name AS organisation, l.created_at AS since FROM org_links l JOIN org_accounts a ON a.id=l.org_id WHERE l.farmer_id=?"),
        "saved_plans": rows("SELECT name, crop, query, area, revenue, cost, profit_low, profit_typ, profit_high, created_at FROM saved_plans WHERE user_id=?"),
        "pro_requests": rows("SELECT note, status, pay_method, pay_amount, created_at FROM plan_requests WHERE user_id=?"),
    }
    conn.close()
    r = Response(json.dumps(data, ensure_ascii=False, indent=2, default=str), mimetype="application/json")
    r.headers["Content-Disposition"] = f'attachment; filename="greenfield-my-data-{datetime.now():%Y%m%d}.json"'
    r.headers["Cache-Control"] = "no-store"
    return r


# ══════════════════════════════════════════════════════════════════
#  PUSH ALERTS  (Web Push - needs VAPID keys in the environment; otherwise the feature stays hidden)
# ══════════════════════════════════════════════════════════════════
VAPID_PUBLIC_KEY  = os.environ.get("VAPID_PUBLIC_KEY", "")
VAPID_PRIVATE_KEY = os.environ.get("VAPID_PRIVATE_KEY", "")
VAPID_SUBJECT     = os.environ.get("VAPID_SUBJECT", "mailto:admin@example.com")
CRON_TOKEN        = os.environ.get("CRON_TOKEN", "")
PUSH_ENABLED      = bool(VAPID_PUBLIC_KEY and VAPID_PRIVATE_KEY)
PUSH_KINDS        = {"rain_alert", "heat_alert", "cold_alert", "fungal", "harvest_now", "harvest_soon", "irrigate", "skip_irrigation", "soil_dry"}
# Alerts that would repeat every day are sent once per this many days (default: once a day).
PUSH_REPEAT_DAYS  = {"harvest_soon": 3, "harvest_now": 2, "irrigate": 2, "skip_irrigation": 1, "soil_dry": 1, "cold_alert": 1}

@app.route("/api/push/key")
@login_required
def api_push_key():
    if not PUSH_ENABLED:
        return jsonify({"enabled": False}), 200
    return jsonify({"enabled": True, "key": VAPID_PUBLIC_KEY})

_PUSH_HOSTS = ("fcm.googleapis.com", "updates.push.services.mozilla.com", "push.services.mozilla.com",
               "notify.windows.com", "push.apple.com", "web.push.apple.com")
def push_endpoint_ok(ep):
    """Only the real browser push services may be called by the server (blocks SSRF / internal hosts)."""
    try:
        u = urlparse(ep)
        host = (u.hostname or "").lower()
        if u.scheme != "https" or u.username or u.password or u.port not in (None, 443) or len(ep) > 1000:
            return False
        return any(host == h or host.endswith("." + h) for h in _PUSH_HOSTS)
    except Exception:
        return False

@app.route("/api/push/subscribe", methods=["POST"])
@login_required
def api_push_subscribe():
    if is_demo():
        return demo_block_json()
    if not PUSH_ENABLED:
        return jsonify({"error": "Alerts are not configured on this server."}), 503
    b = request.get_json(silent=True) or {}
    ep, keys = (b.get("endpoint") or ""), (b.get("keys") or {})
    if (not isinstance(ep, str) or not isinstance(keys, dict) or not push_endpoint_ok(ep)
            or not isinstance(keys.get("p256dh"), str) or not isinstance(keys.get("auth"), str)
            or not keys.get("p256dh") or not keys.get("auth")):
        return jsonify({"error": "Invalid subscription."}), 400
    uid = session["user_id"]
    conn = get_db()
    conn.execute("DELETE FROM push_subs WHERE endpoint=?", (ep,))
    # at most 5 devices per user: forget the oldest ones
    old = conn.execute("SELECT id FROM push_subs WHERE user_id=? ORDER BY id DESC", (uid,)).fetchall()
    for r in old[4:]:
        conn.execute("DELETE FROM push_subs WHERE id=?", (r["id"],))
    conn.execute("INSERT INTO push_subs (user_id,endpoint,p256dh,auth,lang) VALUES (?,?,?,?,?)",
                 (uid, ep, keys["p256dh"][:200], keys["auth"][:100], session.get("lang", "en")))
    conn.commit(); conn.close()
    return jsonify({"ok": True})

@app.route("/api/push/unsubscribe", methods=["POST"])
@login_required
def api_push_unsubscribe():
    ep = (request.get_json(silent=True) or {}).get("endpoint", "")
    conn = get_db()
    conn.execute("DELETE FROM push_subs WHERE endpoint=? AND user_id=?", (ep, session["user_id"]))
    conn.commit(); conn.close()
    return jsonify({"ok": True})

_last_test_push = {}

@app.route("/api/push/test", methods=["POST"])
@login_required
def api_push_test():
    if is_demo():
        return demo_block_json()
    """Send a test notification to the signed-in user's own devices (once per 20 s)."""
    if not PUSH_ENABLED:
        return jsonify({"error": "Alerts are not configured on this server."}), 503
    uid = session["user_id"]
    now = time.time()
    if now - _last_test_push.get(uid, 0) < 20:
        return jsonify({"error": "Please wait a few seconds."}), 429
    _last_test_push[uid] = now
    conn = get_db()
    subs = [dict(r) for r in conn.execute("SELECT * FROM push_subs WHERE user_id=?", (uid,)).fetchall()]
    sent = gone = failed = 0
    bn = session.get("lang") == "bn"
    payload = {"title": "🌱 GreenField", "tag": "gf-test", "url": "/dashboard",
               "body": "অ্যালার্ট ঠিকমতো কাজ করছে ✓" if bn else "Test alert — your alerts are working ✓"}
    for sub in subs:
        r = send_push(sub, payload)
        if r == "ok": sent += 1
        elif r == "gone":
            gone += 1
            conn.execute("DELETE FROM push_subs WHERE id=?", (sub["id"],)); conn.commit()
        else: failed += 1
    conn.close()
    return jsonify({"sent": sent, "expired": gone, "failed": failed, "devices": len(subs)})

def send_push(sub, payload):
    """Send one notification. Returns 'ok', 'gone' (subscription expired) or 'error'."""
    try:
        from pywebpush import webpush, WebPushException
    except Exception:
        return "error"
    if not push_endpoint_ok(sub["endpoint"]):
        return "gone"                              # not a real browser push service: drop it
    try:
        webpush(subscription_info={"endpoint": sub["endpoint"], "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]}},
                data=json.dumps(payload, ensure_ascii=False), vapid_private_key=VAPID_PRIVATE_KEY,
                vapid_claims={"sub": VAPID_SUBJECT}, ttl=6 * 3600, timeout=10)
        return "ok"
    except WebPushException as e:
        code = getattr(getattr(e, "response", None), "status_code", None)
        return "gone" if code in (404, 410) else "error"
    except Exception:
        return "error"

@app.route("/api/cron/alerts", methods=["POST"])
def api_cron_alerts():
    """Called every few hours by the GitHub Actions 'alerts' workflow. Protected by CRON_TOKEN."""
    tok = request.headers.get("X-Cron-Token", "")
    if not CRON_TOKEN or not PUSH_ENABLED or not hmac.compare_digest(tok.encode("utf-8"), CRON_TOKEN.encode("utf-8")):
        return jsonify({"error": "forbidden"}), 403
    day = datetime.now().strftime("%Y-%m-%d")
    conn = get_db()
    subs = [dict(r) for r in conn.execute("SELECT * FROM push_subs").fetchall()]
    conn.close()
    sent = gone = 0
    by_user = {}
    for s in subs:
        by_user.setdefault(s["user_id"], []).append(s)
    for uid, usubs in by_user.items():
        lang = usubs[0].get("lang") or "en"
        try:
            tasks, _, _ = tasks_for_user(uid, lang)
        except Exception as e:
            print("[alerts] tasks failed", uid, repr(e)); continue
        conn = get_db()
        for t in tasks:
            if t["kind"] not in PUSH_KINDS:
                continue
            since = (datetime.now() - timedelta(days=PUSH_REPEAT_DAYS.get(t["kind"], 1) - 1)).strftime("%Y-%m-%d")
            if conn.execute("SELECT id FROM push_log WHERE user_id=? AND task_id=? AND day>=?", (uid, t["id"], since)).fetchone():
                continue
            conn.execute("INSERT INTO push_log (user_id,task_id,day) VALUES (?,?,?)", (uid, t["id"], day))
            conn.commit()
            payload = {"title": f'{t["icon"]} {t["title"]} — {t["farm"]}', "body": t["detail"][:180],
                       "url": t["link"] or "/dashboard", "tag": t["id"]}
            for s in usubs:
                r = send_push(s, payload)
                if r == "ok": sent += 1
                elif r == "gone":
                    gone += 1
                    conn.execute("DELETE FROM push_subs WHERE id=?", (s["id"],)); conn.commit()
        conn.execute("DELETE FROM push_log WHERE day<?", ((datetime.now() - timedelta(days=3)).strftime("%Y-%m-%d"),))
        conn.commit(); conn.close()
    return jsonify({"users": len(by_user), "sent": sent, "expired": gone})


# ══════════════════════════════════════════════════════════════════
#  SOIL SENSORS  (a device sends readings with its own secret token; the owner sees them here)
#  No hardware is required: readings can also be typed in by hand or sent by tools/sensor_simulator.py
# ══════════════════════════════════════════════════════════════════

@app.template_global()
def tr(en, bn):
    """Pick the English or Bangla text for the current language (used by the newer pages)."""
    return bn if session.get("lang") == "bn" else en

@app.template_filter("money")
def money_filter(v):
    try:
        return "৳{:,.0f}".format(float(v))
    except (TypeError, ValueError):
        return "—"

def _utcnow_str():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

def _age_hours(created_at):
    """Hours since a reading (stored as naive UTC text); a huge number if it cannot be read."""
    try:
        t = datetime.strptime(str(created_at)[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return 9999.0
    return max(0.0, (datetime.now(timezone.utc) - t).total_seconds() / 3600)

def _bd_label(created_at):
    """UTC text -> 'MM-DD HH:MM' in Bangladesh time (UTC+6, no daylight saving)."""
    try:
        t = datetime.strptime(str(created_at)[:19], "%Y-%m-%d %H:%M:%S") + timedelta(hours=6)
        return t.strftime("%m-%d %H:%M")
    except ValueError:
        return ""


# ── Blueprints (route groups split out of this file) ─────────────
# Imported here, after every shared helper above is defined; each module does `from app import ...`.
import sys as _sys
_sys.modules.setdefault("app", _sys.modules[__name__])      # also correct when started as `python app.py`
from routes.sensors import bp as _sensors_bp   # noqa: E402
from routes.forecast import bp as _forecast_bp   # noqa: E402
app.register_blueprint(_sensors_bp)
app.register_blueprint(_forecast_bp)
from routes.growth import bp as _growth_bp          # noqa: E402
from routes.irrigation import bp as _irrigation_bp  # noqa: E402
app.register_blueprint(_growth_bp)
app.register_blueprint(_irrigation_bp)
from routes.poultry import bp as _poultry_bp      # noqa: E402
from routes.poultry import save_log as _pl_log, save_money as _pl_money, save_health as _pl_health, save_weight as _pl_weight  # noqa: E402
app.register_blueprint(_poultry_bp)
from routes.livestock import bp as _livestock_bp      # noqa: E402
from routes.livestock import save_log as _lv_log, save_money as _lv_money, save_health as _lv_health, save_weight as _lv_weight  # noqa: E402
app.register_blueprint(_livestock_bp)
from routes.plans import bp as _plans_bp      # noqa: E402
app.register_blueprint(_plans_bp)
from routes.statement import bp as _statement_bp      # noqa: E402
app.register_blueprint(_statement_bp)
from routes.newpills import bp as _newpills_bp      # noqa: E402
app.register_blueprint(_newpills_bp)
from routes.legal import bp as _legal_bp
app.register_blueprint(_legal_bp)
from routes.farmsections import bp as _farmsections_bp      # noqa: E402
app.register_blueprint(_farmsections_bp)
from routes.sectiondash import bp as _sectiondash_bp  # noqa: E402
app.register_blueprint(_sectiondash_bp)
from routes.org import bp as _org_bp
from routes.usagestats import bp as _usagestats_bp  # noqa: E402
app.register_blueprint(_usagestats_bp)
app.register_blueprint(_org_bp)
# Poultry entries written with no network are replayed through the very same savers (same rules, same duplicate guard).
OFFLINE_SAVERS.update({"poultry_log": _pl_log, "poultry_money": _pl_money, "poultry_health": _pl_health, "poultry_weight": _pl_weight})
OFFLINE_SAVERS.update({"livestock_log": _lv_log, "livestock_money": _lv_money, "livestock_health": _lv_health, "livestock_weight": _lv_weight})


# ── Entry ─────────────────────────────────────────────────────────
# Always init DB (works for both gunicorn and dev server)
init_db()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    debug = os.environ.get("FLASK_ENV", "development") != "production"
    print(f"🌱  GreenField → http://127.0.0.1:{port}")
    app.run(debug=debug, host="0.0.0.0", port=port)
