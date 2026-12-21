# Metering-provider M&A longlist: plan

Pipeline that builds Heidi Systems' M&A longlist of German metering service providers
(Messdienstleister) and fills the workbook `Heidi_Systems_MA_Metering_Providers.xlsx`
(Slack file F0CV55QN6P2, 20 Dec 2026; copy in `data/template/`).

Status: plan written 21 Dec 2026. Nothing built yet.

---

## 1. Goal

- Up to **300 unique, eligible German metering providers**, one row per **legal entity**
  (not per branch, brand or website). Do not pad the list if fewer than 300 qualify.
- For each provider: fill the **public** workbook fields, with one **Evidence** row per fact
  (source URL, excerpt, date, confidence).
- **Run a pilot first** to measure cost, time and field fill rates, then decide on the full run.

**The workbook is the spec.** The field list, types, allowed values and collection stages come
from its `Data Dictionary` tab, and the rules come from its `Engineer Brief` tab. The plan does
not add, merge or drop fields (decision 21 Dec 2026).

### What the pipeline fills and what it never touches

| Collection stage (Data Dictionary) | Fields | Pipeline |
|---|---|---|
| Public core | 23 | Fills. Required for acceptance where found. |
| Public optional | 61 | Fills where published. |
| System | 1 (`target_id`) | Assigns, stable (MD-001 …). |
| Calculated | 7 | Never written (workbook formulas). |
| Review | 9 (incl. `succession_signal`, `digital_maturity_rating`, 7 ratings) | Never written. `succession_signal` may get **suggested evidence** in Evidence only, flagged for review. |
| Due diligence | 19 | Never written. |
| Internal | 8 | Never written, except `research_status` (provenance). |

### Rules taken from the Engineer Brief (hard rules)

1. **Blank vs Unknown vs No:** blank = not yet researched; `Unknown` = researched, no reliable
   answer; `No` = explicit negative evidence only.
2. **No speculation:** no willingness to sell, succession, profit, contract values, AES access or
   ownership inferred. No inference from age or personal information.
3. **Evidence must support the exact claim:** a portal login proves a portal, not an API;
   "installation offered" does not prove an own installation team.
4. **Do not confuse units:** residential units ≠ meters ≠ buildings ≠ tenants ≠ customers.
5. **Normalisation:** ZIP and phone stored as text; dates `YYYY-MM-DD` or year only; numbers with
   no separators or currency; percentages as decimals 0–1; multiple values separated by `;`.
6. **Contacts:** professional contact details only, **no guessed e-mail patterns**. The
   lead-scraper's `emailguess.py` is **not** reused.
7. **Conflicts:** conflicting sources go into Evidence with a review note. Never silently pick one.
8. **Access:** permitted public sources only; respect robots.txt, terms and rate limits; never
   crawl behind a login.
9. **Writeback:** never overwrite formulas, human notes, outreach status, ratings or due-diligence
   fields. Upsert by `target_id`.

---

## 2. Reuse from the lead-scraper

Lead-scraper code lives in `../lead-scraper`. Modules are **copied and trimmed**, not imported,
so the two projects stay independent.

| Need | Reuse | Change |
|---|---|---|
| OpenAI client, cost logging, model prices | `core.py` (client, `usage` table, `PRICES`) | Same key file, read by path, never printed or copied |
| Site crawl into numbered text blocks, reserved Impressum slot, robots.txt, Playwright fallback | `crawl.py` | Reserved-slot keywords for metering pages (3.4) |
| Website finder, web-search gap pass | `search.py` | New prompts (provider, not property manager) |
| Span-anchored quotes, code checks | `extract.py`, `checks.py` | New field guide and schema |
| Overture Maps Places extract | `discovery.py` (DuckDB part) | New category and name filter |
| xlsx helpers | `xlsx.py` | Writeback into the template, formulas kept |

Lessons from the lead-scraper's section 6 that apply here (numbers are from that file):

| # | Rule |
|---|---|
| 1 | No model reviewer. Code checks plus a hand check. |
| 2 | Span-anchored quotes: the model copies a short quote, code finds it in the block. Numbers and e-mails must be inside the quote. |
| 3 | Structured Outputs with a strict schema, so no repair calls. |
| 5 | Store the scope of a number (`company` / `group` / `region`). Never add numbers up. |
| 6 | Rauchwarnmelder is a service (`smoke_detector_service`), never a consumption meter. |
| 7 | Store the page date. Facts older than 5 years are flagged `historical`. |
| 9 | A name seen only in a list or a privacy notice is not evidence of a partnership or membership. |
| 12–13 | SQLite in WAL mode, one writer. Small resumable batches. Batch jobs tracked by ID. |
| 14 | Impressum always gets a reserved crawl slot. |
| 16 | Search snippets give URLs only. The page itself is fetched and checked. |
| 17 | Every hard-coded list entry carries a verified source URL. |
| 20 | Short prompts: fields split into groups (3.5). Fields that code can read (address, register number) are set by code. |
| 22 | Check robots.txt per host and log every skip. |

