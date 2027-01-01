"""The project's update history - shown on the Updates page and in the "What's new" pop-up.

HOW TO ADD AN UPDATE (do this in every deploy):
  1. Append ONE _r(...) line at the END of _ENTRIES (oldest first, newest last). Never reorder or delete old
     ones - each entry's id (u1, u2 ...) is its position, and users' "last seen" marker relies on it.
       date    : "2026-12-05"                - the day it was deployed (ISO)
       tag     : one of TAGS below
       title   : short, <= 90 characters
       text    : what changed and why it matters to a user, <= 420 characters. Plain English, no secrets,
                 nothing that is not true yet.
  2. If the update changed something people can see on a screen, say where, so a green "New" pill shows there
     until they open it (see newtags.py):
       screens  : ["poultry"]            - the screen's address part: /poultry/5 -> "poultry"
       sections : ["plans:statement"]    - optional, a part of a screen; add  {{ new_pill('plans:statement') }}  next
                                           to that heading in the template
     Leave both out for changes that touch no particular screen.
  3. That is all. Every signed-in user sees the pop-up once after the deploy (it lists everything newer than the
     last update they saw). tests/test_updates.py checks the list is well formed.

The first 47 entries were written from the real Git history of the repository (dates are the commit dates).
"""

TAGS = {
    "launch":   "Launch",
    "feature":  "New feature",
    "ai":       "AI",
    "data":     "Data",
    "security": "Security",
    "fix":      "Fix",
    "ui":       "Design",
    "quality":  "Quality",
    "docs":     "Docs",
}


def _r(date, tag, title, text, screens=(), sections=()):
    return {"date": date, "tag": tag, "title": title, "text": text,
            "screens": list(screens), "sections": list(sections)}


