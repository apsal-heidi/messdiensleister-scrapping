"""Discovery (PLAN 3.2): candidate sources -> candidates + candidate_sources (+ overlap report).

Sources (CLI names): co2online, partner, leaddb, deumess, overture, websearch.
    python -m ma_pipeline discover --sources co2online,partner,leaddb,deumess,overture,websearch --states Berlin

Each candidate row stores the first source; every sighting goes to candidate_sources (source, source_url).
Candidates are matched across sources by normalised name key (dedup.name_key); the real merge into legal entities
is dedup.py. raw_json holds per-source details (PLZ groups, region, membership URL, ...).
"""
from __future__ import annotations

import csv
import json
import re
import sqlite3
import subprocess
import time
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path

from . import core, geo
from . import db as dbm
from . import dedup

SEEDS = core.DATA / 'seeds'
CO2_URL = 'https://www.co2online.de/co2online/Multimedia/Publikationen/Liste_Messdienstleister_nach_PLZ.pdf'
CO2_PDF = SEEDS / 'Liste_Messdienstleister_nach_PLZ.pdf'
PARTNER_CSV = SEEDS / 'partner_tab.csv'
LEADS_DB = core.ROOT.parent / 'lead-scraper' / 'data' / 'leads.sqlite'
DEUMESS_URL = 'https://www.deumess.de/umkreissuche'
OVERTURE_RELEASE = '2026-11-18.0'      # same release as ../lead-scraper
OVERTURE_S3 = f's3://overturemaps-us-west-2/release/{OVERTURE_RELEASE}/theme=places/type=place/*'
OVERTURE_CACHE = core.CACHE / f'overture_messdienst_de_{OVERTURE_RELEASE}.parquet'
OVERTURE_NAME_RX = ('(?i)(Messdienst|Wärmemess|Waermemess|Heizkosten|Verbrauchserfassung|Funkablesung|Wasserzähler|'
                    'Nebenkostenabrechnung|Heizkostenabrechnung|Ablesedienst|Wärmedienst|Mess-?\\s?und\\s?Abrechnung)')
# categories that count as relevant even when the name regex is the only hit (reported, not used as a filter)
OVERTURE_CATEGORIES = {'property_management', 'real_estate_service', 'utility_service', 'hvac_service', 'energy_company',
                       'b2b_service', 'business_consulting', 'professional_service', 'plumbing', 'heating_and_air_conditioning'}
SOURCE_NAMES = {'co2online': 'co2online', 'partner': 'partner_sheet', 'leaddb': 'lead_scraper', 'deumess': 'deumess',
                'overture': 'overture', 'websearch': 'web_search'}
ALL_SOURCES = tuple(SOURCE_NAMES)


# ---------------------------------------------------------------- candidate store
def _legal_score(name: str) -> int:
    return 1 if dedup.legal_form(name) else 0