---

## 3. Pipeline

SQLite (`data/ma.sqlite`) is the master copy. The workbook is an export. Every step is resumable
and idempotent.

```
discover → dedup → eligibility → crawl → extract → gap search → normalise/validate → writeback → QA report
```

### 3.1 Schema from the workbook (code, no model)

- Parse `Data Dictionary` → `fields.json`: field name, column letter, group, type, allowed
  values, stage.
- Generate the Structured Outputs schemas and code validators from it. If the workbook changes,
  regenerate; there is no hand-typed field list.
- Tables: `candidates`, `entities` (one per legal entity, holds `target_id`), `pages`, `facts`
  (field, value, status, URL, quote, as-of date, confidence), `evidence` (export view),
  `usage`, `runs`.

### 3.2 Discovery (candidate list)

The brief asks for all 16 federal states and must not be limited to DEUMESS members.

| Source | What it gives | How |
|---|---|---|
| DEUMESS member directory | Members plus `deumess_member` and `membership_source_url` | Fetch the public member list (robots.txt check) |
| co2online "Messdienstleister nach PLZ" | Provider names by postcode region | Fetch the public list |
| Partner-Management sheet, tab "Messdienstleister (Nachfolge)" | 41 known names (seed) | Google Sheets read |
| Lead-scraper DB, KPI 6 facts | Providers named by property managers (about 100 distinct names, many small regional ones) | SQL on `../lead-scraper/data/leads.sqlite`, read-only |
| Overture Maps Places (Germany) | Businesses with matching names or categories | DuckDB. Name filter: Messdienst, Wärmemess, Heizkosten(abrechnung), Verbrauchserfassung, Funkablesung, Wasserzähler, Nebenkostenabrechnung |
| OpenAI web search | Long tail | 16 states × ~8 brief terms ≈ 128 calls, plus city-level calls where a state returns many hits |
| Partner references | Firms named on provider, manufacturer or software partner pages | Followed during crawl, added as candidates |

- Each candidate stores its source and the URL it was found at.
- Output: candidate count per source and overlap between sources. This is the recall check: if
  web search finds few firms that no other source has, discovery is close to complete.

### 3.3 Dedup and eligibility

1. **Website:** website finder (web search) only for candidates without a domain. Domain
   normalised (redirects followed, `www`, tracking parameters removed).
2. **Dedup keys:** in this order: register court + number (from the Impressum), then normalised
   legal name, then domain. Brands, branches and redirects map to one entity. Separate legal
   entities that operate independently stay separate and are linked through `parent_company`.
3. **Eligibility** (one small model call on the service pages plus code rules): the firm offers
   third-party heating/water metering, meter reading or heating-cost billing in Germany.
   - Sets `provider_category`: Independent metering provider / Group-owned metering provider /
     Billing-only provider / Installation-only provider / Hardware-only vendor / Other / review.
   - Excluded: pure device suppliers, general plumbers, unrelated utilities (unless evidence of a
     qualifying service). Excluded firms stay in SQLite with a reason and are counted in the QA
     report.
   - The big providers (ista, Techem, Brunata-Metrona, Minol, Kalo) are kept and classified as
     group-owned, as the brief says (open question 2).
4. `primary_source_url` = the service page that proves eligibility.

### 3.4 Crawl

- Reuse `crawl.py`. Per site: about 25 pages.
- **Reserved slots:** Impressum, Kontakt, Über uns / Unternehmen / Geschichte, Leistungen /
  Services, Referenzen, Partner, Kundenportal / Mieterportal / UVI, Karriere, Downloads (device
  data sheets).
- PDFs (service brochures, data sheets) through `pdftotext`, no OCR unless the pilot shows it is
  needed.
- Page date stored where detectable.

### 3.5 Extraction

- `gpt-5.4-mini` with Structured Outputs. **One call per field group** to keep prompts short:
  1. Identity + contact + ownership + geography (Impressum, Kontakt, Über uns)
  2. Scale + clients + memberships
  3. Services
  4. Hardware + operations (public fields only)
  5. Software + digital
  6. Financial (public only: `financial_reporting_year`, `annual_revenue_eur`)
