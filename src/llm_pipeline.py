"""Pitch generation: Groq with multi-key / multi-model failover and an honest template fallback."""

from __future__ import annotations

import logging
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Tuple

from src.config import get_settings

logger = logging.getLogger(__name__)

# Tried in order for each key. Unknown / retired model IDs just fail over to the next.
FALLBACK_MODELS = (
    "llama-3.3-70b-versatile",
    "llama-3.1-8b-instant",
    "openai/gpt-oss-20b",
    "openai/gpt-oss-120b",
)

STOPWORDS = {
    "about", "after", "also", "been", "being", "between", "channel", "check", "click",
    "collab", "collaboration", "contact", "content", "creator", "daily", "email", "every",
    "follow", "from", "have", "here", "https", "into", "just", "like", "link", "make",
    "more", "official", "please", "subscribe", "their", "there", "these", "this", "that",
    "video", "videos", "watch", "website", "welcome", "what", "when", "where", "with",
    "would", "your", "yours", "youtube", "business", "free", "best", "new", "get",
    "http", "www", "com", "org", "net", "mail", "gmail", "outlook", "hello", "thanks",
    "inquiries", "inquiry", "enquiries", "instagram", "twitter", "facebook",
    "podcast", "podcasts", "episode", "episodes", "show", "shows", "listen", "host", "hosted",
    # common short English words that the tokenizer would otherwise rank as topics
    "and", "the", "for", "you", "are", "our", "all", "can", "how", "who", "why", "its", "was",
    "has", "had", "not", "but", "out", "his", "her", "him", "she", "they", "them", "then", "than",
    "one", "two", "now", "any", "each", "some", "most", "much", "many", "very", "will", "can't",
    "don", "want", "need", "help", "join", "weekly", "week", "through", "over",
    "people", "world", "life", "time", "real", "talk", "talks", "conversations", "stories",
    "interviews", "guests", "which", "while", "those", "other", "what's", "it's", "let",
    "lets", "use", "way", "ways", "tips", "top", "may", "own", "via", "per", "helping",
}

NICHE_SEEDS = {
    "fitness", "health", "workout", "nutrition", "tech", "saas", "software", "startup",
    "marketing", "agency", "finance", "fintech", "crypto", "web3", "reviews", "gaming",
    "education", "coaching", "realestate", "ecommerce", "brand", "growth", "b2b",
    "ai", "devtools", "productivity", "design", "travel", "beauty",
}


def _system_prompt() -> str:
    s = get_settings()
    return (
        f"You are an expert B2B outreach writer for {s.brand_name}, {s.brand_description}. "
        "Write concise, professional cold emails. Avoid hype and fluff. Never invent facts "
        "about the recipient and never claim to have watched, followed or used their content "
        "unless the provided context states it."
    )


# What each lead source is called in prompts and in the template email
_KINDS = {"youtube": ("YouTube channel", "channel"), "podcast": ("podcast", "show")}


def _kind(source: str) -> Tuple[str, str]:
    return _KINDS.get((source or "youtube").lower(), _KINDS["youtube"])


def _build_user_prompt(channel_name: str, channel_description: str, source: str = "youtube") -> str:
    s = get_settings()
    long_name, short_name = _kind(source)
    context = (channel_description or "").strip()[:1200] or "No description available."
    return (
        f"Write a personalized 3-sentence cold email from {s.brand_name} to the {long_name} "
        f'"{channel_name}".\n\n'
        f"Description of the {short_name} (only source of facts about them):\n{context}\n\n"
        "Requirements:\n"
        "- Exactly 3 sentences.\n"
        "- Sentence 1: a specific, true observation drawn only from the description above.\n"
        f"- Sentence 2: one line on how {s.brand_name} could help a {short_name} like theirs.\n"
        "- Sentence 3: a soft call to action (short call or reply).\n"
        "- No placeholders like [Name], no subject line, no greeting, no signature."
    )


def _clean_pitch(text: str) -> str:
    text = (text or "").strip()
    text = re.sub(r"^(subject|re)\s*:.*\n+", "", text, flags=re.IGNORECASE)
    text = text.strip().strip('"').strip()
    return text


def _call_groq(api_key: str, model: str, channel_name: str, channel_description: str, source: str = "youtube") -> str:
    from groq import Groq  # lazy: keeps imports light and the module testable

    client = Groq(api_key=api_key)
    response = client.chat.completions.create(
        model=model,
        temperature=0.6,
        max_tokens=400,
        messages=[
            {"role": "system", "content": _system_prompt()},
            {"role": "user", "content": _build_user_prompt(channel_name, channel_description, source)},
        ],
    )
    content = response.choices[0].message.content if response.choices else None
    cleaned = _clean_pitch(content or "")
    if not cleaned:
        raise RuntimeError("Empty response from Groq")
    return cleaned