def upsert_candidate(db: sqlite3.Connection, name: str, source: str, source_url: str = '', *, website: str | None = None,
                     state: str | None = None, city: str | None = None, postcode: str | None = None,
                     raw: dict | None = None) -> tuple[str, bool]:
    """Insert or enrich a candidate keyed by name key. Returns (candidate_id, is_new)."""
    name = core.norm(name)
    key = dedup.name_key(name)
    if not key:
        raise ValueError(f'empty name key for {name!r}')
    cid = core.ident('cand', key)
    web = core.norm(website) if website else None
    if web and (dedup.is_portal(web) or not core.domain(web)):
        web = None
    if web and '://' not in web:
        web = 'https://' + web
    dom = core.domain(web) if web else None
    now = core.now()
    with core.write_lock, db:
        row = db.execute('SELECT * FROM candidates WHERE id=?', (cid,)).fetchone()
        if row is None:
            db.execute('INSERT INTO candidates(id,name,domain,website_url,source,source_url,state,city,postcode,raw_json,'
                       'created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                       (cid, name, dom, web, source, source_url, state, city, postcode,
                        core.jdump({source: raw or {}}), now))
            new = True
        else:
            new = False
            raws = json.loads(row['raw_json'] or '{}')
            raws.setdefault(source, {})
            for k, v in (raw or {}).items():
                if isinstance(v, list) and isinstance(raws[source].get(k), list):
                    raws[source][k] = sorted(set(raws[source][k]) | set(v), key=str)
                else:
                    raws[source][k] = v
            upd = {'raw_json': core.jdump(raws)}
            if _legal_score(name) > _legal_score(row['name']):
                upd['name'] = name
            if web and not row['website_url']:
                upd.update(website_url=web, domain=dom)
            for col, v in (('state', state), ('city', city), ('postcode', postcode)):
                if v and not row[col]:
                    upd[col] = v
            db.execute(f'UPDATE candidates SET {", ".join(k + "=?" for k in upd)} WHERE id=?', (*upd.values(), cid))
        db.execute('INSERT OR IGNORE INTO candidate_sources(candidate_id,source,source_url,seen_at) VALUES(?,?,?,?)',
                   (cid, source, source_url or '', now))
    return cid, new


def _count(db, source: str, new: int, seen: int) -> dict:
    return {'source': source, 'seen': seen, 'new': new, 'existing': seen - new}


# ---------------------------------------------------------------- a. co2online
_TAILS = {'gmbh', 'mbh', 'abrechnungsdienst', 'messdienst.de', 'kg', 'ag'}


def parse_co2online_text(text: str) -> dict[str, dict]:
    """pdftotext -layout output -> {display name: {'plz2': [...], 'nationwide': bool, 'variants': {raw: n}}}.
    Layout: a nationwide block, then groups '01xxx: Name' followed by indented names, one per line; long names wrap
    onto the next line (joined when the line is a known tail like 'GmbH', or the previous line ends with '-'/'und')."""
    lines = text.split('\n')
    entries: list[tuple[str | None, str]] = []          # (plz2 or 'ALL', raw line)
    group = None
    in_all = False
    for line in lines:
        if 'Deutschlandweit' in line:
            in_all = True
            group = 'ALL'
            continue
        m = re.match(r'^\s*(\d{2})xxx:\s*(\S.*)$', line)
        if m:
            group, in_all = m.group(1), False
            entries.append((group, m.group(2).strip()))
            continue
        if group and re.match(r'^\s{4,}\S', line) and not re.match(r'^\s*Seite \d+ von', line.strip()):
            entries.append((group, line.strip()))
    merged: list[tuple[str, str]] = []
    for g, raw in entries:
        if merged and merged[-1][0] == g and (raw.lower() in _TAILS or merged[-1][1].endswith(('-', ' und', '&'))):
            sep = '' if merged[-1][1].endswith('-') else ' '
            merged[-1] = (g, merged[-1][1] + sep + raw)
        else:
            merged.append((g, raw))
    out: dict[str, dict] = {}
    for g, raw in merged:
        raw = re.sub(r'^(Calorica Messdienst) (delta-t Messdienst.*)$', r'\1\n\2', raw)      # two names on one line in the PDF
        raw = re.sub(r'(GmbH|mbH|AG|KG|e\.K\.?|OHG|GbR)(?=[A-ZÄÖÜ])', r'\1\n', raw)       # glued: 'GmbHWDV/MOLLINÉ GmbH'
        for part in raw.split('\n'):
            part = re.sub(r'\s*\((Einzugsgebiet|Gebiet)[^)]*\)', '', part).strip(' –-')
            part = part.replace('\u2011', '-')
            if len(part) < 3 or part.lower() in _TAILS:
                continue
            key = dedup.name_key(part)
            if not key:
                continue
            e = out.setdefault(key, {'plz2': set(), 'nationwide': False, 'variants': Counter()})
            if g == 'ALL':
                e['nationwide'] = True
            else:
                e['plz2'].add(g)
            e['variants'][part] += 1
    for e in out.values():
        e['plz2'] = sorted(e['plz2'])
    return out


