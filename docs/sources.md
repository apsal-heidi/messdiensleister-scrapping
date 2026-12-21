# Source research: German Messdienstleister (heat/water metering providers)

Scope: public web sources that can fill the field groups of the M&A longlist (up to 300 companies).
Method: web search plus page fetches on 2026-12-21. Every URL below was either fetched or appeared in search results. Items marked **UNVERIFIED** were not confirmed by fetch.

Legend
- **Coverage** (for small regional providers): H = high, M = medium, L = low
- **Evidence**: O = official/register, S = self-reported (company site), T = third-party
- **Access**: robots/terms status as checked; no source was accessed beyond fetch/search

---

## 1. Source inventory

### 1.1 Association and directory sources

| # | Source | URL (verified) | Fields it can fill | Coverage (small) | Evidence | Automated access |
|---|---|---|---|---|---|---|
| A1 | **co2online Messdienstleister nach PLZ** (PDF, 33 pp., "Stand 06.11.2026") | https://www.co2online.de/co2online/Multimedia/Publikationen/Liste_Messdienstleister_nach_PLZ.pdf (also linked from https://www.heizspiegel.de/) | company_name, provider_category (implied), service_postcode_regions (PLZ group membership), coverage_scope (nationwide vs. regional). Contact and legal form are **not** in the list. | H for coverage. ~276 unique names across 97 PLZ groups (approx., my count from text extraction; duplicates across groups). | T (publisher is a non-profit; list is self-compiled, "erhebt keinen Anspruch auf Vollständigkeit") | PDF, free download. No robots/API. Use as a seed list, not as a fact source. |
| A2 | **DEUMESS** (member network of independent metering and energy services; website says it connects independent metering providers, Stadtwerke and property companies) | https://www.deumess.de/ | Membership status (deumess_member), other_memberships context. Has "Mitglieder", "Mitgliederportal", "Mitglied werden", and a Messdienst search with Umkreissuche (PLZ/place) and an A–Z overview. | M. Public member list **not found**. Lobby register gives 216 members (27.05.2024) and states members are legal entities. | O (lobby register) / S (website) | Member list is not public. The Messdienst search is web-form based; a guessed URL `/messdienst-suche` returned 404 (not a valid URL). Do not automate form queries without checking the site's terms. |
| A3 | **DEUMESS Lobbyregister entries** | https://www.lobbyregister.bundestag.de/ (entries R004960; PDF "Jahresabschlussbericht DEUMESS e.V." 2025 found in search) | Lobbying association facts, member count, sometimes association financials (only for the association, not members) | M (association-level only) | O | Lobbyregister is official public register; PDFs are downloadable. |
| A4 | **ARGE HeiWaKo / bved** | arge-heiwako.de **redirects (301) to https://bved.info/** (verified). Search snippets claim ARGE HeiWaKo sets the data-exchange standard and has a "Schlüsselnummern" table ("U") on arge-heiwako.de; **UNVERIFIED** (site now redirects). | If the Schlüsselnummer table is still available: company_name, provider code, other_memberships. | L–M (unclear after redirect) | T / O (lobby register mention) | bved.info (verified): navigation has "Mitglieder" and "Datenaustausch" (Aktive Spezifikationen), but **no member list in the fetched text**. Robots/terms not checked (fetch of robots failed). |
| A5 | **BVED Datenaustausch specifications** (BVED/ARGE HeiWaKo standard, versions 3.05–3.08 cited by immoware24) | https://bved.info/ (Datenaustausch → Aktive Spezifikationen) | Technical: data_export_formats, radio/data standard context. Not a company list. | n/a for companies | O | As A4. |
| A6 | **VDIV Deutschland partner overview** | https://vdiv.de/partneruebersicht (linked from partner profile pages, e.g. https://vdiv.de/partneruebersicht/heidi-systems — verified) | company_name, provider_category ("Kooperationspartner"), contact person, business address, email, website, services text (for partners only). | M (lists VDIV partner companies, which are mostly software/service vendors, not all Messdienste) | S (self-written profile) | Partner profile pages are public and fetchable. Robots/terms **not checked**. |
| A7 | **VDIV magazine / partner news** | https://vdiv.de/publikationen/magazine/detail/vom-zaehler-bis-zur-abrechnung (found in search; not fetched) | Possibly company mentions (trade-press) | L | T | Not checked. |

