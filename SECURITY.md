# Security notes — GreenField Smart Farming

Last full review: 2026-11-28 (code audit + attack tests + dependency scan + static scan). Regression tests live in `tests/test_security.py`.

## What is protected
- Passwords: salted hashes (werkzeug); login/registration/reset are rate-limited; reset tokens are random, stored hashed, single-use, expire in 1 h.
- Sessions: HttpOnly + SameSite=Lax (+ Secure on HTTPS); changing/resetting a password signs out every device.
- Cross-site requests: every POST must come from this same site (Origin / Referer / Sec-Fetch-Site).
- Data isolation: every record query is filtered by `user_id`; `farm_id` sent by a form is checked to belong to the user.
- Uploads: file type is checked from the real bytes, max 2 MB.
- Push alerts: only real browser push services are accepted as destinations; max 5 devices per user.
- Soil-sensor API (`/api/sensor/ingest`): the only endpoint without a login. Each sensor has a random secret token (shown once, only its SHA-256 hash is stored, never exported); wrong tokens are throttled per IP, readings per device (120/hour), payload max 2 KB, values range-checked, data older than 30 days is deleted. Deleting a sensor revokes its token at once.
- Demo accounts (`POST /demo`): each click makes its own temporary account with sample data (random password nobody knows, e-mail `…@demo.invalid`), so visitors never share data. Limited to 6 per network per hour and 150 in total; deleted with all their data after 24 h; they cannot change e-mail/password, delete the account, or use the paid AI photo scan and push alerts; they are not counted in the admin numbers.
- Headers: strict CSP - scripts only from this site (`'self'`) or with a per-request nonce; no inline event handlers, no `eval`, no third-party scripts (Chart.js, Leaflet and Font Awesome are served from `static/vendor/`). Plus `frame-ancestors`, `base-uri`, `object-src`, `form-action`, nosniff, Referrer-Policy, HSTS on HTTPS.

- Weak passwords: a list of very common passwords, one-character repeats and "same as your name/e-mail" are refused at sign-up, reset and change.
- Extra isolation headers: `Cross-Origin-Opener-Policy: same-origin`, `Cross-Origin-Resource-Policy: same-site`; request line/header size limits in gunicorn.
- Google sign-in redirect and password-reset links are built from the configured `APP_BASE_URL`, not from the request's Host header.
- `/.well-known/security.txt` tells researchers where to report problems.
- Automatic checks on every push: tests (incl. a test that SQL is only built from placeholders, and one that fails if a key/token/private key is committed), `pip-audit` (known-vulnerable dependencies), `bandit` (static scan), CodeQL (weekly + on pushes), Dependabot (weekly update PRs).

- Photo privacy: GPS/EXIF/text metadata is stripped from every photo before it is stored or sent to the AI provider; logged-in pages are sent with `Cache-Control: no-store` so the Back button on a shared computer cannot show a previous user's pages.
- Fuzz check (2026-11-28): every route was called with garbage, oversized and malformed input (forms and JSON) while signed in - no server errors.

- Who can sign in: only (1) an account whose e-mail inbox was proven - password sign-ups get a 24-hour link and the confirmation page also asks for the sign-up password, so a stranger who registers with your address cannot activate it by getting you to click - or (2) a Google account whose e-mail Google reports as verified. A correct password alone does not create a session for an unconfirmed account; old sessions of unconfirmed accounts are signed out; an e-mail change takes effect only after the new inbox confirms; an admin address that is not confirmed has no admin powers; unconfirmed sign-ups with no data disappear after 3 days.
- Robots: every public form (sign-in, sign-up, forgot password, resend, demo) has a hidden honeypot box and a signed time stamp (sent back in under 1 s or after 13 h = refused); scanners and scripts (sqlmap, nikto, curl, python-requests ...) are refused on those forms; throw-away mail domains are refused at sign-up; sign-in, sign-up, reset and confirmation are rate-limited per network and per address. Optional Cloudflare Turnstile ("I am not a robot", free): set `TURNSTILE_SITE_KEY` and `TURNSTILE_SECRET_KEY` in Render and it is enforced on all of those forms (if Cloudflare cannot be reached the form is refused, never waved through). `robots.txt` keeps private pages out of search engines.