def fetch_co2online_pdf(refresh: bool = False) -> Path:
    if refresh or not CO2_PDF.exists() or CO2_PDF.stat().st_size < 10_000:
        import requests
        r = requests.get(CO2_URL, timeout=60, headers={'User-Agent': core.UA})
        r.raise_for_status()
        core.atomic_write(CO2_PDF, r.content)
    return CO2_PDF


def discover_co2online(db, args=None) -> dict:
    pdf = fetch_co2online_pdf(bool(getattr(args, 'refresh', False)))
    text = subprocess.run(['pdftotext', '-layout', str(pdf), '-'], capture_output=True, text=True, check=True).stdout
    entries = parse_co2online_text(text)
    new = 0
    for key, e in entries.items():
        name = e['variants'].most_common(1)[0][0]
        states = sorted({s for p in e['plz2'] for s in geo.plz_prefix_states(p)})
        _, is_new = upsert_candidate(db, name, 'co2online', CO2_URL, raw={
            'plz2': e['plz2'], 'n_plz_groups': len(e['plz2']), 'nationwide': e['nationwide'], 'states': states,
            'variants': sorted(e['variants'])})
        new += is_new
    return _count(db, 'co2online', new, len(entries))


# ---------------------------------------------------------------- b. partner tab
def discover_partner(db, args=None) -> dict:
    new = n = 0
    with open(PARTNER_CSV, newline='', encoding='utf-8') as f:
        for r in csv.DictReader(f):
            if not r.get('name', '').strip():
                continue
            n += 1
            _, is_new = upsert_candidate(db, r['name'], 'partner_sheet', f'partner_tab:{r["partner_id"]}',
                                         website=r.get('website') or None,
                                         raw={'partner_id': r['partner_id'], 'region': r.get('region', '')})
            new += is_new
    return _count(db, 'partner_sheet', new, n)


# ---------------------------------------------------------------- c. lead-scraper DB (KPI 6)
# Reviewed stop list (21 Dec 2026): generic words, "in-house", software vendors, utilities without a name, acronyms
# that cannot be resolved without a website, property managers / housing companies that are the lead's own affiliates.
LEADDB_STOP = {x.lower() for x in (
    'in_house', 'Wärmemessdienst', 'Messdienstleister', 'Messdienst', 'externe Mess-Dienstleister', 'Messdienstfirma',
    'verschiedenen großen Messdienstleisterfirmen', 'spezialisierte Dienstleister', 'messdienst', 'Wärmemessfirma',
    'Wärmedienst', 'Versorger', 'Stadtwerke', 'Messdienstunternehmen', 'Messdienstfirmen', 'Partner-Ablesedienst',
    'Intern', 'MET', 'WMA', 'MMB', 'ECA', 'GEG', 'SVS', 'DIWO', 'Messtech',
    # software / platform vendors, not metering providers
    'facilioo', 'Wodis Sigma', 'Nemetschek CREM Solutions', 'Mittwald', 'iDWELL', 'imviso', 'Youtilly', 'Discovergy',
    'Metergrid', 'arensis', 'Figenio', 'WIN CASA', 'Casa Metric', 'Green Fusion', 'Qundis', 'Engelmann',
    # unrelated
    'Malteser Hilfsdienst GmbH', 'Hecker Gebäudereinigung', 'HausService4you UG', 'Greif & Contzen Immobilien GmbH',
    'FIS – Förster Immobilien Service', 'SBV Immobilienmanagement GmbH', 'NEUWOBA eG', 'Mittwald', 'Gimpex')}