def _is_auth_error(exc: Exception) -> bool:
    """True for an invalid or revoked API key (groq.AuthenticationError or HTTP 401)."""
    if type(exc).__name__ in ("AuthenticationError", "PermissionDeniedError"):
        return True
    return getattr(exc, "status_code", None) in (401, 403)


def extract_niche_keywords(channel_description: str, limit: int = 3, channel_name: str = "") -> List[str]:
    """Pull up to `limit` niche keywords from a channel description.

    Words from the channel's own name (often a person's name) are skipped unless they
    are a known niche word, so "Jane Doe Fitness" gives "fitness", not "jane".
    """
    name_words = set(re.findall(r"[a-z][a-z0-9+]{2,}", (channel_name or "").lower())) - NICHE_SEEDS
    text = (channel_description or "").lower()
    text = re.sub(r"https?://\S+|www\.\S+|[\w.+-]+@[\w.-]+", " ", text)
    tokens = re.findall(r"[a-z][a-z0-9+]{2,}", text)

    counts: Counter[str] = Counter()
    for tok in tokens:
        if tok in STOPWORDS or tok in name_words or tok.isdigit():
            continue
        counts[tok] += 3 if tok in NICHE_SEEDS else 1

    ranked = [w for w, _ in counts.most_common(12)]
    keywords: List[str] = []
    for word in ranked:
        if word in NICHE_SEEDS and word not in keywords:
            keywords.append(word)
        if len(keywords) >= limit:
            break
    if len(keywords) < 2:
        for word in ranked:
            if word not in keywords:
                keywords.append(word)
            if len(keywords) >= limit:
                break
    return keywords[:limit]


def template_pitch(channel_name: str, channel_description: str, source: str = "youtube") -> str:
    """Fallback 3-sentence email. Makes no claims about the recipient we cannot back up."""
    s = get_settings()
    short_name = _kind(source)[1]
    kws = extract_niche_keywords(channel_description, limit=2, channel_name=channel_name)
    name = (channel_name or f"your {short_name}").strip()
    if len(kws) >= 2:
        topic = f"{kws[0]} and {kws[1]}"
    elif kws:
        topic = kws[0]
    else:
        topic = ""
    opener = (
        f"I came across {name} while researching {short_name}s in the {topic} space."
        if topic
        else f"I came across {name} while researching creators in your niche."
    )
    return (
        f"{opener} "
        f"{s.brand_name} is {s.brand_description}, and I think it could be a good fit for a {short_name} like yours. "
        "If it's useful, I'd be glad to share a short walkthrough - would you be open to a quick reply or call?"
    )


def generate_pitch(
    channel_name: str,
    channel_description: str,
    errors: Optional[List[str]] = None,
    source: str = "youtube",
) -> Tuple[str, bool]:
    """
    Return (pitch, is_fallback). is_fallback=True means Groq was unavailable and the
    template was used. Failure reasons are appended to `errors` (if given) and logged.
    """
    keys = get_settings().groq_keys()
    sink = errors if errors is not None else []
    if not keys:
        sink.append("No Groq API key configured")
    for key_index, api_key in enumerate(keys):
        for model in FALLBACK_MODELS:
            try:
                return _call_groq(api_key, model, channel_name, channel_description, source), False
            except Exception as exc:  # noqa: BLE001 - intentional broad failover
                msg = f"key[{key_index}]/{model}: {exc}"
                sink.append(msg)
                logger.warning("Groq failed: %s", msg)
                if _is_auth_error(exc):
                    break  # a rejected key fails for every model: go straight to the next key
    return template_pitch(channel_name, channel_description, source), True


def generate_pitches_bulk(
    leads: List[Dict[str, Any]],
    max_workers: int = 4,
) -> Dict[str, Dict[str, Any]]:
    """
    Generate pitches for many leads concurrently.
    Returns {channel_id: {"pitch": str, "fallback": bool, "error": str}}.
    """
    results: Dict[str, Dict[str, Any]] = {}

    def work(lead: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
        errors: List[str] = []
        pitch, fallback = generate_pitch(
            lead.get("channel_name", ""), lead.get("description", ""), errors, lead.get("source") or "youtube"
        )
        return lead["channel_id"], {
            "pitch": pitch,
            "fallback": fallback,
            "error": errors[-1] if errors else "",
        }

    if not leads:
        return results
    with ThreadPoolExecutor(max_workers=max(1, min(max_workers, len(leads)))) as pool:
        for channel_id, payload in pool.map(work, leads):
            results[channel_id] = payload
    return results
