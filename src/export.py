"""Helpers for writing lead data to spreadsheets safely."""

from __future__ import annotations

from typing import Any, Dict, List

import pandas as pd

from src.database import primary_contact

# Excel, LibreOffice and Google Sheets run cells that start with one of these characters
# as formulas. Channel names and pitches come from the public internet, so they are untrusted.
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def neutralize_formula(value: Any) -> Any:
    """Prefix text that a spreadsheet would run as a formula with an apostrophe."""
    if isinstance(value, str) and value.startswith(_FORMULA_PREFIXES):
        return "'" + value
    return value


def safe_export_frame(frame: Any) -> Any:
    """Return a copy of a pandas DataFrame with every text cell neutralised."""
    return frame.apply(lambda column: column.map(neutralize_formula))


def leads_dataframe(leads: List[Dict[str, Any]], include_pitch: bool = False) -> pd.DataFrame:
    """One row per lead with a readable contact column, in a stable column order."""
    cols = [
        "channel_name", "source", "priority", "lead_score", "Monetized?", "country", "subscriber_count",
        "avg_views", "contact", "email", "linkedin", "instagram", "twitter", "profile_url", "stage",
        "email_status", "channel_id",
    ]
    if include_pitch:
        cols.insert(-1, "pitch_draft")
    if not leads:
        return pd.DataFrame(columns=cols)
    rows = []
    for lead in leads:
        row = dict(lead)
        row["contact"] = primary_contact(lead)
        row["Monetized?"] = "Yes" if int(lead.get("has_monetization") or 0) else "No"
        rows.append(row)
    df = pd.DataFrame(rows)
    return df[[c for c in cols if c in df.columns]]