LEADDB_ALIAS = {   # short names in property-manager sites -> the legal name used by other sources
    'ista': 'Ista Deutschland GmbH', 'techem': 'Techem GmbH', 'brunata-metrona': 'Brunata Wärmemesser GmbH & Co. KG',
    'minol': 'Minol Messtechnik W. Lehmann GmbH & Co. KG', 'kalo': 'Kalo Kalorimeta Messdienste AG & Co. KG',
    'bfw': 'BFW Büro für Wärmemesstechnik', 'delta-t': 'delta-t Messdienst GmbH', 'delta t': 'delta-t Messdienst GmbH',
    'skibatron': 'Skibatron Gesellschaft für Meß- und Abrechnungssysteme mbH', 'ead': 'EAD Energieabrechnungs-Systeme GmbH',
    'thermomess': 'Thermomess Wärmemessdienst AG', 'qivalo': 'Qivalo GmbH', 'wdv molliné gmbh': 'WDV/MOLLINÉ GmbH',
    'messtronic': 'MESSTRONIC-HEIZKOSTENABRECHNUNG', 'hanug': 'Hanug Abrechnungsdienst GmbH',
    'hecon': 'Hecon Abrechnungssysteme GmbH', 'alphamess': 'Alphamess GmbH', 'fidentia': 'Fidentia Meßdienst und Energieservice GmbH',
    'extern messdienst gmbh': 'EXTERN Messdienst GmbH', 'immovadis': 'Immovadis', 'servicehaus': 'ServiceHaus GmbH',
    'hewako.de': 'hewako.de', 'wms wärme messdienst schmidt': 'Wärme-Messdienst Schmidt GmbH',
    'mess-wärmedienst schmidt gmbh': 'Wärme-Messdienst Schmidt GmbH', 'messwärme minden': 'Mess Wärme Minden GmbH',
}


def leaddb_providers(path: Path = LEADS_DB) -> list[tuple[str, int]]:
    import sqlite3 as s3
    c = s3.connect(f'file:{path}?mode=ro', uri=True)
    try:
        rows = c.execute("select value_json, count(distinct lead_id) from facts where kpi=6 and status in "
                         "('found','found_indirect') group by 1").fetchall()
    finally:
        c.close()
    agg: Counter = Counter()
    for vj, n in rows:
        try:
            v = json.loads(vj).get('provider')
        except (ValueError, AttributeError):
            continue
        v = core.norm(v)
        if not v or v.lower() in LEADDB_STOP:
            continue
        v = LEADDB_ALIAS.get(v.lower(), v)
        agg[v] += n
    return sorted(agg.items(), key=lambda kv: -kv[1])


def discover_leaddb(db, args=None) -> dict:
    if not LEADS_DB.exists():
        return {'source': 'lead_scraper', 'seen': 0, 'new': 0, 'existing': 0, 'note': 'leads.sqlite not found'}
    new = n = 0
    for name, leads in leaddb_providers():
        n += 1
        _, is_new = upsert_candidate(db, name, 'lead_scraper', 'lead_scraper:kpi6', raw={'leads_naming': leads})
        new += is_new
    return _count(db, 'lead_scraper', new, n)


# ---------------------------------------------------------------- d. DEUMESS member search
_BRANCH_RX = re.compile(r'\s+[-–]\s+(Niederlassung|Außenstelle|Aussenstelle|Standort|Filiale|Regionalleitung|Region|Büro|'
                        r'Zweigstelle|Geschäftsstelle|Vertrieb)\b.*$', re.I)