### 1.2 Manufacturer partner finders

| # | Source | URL | Fields | Coverage | Evidence | Automated access |
|---|---|---|---|---|---|---|
| M1 | **QUNDIS** contact/support pages | https://www.qundis.com/contact/contact-us (verified) | Only QUNDIS' own contacts. **No partner or dealer locator found.** Page states QUNDIS does not support tenants or homeowners directly. | L (no partner data) | O (manufacturer) | Not applicable. Do not expect a fill from QUNDIS. |
| M2 | **Engelmann Sensor** | Official site not returned by search. Third-party partner pages: https://www.officium.gmbh/en/partner/product-partner-engelmann/ (names Officium as product partner, not a list); https://elvaco.se/sv/product/oem-partners/engelmann-sensor-gmbh--Partner-Engelmann | Only reseller-pair evidence (who sells Engelmann-based products). Product: HCA e2 with integrated wM-Bus (product page on third-party reseller zaehlershop.com) | L | T | Not checked. |
| M3 | **Techem** (large national provider, not a small regional one) | https://www.techem.com/de/de (redirect target of techem.de, verified redirect only; content **not read**) | Not used for small providers; useful as large-player reference only. | n/a | O | Not checked. |
| M4 | **ista developer portal** | https://www.ista.com/developer-portal/ (verified) | Technical integration docs for the ista Data Hub (OAuth 2.0, Swagger/YAML). Helpful for `api_available` on ista only, not a provider list. | L (for small providers) | O | Documentation is public; access requires OAuth, and no usage terms were stated on the page. Do not use it for scraping. |

### 1.3 Software vendor partner lists

| # | Source | URL | Fields | Coverage | Evidence | Automated access |
|---|---|---|---|---|---|---|
| S1 | **Impower partner overview** (casavi × Impower integration; "Partners" nav → /partner-overview) | https://www.impower.de/partners/incon (verified); overview at https://www.impower.de/partner-overview (linked from partner page, **not fetched**) | other_software_partners, aareon/casavi/impower integration (property-side, not Messdienst data). Messdienst-specific: ista link ("Impower – ista webservice") mentioned in an Impower/ista page (search result, not fetched). | M for the integration flag; L for Messdienst-specific data | S (vendor) | Not checked. |
| S2 | **Aareon Wechselmanagement** service description (PDF, 09/2025) | https://www.aareon.de/hubfs/Aareon%20-%20Documentencenter/Final_073_Leistungsbeschreibung_Aareon%20Wechselmanagement_202509.pdf (found in search; **not fetched**) | Notes an interface to Wärmemessdienstleister (Messdienst integration in principle). Does not name providers. | L | S | Not checked. |
| S3 | **Conlivo** (softguide listing) | https://www.softguide.de/programm/conlivo (found in search; not fetched) | billing_software (product), lists Aareon and Impower as connected ERPs | L–M (product evidence, not provider evidence) | T | softguide is a directory; terms not checked. |
| S4 | **softguide Heizkosten-/Nebenkostenabrechnung category** | https://www.softguide.de/software/heizkostenabrechnung (found in search; not fetched) | billing_software vendor list (for small Messdienste, e.g. DIGIHEIZ by hellohousing is mentioned in a search summary; **UNVERIFIED**) | L–M | T | Not checked. |
| S5 | **immoware24 Liegenschaften PDFs** (customer/property lists with DTA import instructions) | https://www.immoware24.de/wp-content/uploads/2025/01/7_Liegenschaften.pdf (found in search; not fetched) | Shows DTA-file data import from Messdienste (data_export_formats). | L | S (software vendor) | Not checked. |

### 1.4 Company and register sources

