#!/usr/bin/env python3
"""VOX Cinemas tracker: push-notifies your phone (via ntfy) when a new movie
starts showing, new showtimes/tickets are released, or a movie is added to
Coming Soon.

Usage:
  python tracker.py           # check once, notify on changes, update state.json
  python tracker.py --dump    # just print what was scraped (debug)
"""
import json, os, re, sys, time, urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from playwright.sync_api import sync_playwright

BASE = "https://egy.voxcinemas.com"
CINEMA = os.environ.get("CINEMA", "city-centre-almaza")
CINEMA_NAME = os.environ.get("CINEMA_NAME", "City Centre Almaza")
CINEMA_URL = f"{BASE}/showtimes/{CINEMA}"
COMING_SOON_URL = f"{BASE}/movies/comingsoon"
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "")
NTFY_SERVER = os.environ.get("NTFY_SERVER", "https://ntfy.sh")
# Email alerts (optional): recipients need no setup at all.
EMAIL_TO = [e.strip() for e in os.environ.get("EMAIL_TO", "").split(",") if e.strip()]
SMTP_USER = os.environ.get("SMTP_USER", "")          # e.g. your Gmail address
SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")  # Gmail app password
SMTP_HOST = os.environ.get("SMTP_HOST") or "smtp.gmail.com"
SMTP_PORT = int(os.environ.get("SMTP_PORT") or "465")
STATE_FILE = os.environ.get("STATE_FILE", "state.json")
WATCHLIST_FILE = os.environ.get("WATCHLIST_FILE", "watchlist.txt")
TZ = ZoneInfo("Africa/Cairo")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")

SHOWTIMES_JS = r"""
() => {
  const dates = [...document.querySelectorAll('nav.date-filter li a[href*="d="]')].map(a => ({
    url: a.href, label: a.innerText.trim(), code: (a.href.match(/[?&]d=(\d{8})/) || [])[1]
  }));
  const movies = [...document.querySelectorAll('article.movie-compare')].map(art => ({
    slug: art.dataset.slug,
    title: (art.querySelector('.movie-hero h2')?.innerText || art.dataset.slug).trim(),
    sessions: [...art.querySelectorAll('a.showtime')].map(a => {
      const fmt = a.closest('ol.showtimes > li')?.querySelector(':scope > strong')?.innerText?.trim() || '';
      return { id: a.dataset.id || a.href, url: a.href, time: a.innerText.trim(), format: fmt };
    }),
  }));
  return { dates, movies, title: document.title };
}
"""

COMING_SOON_JS = r"""
() => [...document.querySelectorAll('article.movie-summary[data-slug]')].map(a => {
  const rd = [...a.querySelectorAll('p strong')].find(s => /release/i.test(s.innerText));
  return { slug: a.dataset.slug, title: a.dataset.title || a.dataset.slug,
           release: rd ? (rd.nextSibling?.textContent || '').trim() : '' };
})
"""


def load(page, url, script, tries=2):
    for i in range(tries):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            return page.evaluate(script)
        except Exception as e:
            print(f"  load failed ({i + 1}/{tries}) {url}: {str(e)[:120]}")
            time.sleep(10)
    return None


ROTATE_PER_RUN = int(os.environ.get("ROTATE_PER_RUN", "2"))


def scrape(state):
    """Loads the main page (today + list of dates), then only a few date pages per
    run: dates never seen before, plus a couple of others in rotation. This keeps
    requests low so the site doesn't block us."""
    today = datetime.now(TZ).strftime("%Y%m%d")
    known_dates = set((state or {}).get("dates", []))
    cursor = (state or {}).get("rotate_cursor", 0)
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH") or None,
                                    args=["--disable-http2"])  # the site drops HTTP/2 connections
        page = browser.new_page(user_agent=UA, locale="en-US")
        page.route("**/*", lambda r: r.abort() if r.request.resource_type in ("image", "media", "font")
                   else r.continue_())
        first = load(page, CINEMA_URL, SHOWTIMES_JS)
        days, all_dates = {}, [today]
        soon = None
        if first:
            days[today] = {"label": "Today", "movies": first["movies"]}
            others = [d for d in first["dates"] if d["code"] and d["code"] != today]
            all_dates += [d["code"] for d in others]
            new = [d for d in others if d["code"] not in known_dates]
            old = [d for d in others if d["code"] in known_dates]
            pick = []
            if old:
                cursor %= len(old)
                pick = (old[cursor:] + old[:cursor])[:ROTATE_PER_RUN]
                cursor += ROTATE_PER_RUN
            if not state:  # first run: just a couple of dates; the rest get filled in quietly later
                new, pick = [], others[:ROTATE_PER_RUN]
            for d in new + pick:
                time.sleep(4)
                r = load(page, d["url"], SHOWTIMES_JS)
                if r is not None:
                    days[d["code"]] = {"label": d["label"], "movies": r["movies"]}
            # Coming Soon changes rarely: check it about once every 3 hours.
            if not state or datetime.now(TZ).hour % 3 == 0 and datetime.now(TZ).minute < 30:
                time.sleep(4)
                soon = load(page, COMING_SOON_URL, COMING_SOON_JS)
        browser.close()
    return today, first, days, soon, all_dates, cursor