- Only pages relevant to each group are sent (keyword routing over blocks), so each call stays
  small.
- Each value comes with a quote, block ID and as-of date. Code checks:
  - The quote is found in the block, and numbers or e-mails are inside the quote.
  - The value fits its type and allowed values.
  - Unit rules: Wohnungen/Wohneinheiten → `managed_residential_units`; Geräte/Zähler →
    `managed_devices`; Liegenschaften/Gebäude → `managed_properties`.
  - Brand names must be in the quote (for `device_manufacturers` and similar).
- Fields read by code, not the model: `register_number`, `register_court`, `legal_form`,
  `hq_postcode`, `federal_state` (from the postcode), `business_phone` format.
- `units_evidence_status`: `Verified` if stated; `Estimate` only with a derivation written in
  Evidence; otherwise `Unknown`.
- **Yes/No/Unknown:** `Yes` needs a quote. `No` only with explicit negative evidence. If the site
  was read and nothing was found: `Unknown`.

### 3.6 Gap search (bounded)

- For **missing core fields only** (for example founding year, managing director, residential
  units, DEUMESS membership, service area): at most 2 web-search calls per entity.
- Found URLs are fetched and go through the same extraction and checks (rule 16).
- Third-party sources (trade press, association pages) are allowed. Generic directories only when
  nothing better exists, with confidence lowered.
- **Registers:**
  - `register_number`, `register_court` and `managing_director` come from the Impressum.
  - The Handelsregister portal is **not** crawled automatically: its usage rules forbid systematic
    retrieval (the lead-scraper skipped it on 10 Dec 2026).
  - Bundesanzeiger (published accounts, for `annual_revenue_eur`): open question 1.

### 3.7 Normalise, validate, assign IDs

- Apply the brief's normalisation (rule 5). Validate IDs, URLs (live check), numeric types and
  allowed values.
- `target_id` assigned once per entity in discovery order after dedup (MD-001 …) and never
  reused, even if an entity is later excluded.
- `research_date` = date of the last research pass. `research_status`: Researched / Needs review
  (conflicts, low confidence, eligibility "review") / Excluded.
- `research_notes`: conflicts and missing core fields, short.

### 3.8 Writeback

- Write into a **copy** of the template (`data/out/…_YYYY-MM-DD.xlsx`), Targets from row 5,
  exact row-4 field names, openpyxl with formulas kept.
- Only public fields and provenance are written. The writer has an allow-list made from
  `fields.json` (stages Public core / Public optional / System, plus `research_status`).
- **Upsert:** if the target workbook already has a value in a protected column (human notes,
  outreach, ratings, due diligence), it is never touched. For public fields, a human edit in the
  last workbook wins over a new pipeline value; the conflict is listed in the QA report.
- Evidence tab: one row per fact (all columns of the tab). The table range is extended as needed.
- `core_data_coverage` and the score are left to the workbook formulas.

### 3.9 QA report

- Counts: candidates by source, researched, eligible, duplicates, excluded (by reason), needs
  review.
- Missing-field rate per field (core and optional), cost and time per step.
- **Hand check:** 30 random records against their sources, field by field (brief acceptance
  criterion). Precision per field group is reported.
- Output: `reports/qa_YYYY-MM-DD.md` plus the populated workbook.

---

## 4. Pilot

### 4.1 Scope

1. **Discovery pilot**: all discovery sources for **3 federal states**: Berlin, Bavaria and
   Saxony (one city-state, one large state, one eastern state).
   - Measures candidates per state, overlap between sources, eligibility rate and search cost.
   - Projection to 16 states is weighted by population or number of households.
2. **Research pilot**: **25 eligible entities**, chosen to cover the mix:
   - 3 big groups (for example ista, Techem, Brunata-Metrona)
   - 5 nationwide independents or digital firms
   - 10 regional firms
   - 7 local firms
   - at least 5 of them from the Partner-Management list
3. **Answer key**: for 10 of the 25, every public core field is filled by hand from the sources
   **before** the pipeline runs. This measures precision and recall honestly (lead-scraper
   lesson 19).

### 4.2 What the pilot measures

| Measure | How |
|---|---|
| Cost per candidate and per eligible entity, per step | `usage` table (tokens, tool calls, USD) |
| Wall time per entity, per step | `runs` table timestamps; crawl concurrency recorded |
| Eligibility rate (eligible / candidates) | Drives the number of candidates needed for 300 |
| Duplicate rate | Brand, branch and redirect merges |
| Fill rate per field | Share of entities with a value (`Unknown` counted separately) |
| Precision per field group | Answer key (10 entities) plus a hand check of the other 15 |
| Failures | Blocked sites, robots.txt skips, JS-only sites, PDFs |

