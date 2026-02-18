"""FFG Grants MCP Server – FastMCP tools for querying FFG foerderungen."""

import asyncio
import logging
import re
import sys
from datetime import date, timedelta
from typing import Any

from fastmcp import FastMCP

from ffg_mcp.models import Grant
from ffg_mcp.scraper import (
    SearchParams,
    fetch_detail_page,
    fetch_listing_page,
    parse_detail,
    parse_filters,
    search_grants as scraper_search_grants,
)
from ffg_mcp.suggest import resolve_profile_to_params

logging.basicConfig(
    level=logging.INFO,
    format="%(name)s %(levelname)s %(message)s",
    stream=sys.stderr,
)
logger = logging.getLogger("ffg_mcp")

mcp = FastMCP(
    "ffg-grants",
    instructions="Query FFG (Austrian Research Promotion Agency) grants from ffg.at/foerderungen",
)


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------

def _format_filters_for_tools(dimensions: list[Any]) -> str:
    """Format filter dimensions as readable text for the agent."""
    lines = []
    for dim in dimensions:
        lines.append(f"\n### {dim.name} (param: {dim.param})")
        for opt in dim.options:
            count = f" ({opt.count} results)" if opt.count is not None else ""
            lines.append(f"- {opt.label} → use value: `{opt.id}`{count}")
    return "\n".join(lines) if lines else "No filters found."


def _format_grant(i: int, g: Grant, snippet_len: int = 300) -> str:
    block = [
        f"{i}. **{g.title}**",
        f"   URL: {g.url}",
        f"   {g.snippet[:snippet_len]}{'…' if len(g.snippet) > snippet_len else ''}",
    ]
    if g.deadline:
        block.append(f"   Einreichzeitraum: {g.deadline}")
    if g.status:
        block.append(f"   Status: {g.status}")
    return "\n".join(block)


# ---------------------------------------------------------------------------
# Deadline helpers
# ---------------------------------------------------------------------------

