# FFG foerderungen page – discovery notes

## Base URL

- **Listing**: `https://www.ffg.at/foerderungen`
- **Detail**: `https://www.ffg.at` + relative path from card link (e.g. `/ausschreibung/technologieinfrastrukturfoerderung-2025`, `/europa/heu/cluster4/call2025-Space-EUSPA`)

## URL parameters (GET)

FFG uses **value-as-key** bracket notation (PHP checkbox array encoding), not sequential indices.
The value appears as both the bracket key and the parameter value.

| Param | Example | Description |
|-------|---------|-------------|
| `field_geltungsbereich[{id}]` | `field_geltungsbereich[817]=817` | Scope: 816 = Europäisch & International, 817 = National |
| `field_themenbereich[{id}]` | `field_themenbereich[2]=2` | Topic ID (see filter links for ids) |
| `name[{label}]` | `name[Kleine%20und%20mittlere%20Unternehmen%20(KMU)]=Kleine%20und%20mittlere%20Unternehmen%20(KMU)` | Target group – the label is used as both key and value |
| `status[1]` | `status[1]=1` | 1 = Geöffnet (open) |
| `sponsor[{code}]` | `sponsor[BMWKMS]=BMWKMS` | Sponsor code |
| `boolean_as_yes_no[{id}]` | `boolean_as_yes_no[2]=2` | Cooperation required: 1 = Ja, 2 = Nein |
| `search` | string | Keyword search (input name="search") |
| `page` | `0`, `1`, … | Pagination (0 = first page; "10 weitere Ergebnisse laden" → page=1) |

Multiple values for the same dimension: repeat with each value as its own key
(e.g. `field_themenbereich[2]=2&field_themenbereich[36]=36`).

**Example URL with all filters combined:**
```
https://www.ffg.at/foerderungen?field_geltungsbereich[817]=817&field_themenbereich[2]=2&name[Kleine%20und%20mittlere%20Unternehmen%20(KMU)]=Kleine%20und%20mittlere%20Unternehmen%20(KMU)&status[1]=1&boolean_as_yes_no[2]=2
```

## HTML selectors

### Filters (sidebar)

- Filter sections: `form#views-exposed-form-financial-support-page-block-2--2` (or block-2) then divs with `data-drupal-selector="edit-<field>"`.
- **Geltungsbereich**: `#edit-field-geltungsbereich--2` → `ul.filtersList li a.bef-link`; href has `field_geltungsbereich[<id>]=<id>` (value-as-key); label in `span`; count in `span.text-\[0\.625rem\]`.
- **Thema**: `#edit-field-themenbereich--2` → same pattern, param `field_themenbereich[<id>]=<id>`.
- **Förderungen Für (target)**: `#edit-name--2` → param `name[<label>]=<label>`, value is the **URL-encoded label** used as both key and value.
- **Sponsor**: `#edit-sponsor--2` (or similar) → `sponsor[<code>]=<code>`. Some options are hidden behind "X mehr anzeigen" (Alpine.js `x-show="showMore"`); the links are still in the DOM, so parse all `a.bef-link` under the sponsor list.
- **Kooperation erforderlich**: `#edit-boolean-as-yes-no--2` → `boolean_as_yes_no[1]=1` (Ja) or `boolean_as_yes_no[2]=2` (Nein).
- **Status**: likely `status[1]=1` for "Geöffnet" (open).

Filter links: `a.bef-link` with `href` containing the param; `aria-label` often has "Label, N results". Label text in first `span`.

### Listing (results)

- Container: `#search-results-region.view-content` or `div.view-content#search-results-region`.
- Each grant: `div.list-item` > `article[data-component-id="ao_canvas:call-teaser"]` > `a[href]` (one link wrapping the card).
- Inside each card:
  - **Link**: `a[href]` – relative path, e.g. `/ausschreibung/...`, `/europa/...`.
  - **Title**: `h2.text-lg` (main title), `h3.text-base` (subtitle).
  - **Snippet**: `div.text-sm.text-colorGreyDarkest p`.
  - **Status**: `span` with "Geöffnet", "Förderung" etc. (badges).
  - **Deadline**: "Einreichzeitraum" label + next `span.text-lg` (e.g. "22.10.2025 - 24.02.2026").
  - **Max funding**: "Max. Förderung pro Projekt" + following span (optional).

### Load more

- Pager: `nav.pager--load-more` or `ul.pager__items.pager-show-more` > `li` > `a[href]`.
- Link format: `?<current_query>&page=1` (next page). First page has no `page` or `page=0`; subsequent pages `page=1`, `page=2`, …
- Text: "10 weitere Ergebnisse laden" (or similar).

### Keyword search

- Form: `form[action="/foerderungen"]` or `form#views-exposed-form-financial-support-page-block-2--2`, `method="get"`.
- Search input: `input#edit-search--2` or `input[name="search"]`.

## "... mehr anzeigen" (show more filters)

- Implemented with Alpine.js (`x-show="showMore"`). The extra filter options (e.g. sponsor list) are present in the HTML; they are only hidden. So a single GET of the listing page returns all filter options; no need for a separate request or browser click.

## Pagination strategy

1. Fetch `https://www.ffg.at/foerderungen?<params>&search=<keyword>` (no `page` for first page).
2. Parse all `div.list-item` in `#search-results-region`.
3. If "10 weitere Ergebnisse laden" link exists, extract `href`, build full URL, fetch next page, append results, repeat until no pager or `max_results` reached.

## Detail page

- Fetch `https://www.ffg.at` + path from card (e.g. `/ausschreibung/technologieinfrastrukturfoerderung-2025`).
- **Main content**: `main#main-content`; title in `h1`, subtitle in `h2`, lead in block with id containing `field_lead`. Body: headings `h1`–`h4`, paragraphs `p`, lists `ul > li`. Content is extracted as markdown-like text.