def parse_deumess_html(html: str) -> list[dict]:
    """Member cards of https://www.deumess.de/umkreissuche (the whole list is server-rendered, ~226 cards).
    Only company data is taken (name, address, web, services); the named contact person is NOT stored."""
    import lxml.html
    doc = lxml.html.fromstring(html)
    out = []
    for c in doc.xpath('//div[contains(@class,"col-lg-4")][.//h3/a[contains(@href,"anbieter=")]]'):
        a = c.xpath('.//h3/a')[0]
        name = core.norm(a.text_content())
        href = a.get('href') or ''
        pc = c.xpath('.//p[contains(@class,"text-muted")]/strong')
        m = re.match(r'(\d{5})\s+(.*)', core.norm(pc[0].text_content())) if pc else None
        street = ''
        p = c.xpath('.//p[contains(@class,"text-muted")]')
        if p:
            street = core.norm((p[0].xpath('./text()') or [''])[0])
        web = [w for w in c.xpath('.//a[@target="_blank"]/@href') if w.startswith('http')]
        out.append({'name': name, 'base_name': _BRANCH_RX.sub('', name).strip(), 'url': DEUMESS_URL + href,
                    'branch': bool(_BRANCH_RX.search(name)), 'street': street, 'postcode': m.group(1) if m else None,
                    'city': m.group(2) if m else None, 'website': web[0] if web else None})
    return out


def fetch_deumess_html(refresh: bool = False) -> str:
    """robots.txt of deumess.de only disallows login / shop / my paths; /umkreissuche is allowed. One GET, cached."""
    cache = core.CACHE / 'deumess_umkreissuche.html'
    if cache.exists() and not refresh:
        return cache.read_text(encoding='utf-8')
    import requests
    from urllib.robotparser import RobotFileParser
    rp = RobotFileParser('https://www.deumess.de/robots.txt')
    rp.parse(requests.get('https://www.deumess.de/robots.txt', timeout=30, headers={'User-Agent': core.UA}).text.splitlines())
    if not rp.can_fetch(core.UA, DEUMESS_URL):
        raise RuntimeError('robots.txt disallows ' + DEUMESS_URL)
    r = requests.get(DEUMESS_URL, timeout=60, headers={'User-Agent': core.UA})
    r.raise_for_status()
    core.atomic_write(cache, r.text)
    return r.text


def discover_deumess(db, args=None) -> dict:
    cards = parse_deumess_html(fetch_deumess_html(bool(getattr(args, 'refresh', False))))
    new = 0
    names = set()
    for c in cards:
        st = geo.state_of(c['postcode'])
        base_card = not c['branch']
        _, is_new = upsert_candidate(
            db, c['base_name'], 'deumess', c['url'], website=c['website'], state=st, city=c['city'], postcode=c['postcode'],
            raw={'deumess_member': True, 'membership_source_url': c['url'],
                 'locations': [f"{c['city']} ({c['postcode']}){' branch' if c['branch'] else ''}"]})
        names.add(dedup.name_key(c['base_name']))
        new += is_new
    return _count(db, 'deumess', new, len(names)) | {'cards': len(cards)}


# ---------------------------------------------------------------- e. Overture Maps
def ensure_overture(refresh: bool = False) -> Path:
    """Name-regex extract of Overture Places for Germany (one S3 scan, cached as Parquet in data/cache)."""
    if OVERTURE_CACHE.exists() and OVERTURE_CACHE.stat().st_size > 1000 and not refresh:
        return OVERTURE_CACHE
    import duckdb
    OVERTURE_CACHE.parent.mkdir(parents=True, exist_ok=True)
    tmp = OVERTURE_CACHE.with_suffix('.tmp.parquet')
    c = duckdb.connect()
    c.execute("INSTALL httpfs; LOAD httpfs; SET s3_region='us-west-2';")
    c.execute(f"""COPY (
        SELECT id, names.primary AS name, taxonomy.primary AS category, websites, phones, emails,
               addresses[1].freeform AS street, addresses[1].locality AS city, addresses[1].postcode AS postcode,
               addresses[1].region AS region, confidence, operating_status
        FROM read_parquet('{OVERTURE_S3}', hive_partitioning=1)
        WHERE bbox.xmin >= 5.8 AND bbox.xmax <= 15.1 AND bbox.ymin >= 47.2 AND bbox.ymax <= 55.1
          AND (addresses[1].country = 'DE' OR addresses[1].country IS NULL)
          AND regexp_matches(names.primary, '{OVERTURE_NAME_RX}')
    ) TO '{tmp}' (FORMAT parquet)""")
    tmp.replace(OVERTURE_CACHE)
    return OVERTURE_CACHE


