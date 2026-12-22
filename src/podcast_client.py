"""Podcast lead sourcing: Apple's public iTunes Search API plus each show's RSS feed.

No API key is needed. The iTunes Search API finds shows by keyword and market; the
show's own RSS feed supplies the description and, usually, the owner's contact email
(the `itunes:owner` block that podcast directories read).
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional

from src.database import calculate_podcast_score, insert_lead, known_channel_ids, priority_for_score
from src.youtube_client import (
    SearchError,
    _email_ok,
    _finalize_batch,
    _normalize_regions,
    detect_monetization,
    extract_contacts,
    has_contact,
)

ITUNES_SEARCH_URL = "https://itunes.apple.com/search"
USER_AGENT = "CreatorReach/1.0 (+https://github.com/jafersathikb48/CreatorReach)"
MAX_FEED_BYTES = 1_000_000  # the channel header is at the top; episodes are never needed
SEARCH_LIMIT = 200  # the most results the iTunes Search API returns for one query
FEED_WORKERS = 8
SEARCH_PAUSE_SECONDS = 3.0  # Apple allows roughly 20 search calls a minute

_ITUNES = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"

# iTunes reports the store country as an ISO 3166 alpha-3 code
ALPHA3_TO_ALPHA2 = {
    "USA": "US", "GBR": "GB", "CAN": "CA", "AUS": "AU", "IRL": "IE", "NZL": "NZ",
    "IND": "IN", "DEU": "DE", "SGP": "SG", "FRA": "FR", "NLD": "NL", "SWE": "SE",
    "ARE": "AE", "ZAF": "ZA", "PHL": "PH", "BRA": "BR",
}

HttpGet = Callable[[str, int], bytes]
_last_search_at = 0.0  # monotonic time of the last Apple search, shared by every caller


def http_get(url: str, max_bytes: int = MAX_FEED_BYTES) -> bytes:
    """GET a URL (15 s timeout) and return at most `max_bytes` of the body."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=15) as response:
        return response.read(max_bytes)


def _is_http_url(url: str) -> bool:
    return urllib.parse.urlparse(url or "").scheme in ("http", "https")


# --------------------------------------------------------------------------- #
# iTunes Search API
# --------------------------------------------------------------------------- #
def search_url(term: str, country: str, limit: int = SEARCH_LIMIT) -> str:
    params = {
        "term": term,
        "media": "podcast",
        "entity": "podcast",
        "country": country,
        "limit": max(1, min(int(limit), SEARCH_LIMIT)),
    }
    return f"{ITUNES_SEARCH_URL}?{urllib.parse.urlencode(params)}"


def _pace(sleep: Callable[[float], None]) -> None:
    """Keep at least SEARCH_PAUSE_SECONDS between Apple searches, across all searches."""
    global _last_search_at
    wait = _last_search_at + SEARCH_PAUSE_SECONDS - time.monotonic()
    if wait > 0:
        sleep(wait)
    _last_search_at = time.monotonic()


def search_podcasts(
    term: str,
    country: str = "US",
    get: HttpGet = http_get,
    sleep: Callable[[float], None] = time.sleep,
) -> List[Dict[str, Any]]:
    """Shows matching `term` in one Apple Podcasts market (up to 200)."""
    _pace(sleep)
    raw = get(search_url(term, country), 5_000_000)
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise SearchError("Apple returned an unreadable search response. Try again later.") from exc
    results = data.get("results") if isinstance(data, dict) else None
    return [r for r in (results or []) if isinstance(r, dict) and r.get("collectionId")]


# --------------------------------------------------------------------------- #
# RSS feed header
# --------------------------------------------------------------------------- #
def parse_feed_header(data: bytes) -> Dict[str, str]:
    """
    Read the show-level fields of an RSS feed and stop at the first episode.

    Returns title, description, link, author, owner_name, owner_email and
    managing_editor (each '' when missing). Malformed feeds give what was read so far.
    """
    fields = {k: "" for k in ("title", "description", "link", "author", "owner_name", "owner_email", "managing_editor")}
    parser: Any = ET.XMLPullParser(events=("start", "end"))
    path: List[str] = []
    try:
        parser.feed(data)
        for event, elem in parser.read_events():
            tag = str(elem.tag)
            if event == "start":
                path.append(tag)
                if tag == "item":
                    break  # first episode: the show-level fields are all above it
                continue
            if path:
                path.pop()
            text = (elem.text or "").strip()
            parent = path[-1] if path else ""
            if parent == "channel":
                if tag == "title" and not fields["title"]:
                    fields["title"] = text
                elif text and (tag == "description" or (tag == f"{_ITUNES}summary" and not fields["description"])):
                    fields["description"] = text
                elif tag == "link" and text and not fields["link"]:
                    fields["link"] = text
                elif tag == f"{_ITUNES}author" and text:
                    fields["author"] = text
                elif tag == "managingEditor" and text:
                    fields["managing_editor"] = text
            elif parent == f"{_ITUNES}owner":
                if tag == f"{_ITUNES}email" and text:
                    fields["owner_email"] = text
                elif tag == f"{_ITUNES}name" and text:
                    fields["owner_name"] = text
    except ET.ParseError:
        pass  # truncated or malformed feed: keep what was read
    return fields