### 4.3 Projection formula

```
full_cost  = discovery_cost_per_state × 16 (weighted)
           + candidates_needed × (website + eligibility + crawl cost)
           + eligible_target (≤300) × (extraction + gap search cost)
candidates_needed = 300 / eligibility_rate
full_time  = (candidates_needed × crawl_time / concurrency) + model time (or the Batch API window)
           + hand QA hours (30 records × ~10 min)
```

### 4.4 Pilot decision (go / change / stop)

- **Go** if core-field precision ≥ 95% on the answer key and the projected cost is within budget.
- **Change** if a field group has precision < 90%: fix its prompt or checks, then rerun only the
  pilot cohort.
- Fields with < 5% fill in the pilot are still kept (the workbook is the spec), but the
  pipeline stops gap-searching for them.

---

## 5. First cost and time estimate (to be replaced by pilot numbers)

Based on real lead-scraper costs (`usage` table, Dec 2026, `gpt-5.4-mini` at $0.75 / $4.50
per 1M input / output tokens):

| Step | Lead-scraper reference | Per unit | Units (full run) | Cost |
|---|---|---|---|---|
| Discovery web search | `search.discovery` $0.053/call | 128–250 calls | 1 run | $7–13 |
| Website finder | `search.find_website` $0.054/call | only candidates without a domain, ~50% | ~400 | ~$22 |
| Eligibility | `classify` / `extract_qualify` ~$0.008 | 1 call | ~800 candidates | ~$6 |
| Extraction (6 groups) | `extract_deep` $0.011/call | ~$0.07/entity | 300 | ~$21 |
| Gap search | `search.gap2` $0.018/call | ≤2 calls, ~$0.03/entity | 300 | ~$9 |
| **Total OpenAI** | | | | **~$65–100** (safety ×1.5: **≤ $150**) |
| Pilot | | 3 states + 25 entities | | **~$10–20** |

- Assumption: about 800 candidates are needed for 300 eligible (an eligibility rate of about 40%
  is a guess; the pilot sets it).
- **Run time:**
  - Crawl: about 1–2 min per site, 8 in parallel → about 3–4 h for 800 candidates.
  - Model calls: about 2–3 h, or up to 24 h through the Batch API at half price.
  - Hand QA: about 5 h.
- **Build time:**
  - M0–M3 (below): about 4–5 working days.
  - Pilot: run plus review, about 1 day.
  - Full run plus QA: about 2 days.

---

## 6. Milestones

| # | Milestone | Done when |
|---|---|---|
| M0 | Setup: `git init`, venv, modules copied from the lead-scraper, `fields.json` generated from the Data Dictionary, SQLite schema | Schema built from the workbook; tests run offline |
| M1 | Discovery + dedup + eligibility | Pilot states produce a candidate list with sources and categories |
| M2 | Crawl + extraction + checks + gap search | 5 test entities produce facts with quotes; checks reject bad samples |
| M3 | Normalise + writeback + QA report | Workbook copy opens in Excel and Google Sheets, formulas intact, Evidence filled |
| M4 | **Pilot** (section 4), answer key prepared first | Pilot report: cost, time, fill rates, precision, projection |
| M5 | **Decision with you**: go / change / stop, budget OK | Your approval |
| M6 | Full run: all 16 states, up to 300 eligible | QA counts complete |
| M7 | QA: 30-record hand check, QA report, workbook delivered (Slack / Drive) | Acceptance criteria of the brief met or shortfall explained |

---

## 7. Open questions (defaults used until answered)

| # | Question | Default |
|---|---|---|
| 1 | Bundesanzeiger (published accounts, for `annual_revenue_eur`): automated lookups allowed by its terms? | No automation. The field is filled only from the company's own pages or press. The Bundesanzeiger is checked by hand for A/B targets later. |
| 2 | Do the big 5 (ista, Techem, Brunata-Metrona, Minol, Kalo) and their subsidiaries count toward the 300? | Yes, classified as group-owned, as the brief says. |
| 3 | Output: xlsx only, or also a Google Sheet? | xlsx (the brief says "populated workbook"), uploaded to Drive / Slack on request. |
| 4 | Budget cap for the full run? | $150 OpenAI; a stop is triggered at $200. |
| 5 | Who does the 30-record hand check? | Me (Apsal), with a list prepared by the pipeline. |
| 6 | Is `succession_signal` evidence (for example a public sale listing that names the firm) wanted in Evidence for reviewers? | Only explicit, named public sources, written to Evidence flagged "review". The Targets field stays blank. |