def _parse_deadline_end(deadline: str) -> date | None:
    """Extract the end date from a deadline string like '01.01.2026 - 30.06.2026'."""
    dates = re.findall(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", deadline)
    if not dates:
        return None
    # Last date in the string is the end date
    day, month, year = dates[-1]
    try:
        return date(int(year), int(month), int(day))
    except ValueError:
        return None


def _filter_by_closing(grants: list[Grant], within_days: int) -> list[Grant]:
    """Keep only grants whose deadline end date falls within the next within_days days."""
    today = date.today()
    cutoff = today + timedelta(days=within_days)
    result = []
    for g in grants:
        if not g.deadline:
            continue
        end = _parse_deadline_end(g.deadline)
        if end and today <= end <= cutoff:
            result.append(g)
    return result


# ---------------------------------------------------------------------------
# Detail-page extraction helpers
# ---------------------------------------------------------------------------

def _extract_section(text: str, *heading_fragments: str) -> str:
    """Extract content under the first heading matching any of the given fragments.

    Returns text from just after the matched heading until the next heading of
    equal or higher level (fewer or equal '#' chars), or end of text.
    Matching is case-insensitive substring on the heading text.
    """
    lines = text.splitlines()
    section_lines: list[str] = []
    in_section = False
    section_level = 0

    for line in lines:
        if in_section:
            m = re.match(r"^(#{1,6})\s", line)
            if m and len(m.group(1)) <= section_level:
                break
            section_lines.append(line)
        else:
            m = re.match(r"^(#{1,6})\s+(.*)", line)
            if m:
                level = len(m.group(1))
                heading_text = m.group(2).lower()
                if any(frag.lower() in heading_text for frag in heading_fragments):
                    in_section = True
                    section_level = level

    return "\n".join(section_lines).strip()


def _detect_cooperation(detail_text: str) -> str:
    """Infer cooperation requirement from a parsed grant detail text.

    Returns one of:
        'Nur Einzelantrag'  – cooperation explicitly forbidden
        'Optional'          – cooperation possible but not required
        'Verpflichtend'     – cooperation with partners is mandatory
        'Unbekannt'         – could not be determined from text
    """
    submission = _extract_section(detail_text, "wie erfolgt die einreichung", "einreichung")
    eligibility = _extract_section(detail_text, "wer wird gefördert")
    haystack = (submission + " " + eligibility).lower()

    if re.search(
        r"kooperation\s+nicht\s+m[öo]glich"
        r"|ausschlie[sß]lich.{0,40}einzelantrag"
        r"|kooperation.{0,40}nicht.{0,15}zul[äa]ssig"
        r"|nur.{0,20}einzelantrag",
        haystack,
    ):
        return "Nur Einzelantrag"

    if re.search(
        r"kooperation\s*\w{0,20}\s*nicht\s+verpflichtend"
        r"|nicht\s+verpflichtend"
        r"|single[- ]firm"
        r"|keine\s+kooperation.{0,20}verpflichtend",
        haystack,
    ):
        return "Optional"

    if re.search(
        r"kooperation\s+erforderlich"
        r"|kooperation.{0,40}zwingend"
        r"|mindestens\s+\d+.{0,30}partner"
        r"|mindestens\s+\d+.{0,30}unternehmen",
        haystack,
    ):
        return "Verpflichtend"

    return "Unbekannt"


# ---------------------------------------------------------------------------
# MCP tools
# ---------------------------------------------------------------------------

@mcp.tool()
async def get_available_filters() -> str:
    """Return all available filter dimensions and options for searching grants.

    Use this to know which filter values you can pass to search_grants
    (e.g. topic, target group, scope, status, sponsor).
    Results are cached for 1 hour.
    """
    try:
        html = await fetch_listing_page(SearchParams())
        dimensions = parse_filters(html)
        return _format_filters_for_tools(dimensions)
    except Exception as e:
        logger.exception("get_available_filters failed")
        return f"Error loading filters: {e}"


@mcp.tool()
async def search_grants(
    keyword: str | None = None,
    scope: str | None = None,
    topic_ids: str | None = None,
    target_group: str | None = None,
    sponsor: str | None = None,
    cooperation_required: bool | None = None,
    status_open: bool = True,
    closing_within_days: int | None = None,
    max_results: int = 30,
) -> str:
    """Search FFG grants with optional filters and keyword.

    Args:
        keyword: Free-text search (e.g. "Mobilität", "AI").
        scope: "national" or "european" (or raw IDs 817/816).
        topic_ids: One or more topic IDs from get_available_filters, comma-separated
            (e.g. "2" or "2,36" for digital + energy). Multiple IDs are OR-combined.
        target_group: Target group label or id from get_available_filters
            (e.g. "Kleine und mittlere Unternehmen (KMU)").
        sponsor: Sponsor code from get_available_filters (e.g. "BMWKMS").
        cooperation_required: Filter by whether cooperation with partners is mandatory.
            True = only grants that require cooperation.
            False = only grants where cooperation is NOT required (single-applicant friendly).
            None (default) = no filter applied (show all).
        status_open: If True, restrict to open calls only (default True).
        closing_within_days: If set, only return grants closing within this many days.
            Note: post-filters on the deadline shown in listings; grants without a
            deadline listed are excluded.
        max_results: Maximum number of grants to fetch before filtering (default 30).
    """
    try:
        params = SearchParams(search=keyword or None)

        if scope:
            scope_lower = str(scope).strip().lower()
            if scope_lower in ("national", "817"):
                params.field_geltungsbereich = ["817"]
            elif scope_lower in ("european", "europäisch", "international", "816"):
                params.field_geltungsbereich = ["816"]
            else:
                params.field_geltungsbereich = [scope]

        if topic_ids:
            ids = [t.strip() for t in re.split(r"[,\s]+", topic_ids) if t.strip()]
            if ids:
                params.field_themenbereich = ids

        if target_group:
            params.name = [target_group.strip()]

        if sponsor:
            params.sponsor = [sponsor.strip()]

        if cooperation_required is True:
            params.boolean_as_yes_no = ["1"]
        elif cooperation_required is False:
            params.boolean_as_yes_no = ["2"]

        if status_open:
            params.status = ["1"]

        grants = await scraper_search_grants(params, max_results=max_results)

        if closing_within_days is not None:
            grants = _filter_by_closing(grants, closing_within_days)
            deadline_note = f" closing within {closing_within_days} day(s)"
        else:
            deadline_note = ""

        if not grants:
            return f"No grants found for the given filters{deadline_note}."

        out = [f"Found {len(grants)} grant(s){deadline_note}:\n"]
        for i, g in enumerate(grants, 1):
            out.append(_format_grant(i, g))
        return "\n\n".join(out)

    except Exception as e:
        logger.exception("search_grants failed")
        return f"Error searching grants: {e}"


@mcp.tool()
async def get_grants_closing_soon(
    within_days: int = 30,
    scope: str | None = None,
    topic_ids: str | None = None,
    max_results: int = 50,
) -> str:
    """Return open grants whose submission deadline closes within the next N days.

    Practical for finding actionable calls that need immediate attention.

    Args:
        within_days: Number of days to look ahead (default 30).
        scope: Optional scope filter – "national" or "european".
        topic_ids: Optional comma-separated topic IDs from get_available_filters.
        max_results: How many grants to fetch (pre-filter) from FFG (default 50).
    """
    try:
        params = SearchParams(status=["1"])  # open only

        if scope:
            scope_lower = str(scope).strip().lower()
            if scope_lower in ("national", "817"):
                params.field_geltungsbereich = ["817"]
            elif scope_lower in ("european", "europäisch", "international", "816"):
                params.field_geltungsbereich = ["816"]
            else:
                params.field_geltungsbereich = [scope]

        if topic_ids:
            ids = [t.strip() for t in re.split(r"[,\s]+", topic_ids) if t.strip()]
            if ids:
                params.field_themenbereich = ids

        grants = await scraper_search_grants(params, max_results=max_results)
        grants = _filter_by_closing(grants, within_days)

        # Sort by deadline ascending so most urgent appear first
        def _sort_key(g: Grant) -> date:
            if g.deadline:
                d = _parse_deadline_end(g.deadline)
                if d:
                    return d
            return date.max

        grants.sort(key=_sort_key)

        if not grants:
            return (
                f"No open grants found closing within the next {within_days} day(s). "
                "Try increasing within_days or broadening the filters."
            )

        out = [f"Found {len(grants)} grant(s) closing within {within_days} day(s) (sorted by deadline):\n"]
        for i, g in enumerate(grants, 1):
            out.append(_format_grant(i, g))
        return "\n\n".join(out)

    except Exception as e:
        logger.exception("get_grants_closing_soon failed")
        return f"Error fetching closing grants: {e}"


@mcp.tool()
async def suggest_grants(profile_or_project_description: str, max_results: int = 20) -> str:
    """Suggest grants based on a short profile or project idea (free text).

    Use when the user describes themselves (e.g. "I'm a university doing AI research")
    or their project (e.g. "mobility startup working on climate tech"). Maps keywords
    to live FFG filters (topic, target group, scope) and returns matching open grants.

    The resolved filters are shown in the output so you can see what was inferred.

    Args:
        profile_or_project_description: Free text, e.g. "KMU, Digitalisierung" or
            "university research in renewable energy and mobility".
        max_results: Maximum number of grants to return (default 20).
    """
    try:
        params, matched = await resolve_profile_to_params(profile_or_project_description)
        params.status = ["1"]  # open calls only

        grants = await scraper_search_grants(params, max_results=max_results)

        # Build the matched-filters summary
        if matched:
            filter_lines = []
            for dim, labels in matched.items():
                filter_lines.append(f"  - {dim}: {', '.join(labels)}")
            filter_summary = "Inferred filters from your description:\n" + "\n".join(filter_lines)
        else:
            filter_summary = "No specific filters could be inferred – showing all open grants."

        if not grants:
            return (
                f"{filter_summary}\n\n"
                "No matching grants found. Try broadening your description or use "
                "search_grants with explicit filters (see get_available_filters)."
            )

        out = [
            filter_summary,
            f"\nSuggested {len(grants)} grant(s) based on your profile/idea:\n",
        ]
        for i, g in enumerate(grants, 1):
            out.append(_format_grant(i, g, snippet_len=280))
        return "\n\n".join(out)

    except Exception as e:
        logger.exception("suggest_grants failed")
        return f"Error suggesting grants: {e}"


@mcp.tool()
async def get_grant_details(grant_url: str) -> str:
    """Fetch full details for a single grant (description, eligibility, deadlines, etc.).

    Args:
        grant_url: Full URL of the grant page (e.g. https://www.ffg.at/ausschreibung/...) or path.
    """
    try:
        html = await fetch_detail_page(grant_url)
        text = parse_detail(html)
        if not text:
            return "Could not extract content from this grant page."
        return text
    except Exception as e:
        logger.exception("get_grant_details failed")
        return f"Error fetching grant details: {e}"


@mcp.tool()
async def get_funding_landscape(
    scope: str | None = None,
    topic_ids: str | None = None,
    target_group: str | None = None,
) -> str:
    """Return a high-level dashboard overview of the current FFG funding landscape.

    Fetches all open grants matching the given filters in parallel – once without
    a cooperation constraint (total) and once filtered to solo-eligible grants –
    then produces a structured report with:
    - Total grant count and solo vs. cooperation breakdown
    - Deadline urgency buckets (≤30 / 31–60 / 61–90 days / laufend)
    - Full grant list with deadline and solo-eligible flag

    Use this instead of calling search_grants twice and manually computing stats.

    Args:
        scope: "national" or "european" (or raw IDs 817/816).
        topic_ids: Comma-separated topic IDs from get_available_filters.
        target_group: Target group label (e.g. "Kleine und mittlere Unternehmen (KMU)").
    """
    try:
        def _make_params(cooperation_filter: str | None = None) -> SearchParams:
            p = SearchParams(status=["1"])
            if scope:
                s = scope.strip().lower()
                if s in ("national", "817"):
                    p.field_geltungsbereich = ["817"]
                elif s in ("european", "europäisch", "international", "816"):
                    p.field_geltungsbereich = ["816"]
                else:
                    p.field_geltungsbereich = [scope]
            if topic_ids:
                ids = [t.strip() for t in re.split(r"[,\s]+", topic_ids) if t.strip()]
                if ids:
                    p.field_themenbereich = ids
            if target_group:
                p.name = [target_group.strip()]
            if cooperation_filter:
                p.boolean_as_yes_no = [cooperation_filter]
            return p

        all_grants, solo_grants = await asyncio.gather(
            scraper_search_grants(_make_params(), max_results=200),
            scraper_search_grants(_make_params("2"), max_results=200),
        )

        total = len(all_grants)
        solo_count = len(solo_grants)
        coop_count = total - solo_count
        solo_urls = {g.url for g in solo_grants}

        today = date.today()
        buckets: dict[int, list[Grant]] = {30: [], 60: [], 90: []}
        no_deadline: list[Grant] = []

        for g in all_grants:
            if not g.deadline:
                no_deadline.append(g)
                continue
            end = _parse_deadline_end(g.deadline)
            if not end or end < today:
                no_deadline.append(g)
                continue
            days_left = (end - today).days
            if days_left <= 30:
                buckets[30].append(g)
            elif days_left <= 60:
                buckets[60].append(g)
            elif days_left <= 90:
                buckets[90].append(g)
            else:
                no_deadline.append(g)

        filter_parts: list[str] = []
        if scope:
            filter_parts.append(scope.capitalize())
        if topic_ids:
            filter_parts.append(f"Thema {topic_ids}")
        if target_group:
            filter_parts.append(target_group)
        filter_label = " / ".join(filter_parts) if filter_parts else "Alle offenen Förderungen"

        lines = [
            f"## Förderlandschaft – {filter_label}",
            "",
            f"**Offene Förderungen gesamt:** {total}",
            f"**Einzelantrag möglich (keine Kooperation nötig):** {solo_count}",
            f"**Kooperation verpflichtend oder erforderlich:** {coop_count}",
            "",
            f"**Schließend in ≤30 Tagen:** {len(buckets[30])}",
            f"**Schließend in 31–60 Tagen:** {len(buckets[60])}",
            f"**Schließend in 61–90 Tagen:** {len(buckets[90])}",
            f"**Laufend / kein Stichtag / >90 Tage:** {len(no_deadline)}",
            "",
            "---",
            "",
            "| # | Förderung | Deadline | Einzel? |",
            "|---|-----------|----------|---------|",
        ]

        for i, g in enumerate(all_grants, 1):
            solo_flag = "Ja" if g.url in solo_urls else "Nein"
            deadline_str = g.deadline if g.deadline else "laufend"
            lines.append(f"| {i} | [{g.title}]({g.url}) | {deadline_str} | {solo_flag} |")

        return "\n".join(lines)

    except Exception as e:
        logger.exception("get_funding_landscape failed")
        return f"Error building funding landscape: {e}"


@mcp.tool()
async def compare_grants(grant_urls: str) -> str:
    """Compare 2–5 grants side by side on key eligibility and funding criteria.

    Fetches full detail pages for all grants in parallel and summarises the most
    relevant criteria: who is eligible, how much funding is available, cooperation
    requirement, and submission process. Use this instead of calling get_grant_details
    N times and then manually comparing.

    Args:
        grant_urls: Comma-separated grant page URLs (2–5 grants), e.g.
            "https://www.ffg.at/ausschreibung/basisprogramm-2026,
             https://www.ffg.at/ausschreibung/frontrunner-2026".
    """
    try:
        urls = [u.strip() for u in re.split(r"[,\n]+", grant_urls) if u.strip()]
        if len(urls) < 2:
            return "Bitte mindestens 2 Förderungs-URLs angeben (komma-separiert)."
        if len(urls) > 5:
            urls = urls[:5]

        htmls = await asyncio.gather(
            *[fetch_detail_page(u) for u in urls],
            return_exceptions=True,
        )

        cards: list[dict] = []
        for url, result in zip(urls, htmls):
            if isinstance(result, Exception):
                cards.append({"url": url, "error": str(result)})
                continue
            text = parse_detail(result)  # type: ignore[arg-type]
            title_m = re.search(r"^#\s+(.+)$", text, re.MULTILINE)
            title = title_m.group(1).strip() if title_m else url.split("/")[-1]
            cards.append({
                "url": url,
                "title": title,
                "wer": _extract_section(text, "wer wird gefördert"),
                "foerderung": _extract_section(text, "wie hoch ist die förderung", "höhe der förderung"),
                "einreichung": _extract_section(text, "wie erfolgt die einreichung", "einreichung"),
                "kriterien": _extract_section(text, "einreichkriterien", "kriterien"),
                "kooperation": _detect_cooperation(text),
            })

        # Short names for table headers (last URL path segment)
        def _short(c: dict) -> str:
            return c.get("title", c["url"].rstrip("/").split("/")[-1])

        lines: list[str] = ["# Förderungs-Vergleich\n"]

        # Summary table
        lines.append("## Kurzübersicht\n")
        header = "| Kriterium | " + " | ".join(_short(c) for c in cards) + " |"
        sep = "|---|" + "---|" * len(cards)
        lines += [header, sep]
        lines.append("| Kooperation | " + " | ".join(c.get("kooperation", "–") for c in cards) + " |")
        lines.append("")
        lines.append("---\n")

        # Per-grant detail cards
        for c in cards:
            if "error" in c:
                lines.append(f"## {c['url']}\n\nFehler beim Laden: {c['error']}\n")
                continue
            lines.append(f"## {_short(c)}")
            lines.append(f"URL: {c['url']}\n")
            if c["wer"]:
                snippet = c["wer"][:400] + ("…" if len(c["wer"]) > 400 else "")
                lines.append(f"**Wer wird gefördert?**\n{snippet}\n")
            if c["foerderung"]:
                snippet = c["foerderung"][:400] + ("…" if len(c["foerderung"]) > 400 else "")
                lines.append(f"**Wie hoch ist die Förderung?**\n{snippet}\n")
            if c["einreichung"]:
                snippet = c["einreichung"][:300] + ("…" if len(c["einreichung"]) > 300 else "")
                lines.append(f"**Einreichung / Kooperation:**\n{snippet}\n")
            lines.append(f"**Kooperation (erkannt):** {c['kooperation']}\n")
            lines.append("---\n")

        return "\n".join(lines)

    except Exception as e:
        logger.exception("compare_grants failed")
        return f"Error comparing grants: {e}"


@mcp.tool()
async def check_grant_fit(
    grant_url: str,
    organization_description: str,
) -> str:
    """Assess how well a specific FFG grant fits a given organization or project.

    Fetches the grant's full detail page and checks key eligibility criteria,
    cooperation requirements, funding scope, and topic alignment against the
    provided organization description. Returns a structured fit report with an
    overall rating (HOCH / MITTEL / NIEDRIG) and a per-criterion checklist.

    Args:
        grant_url: Full URL of the grant page.
        organization_description: Brief description of the organization and project,
            e.g. "Wir sind ein KMU mit 15 Mitarbeitenden im Bereich Softwareentwicklung
            und planen ein KI-Projekt ohne externe Partner."
    """
    try:
        html = await fetch_detail_page(grant_url)
        text = parse_detail(html)
        if not text:
            return "Could not extract content from this grant page."

        title_m = re.search(r"^#\s+(.+)$", text, re.MULTILINE)
        title = title_m.group(1).strip() if title_m else grant_url.split("/")[-1]

        wer = _extract_section(text, "wer wird gefördert")
        foerderung = _extract_section(text, "wie hoch ist die förderung", "höhe der förderung")
        einreichung = _extract_section(text, "wie erfolgt die einreichung", "einreichung")
        kooperation_flag = _detect_cooperation(text)

        org = organization_description.lower()
        checklist: list[tuple[str, str, str]] = []  # (icon, label, note)

        # --- Org-Typ ---
        ORG_CHECKS = [
            (r"\b(kmu|klein|mittel|sme)\b", "KMU", r"kmu|kleine.{0,10}und.{0,10}mittle|klein- und mittelunternehmen"),
            (r"\b(startup|start-up|gründung)\b", "Startup", r"startup|unternehmen.{0,20}gründung"),
            (r"\b(gro[sß]e.{0,10}unternehmen|großunternehmen|gu(?!\w)|large.{0,10}(company|enterprise))\b", "Großunternehmen", r"gro[sß].{0,10}unternehmen|gu(?!\w)"),
            (r"\b(universität|university)\b", "Universität", r"universit"),
            (r"\b(fachhochschule|fh(?!\w))\b", "Fachhochschule", r"fachhochschule"),
            (r"\b(forschungseinrichtung|forschungsinstitut|research.{0,10}(center|institute))\b", "Forschungseinrichtung", r"forschungseinrichtung|forschungsinstitut"),
        ]
        org_matched = False
        for org_pat, org_label, grant_pat in ORG_CHECKS:
            if re.search(org_pat, org, re.I):
                if re.search(grant_pat, wer.lower()):
                    checklist.append(("✅", f"Org-Typ: {org_label}", "Explizit als Zielgruppe genannt"))
                else:
                    checklist.append(("⚠️", f"Org-Typ: {org_label}", "Nicht explizit in Zielgruppe erwähnt – Leitfaden prüfen"))
                org_matched = True
                break
        if not org_matched:
            checklist.append(("❓", "Org-Typ", "Konnte nicht aus der Beschreibung abgeleitet werden"))

        # --- Kooperation ---
        wants_solo = bool(re.search(
            r"\b(ohne\s+partner|alleine|keine\s+kooperation|solo|einzeln|single[- ]firm|kein\s+partner)\b",
            org, re.I,
        ))
        wants_coop = bool(re.search(
            r"\b(mit\s+partner|kooperation|consortium|konsortium|zusammen\s+mit)\b",
            org, re.I,
        ))
        if kooperation_flag == "Nur Einzelantrag":
            if wants_coop:
                checklist.append(("❌", "Kooperation", "Sie erwähnen Partner – diese Förderung erlaubt ausschließlich Einzelanträge"))
            else:
                checklist.append(("✅", "Kooperation", "Nur Einzelantrag – passt zu Ihrer Beschreibung"))
        elif kooperation_flag == "Optional":
            checklist.append(("✅", "Kooperation", "Optional – Einzel- oder Partnerantrag möglich"))
        elif kooperation_flag == "Verpflichtend":
            if wants_solo:
                checklist.append(("❌", "Kooperation", "Diese Förderung erfordert Kooperationspartner – Sie planen keinen"))
            else:
                checklist.append(("⚠️", "Kooperation", "Kooperation verpflichtend – stellen Sie sicher, dass Partner vorhanden sind"))
        else:
            checklist.append(("❓", "Kooperation", "Anforderung unklar – im Leitfaden prüfen"))

        # --- Thema / Sektor ---
        TOPIC_CHECKS = [
            (r"\b(digital|ki\b|ai\b|software|daten|data|algorithmus|algorithmen|plattform|app\b)\b", "Digitalisierung"),
            (r"\b(energie|solar|wind|wasserstoff|erneuerbar|klimaneutral)\b", "Energie / Klima"),
            (r"\b(mobilität|verkehr|transport|automotive|logistik)\b", "Mobilität"),
            (r"\b(gesundheit|medizin|pharma|biotech|life.science)\b", "Lebenswissenschaften"),
            (r"\b(produktion|fertigung|industrie|manufacturing)\b", "Produktion"),
        ]
        topics_matched = [lbl for pat, lbl in TOPIC_CHECKS if re.search(pat, org, re.I)]
        if topics_matched:
            checklist.append(("✅", f"Thema: {', '.join(topics_matched)}", "Passt zu FFG-Themengebieten"))
        else:
            checklist.append(("❓", "Thema", "Kein spezifisches Thema erkannt – Förderung ggf. themenoffen"))

        # --- Förderungshöhe & Einreichung als Info ---
        if foerderung:
            checklist.append(("ℹ️", "Förderungshöhe", foerderung[:200].replace("\n", " ")))
        if einreichung:
            checklist.append(("ℹ️", "Einreichung", einreichung[:150].replace("\n", " ")))

        # --- Gesamtbewertung ---
        positives = sum(1 for icon, _, _ in checklist if icon == "✅")
        negatives = sum(1 for icon, _, _ in checklist if icon == "❌")
        warnings = sum(1 for icon, _, _ in checklist if icon == "⚠️")

        if negatives >= 1:
            fit = "NIEDRIG"
        elif warnings >= 2:
            fit = "MITTEL"
        elif positives >= 2:
            fit = "HOCH"
        else:
            fit = "MITTEL"

        out: list[str] = [
            f"## Fit-Prüfung: {title}",
            f"URL: {grant_url}",
            "",
            f"**Passgenauigkeit: {fit}**",
            "",
            "### Checkliste",
        ]
        for icon, label, note in checklist:
            out.append(f"- {icon} **{label}** – {note}")

        out += [
            "",
            "### Zielgruppe (Förderungsseite)",
            (wer[:400] + ("…" if len(wer) > 400 else "")) if wer else "Keine Angabe",
            "",
            "### Empfehlung",
        ]
        if fit == "HOCH":
            out.append(
                f"Die Förderung passt gut zu Ihrem Profil. Lesen Sie den Ausschreibungsleitfaden "
                f"und reichen Sie über das FFG eCall-System ein: {grant_url}"
            )
        elif fit == "MITTEL":
            out.append(
                "Die Förderung passt teilweise. Prüfen Sie die markierten Punkte (⚠️) im "
                "Ausschreibungsleitfaden, bevor Sie einreichen."
            )
        else:
            out.append(
                "Die Förderung passt wahrscheinlich nicht zu Ihrem Profil (❌-Punkte beachten). "
                "Prüfen Sie alternative Förderungen via search_grants."
            )

        return "\n".join(out)

    except Exception as e:
        logger.exception("check_grant_fit failed")
        return f"Error checking grant fit: {e}"


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