def fetch_feed_header(feed_url: str, get: HttpGet = http_get) -> Optional[Dict[str, str]]:
    """Show-level fields of a feed, or None when the feed cannot be read."""
    if not _is_http_url(feed_url):
        return None
    try:
        return parse_feed_header(get(feed_url, MAX_FEED_BYTES))
    except (OSError, urllib.error.URLError, ValueError):
        return None


# --------------------------------------------------------------------------- #
# Lead building
# --------------------------------------------------------------------------- #
def _owner_email(feed: Dict[str, str]) -> str:
    for candidate in (feed.get("owner_email", ""), feed.get("managing_editor", "")):
        contacts = extract_contacts(candidate)
        email = contacts.get("email") or ""
        if email and _email_ok(email):
            return email
    return ""


def podcast_to_lead(result: Dict[str, Any], feed: Dict[str, str], region_hint: str = "") -> Optional[Dict[str, Any]]:
    """Turn an iTunes result and its feed header into a lead, or None without a contact."""
    description = feed.get("description") or ""
    link = feed.get("link") or ""
    contacts = extract_contacts(description, extra_links={"website": link} if link else None)
    owner = _owner_email(feed)
    if owner:
        contacts["email"] = owner
    if not has_contact(contacts):
        return None

    episodes = int(result.get("trackCount") or 0)
    country = ALPHA3_TO_ALPHA2.get(str(result.get("country") or "").upper(), "")
    monetized = detect_monetization(description, extra_links={"website": link} if link else None, contacts=contacts)
    score = calculate_podcast_score(
        episode_count=episodes,
        country=country,
        has_monetization=monetized,
        region_hint=region_hint,
        has_email=bool(contacts.get("email")),
    )
    name = str(result.get("collectionName") or feed.get("title") or "Unknown podcast")
    return {
        "channel_id": f"itunes:{result['collectionId']}",
        "channel_name": name,
        "subscriber_count": 0,  # Apple publishes no audience figures
        "avg_views": 0,
        "total_views": 0,
        "email": contacts.get("email") or "",
        "linkedin": contacts.get("linkedin") or "",
        "instagram": contacts.get("instagram") or "",
        "twitter": contacts.get("twitter") or "",
        "country": country,
        "region_hint": (region_hint or "").upper(),
        "lead_score": score,
        "priority": priority_for_score(score),
        "has_monetization": monetized,
        "description": description,
        "pitch_draft": "",
        "email_status": "pending",
        "stage": "new",
        "source": "podcast",
        "profile_url": str(result.get("collectionViewUrl") or "").split("?")[0],
        "episode_count": episodes,
    }


# --------------------------------------------------------------------------- #
# Public entry point
# --------------------------------------------------------------------------- #
def fetch_podcast_leads(
    query: str,
    region_codes: Optional[List[str]] = None,
    max_results: int = 50,
    min_episodes: int = 0,
    progress_callback: Optional[Callable[[float, str], None]] = None,
    get: HttpGet = http_get,
    sleep: Callable[[float], None] = time.sleep,
) -> List[Dict[str, Any]]:
    """
    Search Apple Podcasts in each selected market, keep shows with a contact,
    score and save them, and write pitches for the ones with an email.

    Shows already in the database are skipped. Raises SearchError (with the leads
    saved so far in `.leads`) if Apple's search cannot be reached.
    """
    regions = _normalize_regions(region_codes)
    target = max(1, int(max_results))
    known = known_channel_ids()
    found: List[Dict[str, Any]] = []
    seen: set = set()
    scanned = no_contact = unreadable = 0

    def report(pct: float, msg: str) -> None:
        if progress_callback:
            progress_callback(min(pct, 1.0), msg)

    report(0.02, f"Apple Podcasts · markets {', '.join(regions)}")
    try:
        for region in regions:
            if len(found) >= target:
                break
            candidates = []
            for result in search_podcasts(query, region, get=get, sleep=sleep):
                cid = f"itunes:{result['collectionId']}"
                if cid in seen or cid in known:
                    continue
                seen.add(cid)
                if int(result.get("trackCount") or 0) < min_episodes:
                    continue
                candidates.append(result)

            with ThreadPoolExecutor(max_workers=FEED_WORKERS) as pool:
                feeds = pool.map(lambda r: fetch_feed_header(str(r.get("feedUrl") or ""), get=get), candidates)
                for result, feed in zip(candidates, feeds, strict=True):
                    if len(found) >= target:
                        break
                    scanned += 1
                    if feed is None:
                        unreadable += 1
                        continue
                    lead = podcast_to_lead(result, feed, region_hint=region)
                    if lead is None:
                        no_contact += 1
                        continue
                    insert_lead(lead)
                    found.append(lead)
                    report(
                        0.05 + 0.85 * (len(found) / target),
                        f"{len(found)}/{target} podcasts · market {region} · scanned {scanned}",
                    )
    except SearchError as exc:
        exc.leads = _finalize_batch(found)
        raise
    except (OSError, urllib.error.URLError) as exc:
        status = getattr(exc, "code", None)
        reason = (
            "Apple is rate-limiting searches. Wait a minute and try again."
            if status in (403, 429)
            else "Could not reach the Apple Podcasts search. Check your internet connection and try again."
        )
        raise SearchError(reason, leads=_finalize_batch(found)) from exc

    report(0.92, f"Writing pitches for {len(found)} podcast(s)…")
    ranked = _finalize_batch(found)
    report(1.0, f"Done - {len(ranked)} new podcast(s); {no_contact} without a contact, {unreadable} unreadable feed(s).")
    return ranked
