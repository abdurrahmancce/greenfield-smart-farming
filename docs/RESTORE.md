# Restoring the nightly database backup (drill)

The `backup.yml` workflow uploads an **encrypted** `pg_dump` (artifact `db-backup`, kept 14 days).
A backup you have never restored is only a hope, so do this drill once and note the date in the README.
**Never restore into the live Supabase database** — use a throw-away local PostgreSQL.

1. Download the newest `db-backup` artifact from GitHub → Actions → "Nightly DB backup" and unzip it.
2. Decrypt (the key/passphrase stays on your computer; never paste it anywhere):
   * age:  `age -d -i my-age-key.txt -o backup.sql.gz greenfield-*.sql.gz.age`
   * gpg:  `gpg --decrypt -o backup.sql.gz greenfield-*.sql.gz.gpg`   (asks for the passphrase)
3. Start an empty PostgreSQL 17 (Docker):
   `docker run -d --name gf-restore -e POSTGRES_PASSWORD=drill -p 55432:5432 postgres:17`
4. Load it:
   `gunzip -c backup.sql.gz | docker exec -i gf-restore psql -U postgres -v ON_ERROR_STOP=1`
5. Check it is real data:
   `docker exec gf-restore psql -U postgres -c "SELECT (SELECT count(*) FROM users) AS users, (SELECT count(*) FROM farms) AS farms;"`
   The counts should match the live app (demo users excluded).
6. Optional: run the app against it — `DATABASE_URL=postgresql://postgres:drill@localhost:55432/postgres python app.py` — and log in.
7. Clean up: `docker rm -f gf-restore`, then securely delete `backup.sql.gz`.

## Automatic check (every night)

Since v81 the nightly workflow also loads the fresh dump into a throw-away PostgreSQL and compares row counts table by table
with the live database (`tools/verify_backup.sh`). If a table is missing, empty or far off, the run is marked **failed** (you get
GitHub's failure e-mail) while the encrypted file is still kept. Look at the step "Prove the dump restores" for the table list.

You can run the same check yourself on your computer against any dump you decrypted:

    docker run -d --name gf-restore -e POSTGRES_PASSWORD=drill -p 55432:5432 postgres:17
    tools/verify_backup.sh "$LIVE_DATABASE_URL" backup.sql.gz postgresql://postgres:drill@127.0.0.1:55432/postgres

Status: the checking script was tested against a real PostgreSQL 16 with a good dump, a truncated file, a dump missing a table and a
schema-only dump (each is reported correctly). It has **not yet run against your Supabase database**: the first nightly run after
this update is that test. The full drill above (decrypting with your own key) still needs doing once by you.