_ENTRIES = [
    _r("2026-09-16", "launch", "GreenField Smart Farming goes live",
       "First version: farm management, farm notes, a fertilizer calculator, weather, analytics, a profile page and "
       "sign-in, running on Render with a PostgreSQL database."),
    _r("2026-09-16", "fix", "Mobile menu fixed",
       "The hamburger menu now opens and closes properly on phones."),
    _r("2026-09-17", "fix", "Stable deployment on PostgreSQL",
       "Pinned Python 3.12 and fixed a database row-access error so the live site starts reliably."),
    _r("2026-09-19", "ui", "Better on small screens",
       "Tables scroll sideways instead of breaking the page, pinch-zoom works naturally, and dark-mode "
       "dropdowns are readable."),
    _r("2026-09-20", "docs", "README published",
       "The project description, setup steps and screenshots were added on GitHub."),
    _r("2026-11-06", "ai", "Crop disease detection (first version)",
       "Added a Disease Detector page, the start of the photo-based plant health check."),
    _r("2026-11-08", "feature", "Profile photo and Google sign-in",
       "Upload a profile photo and sign in with your Google account."),
    _r("2026-11-08", "feature", "Seven new farm tools",
       "Growth Tracker, Irrigation Log, Expense Tracker, Market Prices, Crop Calendar, a PDF farm report and a "
       "Bangla language toggle."),
    _r("2026-11-09", "data", "Real data instead of demo numbers",
       "Pages now read from your own saved records instead of sample figures."),
    _r("2026-11-09", "ui", "Professional look and photo preview",
       "Cleaner cards and spacing, a photo preview before upload, and a layout that adapts to every screen size."),
    _r("2026-11-10", "fix", "Mobile layout fixes",
       "Fixed grids that overflowed on phones and made the expense filters stack neatly."),
    _r("2026-11-11", "feature", "English and Bangla, Account IDs, avatar menu",
       "Switch the whole app between English and Bangla, every account gets a unique Account ID, your photo "
       "shows in the menu, and dark mode looks right everywhere."),
    _r("2026-11-13", "ai", "Photo disease analysis and offline page",
       "Take a photo of a leaf and get an AI analysis (Google Gemini). Also a friendly offline page and a "
       "faster wake-up after the free server sleeps."),
    _r("2026-11-13", "fix", "More reliable photo analysis",
       "Moved to the current AI models and handled slow answers and errors without breaking the page."),
    _r("2026-11-13", "ai", "Honest AI certainty",
       "Two AI models now cross-check each other, the confidence shown is capped when they disagree, and an "
       "evaluation script measures accuracy on real plant photos."),
    _r("2026-11-14", "ai", "Disease field guide and caution notes",
       "Clearer wording about how sure the result is, a field guide for common diseases, and cautions about "
       "what a photo cannot show."),
    _r("2026-11-14", "feature", "Multi-photo analysis and sharing",
       "Check up to several photos together, follow a photo-taking guide, share or print the result, and "
       "repeated scans no longer clutter your history."),
    _r("2026-11-14", "ui", "Install GreenField as an app",
       "An Install card on every page, and the GreenField logo now takes you to your dashboard."),
    _r("2026-11-14", "security", "Daily tasks, finance summary, push alerts, backups",
       "Today's Tasks on the dashboard, a finance summary, market price history, push alerts, nightly encrypted "
       "backups, automatic tests on every change, and a first round of security hardening."),
    _r("2026-11-15", "fix", "Forecast and report accuracy",
       "Fixed the 5-day forecast, report totals, and added profit and loss per farm to the report."),
    _r("2026-11-15", "security", "Sign out other devices",
       "Changing your password signs out every other device. You can also record your own market prices and the "
       "report shows an outlook."),
    _r("2026-11-15", "feature", "Send test alert",
       "A button to check that push alerts really reach your phone or computer."),
    _r("2026-11-15", "data", "Market prices labelled honestly",
       "Live price scraping was stopped because it was not reliable; prices are now clearly labelled as your "
       "own records or reference values."),
    _r("2026-11-15", "fix", "Weather title, Bangla text, crop warning",
       "Fixed the weather page title, a Bangla placeholder, and added a warning when a crop does not match the "
       "chosen task. More automatic tests."),
    _r("2026-11-16", "docs", "README with screenshots and limits",
       "Screenshots, highlights, and an honest list of what the app cannot do yet."),
    _r("2026-11-17", "security", "Security hardening round 2",
       "Every record is checked to belong to the signed-in user, Google sign-in can no longer take over an "
       "account that was pre-registered, outside-address requests are blocked, offline cache is cleared on "
       "logout, full account deletion, and dependency updates."),
    _r("2026-11-18", "feature", "Offline entries, exports, admin overview",
       "Entries saved without internet upload automatically when you are back online, download CSV and PDF "
       "files, get harvest and irrigation push alerts, and see a simple admin overview."),
    _r("2026-11-18", "docs", "README refresh",
       "The README was rewritten with the current features and screenshots."),
    _r("2026-11-19", "security", "Strict content security policy",
       "Pages can only run scripts from GreenField itself; Chart.js, maps and icons are now served from the "
       "app, so nothing third-party runs in your browser."),
    _r("2026-11-19", "feature", "Password-reset email that works",
       "Reset links are sent over a secure email API, which works on the free hosting plan."),
    _r("2026-11-20", "feature", "Soil sensors and yield forecast",
       "Connect a soil-moisture sensor (demo data now, ESP32 hardware later) and see an expected yield and "
       "profit forecast for each farm."),
    _r("2026-11-21", "fix", "Email diagnostics, forecast colours",
       "Clearer reasons when an email cannot be sent, and the forecast is readable in dark mode."),
    _r("2026-11-22", "docs", "Email and soil-sensor notes",
       "Added guides for email delivery and soil-sensor screenshots."),
    _r("2026-11-22", "feature", "One-click demo account",
       "Try GreenField without signing up: a temporary account with sample farms that is deleted after 24 "
       "hours. A demo GIF was added to the README."),
    _r("2026-11-22", "feature", "Forecast seasons, sensor summary",
       "The forecast now follows Bangladesh seasons and compares forecast with recorded income. Sensors show a "
       "7-day summary and CSV download."),
    _r("2026-11-23", "quality", "Test coverage gate and sleep note",
       "Every change must keep test coverage above 60 percent, and the site now explains that the free server "
       "may need about 30 seconds to wake."),
    _r("2026-11-23", "fix", "Break-even hidden until costs exist",
       "Break-even no longer shows a misleading 0 when no cost is entered yet."),
    _r("2026-11-23", "data", "Yields checked against official data",
       "Forecast yields were compared with Bangladesh Bureau of Statistics and DAE figures; the sources are "
       "listed in docs/YIELD_SOURCES.md and chilli is marked as uncertain."),
    _r("2026-11-23", "quality", "Cleaner code, accessibility, restore guide",
       "The app was split into separate modules, form accessibility was improved (Lighthouse 100 on sign-in), "
       "a backup restore guide was written and the weather page explains rain more clearly."),
    _r("2026-11-24", "security", "Security hardening round 3",
       "Extra isolation headers, a common-password list at sign-up and reset, safer redirects and stricter "
       "request limits."),
    _r("2026-11-25", "security", "Fixes from the CodeQL scan",
       "Closed the findings of GitHub's automatic code scan: safer weather lookups, same-site language "
       "redirects, cleaner error handling."),
    _r("2026-11-25", "quality", "Errors are logged, not hidden",
       "Ignored errors are now written to the log at debug level and the code was tidied."),
    _r("2026-11-28", "security", "Requests must prove they come from this site",
       "Every state-changing request must carry an Origin from GreenField; only soil sensors and the alert "
       "job, which use their own secret tokens, are exempt."),
    _r("2026-11-28", "security", "Photo privacy and private pages",
       "GPS and camera details are stripped from every photo before it is stored or sent to the AI, and "
       "signed-in pages are not kept by the browser after you log out."),
    _r("2026-11-29", "security", "Confirm your email, bot protection",
       "New accounts must confirm their email before signing in, an unconfirmed address has no admin powers, "
       "and sign-in, sign-up, reset and demo forms have robot traps and an optional Cloudflare check."),
    _r("2026-12-02", "security", "Smoother robot check",
       "The robot check now waits until it has finished before sending a form, shows a clear message if it "
       "cannot load, and records the reason in the server log."),
    _r("2026-12-03", "feature", "What's new and Updates page",
       "After every update a short pop-up tells you what changed, and the new Updates page lists everything "
       "done since the project started, plus what is planned next."),
    _r("2026-12-11", "feature", "Plan before planting",
       "A new page estimates profit before you spend: choose a crop and land size, type the costs you expect, "
       "and see a low, typical and high result, the break-even price and what happens if the price moves by 20 percent."),
    _r("2026-12-12", "fix", "Works better without internet",
       "The main pages are now saved on your phone in the background, so they open with no signal even if you never "
       "visited them, and a saved page no longer disappears after 12 hours. Notes and growth records you write offline "
       "are now kept and sent automatically when the internet returns, like expenses and irrigation."),
    _r("2026-12-12", "ui", "Online indicator, clearer dark mode, faster loading",
       "A green Online / red Offline badge now sits at the top of every page. Dark mode no longer hides text (user menu, "
       "home page, badges, money tiles, notices). Pages load faster: files are cached for a year and compressed, the "
       "database connection is reused, and the task list shows a placeholder and works offline."),
    _r("2026-12-13", "feature", "Weather warnings on the dashboard",
       "A warning box now sits above today's tasks: heavy rain or storm, heat, and new cold-night and do-not-spray warnings, "
       "and fertilizer is held back when heavy rain is coming. One box covers all farms in the same place. Cold nights are also sent as push alerts."),
    _r("2026-12-13", "security", "Sign-in history and new-device alert",
       "Your profile now lists your recent sign-ins (browser, system, partly hidden network). A sign-in from a device we have not seen "
       "before sends you an e-mail, and one button signs you out of every other device. Sessions also expire after 30 days, and sign-in pages are never cached."),
    _r("2026-12-13", "fix", "Visitors no longer share one network address",
       "On the live server every visitor was seen as the hosting network's own address (internal 10.x, then Cloudflare's), so sign-in history "
       "showed the wrong network and all visitors shared one limit for failed sign-ins. The real visitor address is now used."),
    _r("2026-12-13", "ui", "Danger Zone readable in dark mode",
       "The delete-account card on your profile no longer shows a bright header with faint pink text in dark mode, and the delete button now matches the dark theme."),
    _r("2026-12-13", "ui", "Newest updates first, Online badge on phones",
       "The Updates page now opens with the latest update at the top, and the Online / Offline badge shows its text on phones too."),
    _r("2026-12-14", "fix", "Crop Monitor and irrigation use your own records",
       "The Crop Monitor showed fixed percentages picked by row number. It now works growth out from the planting date and shows your last irrigation and the soil-sensor "
       "reading. Irrigation reminders count from your irrigation log, and the growth form fills in the crop's usual days."),
    _r("2026-12-14", "fix", "Analytics and weather figures corrected",
       "Analytics used 2.5 t and 45 L for every farm. Yield now uses the BBS national average per crop and water uses mm per week times 4,046.86 L per acre-mm. "
       "Sunrise and sunset were shown in UTC and now use the city's clock, and times use Bangladesh time. Dashboard shows no temperature when live weather is unavailable."),
    _r("2026-12-14", "data", "Honest market page and one fertilizer table",
       "The Market page no longer says it was updated just now. Built-in prices are labelled reference and unverified, with a link to DAM, and a user-reported price shows once "
       "3 people recorded one. The two fertilizer calculators now share one table (they differed by 2x). Landing-page claims were corrected."),
    _r("2026-12-14", "data", "Rice fertilizer dose now has a named source",
       "The rice N-P-K amounts follow the BRRI (2010) recommendation for HYV Boro rice, converted to per acre. "
       "Other crops are still approximate and say so on the page."),
    _r("2026-12-14", "ai", "Disease certainty shown as High, Medium or Low",
       "A model's own percentage looks precise but is not, so the diagnosis now shows a level only, in the result, "
       "history, notes and shared text."),
    _r("2026-12-14", "fix", "Farm map places pins more reliably",
       "District centres are built in, found places are remembered on the device, and a failed lookup is retried. "
       "Farms that still cannot be placed are counted under the map."),
    _r("2026-12-14", "fix", "Spray and irrigation messages agree",
       "A farm could be told rain was likely (so do not spray) and also that no rain was expected (so irrigate). "
       "Both now use the same rain test. The disease page footer no longer mentions a percentage."),
    _r("2026-12-14", "fix", "Symptom checker works again",
       "The previous update broke the keyword symptom checker with an 'LVL is not defined' error. It now shows "
       "High, Medium or Low again, in English and Bangla, and a test guards against the same slip."),
    _r("2026-12-15", "fix", "Clearer symptom checker result",
       "The keyword result is now labelled Keyword match instead of Confidence, since it only shows how many symptoms "
       "matched, and its treatment advice reminds you to follow the product label and ask the local agriculture officer."),
    _r("2026-12-16", "feature", "Admin page shows who really uses the app",
       "New counts of people active today, this week and this month, how many came back on 2+ days, and which pages "
       "they open. It stores only user, day and page name, never content, and skips demo accounts and background downloads."),
    _r("2026-12-16", "fix", "Database tables are closed to Supabase's public API",
       "Row-level security is now switched on for every table each time the app starts, so a table added later is "
       "covered too. The app itself is unaffected."),
    _r("2026-12-17", "feature", "Poultry: batches, daily records, vaccines, costs and profit",
       "A new Poultry page for chickens and ducks. Add a batch, then write down deaths, feed and eggs each day, costs and sales, vaccines with a reminder date, and sample weights. The app adds it up: birds alive, death rate, feed per bird, eggs, profit or loss, and the price the unsold birds must bring to cover the cost. CSV download included. It is a record book: it gives no vaccine schedule or medical advice."),
    _r("2026-12-17", "feature", "Poultry: sell by weight, feed and egg stock, charts, printable report",
       "Birds sold can now carry the total kg, so the page shows the price per kg and works out feed per kg from real weight. It also shows feed left, eggs in hand, 30-day charts, profit per bird, a meat-duck type, and a printable report. Due vaccines and a missing daily record appear on the Dashboard. Deaths, feed and weights can no longer be dated before the birds arrived."),
    _r("2026-12-18", "feature", "Poultry: fix wrong records, and write records with no internet",
       "A pen icon beside each poultry record opens a form to correct it; totals and profit update. Daily records, costs and sales, vaccines and weights can now be written with no signal: they wait on the phone and are sent once, by themselves, when the internet returns. Open a batch online once and its tabs are saved for offline use. Editing a record still needs the internet."),
    _r("2026-12-18", "feature", "Free and Pro plans",
       "A new Plans page shows what Free and Pro include and lets you ask for Pro. Free has a daily number of AI photo disease checks and a number of open poultry batches; Pro has more. Typed symptom checks stay unlimited, and nothing already saved is ever deleted. The team switches Pro on after talking to you; no payment is taken in the app."),
    _r("2026-12-18", "feature", "Live alerts for Pro requests, with no refresh needed",
       "When someone asks for Pro, the owner sees a red count on Admin and hears a soft chime; when Pro is switched on, that person sees a count on Plans, a chime and a green notice. The Plans and Admin pages now update by themselves within seconds, with no refresh. The sound needs one tap first and can be turned off. The irrigation page and weather no longer wait on the weather service."),
    _r("2026-12-19", "feature", "The owner gets an e-mail for each new Pro request",
       "When someone asks for Pro, the owner now also gets an e-mail with the person's name, address and note, so a request is not missed while the site is closed. Nothing is switched on until the owner does it on the Admin page. The e-mail is sent in the background, so asking for Pro is not slowed, and at most 20 such e-mails go out an hour."),
    _r("2026-12-19", "feature", "An e-mail when your Pro plan is switched on",
       "When the owner switches Pro on for you, you now also get an e-mail with the end date and a link to the Plans page, so you learn it even if the app is closed. Only confirmed e-mail addresses get it, at most one an hour, and the e-mail is sent in the background."),
    _r("2026-12-22", "feature", "Financial statement for Pro",
       "A new Financial statement page adds up your crop and poultry money entries over a period you choose: income, expenses and net by month, by type, by farm and by poultry batch. Print it or save it as PDF, or download a CSV for Excel. It is a summary of your own entries, not an audited document. Part of the Pro plan; Free users see what it does."),
    _r("2026-12-23", "feature", "A green New tag shows where something changed",
       "After an update, the screen that changed gets a small green New tag in the menu, and a new part of a screen "
       "gets one beside its heading. Open the screen and the tag in the menu goes away; it does not come back after "
       "a reload or on another device. This pop-up works as before."),
    _r("2026-12-24", "fix", "Updates can no longer get stuck while starting",
       "An update could fail to start when another part of the system was busy with the database at that moment, "
       "so the site kept running the older version. Start-up now checks first, never waits for a busy table, and "
       "gives up on one step with a log line instead of hanging."),
    _r("2026-12-24", "feature", "Privacy and Terms pages, Pro payment note, saved plans",
       "New public Privacy and Terms pages say what is stored and who handles it. On the Plans page you can note a "
       "bKash/Nagad/bank payment (a transaction ID can be used only once) and see everything your plan gives you. "
       "Plan Before Planting can now save your calculations; Pro compares them side by side.",
       screens=("plans", "planner")),
    _r("2026-12-26", "feature", "Cattle and goats: milk, births, vaccines, costs and profit",
       "A new Cattle & Goats page, built like Poultry. Add a group (milking cows, fattening cattle, goats), then write "
       "milk, feed, births and deaths each day, costs and sales, vaccine dates you choose and weights. You get profit or "
       "loss, a printable report and CSV, and entries can be saved with no signal. Free allows 3 open groups; Pro more.",
       screens=("livestock",)),
    _r("2026-12-27", "feature", "Financial statement now includes cattle and goats",
       "The Pro financial statement adds your cattle and goat sales, costs, vaccine and vet costs and the price paid for "
       "animals to the totals, months and types, with a table for each group. Animals you still keep are not counted as "
       "income, so a running group can show a loss until you sell.",
       screens=("statement",)),
    _r("2026-12-27", "fix", "Profile photo no longer slows every page",
       "Large profile photos (over 1 MB) were downloaded again on page loads. They are now shown at a small size and the "
       "browser keeps them, so pages open faster, especially on mobile data.",
       screens=("profile",)),
    _r("2026-12-27", "ui", "Tap your photo to see it full screen",
       "Tapping your profile photo now opens it full screen on phones, tablets and computers, sharp, with a close button. "
       "Dates in the poultry and cattle lists no longer break across two lines.",
       screens=("profile",)),
    _r("2026-12-28", "ui", "New GreenField logo everywhere",
       "The new GreenField logo is now the app icon, the browser tab icon, the menu logo, on the sign-in and home pages, "
       "in printed reports and in e-mails. If the app is installed on your phone, remove it and add it again to get the new icon.",
       screens=("dashboard", "profile")),
    _r("2026-12-29", "fix", "What's new now shows on every device",
       "The What's new pop-up and the green New tags are now remembered separately on each phone or computer. Closing the "
       "pop-up on one device no longer hides it on your other devices. The installed-app icon link was also refreshed.",
       screens=("dashboard",)),
    _r("2026-12-30", "feature", "Farm sections: crop, chicken, duck, cattle, goat",
       "Pick what you farm and get a menu with only those tools. 'See your farm' shows each section with your own numbers, and the "
       "menu switches between them. Chicken and duck are separate sections; so are cattle and goats. Your records are not moved or hidden.",
       screens=("dashboard", "poultry", "livestock")),
    _r("2026-12-30", "ui", "Each farm section has its own menu",
       "Open Cattle, Goat, Chicken or Duck and the menu shows only that farm's tools: Overview, Daily records, Costs & sales, "
       "Health & vaccines and Weights, plus Financial statement and Weather. Crop tools show only in the Crop section.",
       screens=("poultry", "livestock")),
    _r("2026-12-30", "feature", "A Pro plan for each farm section",
       "Crop, Chicken, Duck, Cattle and Goat now each have their own Free and Pro plan. Ask for Pro only for the section you use; the "
       "others stay as they are. See your farm now has a New farm, batch or group button on every section.",
       screens=("plans", "dashboard")),
    _r("2026-12-31", "feature", "A dashboard for each animal farm section",
       "Chicken, Duck, Cattle and Goat each open on their own dashboard: animals now, deaths, feed, eggs or milk, income, cost, "
       "profit, 30-day charts, vaccine dates and batches with no record today. Only that section's own records are counted.",
       screens=("poultry", "livestock")),
    _r("2026-12-31", "security", "Another check that your records stay yours",
       "A new automatic test signs in as a second person and tries every page and action that takes a record number, on someone "
       "else's farm, batch or group. None of them can read or change it. Messages shown after an admin action are also escaped now.",
       ),
    _r("2026-12-31", "fix", "Much less data pulled from the database",
       "Your profile photo was being read from the database on every page and every background check. It is now read only when the "
       "picture itself is shown, and the browser keeps it. This keeps the free database plan from running out of its download allowance.",
       ),
    _r("2026-12-31", "feature", "Owner view: who uses which feature, and for how long",
       "The Admin area has a new Usage page. For each farm section (crop, chicken, duck, cattle, goat) it shows which features were used and "
       "for how long, per account, for today, 7 days or 30 days. Several devices on one account add up. Only page names and time are stored.",
       ),
    _r("2027-01-01", "feature", "Financial statement split by farm section",
       "The Pro financial statement now has a tab for each farm section you use: crop, chicken, duck, cattle and goat. Each tab shows only "
       "that section's income, expenses, months and records, and the print page and CSV follow the tab. 'All sections' still adds everything up.",
       ),
    _r("2027-01-01", "feature", "Income and expenses card on each farm section",
       "Every farm section's own dashboard (crop, chicken, duck, cattle, goat) now shows a small card with income, expenses and net for "
       "this month, the last 30 days and this year, plus the biggest expenses. It counts only that section, and links to its statement tab.",
       ),
    _r("2027-01-01", "feature", "Share a summary with a dealer, cooperative or NGO",
       "A new Sharing page lets you join an organisation's group with its code, only if you tick to agree. The organisation sees your name "
       "and income, expenses and net per farm section, never your e-mail, notes, photos or single entries. You can stop at any time.",
       ),
    _r("2027-01-01", "fix", "Disease history loads faster and uses less data",
       "The history of disease checks no longer downloads every small picture each time. Pictures load one by one and your browser keeps "
       "them. The nightly backup now also proves it can be restored, and reports a failure if it cannot.",
       ),
]

