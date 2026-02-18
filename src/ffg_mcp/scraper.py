"""Fetch and parse FFG foerderungen listing and detail pages."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from html import unescape
from typing import Any
from urllib.parse import parse_qs, urlencode, urljoin, urlparse

import httpx
from bs4 import BeautifulSoup, NavigableString, Tag

from ffg_mcp.models import FilterDimension, FilterOption, Grant

BASE_URL = "https://www.ffg.at"
LISTING_URL = f"{BASE_URL}/foerderungen"
USER_AGENT = "FFG-MCP/1.0 (grant discovery)"
TIMEOUT = 30.0

# TTL values in seconds
FILTER_CACHE_TTL = 3600.0   # filters change rarely; 1-hour TTL
LISTING_CACHE_TTL = 300.0   # listings are stable for ~5 minutes

_cache: dict[str, tuple[float, Any]] = {}
_http_client: httpx.AsyncClient | None = None


# ---------------------------------------------------------------------------
# Cache helpers (stdlib – no external deps)
# ---------------------------------------------------------------------------

def _cache_get(key: str, ttl: float) -> Any | None:
    if key in _cache:
        ts, value = _cache[key]
        if time.monotonic() - ts < ttl:
            return value
        del _cache[key]
    return None


def _cache_set(key: str, value: Any) -> None:
    _cache[key] = (time.monotonic(), value)


# ---------------------------------------------------------------------------
# Shared HTTP client (reused across all requests in a session)
# ---------------------------------------------------------------------------

async def _get_client() -> httpx.AsyncClient:
    global _http_client
    if _http_client is None or _http_client.is_closed:
        _http_client = httpx.AsyncClient(
            follow_redirects=True,
            timeout=TIMEOUT,
            headers={"User-Agent": USER_AGENT},
        )
    return _http_client


# ---------------------------------------------------------------------------
# Search parameters
# ---------------------------------------------------------------------------

@dataclass
class SearchParams:
    """Query parameters for the listing page."""

    field_geltungsbereich: list[str] | None = None
    field_themenbereich: list[str] | None = None
    name: list[str] | None = None
    status: list[str] | None = None
    sponsor: list[str] | None = None
    boolean_as_yes_no: list[str] | None = None
    search: str | None = None
    page: int | None = None

    def to_query(self) -> dict[str, list[str]]:
        """Build URL query dict using FFG's value-as-key bracket format.

        FFG uses e.g. field_geltungsbereich[817]=817, not field_geltungsbereich[0]=817.
        The bracket index is the value itself, mirroring PHP checkbox array encoding.
        """
        q: dict[str, list[str]] = {}
        if self.field_geltungsbereich:
            for v in self.field_geltungsbereich:
                q[f"field_geltungsbereich[{v}]"] = [v]
        if self.field_themenbereich:
            for v in self.field_themenbereich:
                q[f"field_themenbereich[{v}]"] = [v]
        if self.name:
            for v in self.name:
                q[f"name[{v}]"] = [v]
        # FFG uses status[1]=1 for "Geöffnet" (open)
        if self.status:
            for v in self.status:
                if v == "1":
                    q["status[1]"] = ["1"]
                    break
        if self.sponsor:
            for v in self.sponsor:
                q[f"sponsor[{v}]"] = [v]
        if self.boolean_as_yes_no:
            for v in self.boolean_as_yes_no:
                q[f"boolean_as_yes_no[{v}]"] = [v]
        if self.search:
            q["search"] = [self.search.strip()]
        if self.page is not None and self.page > 0:
            q["page"] = [str(self.page)]
        return q


def _make_listing_url(params: SearchParams) -> str:
    q = params.to_query()
    if not q:
        return LISTING_URL
    return f"{LISTING_URL}?{urlencode(q, doseq=True)}"


# ---------------------------------------------------------------------------
# HTTP fetch (with caching)
# ---------------------------------------------------------------------------

async def fetch_listing_page(params: SearchParams) -> str:
    """Fetch HTML of the foerderungen listing page (cached for LISTING_CACHE_TTL)."""
    url = _make_listing_url(params)
    cached = _cache_get(url, LISTING_CACHE_TTL)
    if cached is not None:
        return cached
    client = await _get_client()
    resp = await client.get(url)
    resp.raise_for_status()
    html = resp.text
    _cache_set(url, html)
    return html


async def fetch_listing_page_url(url: str) -> str:
    """Fetch listing HTML from a full URL (e.g. pagination), cached."""
    if not url.startswith("http"):
        url = urljoin(BASE_URL, url)
    cached = _cache_get(url, LISTING_CACHE_TTL)
    if cached is not None:
        return cached
    client = await _get_client()
    resp = await client.get(url)
    resp.raise_for_status()
    html = resp.text
    _cache_set(url, html)
    return html


async def fetch_detail_page(url: str) -> str:
    """Fetch HTML of a grant detail page (not cached – details may be updated)."""
    if not url.startswith("http"):
        url = urljoin(BASE_URL, url)
    client = await _get_client()
    resp = await client.get(url)
    resp.raise_for_status()
    return resp.text


# ---------------------------------------------------------------------------
# Filter parsing
# ---------------------------------------------------------------------------

def _parse_filter_links(soup: BeautifulSoup, selector: str, param_name: str) -> list[FilterOption]:
    """Parse filter dimension from BEF links: a.bef-link with href containing param."""
    options: list[FilterOption] = []
    for a in soup.select(selector):
        href = a.get("href")
        if not href:
            continue
        parsed = urlparse(href)
        qs = parse_qs(parsed.query)
        for key, values in qs.items():
            if key.startswith(f"{param_name}[") and values:
                opt_id = values[0]
                break
        else:
            continue
        label = ""
        span = a.find("span", class_=lambda c: c and "text-sm" in c)
        if span:
            label = span.get_text(strip=True)
        if not label and a.get("aria-label"):
            label = a.get("aria-label", "").split(",")[0].strip()
        count = None
        badge = a.find("span", class_=re.compile(r"text-\[0\.625rem\]"))
        if badge:
            try:
                count = int(badge.get_text(strip=True))
            except ValueError:
                pass
        options.append(FilterOption(id=opt_id, label=label or opt_id, count=count))
    return options


def parse_filters(html: str) -> list[FilterDimension]:
    """Extract all filter dimensions and options from the listing page HTML."""
    soup = BeautifulSoup(html, "html.parser")
    dimensions: list[FilterDimension] = []

    geltung = soup.select_one(
        "#edit-field-geltungsbereich--2, [data-drupal-selector='edit-field-geltungsbereich']"
    )
    if geltung:
        opts = _parse_filter_links(geltung, "a.bef-link", "field_geltungsbereich")
        if opts:
            dimensions.append(
                FilterDimension(name="Geltungsbereich (Scope)", param="field_geltungsbereich", options=opts)
            )

    thema = soup.select_one(
        "#edit-field-themenbereich--2, [data-drupal-selector='edit-field-themenbereich']"
    )
    if thema:
        opts = _parse_filter_links(thema, "a.bef-link", "field_themenbereich")
        if opts:
            dimensions.append(FilterDimension(name="Thema", param="field_themenbereich", options=opts))

    name_block = soup.select_one("#edit-name--2, [data-drupal-selector='edit-name']")
    if name_block:
        opts = _parse_filter_links(name_block, "a.bef-link", "name")
        if opts:
            dimensions.append(
                FilterDimension(name="Förderungen Für (Zielgruppe)", param="name", options=opts)
            )

    sponsor_block = soup.select_one("#edit-sponsor--2, [data-drupal-selector='edit-sponsor']")
    if sponsor_block:
        opts = _parse_filter_links(sponsor_block, "a.bef-link", "sponsor")
        if opts:
            dimensions.append(FilterDimension(name="Sponsor", param="sponsor", options=opts))

    bool_block = soup.select_one(
        "#edit-boolean-as-yes-no--2, [data-drupal-selector='edit-boolean-as-yes-no']"
    )
    if bool_block:
        opts = _parse_filter_links(bool_block, "a.bef-link", "boolean_as_yes_no")
        if opts:
            dimensions.append(
                FilterDimension(name="Kooperation erforderlich", param="boolean_as_yes_no", options=opts)
            )

    return dimensions


async def fetch_filters() -> list[FilterDimension]:
    """Fetch (and cache for 1 hour) all filter dimensions from the live listing page."""
    cached = _cache_get("__filters__", FILTER_CACHE_TTL)
    if cached is not None:
        return cached
    html = await fetch_listing_page(SearchParams())
    dims = parse_filters(html)
    _cache_set("__filters__", dims)
    return dims


# ---------------------------------------------------------------------------
# Listing page parsing
# ---------------------------------------------------------------------------

def parse_listing(html: str) -> tuple[list[Grant], str | None]:
    """
    Parse listing HTML into (grants, next_page_query).
    next_page_query is the raw query string for the next page, or None.
    """
    soup = BeautifulSoup(html, "html.parser")
    grants: list[Grant] = []
    region = soup.select_one("#search-results-region, .view-content#search-results-region")
    if not region:
        return grants, None

    for list_item in region.select("div.list-item"):
        article = list_item.find("article", attrs={"data-component-id": "ao_canvas:call-teaser"})
        if not article:
            continue
        link = article.find("a", href=True)
        if not link:
            continue
        href = link.get("href", "")
        if not href.startswith("http"):
            href = urljoin(BASE_URL, href)

        title_el = article.find("h2", class_=lambda c: c and "text-lg" in str(c))
        title = title_el.get_text(strip=True) if title_el else ""
        if not title:
            title = link.get_text(strip=True)[:200]

        subtitle_el = article.find("h3", class_=lambda c: c and "text-base" in str(c))
        snippet_el = article.find("div", class_=lambda c: c and "text-colorGreyDarkest" in str(c))
        snippet = ""
        if snippet_el:
            p = snippet_el.find("p")
            if p:
                snippet = p.get_text(strip=True)
        if subtitle_el and not snippet:
            snippet = subtitle_el.get_text(strip=True)
        elif subtitle_el and snippet:
            snippet = subtitle_el.get_text(strip=True) + " " + snippet

        deadline = None
        for span in article.select("span"):
            if "Einreichzeitraum" in span.get_text():
                parent = span.find_parent("div")
                if parent:
                    next_span = parent.find("span", class_=lambda c: c and "text-lg" in str(c))
                    if next_span:
                        deadline = next_span.get_text(strip=True)
                break

        status = None
        for span in article.select("span.rounded-full"):
            t = span.get_text(strip=True)
            if t in ("Geöffnet", "Geschlossen", "Geplant", "Förderung"):
                status = t
                break

        grants.append(
            Grant(
                title=title,
                url=href,
                snippet=unescape(snippet),
                deadline=deadline,
                status=status,
                grant_id=None,
            )
        )

    next_page: str | None = None
    pager = soup.select_one("nav.pager--load-more a[href], .pager-show-more a[href]")
    if pager and pager.get("href"):
        href = pager["href"]
        parsed = urlparse(href)
        if parsed.query:
            next_page = parsed.query
    return grants, next_page


# ---------------------------------------------------------------------------
# Detail page parsing – fixed: recursive traversal avoids duplicate content
# ---------------------------------------------------------------------------

_SKIP_TAGS = frozenset({"script", "style", "nav", "footer", "header", "noscript", "meta", "link"})
_BLOCK_TAGS = frozenset({"div", "section", "article", "main", "aside", "li"})


def _extract_content(node: Any, parts: list[str]) -> None:
    """Recursively walk an HTML node, appending text to parts exactly once per text node."""
    if isinstance(node, NavigableString):
        return
    if not isinstance(node, Tag):
        return
    tag = node.name
    if tag in _SKIP_TAGS:
        return
    if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
        level = int(tag[1])
        text = node.get_text(strip=True)
        if text:
            parts.append("\n" + "#" * level + " " + text)
    elif tag == "p":
        text = node.get_text(strip=True)
        if text and len(text) > 2:
            parts.append(text)
    elif tag == "ul":
        for li in node.find_all("li", recursive=False):
            text = li.get_text(strip=True)
            if text:
                parts.append("- " + text)
    elif tag == "ol":
        for idx, li in enumerate(node.find_all("li", recursive=False), 1):
            text = li.get_text(strip=True)
            if text:
                parts.append(f"{idx}. " + text)
    else:
        # Generic container – recurse into children without emitting container text
        for child in node.children:
            _extract_content(child, parts)


def parse_detail(html: str, base_url: str = BASE_URL) -> str:
    """Extract main content from a grant detail page as readable markdown-like text."""
    soup = BeautifulSoup(html, "html.parser")
    main = soup.find("main", id="main-content")
    if not main:
        return ""

    parts: list[str] = []
    _extract_content(main, parts)

    # Remove consecutive duplicate lines (e.g. heading repeated by parent div)
    deduped: list[str] = []
    seen: set[str] = set()
    for part in parts:
        if part not in seen:
            deduped.append(part)
            seen.add(part)

    full = "\n".join(deduped)
    full = re.sub(r"\n{3,}", "\n\n", full)
    return full.strip()


# ---------------------------------------------------------------------------
# Grant search (paginated)
# ---------------------------------------------------------------------------

async def search_grants(
    params: SearchParams,
    max_results: int = 50,
) -> list[Grant]:
    """Fetch listing page(s) with optional pagination until max_results or no more pages."""
    all_grants: list[Grant] = []
    first = True
    next_url: str | None = None

    while len(all_grants) < max_results:
        if first:
            html = await fetch_listing_page(params)
            first = False
        elif next_url:
            html = await fetch_listing_page_url(next_url)
        else:
            break
        grants, next_page_query = parse_listing(html)
        if not grants:
            break
        for g in grants:
            if len(all_grants) >= max_results:
                break
            all_grants.append(g)
        if not next_page_query or "page=" not in next_page_query:
            break
        next_url = f"{LISTING_URL}?{next_page_query}"
    return all_grants
