# CreatorReach

[![CI](https://img.shields.io/github/actions/workflow/status/jafersathikb48/CreatorReach/ci.yml?branch=main&style=flat-square&label=CI)](https://github.com/jafersathikb48/CreatorReach/actions/workflows/ci.yml) [![License: MIT](https://img.shields.io/badge/License-MIT-yellow?style=flat-square)](LICENSE) ![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white) ![Streamlit](https://img.shields.io/badge/Streamlit-FF4B4B?style=flat-square&logo=streamlit&logoColor=white) ![SQLite](https://img.shields.io/badge/SQLite-003B57?style=flat-square&logo=sqlite&logoColor=white)

A local Streamlit app for creator outreach. It finds YouTube channels and podcasts, scores them, writes a pitch for each one (with an LLM if you have a Groq key), sends the emails and keeps track of who replied.

Leads come from two real sources, the YouTube Data API and Apple's public podcast directory, and everything (leads, pitches, sending history) lives in one local SQLite file. There's also a command-line collector, `collect.py`, that runs the same search code in bulk. A run on 22 and 23 December 2026 saved 5,525 real leads (98 YouTube channels and 5,427 podcasts), 5,471 of them with an email address.

<img src="docs/images/leads.png" alt="Leads tab showing scored leads and stages, filled with fictional sample channels">

*The channels in this screenshot are made up (note the `example.com` addresses) so no real creator's contact details end up in the README. In normal use every lead comes from the YouTube Data API or Apple Podcasts.*

## What it does

The app has four tabs.

**Lead Scraper** searches YouTube or Apple Podcasts by niche or keyword, across several countries at once. It only keeps leads with a usable contact (email, LinkedIn, Instagram or X) and skips ones you've already saved.

**Leads** is a small CRM. You can search, filter by priority, stage or source, page through results, move leads through stages (New → Contacted → Replied → Demo booked → Not interested / Do not contact), add notes and export to Excel or CSV.

**Outreach** is where you review and edit pitches, then send the selected emails. There's a send-a-test-to-myself button, a daily limit, a delay between emails, and a clear reason shown for every failure.

**Settings** holds API keys, SMTP, brand details, sending limits and an optional app password, all saved to your local `.env`.

## Lead scoring

A YouTube channel can score up to 180 points:

| Signal | Max | How |
|---|---|---|
| Subscribers | 65 | Subscriber count; the sweet spot is 10k to 200k |
| Reach | 30 | Total views |
| Country | 25 | Declared country; if there isn't one, the market it was found in gets partial credit |
| Commercial intent | 50 | Whole-word matches for shop, store, merch, course, consulting, sponsor, Patreon, Gumroad or business-enquiry keywords |
| Emailable | 10 | An email is available |

Apple doesn't publish audience numbers, so podcasts top out at 150. Episode count takes the place of subscribers (up to 65, with 200+ episodes earning the most, since that usually means an active, established show), and there's no reach signal. Country, commercial intent (read from the show description and website) and emailable work the same as for YouTube.

A lead is priority A at 125 points or more, for both sources. The threshold is fixed rather than relative, so priorities mean the same thing across searches. It's `PRIORITY_A_THRESHOLD` in `src/database.py`.

## How it works

`app.py` renders the four tabs and `collect.py` is the CLI. Both call into `src/`.

For YouTube, `youtube_client.fetch_leads` searches the chosen markets in rotation, pulls contacts out of channel descriptions, scores each channel with `database.calculate_lead_score`, saves new leads and asks `llm_pipeline` for a pitch for every lead with an email. If the quota runs out it saves a snapshot to resume from, and can fall back to the optional scraper. Any other failure (missing or rejected key, API not enabled, network error) stops the search with a plain-English reason, and leads found up to that point keep their pitches.

For podcasts, `podcast_client.fetch_podcast_leads` searches Apple Podcasts per market, reads each new show's RSS feed up to the first episode to get the description and owner email, and scores it with `database.calculate_podcast_score`.

`database` keeps leads and the paused-search state in one SQLite file and migrates older schemas in place. `llm_pipeline` tries each Groq key and model in turn (a rejected key skips straight to the next key) and falls back to a plain template if none work. `mailer.send_many` sends one message at a time with a delay and a daily cap and reports each result right away so it can be recorded. `config` reads `.env` and environment variables and writes changes back to `.env`.

```text
app.py                  Streamlit UI (4 tabs)
collect.py              Command-line bulk collector, stats and export
src/config.py           Settings + safe .env read/write
src/database.py         SQLite schema, migrations, scoring, CRM queries
src/youtube_client.py   Contact extraction, geo-rotating search, resume, fallback
src/podcast_client.py   Apple Podcasts search, RSS feed header parsing, podcast leads
src/niches.py           Preset niches and markets shared by the app and the CLI
src/llm_pipeline.py     Groq failover + honest template fallback
src/mailer.py           SMTP (STARTTLS/SSL), throttling, daily cap, footer
src/export.py           Spreadsheet-safe export helpers
src/ui.py               Theme and UI helpers
tests/                  Unit tests (no network or API keys needed)
pyproject.toml          Ruff and mypy settings
```

Built with Python 3.10+, Streamlit, `sqlite3`, the YouTube Data API v3 through `google-api-python-client`, Apple's iTunes Search API and podcast RSS feeds (standard library, no key), the Groq SDK (optional), `smtplib`, pandas and openpyxl. `ytscrape` is an optional, unofficial fallback.

## Running it

You need Python 3.10 or newer and a YouTube Data API v3 key (in Google Cloud Console, enable *YouTube Data API v3* and create an API key). A Groq key is optional; without one, pitches come from a plain template. To actually send, you need an SMTP account, and for Gmail or Outlook that means creating an App Password, since your normal password won't work.

```bash
git clone https://github.com/jafersathikb48/CreatorReach.git
cd CreatorReach
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                 # add your keys here or in the Settings tab
streamlit run app.py
```

Then open <http://127.0.0.1:8501>. The server runs headless, so it won't open a tab on its own.

Everything can be set in the Settings tab or in `.env` (see [`.env.example`](.env.example)). Real environment variables override `.env`, which helps with Docker and hosting.

A typical session: put your YouTube key (and Groq and SMTP details, if you have them) into Settings. In Lead Scraper, pick YouTube or Apple Podcasts, choose a niche or type a keyword, pick the markets and a subscriber range (or minimum episodes for podcasts) and hit **Start new search**. Apple Podcasts doesn't need a key. Then filter and sort the results in Leads, and in Outreach edit the pitches, tick who to email, confirm and press **Send selected**. It's worth sending yourself a test first, and **Write missing pitches** fills in leads that don't have one yet.

### YouTube quota

The default quota is 10,000 units a day. A search page costs 100 units, so that's roughly 100 pages a day (the follow-up statistics lookup costs 1 unit and is skipped for channels you've already saved). By default the search adds "business email" to your keyword, which favours channels that publish a contact. In one test that raised contactable channels on the first page from 5 to 12 out of 50. You can switch it off in Lead Scraper.

When the quota runs out, the search is paused and saved, and a **Resume search** button lets you carry on the next day. If you'd rather not wait, there's an optional scraper fallback:

```bash
pip install -r requirements-optional.txt
```

It's unofficial and depends on YouTube's internals, so it may stop working at any point.

### Bulk collection

`collect.py` uses the same search, scoring and pitch code as the app and writes to the same database, so leads you already have are skipped:

```bash
python collect.py youtube --all-niches --markets US GB --max-pages 3   # stops by itself when the quota runs out
python collect.py podcasts --all-niches --markets US GB CA AU          # no key needed
python collect.py podcasts --queries-file my_keywords.txt
python collect.py stats
python collect.py export creatorreach_leads.xlsx                       # or .csv
```

`python collect.py <command> --help` lists every option.

## Sending responsibly

The app tries to make cold outreach less risky, but how you use it is on you.

Every email includes an unsubscribe line and your postal address (set in Settings). When someone replies "unsubscribe", set their stage to **Do not contact** and they'll never be emailed again. The daily limit (counted per UTC day) and the delay between emails are there to protect your mailbox reputation, so start low and warm up a new mailbox slowly. Make sure your outreach follows the laws that apply to you and your recipients, such as CAN-SPAM, GDPR/PECR or CASL.

Emails are only taken from public channel descriptions and links, and from the contact details podcasts publish in their own RSS feeds.

## Security

API keys and the SMTP password are stored in `.env`, which is gitignored and gets tighter file permissions on Linux and macOS. Don't commit `.env` or your `.db` file.

Streamlit listens on `127.0.0.1` by default. If you host the app anywhere other people can reach, set `APP_PASSWORD` (Settings → Access protection) and put it behind HTTPS.

Excel and CSV exports put an apostrophe in front of cells starting with `=`, `+`, `-` or `@`, so channel names and pitches can't run as spreadsheet formulas.

## Tests

```bash
python -m unittest discover -s tests -t . -v
pip install ruff mypy
ruff check .
mypy
```

The tests use a temporary database, a fake YouTube API and mocked SMTP and Groq calls, so they run offline, need no keys and never read your `.env`. They cover contact extraction, YouTube and podcast scoring, RSS parsing, the Apple Podcasts search (with a fake HTTP layer), the CLI, market rotation and resume, quota and network failures, pitch failover and the template, email building and throttling, `.env` handling and the export. GitHub Actions runs Ruff and mypy, then the tests on Python 3.10 to 3.13.

## Limitations

Most creators don't put an email in their description, so only a modest share of YouTube leads are directly emailable. The rest come with a LinkedIn, Instagram or X link for manual outreach.

YouTube's `regionCode` nudges results toward a market but doesn't guarantee the channel is based there.

Podcast scores rely on episode count, country and commercial intent because Apple publishes no audience numbers. Apple also limits search to about 20 requests a minute, so searches are spaced 3 seconds apart. A podcast's email comes from the `itunes:owner` field of its RSS feed (or its description), and some hosts hide it, so not every show is contactable.

Sending runs inside the browser session, so keep the tab open while a batch is going out.

## License

[MIT](LICENSE). Made by [Jafer Sathik B](https://github.com/jafersathikb48).
