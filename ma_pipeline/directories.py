"""Association / vendor directories (docs/sources.md A2, A6, S1): cheap, allowed, cached once.

  DEUMESS Messdienst-Suche  https://www.deumess.de/umkreissuche   ~226 members, static HTML, robots allows it
      -> deumess_member Yes + membership_source_url. NOT on the list -> status 'unknown' (never 'no'): the list is the
         association's search page, not a proven-complete register, so absence is not explicit negative evidence.
      Shared cache data/cache/deumess_members.json (written by the M1 discovery builder; fetched here if missing):
         list of {name, website, plz, city, source_url}
  VDIV partner overview     https://vdiv.de/partneruebersicht  (VDIV Kooperationspartner, mostly vendors)
      -> other_memberships "VDIV Deutschland (Kooperationspartner)", confidence low (partner, not member).
  Impower partner overview  https://www.impower.de/partner-overview
      -> impower_integration Yes + other_software_partners "Impower".
Match = same registrable domain (DEUMESS has websites) or same normalised company name (VDIV/Impower list names only).
robots.txt is checked first; a robots URL that serves HTML (no User-agent line) counts as "no rules". Facts get pass='directory'.
"""
from __future__ import annotations

import json
import re
import time
from urllib import robotparser
from urllib.parse import urljoin

import requests
from parsel import Selector

from . import core, crawl, extract, prompts

CACHE_DIR = core.CACHE / 'm2'
DEUMESS_CACHE = core.CACHE / 'deumess_members.json'
DELAY = 1.5
SOURCES = {
    'vdiv': 'https://vdiv.de/partneruebersicht',
    'impower': 'https://www.impower.de/partner-overview',
    'deumess': 'https://www.deumess.de/umkreissuche',
}
PASS = 'directory'
_last = [0.0]


# ---------------------------------------------------------------- fetching with robots check
def robots_allows(url: str) -> bool:
    base = '/'.join(url.split('/')[:3])
    try:
        r = requests.get(base + '/robots.txt', headers={'User-Agent': core.UA}, timeout=20)
    except requests.RequestException:
        return False
    if r.status_code >= 400 or 'user-agent' not in r.text.lower():
        return r.status_code < 500          # 404 / HTML page = no rules
    rp = robotparser.RobotFileParser()
    rp.parse(r.text.splitlines())
    return rp.can_fetch(core.UA, url)


def fetch(url: str) -> str:
    wait = DELAY - (time.time() - _last[0])
    if wait > 0:
        time.sleep(wait)
    r = requests.get(url, headers={'User-Agent': core.UA}, timeout=30)
    _last[0] = time.time()
    r.raise_for_status()
    return r.text


# ---------------------------------------------------------------- parsers
def parse_vdiv(html: str, base: str = SOURCES['vdiv']) -> list[dict]:
    out, seen = [], set()
    for a in Selector(html).css('a'):
        href = a.attrib.get('href') or ''
        name = ' '.join(a.xpath('string()').get().split())
        if '/partneruebersicht/' in href and name and href not in seen:
            seen.add(href)
            out.append({'name': name, 'website': '', 'source_url': urljoin(base, href)})
    return out


def parse_impower(html: str, base: str = SOURCES['impower']) -> list[dict]:
    out, seen = [], set()
    for a in Selector(html).css('a'):
        href = a.attrib.get('href') or ''
        name = ' '.join(a.xpath('string()').get().split())
        if re.search(r'/partners/[\w-]+$', href) and name and href not in seen:
            seen.add(href)
            out.append({'name': name, 'website': '', 'source_url': urljoin(base, href)})
    return out


def parse_deumess(html: str, base: str = SOURCES['deumess']) -> list[dict]:
    out = []
    for card in Selector(html).css('#deumessResultsGrid > div'):
        name = ' '.join((card.css('h3 a::text').get() or '').split())
        if not name:
            continue
        href = card.css('h3 a::attr(href)').get() or ''
        loc = ' '.join(' '.join(card.css('p.text-muted strong::text').getall()).split())
        m = re.match(r'(\d{5})\s+(.*)', loc)
        web = next((h for h in card.css('a::attr(href)').getall() if h.startswith('http')), '')
        out.append({'name': name, 'website': web, 'plz': m.group(1) if m else '', 'city': m.group(2) if m else loc,
                    'source_url': urljoin(base, href) if href else base})
    return out


PARSERS = {'vdiv': parse_vdiv, 'impower': parse_impower, 'deumess': parse_deumess}


