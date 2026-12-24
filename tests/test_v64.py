"""v64: start-up must never hang on a busy database (the v62+v63 deploy timed out on ALTER TABLE ... ADD COLUMN)."""
import psycopg2
import pytest

import changelog as C
from conftest import A


class _Cur:
    def __init__(self, rows): self._rows = rows
    def fetchall(self): return self._rows


class _FakeConn:
    """Records every statement. Pretends every column in `have` already exists."""
    def __init__(self, have): self.have, self.sql = have, []
    def execute(self, q, params=()):
        self.sql.append(" ".join(q.split()))
        if "information_schema.columns" in q:
            return _Cur([{"table_name": t, "column_name": c} for t, c in self.have])
        return _Cur([])
    def commit(self): pass
    def rollback(self): pass


def _all_columns():
    import re
    src = open(A.__file__, encoding="utf-8").read()
    block = src[src.index("def migrate_db"):src.index("_ACCOUNT_ALPHABET")]
    return set(re.findall(r'\("(\w+)",\s*"(\w+)",', block))


def test_existing_columns_are_never_altered_on_postgres(monkeypatch):
    monkeypatch.setattr(A, "USE_POSTGRES", True)
    cols = _all_columns()
    assert len(cols) > 20
    cn = _FakeConn(cols)
    A.migrate_db(cn)
    assert [q for q in cn.sql if q.startswith("ALTER TABLE")] == []


def test_a_missing_column_is_still_added_on_postgres(monkeypatch):
    monkeypatch.setattr(A, "USE_POSTGRES", True)
    cols = _all_columns() - {("users", "plan")}
    cn = _FakeConn(cols)
    A.migrate_db(cn)
    alters = [q for q in cn.sql if q.startswith("ALTER TABLE")]
    assert len(alters) == 1 and "users ADD COLUMN plan" in alters[0]


def test_connections_give_up_after_fifteen_seconds(monkeypatch):
    seen = {}
    monkeypatch.setattr(psycopg2, "connect", lambda dsn, **kw: seen.update(kw) or object())
    A._pg_connect("postgresql://x")
    assert seen.get("connect_timeout") == 15


def test_rls_only_touches_tables_that_still_need_it_and_gives_up_on_a_locked_one():
    import inspect
    src = inspect.getsource(A.enable_rls)
    assert "NOT c.relrowsecurity" in src and "lock_timeout" in src and "lock_not_available" in src


def test_start_guard_sets_limits_and_ends_stale_transactions(monkeypatch):
    monkeypatch.setattr(A, "USE_POSTGRES", True)
    cn = _FakeConn(set())
    A._pg_start_guard(cn)
    joined = " | ".join(cn.sql)
    assert "SET lock_timeout" in joined and "SET statement_timeout" in joined
    assert "pg_terminate_backend" in joined and "usename = current_user" in joined and "idle in transaction" in joined
    cn.sql.clear(); A._pg_start_guard_end(cn)
    assert any("RESET lock_timeout" in q for q in cn.sql)


def test_start_guard_does_nothing_on_sqlite(monkeypatch):
    monkeypatch.setattr(A, "USE_POSTGRES", False)
    cn = _FakeConn(set())
    A._pg_start_guard(cn); A._pg_start_guard_end(cn); A.enable_rls(cn)
    assert cn.sql == []


def test_executescript_undoes_only_the_failing_statement():
    ran = []
    class Cur:
        def execute(self, q):
            ran.append(q)
            if "BAD" in q: raise RuntimeError("boom")
    class Raw:
        def cursor(self, **kw): return Cur()
        def commit(self): ran.append("COMMIT")
        def rollback(self): ran.append("FULL ROLLBACK")
    A.PGConnWrapper(Raw()).executescript("CREATE TABLE a (x int); BAD STATEMENT; CREATE TABLE b (x int)")
    assert "ROLLBACK TO SAVEPOINT gf_stmt" in ran and "FULL ROLLBACK" not in ran
    assert "CREATE TABLE a (x int)" in ran and "CREATE TABLE b (x int)" in ran and ran[-1] == "COMMIT"


def test_changelog_has_the_startup_fix_entry():
    assert any("stuck while starting" in r["title"] for r in C.RELEASES)