def send_email(title, message, url=None):
    import smtplib
    from email.message import EmailMessage
    msg = EmailMessage()
    msg["Subject"] = title
    msg["From"] = f"VOX Tracker <{SMTP_USER}>"
    msg["To"] = ", ".join(EMAIL_TO)
    msg.set_content(message + (f"\n\nBook / details: {url}" if url else "")
                    + "\n\n- Sent automatically by VOX tracker")
    try:
        if SMTP_PORT == 465:
            server = smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=30)
        else:
            server = smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=30)
            if SMTP_PORT == 587:
                server.starttls()
        with server:
            if SMTP_PASSWORD:
                server.login(SMTP_USER, SMTP_PASSWORD)
            server.send_message(msg)
    except Exception as e:
        print("  email send failed:", e)


def notify(title, message, url=None, tags="movie_camera", priority="default"):
    print(f"[notify] {title}: {message}")
    if EMAIL_TO and SMTP_USER:
        send_email(title, message, url)
    if not NTFY_TOPIC:
        return
    req = urllib.request.Request(f"{NTFY_SERVER.rstrip('/')}/{NTFY_TOPIC}",
                                 data=message.encode("utf-8"), method="POST")
    # Header values must be latin-1; ntfy accepts RFC 2047 for UTF-8 titles.
    try:
        title.encode("latin-1")
        req.add_header("Title", title)
    except UnicodeEncodeError:
        import base64
        req.add_header("Title", "=?UTF-8?B?" + base64.b64encode(title.encode()).decode() + "?=")
    req.add_header("Tags", tags)
    req.add_header("Priority", priority)
    if url:
        req.add_header("Click", url)
    try:
        urllib.request.urlopen(req, timeout=20).read()
    except Exception as e:
        print("  ntfy send failed:", e)


def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return None


def save(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=1, ensure_ascii=False, sort_keys=True)


def nice_date(code, label):
    try:
        d = datetime.strptime(code, "%Y%m%d")
        return f"{label} ({d.strftime('%a %d %b')})" if label in ("Today", "Tomorrow") else d.strftime("%a %d %b")
    except ValueError:
        return label


def norm(text):
    return " ".join(re.sub(r"[^a-z0-9\u0600-\u06ff]+", " ", (text or "").lower()).split())


def load_watchlist():
    """One keyword per line; lines starting with # are ignored. A movie matches if
    any keyword appears in its title or web address (case/punctuation ignored)."""
    try:
        with open(WATCHLIST_FILE, encoding="utf-8") as f:
            return [norm(l) for l in f if l.strip() and not l.strip().startswith("#") and norm(l)]
    except FileNotFoundError:
        return []


def matches(watch, title, slug=""):
    hay = f" {norm(title)} {norm(slug)} "
    return any(f" {k}" in hay for k in watch)  # keyword must start at a word