- Sign-in history (v51): each sign-in stores the browser/system label, a partly hidden network address (last part cut) and the time - at most 30 per user, deleted with the account. A sign-in from a browser/system combination not seen before e-mails the owner (the account's first sign-in does not). "Sign out of all other devices" in the profile bumps the session version. Every session ends after 30 days even if used daily. Sign-in, sign-up and reset pages are sent with `Cache-Control: no-store`.
- Usage counts (v55): when a signed-in, non-demo user opens one of the main pages, one row (user id, day, page name) is stored, at most one per page per day. No IP address, no browser details, no page content. It feeds only the admin page's active-people numbers, never leaves the app, is never sold or shared, and is deleted with the account. Background downloads by the offline cache are not counted.
- Poultry records (v56): batches, daily logs, costs, vaccine notes and weights are stored per user, every read and write checks that the batch belongs to the signed-in user (another user's batch id returns 404), and everything is deleted with the account. Counts per user are capped. The CSV download neutralises spreadsheet formulas. The app gives no vaccine schedule or medical advice.
- Poultry edits and offline entries (v58): editing a record and replaying a poultry entry written offline go through the same functions as adding one, so every check (the batch belongs to the signed-in user, dates, birds alive, size limits) applies equally. The batch comes from the address, never from a form field; an offline entry carries a random id so a retry cannot be saved twice. The service worker only saves exact poultry page addresses (list, batch, five tabs).
- Plans (v59): the plan is stored on the account and only the owner (ADMIN_EMAILS) can switch Pro on or off; those admin addresses answer 404 to everyone else. The daily AI-photo count stores only (user, day, count). A "I want Pro" request keeps the optional note and the time; the owner sees the person's name and e-mail for it. All of this is removed with the account and included in "download my data". No payment details are handled by the app.
- Database lock-down (v55): on every start the app turns on Row Level Security for all tables in Supabase's `public` schema, so the public Data API cannot read them. The app itself connects directly as the database owner and is unaffected. If the database role lacks permission, the app only logs a warning.
- Limit: the new-device check recognises a browser/system label, not a physical device; two phones of the same model and browser look the same. Two-factor sign-in is not built yet.

## Known limits (accepted / future work)
- Sensor tokens travel in an HTTP header over HTTPS; anyone who obtains a token can add readings for that one sensor (not read any data) until it is deleted. The example ESP32 sketch uses `setInsecure()` for a first test and has not been run on real hardware.
- Cross-site request forgery: every state-changing request must carry an Origin/Referer (or Sec-Fetch-Site) from this same site; a POST with none of them is refused, except the two token-authenticated machine endpoints (`/api/sensor/ingest`, `/api/cron/alerts`). SameSite=Lax cookies are a second layer. Per-form CSRF tokens would be a third, not added.
- Rate-limit counters live in memory (per worker); a restart resets them. The honeypot/time checks stop simple bots only - a determined script that behaves like a browser needs Turnstile (above) to be stopped.
- E-mail confirmation needs the mail provider to work (it is switched on automatically when `BREVO_API_KEY` + `MAIL_FROM` are set). Without it (local development) new accounts are trusted at once.
- `style-src` still allows inline styles (the pages use many `style=` attributes) and Google Fonts; styles cannot run code, so this is a low risk. Map tiles come from OpenStreetMap (`img-src https:`).
- Sign-up tells you if an e-mail is already registered (common trade-off for a friendly UX).

## Reporting
Please open a private security advisory on GitHub (Security tab) instead of a public issue.
- Alerts (v60): `/api/notify` is login-only, returns only the caller's own counts (the owner also gets the number of open Pro requests, never names or notes), is `no-store`, and is limited to 120 calls per 10 minutes per person. Plan grants, revokes and dismissals by the owner are limited to 60 per 10 minutes and are written to the activity log. A "Pro is on" notice holds only the end date; read notices are removed after 30 days, and all notices are exported with the person's data and deleted with the account.
- Live updates (v60): the page asks `/api/notify` about every 8 seconds only while it is visible (every 30 s after 5 quiet minutes) and, when something changed, re-reads its own address and swaps only blocks marked `data-live`. Script tags are stripped from what is swapped in, redirects and non-HTML answers are ignored, and a block you are typing in is never replaced. The weather is shared and cached: a reading up to an hour old is shown while a background thread fetches a new one, and a made-up reading never replaces a real one.
- Pro-request e-mail (v61): goes only to the addresses in ADMIN_EMAILS (at most 5). The subject is fixed text; the requester's name, address and note appear only in the body, collapsed to one line and HTML-escaped, so nothing typed by a visitor can add headers, recipients or markup. Sent in a background thread, failures are swallowed, and at most 20 are sent an hour in total.
- Pro-on e-mail (v61): sent only to the confirmed address of the account that was switched on (never demo or unconfirmed addresses), fixed subject, only the escaped name and the end date in the body, at most one per person per hour, in a background thread.
- Financial statement (v62): Pro only, checked on the server for the page, the printable view and the CSV (Free users are sent back to the explanation and get no numbers). Every query is limited to the signed-in person's own rows with written-out SQL; periods are validated (at most five years, never after today); 40 requests per 10 minutes per person; CSV cells that start with a formula character are neutralised and the file is `no-store`. The statement states that it is an unaudited summary of the person's own entries.
- **"New" pills (v63):** `new_seen` stores only user, screen name and an update number (no content). `/api/new-seen` needs sign-in, is limited to 90 calls per 10 minutes, ignores any screen name no update mentions, and is included in "Download my data" and removed when the account is deleted.

## v65: payments note, saved plans, passwords
- **Payment note (`/plans/payment`):** the app never takes money. A person only records the method and transaction ID; the owner checks it in the bKash/Nagad/bank app before switching Pro on. The ID is upper-cased, 6-24 letters/digits, and can be used once by anybody (checked in code and by a unique database index). 6 tries per hour per person. The ID is not included in "Download my data".
- **Saved plans:** calculated again on the server from the form (nothing the browser says about profit is trusted), 30 saves per hour, each person sees and deletes only their own, deleted with the account.
- **Passwords:** a common password with up to four digits/symbols added (for example `password1234`) is refused.
- **Privacy and Terms** pages are public and describe only what the code does.


## Cattle and goat records (v66)
- Five tables (`livestock_groups`, `_logs`, `_money`, `_health`, `_weights`); every query filters by the signed-in user and a group of someone else is a 404.
- One saver per kind of record is shared by the form, the offline queue and the edit page, so the rules (no more deaths or sales than animals alive, no future dates, no milk for beef cattle or goats) are written once. An offline entry carries a random id so a retry cannot be saved twice.
- No vaccine schedule, medicine or dose is ever suggested; reminder dates are the ones the farmer typed.
- Included in "My data" download and removed with the account.