# Every entry gets its id from its position (u1, u2, ...): never reorder or delete old entries, only append.
# Entries written before the New-tag feature, tagged afterwards: {entry number: (screens, sections)}.
_RETRO = {
    48: (["planner"], []),
    51: (["dashboard"], []),
    52: (["profile"], []),
    56: (["irrigation"], []),
    57: (["analytics", "weather"], []),
    58: (["market", "fertilizer"], []),
    59: (["fertilizer"], []),
    60: (["disease"], []),
    61: (["farms"], []),
    62: (["dashboard", "irrigation"], []),
    63: (["disease"], []),
    64: (["disease"], []),
    65: (["admin"], []),
    67: (["poultry"], []),
    68: (["poultry"], []),
    69: (["poultry"], []),
    70: (["plans", "poultry", "disease"], []),
    71: (["admin", "plans"], ["admin:changes", "plans:sound"]),
    74: (["statement", "plans"], ["plans:statement"]),
}


def _build():
    out = []
    for i, e in enumerate(_ENTRIES, 1):
        e = dict(e)
        if i in _RETRO:
            e["screens"], e["sections"] = list(_RETRO[i][0]), list(_RETRO[i][1])
        out.append(dict(version=f"u{i}", **e))
    return out


RELEASES = _build()

# What is planned next. Honest status words; no dates are promised.
FUTURE = [
    {"status": "Needs hardware", "title": "Soil sensors on real ESP32 boards",
     "text": "The sensor flow works with the built-in simulator; the example ESP32 sketch still has to be tested "
             "on real hardware."},
    {"status": "Planned", "title": "Sign-in alerts and optional two-step verification",
     "text": "An email when your account is used from a new device, and an optional second step at sign-in."},
    {"status": "Planned", "title": "Backup restore drill",
     "text": "Run the written restore guide once on a clean database to prove the nightly backups can be "
             "restored."},
    {"status": "Planned", "title": "More verified crop yields",
     "text": "Confirm the chilli figure with official sources and add more crops to the yield table."},
    {"status": "Planned", "title": "Bangla version of the Updates page",
     "text": "Update titles and descriptions in Bangla, like the rest of the app."},
    {"status": "Idea", "title": "Per-form security tokens",
     "text": "A third layer of protection against forged requests, on top of the Origin check."},
    {"status": "Idea", "title": "Smaller code files",
     "text": "Move the expense, market and admin pages out of the main app file, as was done for sensors, "
             "forecast, growth and irrigation."},
]

CURRENT = RELEASES[-1]["version"]
VERSIONS = [r["version"] for r in RELEASES]


def unseen_after(seen_version, limit=12):
    """Releases newer than the one the user last saw, newest first. Nothing seen yet -> the latest few."""
    if seen_version == CURRENT:
        return []
    if seen_version in VERSIONS:
        fresh = RELEASES[VERSIONS.index(seen_version) + 1:]
    else:
        fresh = RELEASES[-6:]
    return list(reversed(fresh))[:limit]