def load_source(key: str, refresh: bool = False) -> list[dict]:
    """Cached list of a directory ([] if robots disallows or the fetch fails). Fetched once, then read from cache."""
    path = DEUMESS_CACHE if key == 'deumess' else CACHE_DIR / f'{key}_partners.json'
    if path.exists() and not refresh:
        try:
            return json.loads(path.read_text(encoding='utf-8'))
        except json.JSONDecodeError:
            pass
    url = SOURCES[key]
    if not robots_allows(url):
        print(f'directories: robots.txt disallows {url}; skipped')
        return []
    try:
        items = PARSERS[key](fetch(url))
    except requests.RequestException as e:
        print(f'directories: fetch {url} failed: {e}')
        return []
    if items:
        core.atomic_write(path, json.dumps(items, ensure_ascii=False, indent=1))
    return items


# ---------------------------------------------------------------- matching
_LEGAL = re.compile(r'\b(gmbh|mbh|kg|ag|ug|ohg|gbr|co|e\.?\s?v|eg|se|haftungsbeschraenkt|deutschland|germany|group|gruppe|'
                    r'holding|und|u)\b')


def norm_name(name: str) -> str:
    s = prompts.fold(name)
    s = re.sub(r'[&+]', ' ', s)
    s = _LEGAL.sub(' ', s)
    return ' '.join(re.findall(r'[a-z0-9]+', s))


def match(entity: dict, items: list[dict]) -> dict | None:
    dom = crawl.regdom(entity.get('website_url')) if entity.get('website_url') else ''
    nn = norm_name(entity.get('name') or '')
    for it in items:
        if dom and it.get('website') and crawl.regdom(it['website']) == dom:
            return {**it, 'how': 'domain'}
    for it in items:
        if len(nn) >= 4 and norm_name(it['name']) == nn:
            return {**it, 'how': 'name'}
    return None


def _existing(db, eid, field: str) -> list[dict]:
    return core.rows(db, "SELECT value, status FROM facts WHERE entity_id=? AND field=? AND status IN ('found','no','historical')", (eid, field))


def directory_facts(db, entity: dict, refresh: bool = False) -> dict:
    """Match one entity against the three directories and write facts. Returns {'deumess': bool|None, ...}."""
    eid = entity['id']
    extract.clear_facts(db, eid, (PASS,))
    res = {}
    # DEUMESS
    items = load_source('deumess', refresh)
    if items:
        m = match(entity, items)
        have = _existing(db, eid, 'deumess_member')
        if m:
            res['deumess'] = True
            if not any(h['value'] == 'Yes' for h in have):
                quote = f"{m['name']}, {m.get('plz', '')} {m.get('city', '')}".strip(' ,')
                extract.put(db, eid, 'deumess_member', 'Yes', 'found', m['source_url'], None, quote, None, 'medium',
                            f"listed in DEUMESS Messdienst-Suche (match by {m['how']})", PASS)
                extract.put(db, eid, 'membership_source_url', m['source_url'], 'found', m['source_url'], None, quote, None,
                            'medium', 'DEUMESS member list entry', PASS)
        else:
            res['deumess'] = False
            if not have and not core.rows(db, "SELECT 1 FROM facts WHERE entity_id=? AND field='deumess_member' AND status='unknown'", (eid,)):
                extract.put(db, eid, 'deumess_member', 'Unknown', 'unknown', None, None, None, None, None,
                            f'not on the DEUMESS umkreissuche list ({len(items)} entries); absence is not proof of non-membership',
                            PASS)
    # VDIV
    items = load_source('vdiv', refresh)
    m = match(entity, items) if items else None
    if m:
        res['vdiv'] = True
        if not any('VDIV' in (h['value'] or '') for h in _existing(db, eid, 'other_memberships')):
            extract.put(db, eid, 'other_memberships', 'VDIV Deutschland (Kooperationspartner)', 'found', m['source_url'], None,
                        m['name'], None, 'low', f"listed in VDIV partner overview (match by {m['how']}); partner, not member", PASS)
    # Impower
    items = load_source('impower', refresh)
    m = match(entity, items) if items else None
    if m:
        res['impower'] = True
        if not any(h['value'] == 'Yes' for h in _existing(db, eid, 'impower_integration')):
            extract.put(db, eid, 'impower_integration', 'Yes', 'found', m['source_url'], None, m['name'], None, 'medium',
                        f"listed in Impower partner overview (match by {m['how']})", PASS)
        if not any('mpower' in (h['value'] or '') for h in _existing(db, eid, 'other_software_partners')):
            extract.put(db, eid, 'other_software_partners', 'Impower', 'found', m['source_url'], None, m['name'], None,
                        'medium', 'Impower partner overview', PASS)
    return res


def add_args_directories(p) -> None:
    extract._select_args(p)
    p.add_argument('--refresh', action='store_true', help='re-fetch the directory pages')


def cli_directories(db, args) -> int:
    ents = extract.select_entities(db, args)
    for e in ents:
        print(e['id'], e['name'], directory_facts(db, e, args.refresh))
    return 0
