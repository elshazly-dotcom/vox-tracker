# VOX Cinemas tracker (City Centre Almaza)

Checks the showtimes page every 30 minutes and sends a phone notification when:
- 🎉 a new movie starts showing at the cinema
- 🎟️ new showtimes or tickets are released for a movie
- 📅 a movie is added to VOX "Coming Soon"

Tapping a notification opens the booking or showtimes page.

## Pick the movies you want: `watchlist.txt`
You only get alerts for movies that match a keyword in **`watchlist.txt`**, with one keyword per line:
```
dune
spider man
avengers
```
- Capital letters and punctuation don't matter, so `spider man` matches "Spider-Man: Brand New Day".
- A keyword must match the start of a word, so `dune` matches "Dune: Part Three" but not "Undunes".
- To edit it, open `watchlist.txt` on GitHub, click the ✏️ pencil, change the list and click **Commit changes**.
  On the next check you'll get a notification listing what your keywords match right now,
  including movies already showing or in Coming Soon.
- If the list is empty, you won't get any alerts.

## Setup (about 5 minutes, free)
1. **Phone:** install the **ntfy** app (iOS App Store or Google Play). Tap **+** and subscribe to a topic
   with a hard-to-guess name, e.g. `vox-` followed by random letters and numbers. Anyone who knows the name can read it.
2. **GitHub:** create a new **private** repo and upload these files (keep the `.github/workflows` folder).
3. In the repo, go to **Settings → Secrets and variables → Actions → New repository secret**.
   Set the name to `NTFY_TOPIC` and the value to your topic name.
4. Go to the **Actions** tab, enable workflows, open **VOX tracker** and click **Run workflow**.
   You should get a "VOX tracker is running" notification. After that it runs every 30 minutes.

## Send alerts to someone else by email (no setup for them)
The recipient doesn't install anything. Alerts arrive as normal emails, and their phone's mail app shows a notification.
1. On the Gmail account that will **send** the alerts, turn on 2-Step Verification and create an
   **App password** at https://myaccount.google.com/apppasswords. Copy the 16-character code.
2. In the repo, go to **Settings → Secrets and variables → Actions** and add:
   - `SMTP_USER`: that Gmail address
   - `SMTP_PASSWORD`: the app password
   - `EMAIL_TO`: the recipient's email (separate several addresses with commas)
3. To send alerts **only** to them, delete the `NTFY_TOPIC` secret. Keep it if you want alerts too.

Tell the recipient to add the sender address to their contacts so the first alert doesn't go to spam.

## How it checks
- Every run loads the main showtimes page, which covers today's showtimes and the date bar.
  A new day appearing in the date bar triggers an immediate check of that day.
- Other days are re-checked 2 at a time in rotation. A run also adds a few seconds between
  page loads, and Coming Soon is checked about every 3 hours. The VOX site blocks visitors
  that load many pages quickly, so the tracker keeps its traffic low.
- The first run only reads a few days. The rest are filled in quietly over the next few runs,
  so they don't set off false "new" alerts.

## Tips
- To watch a different VOX cinema, add `CINEMA: <slug from the URL>` and `CINEMA_NAME` to the workflow's `env:` block.
- Debug what it sees: `pip install playwright && playwright install chromium && python tracker.py --dump`
- If the site is blocked or its layout changes, you get one "scrape failed" alert,
  then a "recovered" alert once it works again.
- GitHub pauses scheduled workflows after 60 days with no repo activity. The tracker commits
  `state.json` whenever something changes, which normally keeps it active.