| # | Source | URL | Fields | Coverage | Evidence | Automated access |
|---|---|---|---|---|---|---|
| R1 | **Unternehmensregister** (official register of published filings) | https://www.unternehmensregister.de/ureg/ (verified page; terms PDF at https://www.unternehmensregister.de/i18n-doc/D061_UReg_nutz_0118_de.pdf, linked, not read in full) | Official filings: financial_reporting_year, annual_revenue_eur (only for companies filing), shareholders (only for listed/filing companies). | L–M (most small Messdienste are GmbH with § 326 HGB exemption and no public accounts) | O | Search is free; retrieval of § 326(2) HGB deposited accounts requires **registration** (per search snippet from the Nutzungsbedingungen; not confirmed against full PDF). Automated retrieval terms **not confirmed**. |
| R2 | **Bundesanzeiger** (annual financial statements, Jahresabschlüsse) | https://www.bundesanzeiger.de/ (robots.txt verified in part) | financial_reporting_year, annual_revenue_eur, managing_director, shareholders (in some filings). | L–M (small GmbHs often file only "Kleinstkapitalgesellschaft" short forms with no revenue) | O | **robots.txt (partial, fetched):** `User-agent: *` disallows `/nlp` and `/construction_page.html`; AhrefsBot and MJ12bot are fully disallowed. No Crawl-delay. **Commercial API**: a vendor (Dealfront) claims paid API access; not official. Bulk retrieval of Jahresabschlüsse is **paid** per the Bundesanzeiger Verlag (search snippet). Full AGB not read, so automated-use clause **UNVERIFIED**. |
| R3 | **Handelsregister** (court register, register_number, register_court, legal_form, registered_company_name, active status) | https://www.handelsregister.de/rp_web/mask.do (fetched: HTTP 400 to WebFetch; not a usable page for automation) | register_number, register_court, legal_form, registered_company_name, founding_date (where registered), active_company | M for identity fields (every GmbH is in it) | O | **Restricted:** HRV § 52 (gesetze-im-internet.de/hdlregvfg/__52.html) requires that automated retrieval is limited to single Registerblatt lookups and no targeted search for natural persons. Systematic bulk retrieval is treated as data-protection-sensitive (Bundesrat Drucksache 2023 discussion). **Do not run systematic retrieval.** Use per-company manual or consented lookup, or a licensed commercial data provider. robots.txt fetch failed (socket error), so it is **UNVERIFIED**. |
| R4 | **North Data** (aggregator of register data) | https://www.northdata.de/ (AGB link at /_agb and /_terms; **not fetched**) | Shareholders, managing directors, register data, financial data (paid tiers). | M | T (aggregator) | Terms **not read** (fetch returned search page). Treat as **UNVERIFIED** until the AGB are read. |
| R5 | **OpenCorporates / Dealfront / similar** | Not checked. Mentioned only as third-party commercial APIs. | Register-derived fields | M | T | Paid, terms not checked. |

### 1.5 Job portals and employer review

