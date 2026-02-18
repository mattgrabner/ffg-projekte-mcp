"""Heuristic mapping from profile/project description to search params."""

from __future__ import annotations

import re

from ffg_mcp.scraper import SearchParams, fetch_filters

# ---------------------------------------------------------------------------
# Stop words (German + English) stripped before building the search keyword
# ---------------------------------------------------------------------------

_STOP_WORDS: frozenset[str] = frozenset({
    # German
    "ich", "bin", "ein", "eine", "einer", "eines", "für", "und", "oder",
    "in", "an", "auf", "der", "die", "das", "ist", "sind", "wir", "uns",
    "mit", "von", "zu", "bei", "im", "am", "als", "auch", "aber", "nicht",
    "mein", "meine", "unser", "unsere", "über", "nach", "vor", "aus",
    "wird", "werden", "haben", "hat", "war", "wir", "sie", "ihr",
    # English
    "i", "am", "a", "an", "the", "for", "and", "or", "in", "at", "on",
    "is", "are", "we", "our", "my", "of", "to", "do", "with", "it", "this",
    "that", "be", "have", "from", "by", "as", "not", "but", "also", "about",
    "its", "their", "they", "he", "she", "us", "who", "which", "what",
    "working", "doing", "looking", "want", "would", "could", "should",
})

# ---------------------------------------------------------------------------
# Pattern → label-fragment pairs for dynamic filter resolution.
# The label_fragment is matched (case-insensitive substring) against the live
# filter option labels fetched from FFG, so no hardcoded IDs are needed.
# ---------------------------------------------------------------------------

_TOPIC_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"\b(digitalisierung|digital|ai|ki|künstliche\s+intelligenz|machine\s+learning|software|data)\b",
            re.I,
        ),
        "digital",
    ),
    (
        re.compile(r"\b(mobilität|mobility|verkehr|transport|automotive|logistik)\b", re.I),
        "mobil",
    ),
    (
        re.compile(
            r"\b(energie|energy|klima|climate|erneuerbar|renewable|solar|wind|wasserstoff|hydrogen)\b",
            re.I,
        ),
        "energie",
    ),
    (
        re.compile(
            r"\b(gesundheit|health|medizin|medical|pharma|lebenswissenschaften|biotech|life\s+science)\b",
            re.I,
        ),
        "gesundheit",
    ),
    (
        re.compile(r"\b(raumfahrt|space|weltraum|luftfahrt|aviation|aerospace)\b", re.I),
        "raumfahrt",
    ),
    (
        re.compile(r"\b(umwelt|environment|nachhaltigkeit|sustainability|ökologie|ecology)\b", re.I),
        "umwelt",
    ),
    (
        re.compile(r"\b(produktion|manufacturing|industrie|industry|fertigung)\b", re.I),
        "produkti",
    ),
    (
        re.compile(r"\b(sicherheit|security|cybersecurity|safety)\b", re.I),
        "sicherheit",
    ),
]

# Target group: each pattern maps to a label fragment searched in live filter options.
# Separated university/FH entries so "university" no longer incorrectly maps to Fachhochschulen.
_TARGET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"\b(sme|kmu|kleine\s+und\s+mittlere|mittelstand|small\s+(and\s+medium)?)\b", re.I
        ),
        "kmu",
    ),
    (
        re.compile(r"\b(startup|start-up|gründer|founder)\b", re.I),
        "startup",
    ),
    (
        re.compile(r"\b(große\s+unternehmen|gu|large\s+(company|enterprise|firm))\b", re.I),
        "große",
    ),
    # University before FH so "university" doesn't fall through to Fachhochschulen
    (
        re.compile(r"\b(universität|university|uni(?!\w))\b", re.I),
        "universit",
    ),
    (
        re.compile(r"\b(fachhochschule|fh(?!\w))\b", re.I),
        "fachhochschule",
    ),
    (
        re.compile(
            r"\b(forschungseinrichtung|forschungsinstitut|research\s+(center|centre|institute|facility))\b",
            re.I,
        ),
        "forschungseinrichtung",
    ),
    (
        re.compile(r"\b(gemeinde|municipality|public\s+sector|öffentlich)\b", re.I),
        "gemeinde",
    ),
]

_SCOPE_NATIONAL = re.compile(r"\b(national|österreich|austria|(?<!\w)at(?!\w))\b", re.I)
_SCOPE_EUROPEAN = re.compile(r"\b(europäisch|european|(?<!\w)eu(?!\w)|international)\b", re.I)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _fuzzy_match_option(label_fragment: str, options: list) -> tuple[str, str] | None:
    """Return (opt.id, opt.label) for the first option whose label contains label_fragment."""
    frag = label_fragment.lower()
    for opt in options:
        if frag in opt.label.lower():
            return opt.id, opt.label
    return None


def _extract_keywords(text: str) -> str:
    """Extract meaningful content words, stripping stop words and short tokens."""
    words = re.findall(r"[A-Za-zÄÖÜäöüß][A-Za-zÄÖÜäöüß0-9\-]*", text)
    content = [w for w in words if w.lower() not in _STOP_WORDS and len(w) > 2]
    return " ".join(content[:6])


# ---------------------------------------------------------------------------
# Main resolution function
# ---------------------------------------------------------------------------

async def resolve_profile_to_params(
    profile_or_project: str,
) -> tuple[SearchParams, dict[str, list[str]]]:
    """Map free-text profile/project description to SearchParams.

    Returns:
        (params, matched) where matched maps dimension display names to the
        resolved label values, so callers can show the user what was inferred.

    Uses live filter data (cached for 1 hour) for ID resolution, so filter
    IDs are always in sync with the FFG site.
    """
    text = (profile_or_project or "").strip()
    if not text:
        return SearchParams(), {}

    filters = await fetch_filters()
    topic_dim = next((d for d in filters if d.param == "field_themenbereich"), None)
    target_dim = next((d for d in filters if d.param == "name"), None)

    params = SearchParams()
    matched: dict[str, list[str]] = {}

    # Scope
    if _SCOPE_NATIONAL.search(text):
        params.field_geltungsbereich = ["817"]
        matched["Geltungsbereich"] = ["National"]
    elif _SCOPE_EUROPEAN.search(text):
        params.field_geltungsbereich = ["816"]
        matched["Geltungsbereich"] = ["Europäisch/International"]

    # Topics – collect ALL matching topics (not just the first)
    topic_ids: list[str] = []
    topic_labels: list[str] = []
    if topic_dim:
        for pattern, frag in _TOPIC_PATTERNS:
            if pattern.search(text):
                result = _fuzzy_match_option(frag, topic_dim.options)
                if result:
                    opt_id, opt_label = result
                    if opt_id not in topic_ids:
                        topic_ids.append(opt_id)
                        topic_labels.append(opt_label)
    if topic_ids:
        params.field_themenbereich = topic_ids
        matched["Thema"] = topic_labels

    # Target group – first match wins (a person belongs to one primary group)
    if target_dim:
        for pattern, frag in _TARGET_PATTERNS:
            if pattern.search(text):
                result = _fuzzy_match_option(frag, target_dim.options)
                if result:
                    opt_id, opt_label = result
                    params.name = [opt_id]
                    matched["Zielgruppe"] = [opt_label]
                    break

    # Keyword built from content words (stop words removed)
    keyword = _extract_keywords(text)
    if keyword:
        params.search = keyword
        matched["Stichwort"] = [keyword]

    return params, matched