def overture_records(path: Path | None = None) -> list[dict]:
    import duckdb
    c = duckdb.connect()
    cur = c.execute('SELECT * FROM read_parquet(?)', [str(path or OVERTURE_CACHE)])
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def discover_overture(db, args=None) -> dict:
    states = geo.states_arg(getattr(args, 'states', None)) if args else None
    recs = overture_records(ensure_overture(bool(getattr(args, 'refresh', False))))
    new = n = 0
    for r in recs:
        if (r.get('operating_status') or 'open') == 'closed':
            continue
        st = geo.state_of(r.get('postcode')) or geo.canon_state(r.get('region'))
        if states and st not in states:
            continue
        web = (r.get('websites') or [None])[0]
        n += 1
        _, is_new = upsert_candidate(db, r['name'], 'overture', f'overture:place/{r["id"]}', website=web, state=st,
                                     city=r.get('city'), postcode=r.get('postcode'),
                                     raw={'category': r.get('category'), 'confidence': r.get('confidence')})
        new += is_new
    return _count(db, 'overture', new, n) | {'extract_rows': len(recs)}


# ---------------------------------------------------------------- f. OpenAI web search
SEARCH_TERM_GROUPS = (
    ('Messdienst', 'Messdienstleister', 'Wärmemessdienst'),
    ('Heizkostenabrechnung', 'Verbrauchserfassung', 'Funkablesung'),
    ('Wasserzähler Ablesung', 'Nebenkostenabrechnung'),
)
DISCOVERY_STEP = 'discover_websearch'


def websearch_prompt(state_de: str, terms: tuple[str, ...]) -> str:
    return (f'List German companies that offer metering services (Messdienstleister: reading and installing heat cost '
            f'allocators, heat/water meters, remote reading, and heating-cost billing for landlords and property '
            f'managers) in or around the federal state {state_de}. Search these terms: ' + ', '.join(terms) + '. '
            'Include small regional firms, not only ista, Techem, Brunata, Minol, Kalo. Exclude pure device shops, '
            'plumbers, software vendors, directories and portals. For each company give its legal/trade name, its own '
            'website (domain you saw; empty string if unknown) and its city. Up to 25 companies, no duplicates.')


STATE_DE = {'Baden-Württemberg': 'Baden-Württemberg', 'Bavaria': 'Bayern', 'Berlin': 'Berlin', 'Brandenburg': 'Brandenburg',
            'Bremen': 'Bremen', 'Hamburg': 'Hamburg', 'Hesse': 'Hessen', 'Lower Saxony': 'Niedersachsen',
            'Mecklenburg-Vorpommern': 'Mecklenburg-Vorpommern', 'North Rhine-Westphalia': 'Nordrhein-Westfalen',
            'Rhineland-Palatinate': 'Rheinland-Pfalz', 'Saarland': 'Saarland', 'Saxony': 'Sachsen',
            'Saxony-Anhalt': 'Sachsen-Anhalt', 'Schleswig-Holstein': 'Schleswig-Holstein', 'Thuringia': 'Thüringen'}