def main():
    old = load_state()
    today, first, days, soon, all_dates, cursor = scrape(old)

    if "--dump" in sys.argv:
        print(json.dumps({"dates": all_dates, "days": days, "coming_soon": soon}, indent=1, ensure_ascii=False))
        return

    if not first or not first["movies"]:
        print("Showtimes page could not be read (site down, blocked or layout changed).")
        if not (old or {}).get("scrape_failed"):
            notify("VOX tracker: can't read the site",
                   "The VOX site didn't respond to the tracker. It will keep retrying every 30 minutes "
                   "and tell you when it works.", CINEMA_URL, tags="warning")
            old = old or {"never_worked": True}
            old["scrape_failed"] = True
            save(old)
        return

    # Flatten what we saw this run.
    seen_titles, sessions_now = {}, {}
    for code, day in days.items():
        for m in day["movies"]:
            seen_titles[m["slug"]] = m["title"]
            for s in m["sessions"]:
                sessions_now[s["id"]] = {"slug": m["slug"], "date": code, "label": day["label"], **s}

    now_iso = datetime.now(TZ).isoformat(timespec="seconds")
    if old is not None and old.get("never_worked"):
        old = None  # earlier runs only ever failed: treat this as the first real run
    first_run = old is None
    old = old or {"movies": {}, "sessions": {}, "coming_soon": {}}

    # State keeps everything ever seen (until its date passes), so a page that
    # fails to load one run doesn't cause false "new" alerts the next run.
    old_dates, loaded_before = set(old.get("dates", [])), set(old.get("loaded", []))
    alertable = {d for d in days if d in loaded_before or d not in old_dates}
    alert_slugs = {m["slug"] for d in alertable for m in days[d]["movies"]}
    movies = dict(old.get("movies", {}))
    stale = (datetime.now(TZ) - timedelta(days=21)).isoformat()
    new_movies = [s for s in seen_titles if s in alert_slugs
                  and (s not in movies or movies[s].get("last_seen", "") < stale)]
    for slug, title in seen_titles.items():
        movies[slug] = {"title": title, "last_seen": now_iso}

    old_sessions = old.get("sessions", {})
    # Only alert for dates we had already read before, or days that are new to the date bar;
    # a date read for the first time just becomes the baseline.
    new_sessions = [s for sid, s in sessions_now.items() if sid not in old_sessions
                    and (s["date"] in loaded_before or s["date"] not in old_dates)]
    sessions = {sid: d for sid, d in old_sessions.items() if d >= today}
    sessions.update({sid: s["date"] for sid, s in sessions_now.items()})

    coming = dict(old.get("coming_soon", {}))
    new_coming = []
    for c in soon or []:
        if c["slug"] not in coming and old.get("coming_soon_loaded"):
            new_coming.append(c)
        coming[c["slug"]] = c["title"]

    state = {"movies": movies, "sessions": sessions, "coming_soon": coming, "updated": now_iso,
             "dates": sorted(set(all_dates)), "rotate_cursor": cursor,
             "loaded": sorted(d for d in loaded_before | set(days) if d >= today),
             "coming_soon_loaded": bool(old.get("coming_soon_loaded") or soon)}

    watch = load_watchlist()
    state["watchlist"] = watch
    if first_run or watch != old.get("watchlist"):
        # Tell the user what their (new) watchlist currently matches.
        if not watch:
            msg = "Your watchlist is empty, so you won't get any alerts. Add keywords to watchlist.txt in your repo."
        else:
            showing = [f"• {t} ({sum(1 for x in sessions_now.values() if x['slug'] == sl)} showtimes)"
                       for sl, t in seen_titles.items() if matches(watch, t, sl)]
            upcoming = [f"• {t} (coming soon)" for sl, t in coming.items()
                        if matches(watch, t, sl) and sl not in seen_titles]
            found = showing + upcoming
            msg = (f"Keywords: {', '.join(watch)}\n"
                   + ("Matches right now:\n" + "\n".join(found) if found else "Nothing matches yet - you'll be alerted when it does."))
        notify("✅ VOX tracker is working" if first_run else "VOX tracker: watchlist updated", msg[:1500], CINEMA_URL,
               tags="white_check_mark")
        if first_run:
            save(state)
            return

    # Only alert about movies on the watchlist.
    new_movies = [sl for sl in new_movies if matches(watch, seen_titles.get(sl, ""), sl)]
    new_sessions = [x for x in new_sessions if matches(watch, seen_titles.get(x["slug"], ""), x["slug"])]
    new_coming = [c for c in new_coming if matches(watch, c["title"], c["slug"])]

    # 1) Brand-new movie at this cinema.
    for slug in new_movies:
        n = sum(1 for s in sessions_now.values() if s["slug"] == slug)
        first_day = min((s for s in sessions_now.values() if s["slug"] == slug), key=lambda s: s["date"], default=None)
        when = f" from {nice_date(first_day['date'], first_day['label'])}" if first_day else ""
        notify(f"🎬 Now showing: {seen_titles[slug]}",
               f"{seen_titles[slug]} has {n} showtime(s) at {CINEMA_NAME}{when}. Tap to book.",
               f"{BASE}/movies/{slug}", tags="tada", priority="high")

    # 2) New tickets for movies that were already showing.
    by_movie = {}
    for s in new_sessions:
        if s["slug"] not in new_movies:
            by_movie.setdefault(s["slug"], []).append(s)

    def describe(ss):
        out = {}
        for s in sorted(ss, key=lambda s: (s["date"], s["id"])):
            fmt = f" {s['format']}" if s["format"] and s["format"].lower() != "standard" else ""
            out.setdefault(nice_date(s["date"], s["label"]), []).append(s["time"] + fmt)
        return "; ".join(f"{d}: {', '.join(t)}" for d, t in out.items())

    if len(by_movie) > 3:  # e.g. a whole new day was opened: one summary instead of a flood
        lines = [f"• {seen_titles.get(k, k)} ({len(v)})" for k, v in by_movie.items()]
        dates = sorted({nice_date(s["date"], s["label"]) for v in by_movie.values() for s in v})
        notify(f"🎟️ New tickets for {len(by_movie)} movies",
               f"{', '.join(dates)}\n" + "\n".join(lines), CINEMA_URL, tags="ticket", priority="high")
    else:
        for slug, ss in by_movie.items():
            notify(f"🎟️ New tickets: {seen_titles.get(slug, slug)}", describe(ss)[:900],
                   ss[0]["url"] if len(ss) == 1 else CINEMA_URL, tags="ticket", priority="high")

    # 3) New Coming Soon announcements.
    for c in new_coming:
        rel = f" Release date: {c['release']}." if c.get("release") else ""
        notify(f"📅 Coming soon: {c['title']}", f"{c['title']} was added to VOX Coming Soon.{rel}",
               f"{BASE}/movies/{c['slug']}", tags="calendar")

    if old.get("scrape_failed"):
        notify("VOX tracker recovered", "Reading the showtimes page again.", CINEMA_URL,
               tags="white_check_mark", priority="low")
    save(state)


if __name__ == "__main__":
    main()
