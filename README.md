<div align="center">

# CreatorReach

**Find YouTube creators and podcasts, score them, write personalised pitches with AI, send outreach and track replies, all from one local Streamlit app.**

[![CI](https://img.shields.io/github/actions/workflow/status/jafersathikb48/CreatorReach/ci.yml?branch=main&style=flat-square&label=CI)](https://github.com/jafersathikb48/CreatorReach/actions/workflows/ci.yml) [![License: MIT](https://img.shields.io/badge/License-MIT-yellow?style=flat-square)](LICENSE) ![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white) ![Streamlit](https://img.shields.io/badge/Streamlit-FF4B4B?style=flat-square&logo=streamlit&logoColor=white) ![SQLite](https://img.shields.io/badge/SQLite-003B57?style=flat-square&logo=sqlite&logoColor=white)

[Overview](#overview) · [Features](#features) · [Lead Scoring](#lead-scoring) · [Getting Started](#getting-started) · [Usage](#usage) · [Responsible Sending](#sending-email-responsibly) · [Limitations](#limitations)

</div>

---

## Overview

CreatorReach is a local web app for creator outreach. Run it with `streamlit run app.py` and open it in your browser. Leads, pitches and sending history live in a single local SQLite file. Leads come from two real sources: the YouTube Data API and Apple's public podcast directory. A command-line collector (`collect.py`) runs the same search code in bulk.

## Features

| Tab | What you get |
|---|---|
| **Lead Scraper** | Search YouTube or Apple Podcasts by niche or keyword across several countries at once. Only leads with a usable contact (email, LinkedIn, Instagram or X) are kept, and leads you already saved are skipped. |
| **Leads** | A lightweight CRM: search, filter by priority, stage or source, paginate, move leads through stages (New → Contacted → Replied → Demo booked → Not interested / Do not contact), add notes, export to Excel or CSV. |
| **Outreach** | Review and edit AI pitches inline, then send selected emails with a test-to-myself button, a daily limit, a delay between emails and a clear reason for every failure. |
| **Settings** | API keys, SMTP, brand details, sending limits and an optional app password. Everything is saved to your local `.env`. |

## Screenshots

<img src="docs/images/leads.png" alt="Leads tab showing scored leads and stages, filled with fictional sample channels">

*The channels in this screenshot are fictional placeholders (note the `example.com` addresses), used so no real creator's contact details appear here. In normal use every lead comes from the YouTube Data API or Apple Podcasts.*

### Lead Scoring

A YouTube channel can earn up to **180 points**. The points from these rules are added together to give the lead's total score.

| Signal | Maximum | Notes |
|---|---|---|
| Subscribers | 65 | Based on subscriber count; sweet spot 10k to 200k |
| Reach | 30 | Based on total views |
| Country | 25 | Based on declared country; if none is declared, the market it was found in earns partial credit |
| Commercial intent | 50 | Shop, store, merch, course, consulting, sponsor, Patreon, Gumroad or business-enquiry keywords, matched as whole words |
| Directly emailable | 10 | When an email is available |

A podcast can earn up to **150 points**. Apple publishes no audience figures, so the episode count stands in for subscribers and there is no reach signal:

| Signal | Maximum | Notes |
|---|---|---|
| Episodes | 65 | 200+ episodes earn the most; a sign of an active, established show |
| Country | 25 | Same rules as for YouTube |
| Commercial intent | 50 | Same keywords as for YouTube, read from the show description and website |
| Directly emailable | 10 | When an email is available |

**Priority A = score of 125 or more** for both sources. The threshold is absolute, so priorities are comparable across searches. It lives in `src/database.py` (`PRIORITY_A_THRESHOLD`).

## Tech Stack

| Area | Tools |
|---|---|
| Language | Python 3.10+ |
| Interface | Streamlit |
| Storage | SQLite (standard library `sqlite3`) |
| Lead sourcing | YouTube Data API v3 via `google-api-python-client`; Apple's iTunes Search API and podcast RSS feeds (standard library, no key); `ytscrape` as an optional, unofficial fallback |
| AI pitches | Groq SDK (optional) |
| Email | `smtplib` over STARTTLS or SSL |
| Data and export | pandas, openpyxl |
| Quality | `unittest`, Ruff, mypy, GitHub Actions |

## Architecture

`app.py` renders four Streamlit tabs and `collect.py` is a command-line collector; both call into `src/`:

| Stage | How it works |
|---|---|
| **Sourcing** | `youtube_client.fetch_leads` searches the selected markets in rotation, extracts contacts from channel descriptions, scores each channel with `database.calculate_lead_score`, stores new leads and asks `llm_pipeline` for a pitch for every lead that has an email. When the quota runs out it saves a resume snapshot and can fall back to the optional scraper. Any other failure (missing or rejected key, API not enabled, network error) stops the search with a plain-English reason, and the leads found before it keep their pitches. `podcast_client.fetch_podcast_leads` searches Apple Podcasts per market, reads each new show's RSS feed up to the first episode for its description and owner email, and scores it with `database.calculate_podcast_score`. |
| **Storage** | `database` keeps leads and the paused-search state in one SQLite file and migrates older schemas in place. The Leads and Outreach tabs read and update the same table. |
| **Pitches** | `llm_pipeline` tries each Groq key and model in turn (a rejected key skips straight to the next key) and uses a plain template when none works. |
| **Sending** | `mailer.send_many` sends one message at a time with a delay and a daily cap and reports each result straight away, so `database` can record it. |
| **Settings** | `config` reads `.env` and environment variables and writes changes back to `.env`. |

### Project Structure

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

## Getting Started

### Prerequisites

Python 3.10 or newer, plus:

- **YouTube Data API v3 key:** Google Cloud Console → enable *YouTube Data API v3* → create an API key.
- **Groq API key(s)** *(optional)*: for AI-written pitches. Without one, a plain template is used.
- **SMTP account** *(only to send)*: for Gmail or Outlook create an *App Password*; your normal password will not work.

### Installation

```bash
git clone https://github.com/jafersathikb48/CreatorReach.git
cd CreatorReach
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                 # then add your keys (or use the Settings tab)
streamlit run app.py
```

Open <http://127.0.0.1:8501> in your browser. The server runs headless, so it does not open a tab by itself.

### Configuration

All settings can be set in the Settings tab or in `.env`; see [`.env.example`](.env.example). Real environment variables override `.env`, which is handy for Docker and hosting.

### Optional: Scraper Fallback

The default YouTube API quota (10,000 units/day) allows roughly 100 search pages per day (100 units each; the follow-up statistics lookup costs 1 unit and is skipped for channels you already saved). By default the search adds "business email" to your keyword, which favours channels that publish a contact: in one test it raised contactable channels on the first page from 5 to 12 of 50. You can turn it off in the Lead Scraper. When it runs out, the search is **paused and saved**, and you can resume the next day. For a quota-free fallback, install the optional package:

```bash
pip install -r requirements-optional.txt
```

> It is unofficial, depends on YouTube internals and may stop working. Treat it as a convenience, not a guarantee.

## Usage

1. Open **Settings** and enter your YouTube API key. Add Groq key(s) for AI pitches and your SMTP details if you want to send email.
2. In **Lead Scraper**, choose **YouTube** or **Apple Podcasts**, pick a niche or type a keyword, choose the geo markets and the subscriber range (or minimum episodes for podcasts), then press **Start new search**. If the YouTube quota runs out, a **Resume search** button appears so you can continue the next day. Apple Podcasts needs no key.
3. In **Leads**, filter the saved channels, change a lead's stage, add notes and export the filtered list to Excel or CSV.
4. In **Outreach**, edit pitches inline, tick the leads to email, confirm the checkbox and press **Send selected**. Use **Send test to myself** first and **Write missing pitches** for leads that have none.

### Bulk collection from the command line

`collect.py` uses the same search, scoring and pitch code as the app and saves to the same database, so leads already saved are skipped:

```bash
python collect.py youtube --all-niches --markets US GB --max-pages 3   # stops by itself when the quota runs out
python collect.py podcasts --all-niches --markets US GB CA AU          # no key needed
python collect.py podcasts --queries-file my_keywords.txt
python collect.py stats
python collect.py export creatorreach_leads.xlsx                       # or .csv
```

Run `python collect.py <command> --help` for every option.

## Sending Email Responsibly

CreatorReach is built to make cold outreach less risky, but you are responsible for how you use it.

- Every email carries an unsubscribe line and your postal address (set it in Settings). Reply "unsubscribe", then set the lead's stage to **Do not contact**; those leads are never emailed.
- A **daily limit** (counted per UTC day) and a **delay between emails** protect your mailbox reputation. Start low and warm up a new mailbox slowly.
- Use **Send test to myself** before a real batch.
- Make sure outreach complies with the laws that apply to you and your recipients (for example CAN-SPAM, GDPR/PECR, CASL).
- Emails are only taken from public channel descriptions and links, and from the contact details podcasts publish in their own RSS feeds.

## Security

- API keys and the SMTP password are stored in `.env` (git-ignored, file permissions tightened on Linux and macOS).
- By default Streamlit listens on `127.0.0.1` only. If you host the app anywhere reachable by others, **set `APP_PASSWORD`** (Settings → Access protection) and put it behind HTTPS.
- Never commit `.env` or your `.db` file.
- Excel and CSV exports prefix cells that start with `=`, `+`, `-` or `@` with an apostrophe, so channel names and pitches cannot run as spreadsheet formulas.

## Testing

```bash
python -m unittest discover -s tests -t . -v
pip install ruff mypy
ruff check .
mypy
```

The tests use a temporary database, a fake YouTube API and mocked SMTP and Groq calls, so they run offline with no API keys and never read your `.env`. They cover contact extraction, YouTube and podcast scoring, RSS feed parsing, the Apple Podcasts search (with a fake HTTP layer), the command-line collector, the market rotation and resume logic, quota and network failures, pitch failover and the template, email building and throttling, `.env` handling and the spreadsheet export. GitHub Actions runs Ruff and mypy, then the tests on Python 3.10 to 3.13 (`.github/workflows/ci.yml`). Lint and type-check settings live in `pyproject.toml`.

## Limitations

- Most creators do not publish an email in their description, so expect a modest share of leads to be directly emailable; the rest come with a LinkedIn, Instagram or X link for manual outreach.
- YouTube's `regionCode` biases search results toward a market; it does not guarantee the channel is based there.
- Apple publishes no podcast audience numbers, so podcast scores rely on episode count, country and commercial intent. Apple also limits its search to roughly 20 requests a minute, so searches are spaced 3 seconds apart.
- A podcast's email comes from the `itunes:owner` field of its RSS feed (or its description). Some hosts hide it, so not every show is contactable.
- Sending runs inside the browser session, so keep the tab open while a batch is going out.

## License

Released under the [MIT License](LICENSE).

## Author

**Jafer Sathik B** · [@jafersathikb48](https://github.com/jafersathikb48)
