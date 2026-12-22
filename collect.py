"""Collect leads in bulk from the command line, with the same search code as the app.

Examples:
    python collect.py youtube --query "saas reviews" --markets US GB --max-new 200
    python collect.py youtube --all-niches --max-pages 5
    python collect.py podcasts --all-niches --markets US GB CA AU
    python collect.py stats
    python collect.py export creatorreach_leads.xlsx

Leads go into the same SQLite database the app uses (DATABASE_PATH), so channels and
shows already saved are skipped and every run only adds new leads.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import List, Optional

from src.database import count_leads, get_stats, init_db, query_leads
from src.export import leads_dataframe, safe_export_frame
from src.niches import B2B_NICHES
from src.podcast_client import fetch_podcast_leads
from src.youtube_client import (
    DEFAULT_MAX_SUBS,
    DEFAULT_MIN_SUBS,
    MAX_SEARCH_PAGES,
    QuotaExceededError,
    SearchError,
    fetch_leads,
)


def _progress(_pct: float, message: str) -> None:
    print(f"  {message}", file=sys.stderr, flush=True)


def _queries(args: argparse.Namespace) -> List[str]:
    queries = list(args.query or [])
    if args.queries_file:
        lines = Path(args.queries_file).read_text(encoding="utf-8").splitlines()
        queries += [line.strip() for line in lines if line.strip() and not line.startswith("#")]
    if args.all_niches:
        queries += B2B_NICHES
    unique = list(dict.fromkeys(queries))
    if not unique:
        raise SystemExit("Give at least one --query, a --queries-file or --all-niches.")
    return unique


def collect_youtube(args: argparse.Namespace) -> int:
    added = 0
    for query in _queries(args):
        remaining = args.max_new - added
        if remaining <= 0:
            break
        print(f"YouTube: {query!r}", file=sys.stderr)
        try:
            leads, _state, _fallback = fetch_leads(
                query,
                min_subs=args.min_subs,
                max_subs=args.max_subs,
                max_results=min(remaining, args.per_query),
                region_codes=args.markets,
                progress_callback=_progress,
                max_pages=args.max_pages,
                use_fallback=False,
                contact_hint=not args.no_contact_hint,
            )
        except QuotaExceededError as exc:
            added += len(exc.leads)
            print(f"YouTube API quota used up after {added} new lead(s); run again after the daily reset.")
            return added
        except SearchError as exc:
            added += len(exc.leads)
            print(f"Search stopped: {exc}")
            return added
        added += len(leads)
        print(f"  +{len(leads)} (total new this run: {added})", file=sys.stderr)
    return added


def collect_podcasts(args: argparse.Namespace) -> int:
    added = 0
    for query in _queries(args):
        remaining = args.max_new - added
        if remaining <= 0:
            break
        print(f"Apple Podcasts: {query!r}", file=sys.stderr)
        try:
            leads = fetch_podcast_leads(
                query,
                region_codes=args.markets,
                max_results=min(remaining, args.per_query),
                min_episodes=args.min_episodes,
                progress_callback=_progress,
            )
        except SearchError as exc:
            added += len(exc.leads)
            print(f"Search stopped: {exc}")
            return added
        added += len(leads)
        print(f"  +{len(leads)} (total new this run: {added})", file=sys.stderr)
    return added


def export(path: str) -> int:
    rows, _ = query_leads(limit=None)
    frame = safe_export_frame(leads_dataframe(rows, include_pitch=True))
    target = Path(path)
    if target.suffix.lower() == ".csv":
        frame.to_csv(target, index=False, encoding="utf-8")
    else:
        frame.to_excel(target, index=False, sheet_name="leads")
    print(f"Wrote {len(rows)} lead(s) to {target}")
    return len(rows)


def print_stats() -> None:
    stats = get_stats()
    by_source = {}
    for source in ("youtube", "podcast"):
        _, by_source[source] = query_leads(sources=[source], limit=1)
    _, emailable = query_leads(email_only=True, limit=1)
    print(
        f"{stats['total']} lead(s): {by_source['youtube']} YouTube, {by_source['podcast']} podcast · "
        f"{emailable} with an email · {stats['priority_a']} Priority A"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    def add_search_options(p: argparse.ArgumentParser) -> None:
        p.add_argument("--query", action="append", help="search keyword (repeatable)")
        p.add_argument("--queries-file", help="text file with one keyword per line")
        p.add_argument("--all-niches", action="store_true", help="also search every preset niche from the app")
        p.add_argument("--markets", nargs="+", default=["US", "GB"], help="ISO country codes (default: US GB)")
        p.add_argument("--max-new", type=int, default=500, help="stop after this many new leads (default: 500)")
        p.add_argument("--per-query", type=int, default=200, help="new leads to take from one keyword (default: 200)")

    yt = sub.add_parser("youtube", help="search YouTube (needs YOUTUBE_API_KEY)")
    add_search_options(yt)
    yt.add_argument("--min-subs", type=int, default=DEFAULT_MIN_SUBS)
    yt.add_argument(
        "--no-contact-hint", action="store_true",
        help='search the keyword as given, without adding "business email"',
    )
    yt.add_argument("--max-subs", type=int, default=DEFAULT_MAX_SUBS)
    yt.add_argument(
        "--max-pages", type=int, default=10,
        help=f"search pages per keyword, 100 quota units each (default: 10, max {MAX_SEARCH_PAGES})",
    )

    pod = sub.add_parser("podcasts", help="search Apple Podcasts (no key needed)")
    add_search_options(pod)
    pod.add_argument("--min-episodes", type=int, default=10, help="skip shows with fewer episodes (default: 10)")

    sub.add_parser("stats", help="count saved leads")
    exp = sub.add_parser("export", help="write every saved lead to .xlsx or .csv")
    exp.add_argument("path")
    return parser


def _utf8_console() -> None:
    """Show show titles and the "·" separators instead of crashing on a non-UTF-8 console."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            reconfigure(encoding="utf-8", errors="replace")


def main(argv: Optional[List[str]] = None) -> int:
    _utf8_console()
    args = build_parser().parse_args(argv)
    init_db()
    if args.command == "youtube":
        print(f"Added {collect_youtube(args)} new YouTube lead(s).")
    elif args.command == "podcasts":
        print(f"Added {collect_podcasts(args)} new podcast lead(s).")
    elif args.command == "export":
        export(args.path)
        return 0
    if args.command == "stats":
        print_stats()
    else:
        print(f"Database now holds {count_leads()} lead(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