def discover_websearch(db, args=None) -> dict:
    from . import search
    states = geo.states_arg(getattr(args, 'states', None)) if args else None
    if not states:
        states = list(STATE_DE)
    schema = search.list_schema('companies', {'name': {'type': 'string'}, 'website': {'type': 'string'},
                                              'city': {'type': 'string'}})
    new = n = calls = 0
    cost = 0.0
    per_state = {}
    for st in states:
        for terms in SEARCH_TERM_GROUPS:
            rec = search.web_search_json(db, DISCOVERY_STEP, websearch_prompt(STATE_DE[st], terms), schema,
                                         state_hint=STATE_DE[st], schema_name='providers',
                                         refresh=bool(getattr(args, 'refresh', False)))
            calls += 0 if rec['cached'] else 1
            cost += rec['cost_usd']
            for it in (rec['data'] or {}).get('results', []):
                name = core.norm(it.get('name'))
                if not name or len(name) < 3:
                    continue
                web = search.clean_url(it.get('website')) if it.get('website') else None
                n += 1
                src_url = web or (rec['citations'][0] if rec['citations'] else 'web_search')
                _, is_new = upsert_candidate(db, name, 'web_search', src_url, website=web, state=st, city=it.get('city') or None,
                                             raw={'terms': list(terms), 'state_query': st})
                new += is_new
                per_state[st] = per_state.get(st, 0) + 1
    return _count(db, 'web_search', new, n) | {'calls': calls, 'cost_usd': round(cost, 4), 'per_state': per_state}


# ---------------------------------------------------------------- overlap report
def overlap_report(db: sqlite3.Connection) -> dict:
    """Candidates per source, only-this-source counts and pairwise overlaps. Candidates sharing a (non-portal)
    registrable domain count as one company here (union by domain), a first estimate before dedup.py."""
    cands = core.rows(db, 'SELECT id, name, domain FROM candidates')
    srcs: dict[str, set] = defaultdict(set)
    for r in db.execute('SELECT candidate_id, source FROM candidate_sources'):
        srcs[r['candidate_id']].add(r['source'])
    parent = {c['id']: c['id'] for c in cands}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    by_dom: dict[str, str] = {}
    for c in cands:
        if c['domain'] and not dedup.is_portal(c['domain']):
            d = dedup.reg_domain(c['domain'])
            if d in by_dom:
                parent[find(c['id'])] = find(by_dom[d])
            else:
                by_dom[d] = c['id']
    groups: dict[str, set] = defaultdict(set)
    for c in cands:
        groups[find(c['id'])] |= srcs[c['id']]
    per = Counter()
    only = Counter()
    pair = Counter()
    for s in groups.values():
        for x in s:
            per[x] += 1
        if len(s) == 1:
            only[next(iter(s))] += 1
        for a, b in combinations(sorted(s), 2):
            pair[f'{a}&{b}'] += 1
    return {'unique_companies': len(groups), 'per_source': dict(per), 'only_in_source': dict(only),
            'pairs': dict(pair), 'candidates_rows': len(cands)}


# ---------------------------------------------------------------- cli
RUNNERS = {'co2online': discover_co2online, 'partner': discover_partner, 'leaddb': discover_leaddb,
           'deumess': discover_deumess, 'overture': discover_overture, 'websearch': discover_websearch}


def add_args_discover(p) -> None:
    p.add_argument('--sources', default=','.join(ALL_SOURCES),
                   help='comma list of: ' + ', '.join(ALL_SOURCES))
    p.add_argument('--states', help='English state names, comma list (overture and websearch only), e.g. Berlin,Bavaria,Saxony')
    p.add_argument('--refresh', action='store_true', help='re-download caches (PDF, deumess page, Overture, search results)')


def cli_discover(db, args) -> int:
    want = [s.strip() for s in args.sources.split(',') if s.strip()]
    bad = [s for s in want if s not in RUNNERS]
    if bad:
        print(f'unknown source(s): {bad}; valid: {list(RUNNERS)}')
        return 1
    geo.states_arg(getattr(args, 'states', None))          # validate early
    rid = dbm.start_run(db, 'discover')
    results = []
    for s in want:
        t0 = time.time()
        res = RUNNERS[s](db, args)
        res['seconds'] = round(time.time() - t0, 1)
        results.append(res)
        print(core.jdump(res))
    rep = overlap_report(db)
    print('overlap:', core.jdump(rep))
    dbm.end_run(db, rid, {'sources': results, 'overlap': rep})
    return 0