| # | Source | URL | Fields | Coverage | Evidence | Automated access |
|---|---|---|---|---|---|---|
| J1 | **Bundesagentur für Arbeit Jobbörse** | https://www.arbeitsagentur.de/jobsuche/ (job detail pages found in search, e.g. /jobsuche/jobdetail/10001-1003487235-S, /jobsuche/jobdetail/10000-1207356039-S) | Employer name, location, job description (reveals own installers vs. outsourcing, metering hardware named in job text, e.g. Funkanlagen, wM-Bus-like wording) | M | S (employer-written ad) | Job Search API exists (public API for job search by BA, registration/key required). **Not checked.** Job detail pages are public. |
| J2 | **Stepstone** | https://www.stepstone.de/cmp/de/Mess-Profis-GmbH-170215/uber-das-unternehmen.html (verified company profile example); https://www.stepstone.de/robots.txt (fetched) | Company profile text (employer_count sometimes, company description, locations) | L–M | S | **robots.txt (fetched):** `User-agent: *` disallows `/cmp/*/jobs/*/in-*`, `/jobs/*?*`, `/listing`, `/search-results`, `/?*` and `/*?*` (broad query-string block). Automated scraping of listings and company pages is **disallowed in practice**. |
| J3 | **Indeed** | https://de.indeed.com/ (not fetched) | Job ads, company page | M | S | Not checked; Indeed prohibits scraping in its terms (not verified here). |
| J4 | **Kununu** | https://www.kununu.com/de/ (robots.txt fetch returned empty content; **UNVERIFIED**) | employer_count (sometimes), company description | L | S (employee reviews) | Not checked; treat as manual only. |
| J5 | **Workwise / campusjaeger / jobs.ch / join.com** job boards | Found in search (e.g. https://www.workwise.io/en/job/109020, https://join.com/companies/allgaeu-messpartner/16468098-anlagenmechaniker-m-w-d) | Own installers, staffing, employer name, region | L–M | S | Not checked. |

### 1.6 Professional networks and map data

| # | Source | URL | Fields | Coverage | Evidence | Automated access |
|---|---|---|---|---|---|---|
| L1 | **LinkedIn company pages** | https://www.linkedin.com/company/… (pattern; not fetched) | company_linkedin_url, employee_count (ranges), HQ, description, founding_year, specialities | H for company_linkedin_url, M for employee_count | S | **robots.txt (fetched, partial):** explicit statement that automated access requires LinkedIn's permission; `Googlebot` group disallows `/jobs?runSearch*` and `/companyDir*`; AI-training agent fully disallowed. Scraping is contrary to LinkedIn terms. **Do not scrape**; use manual lookups or licensed data. |
| L2 | **Google Business Profile** | via Google Maps | phone, address, opening hours, website | H for phone and address | S | Google Places API is paid and metered; terms restrict caching and storing. Use official API only. |
| L3 | **OpenStreetMap / Nominatim** | https://operations.osmfoundation.org/policies/nominatim/ (verified) | hq address, geocoding (postcode/city/state), some business POIs | M for geo, L for business data | T (crowd-sourced) | **Verified policy:** max 1 request/s, identifying User-Agent required, systematic scraping and enumerating POIs/grids **prohibited**, bulk POI downloads prohibited; use planet files or regional extracts instead. |
| L4 | **Overture Maps Places** | https://docs.overturemaps.org/getting-data/ (verified) | Business name, category, address, geometry; website/phone present in schema (per Overture docs; not fetched in detail) | M for name/address/category | T (aggregated) | Free, bulk download via S3/GeoParquet and CLI (`pip install overturemaps`). **License of Places data not confirmed in fetch**; check "Attribution and Licensing" page before commercial use. Bulk download is the sanctioned way. |
| L5 | **Wikipedia (de)** | https://de.wikipedia.org/ (not fetched) | Founding year, parent company, HQ, employee count for the few large providers (Techem, Ista, Brunata, Minol, Qundis) | L for small providers | T | CC BY-SA; API available for free. Not checked further. |

### 1.7 Trade press and news

| # | Source | URL | Fields | Coverage | Evidence | Automated access |
|---|---|---|---|---|---|---|
| P1 | **DW Die Wohnungswirtschaft** | https://www.diewohnungswirtschaft.de/ (not fetched) | Company news, acquisitions, partnerships | L | T | Not checked. |
| P2 | **IVV (Immobilienverband) / VDIV magazine** | VDIV magazine articles (search hits, e.g. https://vdiv.de/publikationen/magazine/detail/ueber-die-verbrauchs-messung-hinaus, https://vdiv.de/publikationen/magazine/detail/neue-moeglichkeiten) | Company mentions, technology stance, partner ties | L | T | Not checked. |
| P3 | **Heizspiegel (co2online)** | https://www.heizspiegel.de/ (footer link on PDF) | Same list as A1; provider reviews not confirmed | L | T | Not checked. |

### 1.8 Official registers outside Germany's core (quick check)

- **Lobbyregister** (A3) gives association data; it is the most reliable public source for DEUMESS membership count.
- **Gesetze im Internet** (HRV § 52, https://www.gesetze-im-internet.de/hdlregvfg/__52.html): confirms the legal limit on automated Handelsregister retrieval (see R3).

---

## 2. Access and terms findings (summary)

| Source | Check status | Finding | Implication |
|---|---|---|---|
| handelsregister.de | Restricted by law (HRV § 52) | Automated retrieval limited to single Registerblatt; no targeted natural-person search. robots.txt not retrieved. | No systematic crawl. Use per-company lookups or a licensed provider. |
| bundesanzeiger.de | robots.txt fetched (partial) | Only `/nlp` and `/construction_page.html` disallowed for `*`; AhrefsBot and MJ12bot blocked. Full AGB not read. Bulk access paid. | Automated access not explicitly banned in robots.txt; confirm AGB before any bulk use. |
| unternehmensregister.de | Partially checked | Free search; deposited-accounts retrieval needs registration (snippet). Full terms PDF not read. | Registration needed for accounts. Automation terms UNVERIFIED. |
| North Data | Not checked (AGB not returned) | UNVERIFIED | Read AGB before any use. |
| LinkedIn | robots.txt fetched (partial) | Explicit prohibition of automated means without permission. | Do not scrape. |
| Stepstone | robots.txt fetched | Broad disallow for `/jobs/*?*`, `/cmp/*/jobs/*/in-*`, query strings | Do not scrape listings or company pages. |
| Kununu | robots.txt fetch returned empty | UNVERIFIED | Treat as manual only. |
| OSM Nominatim | Policy fetched | 1 req/s, identifying User-Agent, no systematic scraping or POI bulk downloads | Use planet/regional extracts instead. |
| Overture Maps | Docs fetched | Bulk access via S3/GeoParquet; license not confirmed | Use bulk download; confirm license. |
| ista developer portal | Docs fetched | OAuth 2.0 protected API; no public usage terms stated | Only with partner access. |
| DEUMESS website | Fetched | No public member list; search form exists | Do not automate search form without written permission. |
| co2online PDF | Fetched and extracted | Free PDF, non-exhaustive, provider names only | Safe to use as seed list. |
| QUNDIS, Engelmann | Fetched/searched | No partner locator found | Direct contact needed. |

---

## 3. Field-by-field source ranking

Ranking is by expected fill rate for small regional providers. "Best" means most likely to yield a usable value with evidence.

### Identity
1. **Handelsregister** (R3): register_number, register_court, legal_form, registered_company_name, active_company. Restricted for automation; use per-company manual lookup.
2. **co2online PLZ list** (A1): company_name seed, regional coverage.
3. **Company website Impressum** (self-reported): legal_form, registered_company_name, register_number, register_court, managing_director, business_email, business_phone, hq address. Usually the best evidence for identity fields. Not a registry source but legally required under § 5 TMG (Impressumspflicht; statute reference from general knowledge, not fetched).
4. **Google Business Profile / OSM** (L2, L3): phone, hq address, postcode.

### Contact and ownership
1. **Company website Impressum and contact page** (S): managing_director, business_email, business_phone, contact_person.
2. **Bundesanzeiger / Unternehmensregister** (R1, R2): managing_director and shareholders for filing companies only.
3. **North Data** (R4): shareholders and managing directors for GmbHs. Terms must be read first.
4. **LinkedIn company page** (L1): company_linkedin_url (high coverage), management_profile_url. Manual only.

### Geography
1. **co2online PLZ list** (A1): service_postcode_regions, coverage_scope.
2. **Company website** (S): branch_locations, service_area.
3. **OSM / Overture** (L3, L4): hq geocoding, postcode, city, state.

### Scale and clients
1. **Company website** (S): reference_customers, managed_residential_units (often stated), customer_segments.
2. **Lobbyregister / DEUMESS** (A2, A3): deumess_member (yes/no only if the company's own site says so; member list not public).
3. **VDIV partner overview** (A6): membership and partner ties for VDIV partners.
4. **Job ads** (J1, J5): employee_count (rough), own installers (Monteur ads).
5. **Kununu / LinkedIn** (J4, L1): employee_count ranges (manual only).

### Services and hardware
1. **Company website service pages** (S): heating_cost_billing, operating_cost_billing, consumption_reading, device_rental, smoke_detector_service, legionella_testing, electricity_metering, heat_pump_metering, white_label_services. Usually the richest source.
2. **Manufacturer sites** (M1, M2): no partner list found. Low yield; use the company website's "Partner" or "Hersteller" page instead.
3. **Job ads** (J1, J5): wM-Bus, Funk, Heizkostenverteiler, Rauchwarnmelder mentioned in job text; reveals device types in use.
4. **Company website and its PDF brochures**: device_manufacturers and radio_protocols are usually named in product pages.

### Software
1. **Company website "Software" or "Kundenportal" pages** (S): customer_portal, tenant_portal, mobile_app, api_available, data_export_formats.
2. **Impower / casavi / Aareon / ista partner pages** (S1, S2, M4): other_software_partners, Aareon/casavi/impower flags. Confirmed for Impower × casavi and ista; Aareon Wechselmanagement exists as a product description (S2). Messdienst-specific Aareon integration **not confirmed**.
3. **softguide / billing product pages** (S3, S4): names of billing software used in the market.

### Financial
1. **Bundesanzeiger / Unternehmensregister** (R1, R2): financial_reporting_year, annual_revenue_eur. Only for companies that file full accounts. Expect most small GmbHs to be empty.

---

## 4. Recommendation (ranked)

Top 10 sources by expected fill yield across the 300-company list:

1. **Company website Impressum + service pages** (S, all groups): identity, contact, services, reference customers. Highest yield; must be manual or with a per-site crawler that respects robots.txt.
2. **co2online Messdienstleister PLZ list** (A1): seed list of ~276 unique names plus PLZ coverage. Free and non-restricted.
3. **Handelsregister per-company lookups** (R3): register_number, register_court, legal_form, active status. Mandatory for identity. Manual or paid provider only.
4. **Bundesanzeiger / Unternehmensregister** (R1, R2): financial and shareholder data for filing companies. Confirm AGB first.
5. **VDIV partner overview** (A6): partner status and contact for VDIV member companies.
6. **Impower / casavi / ista partner pages** (S1, M4): software integration flags.
7. **DEUMESS website and Lobbyregister** (A2, A3): membership status (yes/no). Member list not public.
8. **Google Business Profile** (L2): phone, address. Official API only.
9. **Job ads at Bundesagentur für Arbeit** (J1): own installers and device names. Official job search API exists.
10. **OSM / Overture bulk extracts** (L3, L4): geocoding, postcode, business name for coverage. Bulk only.

Sources to skip or use only with written permission: Handelsregister systematic crawl (HRV § 52), LinkedIn scraping, Stepstone and Indeed listing scrape, OSM POI enumeration, North Data without reading its AGB, Bundesanzeiger bulk scraping without AGB check.

### Fields likely to stay empty for most small providers
- **financial_reporting_year, annual_revenue_eur**: most small GmbHs publish only short forms or no revenue.
- **shareholders, parent_company, owner_managed, family_business**: not in public registers for most small companies; North Data may fill some, but unverified.
- **employee_count**: only ranges from LinkedIn or Kununu; often blank for small firms.
- **managed_residential_units, managed_properties, managed_devices, customers_count**: rarely published.
- **deumess_member, other_memberships**: DEUMESS member list is not public; BVED/ARGE HeiWaKo member list not found.
- **device_manufacturers, gateway_manufacturers, own_hardware_brand**: only if the company names them on its site; manufacturer partner finders (QUNDIS, Engelmann) have no public list.
- **billing_software, proprietary_software**: rarely named; partial via softguide or job ads.
- **arge_bved_exchange, digital_order_processing, automated_billing, api_available**: usually not stated.
- **uvi, uvi_portal, legionella_testing, electricity_metering**: only if the company lists the service.

---

## 5. Open items and unverified points
- handelsregister.de robots.txt: fetch failed (socket error). Not verified.
- North Data AGB: not retrieved. Not verified.
- Unternehmensregister full Nutzungsbedingungen PDF: not read. Registration requirement comes from a search snippet.
- Bundesanzeiger full AGB: not read; only partial robots.txt.
- Kununu robots.txt: empty response.
- ARGE HeiWaKo: domain now redirects to bved.info; the Schlüsselnummern table referenced in snippets is not confirmed.
- DEUMESS Messdienst search page: guessed URL returned 404; the real search URL is not confirmed.
- Overture Places license: not confirmed in fetched text.
- Engelmann official partner list: not found.
- Aareon Messdienst integration: product description only.
- DIGIHEIZ (hellohousing) as a billing product: mentioned in a search summary; not verified on its own site.
- co2online list entry count: approximate (text extraction, duplicates across PLZ groups). Unique count ~276 by my grep; treat as an estimate.

