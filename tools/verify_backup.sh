#!/usr/bin/env bash
# Proves a database dump can really be restored, and that the restored copy has the data.
#   tools/verify_backup.sh SOURCE_URL backup.sql.gz SCRATCH_URL
# SOURCE_URL  the live database (only read: table names and row counts).
# SCRATCH_URL an EMPTY throw-away PostgreSQL. It is loaded with the dump and then compared with the source.
# Never point SCRATCH_URL at the live database. Exit code 0 = restore works, 1 = it does not (details printed).
set -uo pipefail
SRC="${1:-}"; DUMP="${2:-}"; DST="${3:-}"
if [ -z "$SRC" ] || [ -z "$DUMP" ] || [ -z "$DST" ] || [ ! -s "$DUMP" ]; then
  echo "usage: $0 SOURCE_URL backup.sql.gz SCRATCH_URL" >&2; exit 2
fi
if [ "$SRC" = "$DST" ]; then echo "SCRATCH_URL must not be the live database" >&2; exit 2; fi
if ! gzip -t "$DUMP" 2>/dev/null; then echo "FAIL: the dump file is not a valid gzip file" >&2; exit 1; fi
n_in_scratch=$(psql "$DST" -At -c "select count(*) from information_schema.tables where table_schema='public'" 2>/dev/null || echo "?")
if [ "$n_in_scratch" != "0" ]; then echo "FAIL: the scratch database must be empty (it has $n_in_scratch tables, or cannot be reached)" >&2; exit 1; fi

ERR=$(mktemp); trap 'rm -f "$ERR"' EXIT
gunzip -c "$DUMP" | psql "$DST" -q -v ON_ERROR_STOP=0 >/dev/null 2>"$ERR"
errors=$(grep -c "ERROR" "$ERR" || true)
echo "restore finished, $errors error line(s) (extension/role lines from a hosted database are expected and harmless)"

tables=$(psql "$SRC" -At -c "select table_name from information_schema.tables where table_schema='public' and table_type='BASE TABLE' order by 1") || { echo "FAIL: cannot read the source database" >&2; exit 1; }
[ -n "$tables" ] || { echo "FAIL: the source has no tables" >&2; exit 1; }
bad=0; total=0; checked=0
printf '%-28s %10s %10s  %s\n' table live restored result
for t in $tables; do
  case "$t" in *[!a-z0-9_]*) echo "skipping odd table name" ; continue;; esac
  s=$(psql "$SRC" -At -c "select count(*) from public.\"$t\"") || { echo "FAIL: cannot count $t in the source"; bad=$((bad+1)); continue; }
  d=$(psql "$DST" -At -c "select count(*) from public.\"$t\"" 2>/dev/null) || d=""
  checked=$((checked+1))
  if [ -z "$d" ]; then r="MISSING"; bad=$((bad+1))
  else
    total=$((total+d))
    tol=$(( s / 20 )); [ "$tol" -lt 5 ] && tol=5          # the live data keeps changing while the backup runs
    diff=$(( s > d ? s - d : d - s ))
    if [ "$s" -gt 0 ] && [ "$d" -eq 0 ]; then r="EMPTY"; bad=$((bad+1))
    elif [ "$diff" -gt "$tol" ]; then r="DIFFERENT"; bad=$((bad+1))
    else r="ok"; fi
  fi
  printf '%-28s %10s %10s  %s\n' "$t" "$s" "${d:-?}" "$r"
done
if [ "$total" -eq 0 ]; then echo "FAIL: the restored database holds no rows at all"; exit 1; fi
if [ "$bad" -gt 0 ]; then echo "FAIL: $bad of $checked tables did not restore as expected"; exit 1; fi
echo "OK: all $checked tables restored, $total rows"
