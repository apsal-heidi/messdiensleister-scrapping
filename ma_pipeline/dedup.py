"""Dedup (PLAN 3.3): candidates -> entities (one per legal entity), stable target_id.

Keys, in this order: register court + number (from Impressum facts, re-run after extraction), normalised legal name,
normalised domain. Brands / branches / redirects map to ONE entity. Separate legal entities stay separate and are
linked with entities.parent_entity_id (never merged).

Idempotent and re-runnable: `dedup` can run after discovery and again after extraction. Merging two entities keeps
the LOWER target_id (never reused), moves the loser's candidates and pages to the survivor, and marks the loser
'Excluded' (eligibility_reason 'merged into MD-xxx (reason)') so its ID stays occupied.
"""
from __future__ import annotations

import re
import sqlite3
import unicodedata
from collections import defaultdict

from . import core
from . import db as dbm

# ---------------------------------------------------------------- name normalisation
_LEGAL = {'gmbh', 'mbh', 'ag', 'kg', 'ohg', 'gbr', 'ug', 'ek', 'e k', 'ev', 'eg', 'se', 'co', 'kgaa', 'gmbhco',
          'haftungsbeschraenkt', 'inh', 'inhaber', 'fa', 'firma', 'und', 'u', 'ltd', 'oHG'}
_LEGAL = {x.lower() for x in _LEGAL}
# brand / group names written differently in different sources -> one key (key of the main legal entity)
BRAND_ALIASES = {
    'ista': 'ista deutschland', 'ista deutschland': 'ista deutschland', 'ista international': 'ista deutschland',
    'techem': 'techem', 'techem energy services': 'techem',
    'brunata metrona': 'brunata waermemesser', 'brunata': 'brunata waermemesser',
    'brunata waermemesser': 'brunata waermemesser',
    'minol': 'minol messtechnik w lehmann', 'minol brunata': 'minol messtechnik w lehmann',
    'minol messtechnik': 'minol messtechnik w lehmann',
    'kalo': 'kalo kalorimeta messdienste', 'kalo kalorimeta': 'kalo kalorimeta messdienste',
    'delta t': 'delta t messdienst', 'deltat': 'delta t messdienst',
    'wdv molline': 'wdv molline',
    'qivalo': 'qivalo', 'skibatron': 'skibatron gesellschaft fuer mess abrechnungssysteme',
    'messtronic': 'messtronic heizkostenabrechnung',
    'extern messdienst': 'extern messdienst',
}
BIG_FIVE = {'ista deutschland', 'techem', 'brunata waermemesser', 'minol messtechnik w lehmann',
            'kalo kalorimeta messdienste'}


def fold(s: str | None) -> str:
    s = core.norm(s).lower()
    for a, b in (('ä', 'ae'), ('ö', 'oe'), ('ü', 'ue'), ('ß', 'ss'), ('é', 'e'), ('è', 'e')):
        s = s.replace(a, b)
    s = unicodedata.normalize('NFKD', s)
    return ''.join(ch for ch in s if not unicodedata.combining(ch))


def name_key(name: str | None) -> str:
    """Legal-name key: folded, legal forms (GmbH, mbH, & Co. KG, e.K., ...) and punctuation removed."""
    s = fold(name)
    s = re.sub(r'\bein angebot der\b.*$', '', s)
    s = re.sub(r'\(.*?\)', ' ', s)
    s = s.replace('&', ' ').replace('+', ' ').replace('\u2011', '-')
    s = re.sub(r'\be\.\s*k\b\.?', ' ek ', s)
    s = re.sub(r'\be\.\s*v\b\.?', ' ev ', s)
    s = re.sub(r'\bco\.?\s*kg\b', ' ', s)
    s = re.sub(r'[^a-z0-9]+', ' ', s)
    toks = [t for t in s.split() if t not in _LEGAL]
    key = ' '.join(toks)
    return BRAND_ALIASES.get(key, key)


def legal_form(name: str | None) -> str:
    n = fold(name)
    for pat, lf in ((r'\bgmbh\s*&\s*co\.?\s*kg\b', 'GmbH & Co. KG'), (r'\bag\s*&\s*co\.?\s*kg\b', 'AG & Co. KG'),
                    (r'\bgmbh\b', 'GmbH'), (r'\bmbh\b', 'GmbH'), (r'\bohg\b', 'OHG'), (r'\bgbr\b', 'GbR'),
                    (r'\bkg\b', 'KG'), (r'\bag\b', 'AG'), (r'\bug\b', 'UG'), (r'\be\.?\s?k\b', 'e.K.'), (r'\beg\b', 'eG')):
        if re.search(pat, n):
            return lf
    return ''


# ---------------------------------------------------------------- domain normalisation
# Hosts that are directories / portals / social, never a company's own site
PORTAL_HOSTS = ('gelbeseiten.de', '11880.com', 'dasoertliche.de', 'dastelefonbuch.de', 'goyellow.de', 'meinestadt.de',
                'cylex.de', 'branchenbuch', 'golocal.de', 'yelp.', 'werkenntdenbesten.de', 'firmenwissen.de',
                'northdata.', 'unternehmensregister.de', 'handelsregister.de', 'companyhouse.de', 'firmania.de',
                'wlw.de', 'stadtbranchenbuch.com', 'kununu.com', 'co2online.de', 'heizspiegel.de', 'facebook.com',
                'instagram.com', 'linkedin.com', 'xing.com', 'twitter.com', 'x.com', 'youtube.com', 'tiktok.com',
                'google.', 'wikipedia.org', 'goo.gl', 'maps.apple.com', 'bing.com', 'jimdo.com', 'wixsite.com',
                'stepstone.de', 'indeed.', 'immobilienscout24.de', 'immowelt.de', 'kleinanzeigen.de',
                'deumess.de', 'vdiv.de', 'trustpilot.com', 'provenexpert.com', 'tripadvisor.', 'openstreetmap.org',
                'waermemessdienste.net', 'bundesanzeiger.de', 'creditreform.de', 'dnb.com', 'moneyhouse.',
                'handwerksblatt.de', 'ihk.de', 'dasschnelleblatt', 'amazon.', 'ebay.', 'check24.de', 'verivox.de')


def norm_domain(url_or_host: str | None) -> str:
    """Host without scheme, www and path ('firma.de'). Offline; for registrable domain use reg_domain()."""
    return core.domain(url_or_host)


def reg_domain(url_or_host: str | None) -> str:
    from . import crawl
    return crawl.regdom(url_or_host)


def is_portal(url_or_host: str | None) -> bool:
    d = core.domain(url_or_host)
    return bool(d) and any(d == h or d.endswith('.' + h) or (h.endswith('.') and h in d + '.') or
                           ('.' not in h and h in d) or (h.endswith('.') and d.split('.')[0] == h[:-1])
                           for h in PORTAL_HOSTS)


def resolve_domain(url: str | None, timeout: float = 8.0, session=None) -> tuple[str, str]:
    """Follow redirects ONCE (GET, small timeout) and return (normalised host, final URL). On error: the input host.
    Used for website candidates, so 'firma-alt.de' -> 'firma.de' merge."""
    u = (url or '').strip()
    if not u:
        return '', ''
    if '://' not in u:
        u = 'https://' + u
    import requests
    try:
        r = (session or requests).get(u, timeout=timeout, allow_redirects=True, stream=True,
                                      headers={'User-Agent': core.UA})
        final = r.url
        r.close()
        return norm_domain(final), final
    except Exception:  # noqa: BLE001
        return norm_domain(u), u


# ---------------------------------------------------------------- merge machinery
def _parse_register(court: str | None, number: str | None) -> tuple[str, str] | None:
    n = re.sub(r'\s+', '', fold(number or '')).upper()
    c = fold(court or '')
    c = re.sub(r'^(amtsgericht|ag)\s+', '', c).strip()
    if not n or not c:
        return None
    return c, n


class _UF:
    def __init__(self):
        self.p: dict[str, str] = {}
        self.why: dict[str, str] = {}

    def find(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b, reason):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[rb] = ra
            self.why[b] = reason


def names_compatible(a: str, b: str) -> bool:
    """Same domain AND one name key's tokens are a subset of the other's (brand / branch / short form of the same
    legal entity). 'abm energie service' vs 'abm mess service' are NOT compatible (separate legal entities)."""
    ta, tb = set(name_key(a).split()), set(name_key(b).split())
    return bool(ta and tb) and (ta <= tb or tb <= ta)


def _next_target(db) -> str:
    return dbm.next_target_id(db)


def _candidate_rows(db) -> list[dict]:
    return core.rows(db, 'SELECT * FROM candidates ORDER BY created_at, rowid')


def run_dedup(db: sqlite3.Connection, *, follow_redirects: bool = False, log=print) -> dict:
    """Candidates -> entities. Incremental: candidates already attached to an entity keep it; new candidates join an
    existing entity (same name key / registrable domain) or create one (target_id in discovery order).
    Then merge entities that share a register number or a registrable domain (lower target_id survives)."""
    stats = {'candidates': 0, 'new_entities': 0, 'attached': 0, 'merged_entities': 0}
    attached = {r['candidate_id'] for r in db.execute('SELECT candidate_id FROM entity_candidates')}
    ents = core.rows(db, 'SELECT id, target_id, name, domain, eligibility FROM entities')
    by_name: dict[str, int] = {}
    by_dom: dict[str, int] = {}
    for e in ents:
        by_name.setdefault(name_key(e['name']), e['id'])
        if e['domain'] and not is_portal(e['domain']):
            by_dom.setdefault(reg_domain(e['domain']), e['id'])
    for e in core.rows(db, 'SELECT entity_id, c.name, c.domain FROM entity_candidates ec JOIN candidates c ON c.id=ec.candidate_id'):
        by_name.setdefault(name_key(e['name']), e['entity_id'])
        if e['domain'] and not is_portal(e['domain']):
            by_dom.setdefault(reg_domain(e['domain']), e['entity_id'])

    cands = _candidate_rows(db)
    stats['candidates'] = len(cands)
    # stable discovery order: first source seen
    for c in cands:
        if c['id'] in attached:
            continue
        key = name_key(c['name'])
        dom = ''
        if c['domain'] and not is_portal(c['domain']):
            dom = c['domain']
            if follow_redirects:
                dom, _ = resolve_domain(c['website_url'] or dom)
            dom = reg_domain(dom)
        eid, reason = by_name.get(key), 'legal_name'
        if eid is None and dom and dom in by_dom:
            other = db.execute('SELECT name FROM entities WHERE id=?', (by_dom[dom],)).fetchone()
            if other and names_compatible(other['name'], c['name']):
                eid, reason = by_dom[dom], 'domain'
            else:
                log(f'  note: {c["name"]!r} shares domain {dom} with {other["name"] if other else "?"!r} '
                    f'but is a different legal name: kept separate')
        if eid is None:
            parent = _parent_by_brand(c['name'], by_name)
            tid = _next_target(db)
            ws = (c['website_url'] or '').strip() or None
            with core.write_lock, db:
                cur = db.execute(
                    'INSERT INTO entities(target_id,name,domain,website_url,parent_entity_id,created_at,updated_at) '
                    'VALUES(?,?,?,?,?,?,?)',
                    (tid, c['name'], core.domain(ws) if ws else None, ws, parent, core.now(), core.now()))
                eid = cur.lastrowid
                db.execute('INSERT OR IGNORE INTO entity_candidates VALUES(?,?,?)', (eid, c['id'], 'first'))
            stats['new_entities'] += 1
            by_name[key] = eid
            if dom:
                by_dom.setdefault(dom, eid)
        else:
            with core.write_lock, db:
                db.execute('INSERT OR IGNORE INTO entity_candidates VALUES(?,?,?)', (eid, c['id'], reason))
                e = db.execute('SELECT website_url FROM entities WHERE id=?', (eid,)).fetchone()
                if c['website_url'] and not e['website_url'] and not is_portal(c['website_url']):
                    db.execute('UPDATE entities SET website_url=?, domain=?, updated_at=? WHERE id=?',
                               (c['website_url'], core.domain(c['website_url']), core.now(), eid))
            stats['attached'] += 1
            by_name.setdefault(key, eid)
            if dom:
                by_dom.setdefault(dom, eid)
    stats['merged_entities'] = merge_entities(db, log=log)
    return stats


# parent link: 'EAD Region Stuttgart GmbH' is a separate legal entity of the EAD network -> keep separate, no auto parent.
def _parent_by_brand(name: str, by_name: dict[str, int]) -> int | None:
    """Subsidiary-style names of the big five ('Techem Metering GmbH') link to the group entity, not merge."""
    k = name_key(name)
    for big in BIG_FIVE:
        head = big.split()[0]
        if k != big and k.split()[:1] == [head] and big in by_name and len(head) > 3:
            return by_name[big]
    return None


def merge_entities(db: sqlite3.Connection, log=print) -> int:
    """Merge entities sharing a register court+number, or a (non-portal) registrable domain with the same name key.
    Domain-only matches with different name keys are NOT merged (separate legal entities can share a website
    or a brand site); they are flagged in the log. Register number wins over everything."""
    ents = core.rows(db, 'SELECT * FROM entities ORDER BY target_id')
    ents = [e for e in ents if not (e['eligibility_reason'] or '').startswith('merged into')]
    uf = _UF()
    reg: dict[tuple, int] = {}
    dom: dict[str, list[int]] = defaultdict(list)
    for e in ents:
        r = _parse_register(e['register_court'], e['register_number'])
        if r:
            if r in reg:
                uf.union(reg[r], e['id'], 'register')
            else:
                reg[r] = e['id']
        if e['domain'] and not is_portal(e['domain']):
            dom[reg_domain(e['domain'])].append(e['id'])
    ent_by_id = {e['id']: e for e in ents}
    for d, ids in dom.items():
        base = ids[0]
        for other in ids[1:]:
            if name_key(ent_by_id[base]['name']) == name_key(ent_by_id[other]['name']):
                uf.union(base, other, 'domain')
            else:
                log(f'  note: shared domain {d}: {ent_by_id[base]["target_id"]} "{ent_by_id[base]["name"]}" / '
                    f'{ent_by_id[other]["target_id"]} "{ent_by_id[other]["name"]}" kept separate (check: brand or branch?)')
    groups: dict[int, list[int]] = defaultdict(list)
    for e in ents:
        groups[uf.find(e['id'])].append(e['id'])
    n = 0
    for ids in groups.values():
        if len(ids) < 2:
            continue
        ids.sort(key=lambda i: ent_by_id[i]['target_id'])          # lower target_id survives
        keep = ids[0]
        for lo in ids[1:]:
            reason = uf.why.get(lo) or 'register'
            merge_into(db, keep, lo, reason)
            n += 1
    return n


def merge_into(db: sqlite3.Connection, keep: int, lose: int, reason: str) -> None:
    """Move candidates and pages of `lose` to `keep`; `lose` stays as an Excluded tombstone (ID never reused)."""
    k = db.execute('SELECT * FROM entities WHERE id=?', (keep,)).fetchone()
    lo = db.execute('SELECT * FROM entities WHERE id=?', (lose,)).fetchone()
    with core.write_lock, db:
        db.execute('UPDATE OR IGNORE entity_candidates SET entity_id=?, merge_reason=? WHERE entity_id=?',
                   (keep, reason, lose))
        db.execute('DELETE FROM entity_candidates WHERE entity_id=?', (lose,))
        for t in ('pages', 'facts'):
            if t == 'pages':        # pages id = ident(entity_id,url): re-key
                for p in db.execute('SELECT id, url FROM pages WHERE entity_id=?', (lose,)).fetchall():
                    db.execute('INSERT OR IGNORE INTO pages SELECT ?, ?, url, kind, fetched_at, status, content_hash, '
                               'page_date, page_date_source, blocks_json, robots_skip FROM pages WHERE id=?',
                               (core.ident(keep, p['url']), keep, p['id']))
                db.execute('DELETE FROM pages WHERE entity_id=?', (lose,))
            else:
                db.execute('UPDATE facts SET entity_id=? WHERE entity_id=?', (keep, lose))
        # carry over what the survivor lacks
        for col in ('website_url', 'domain', 'register_court', 'register_number'):
            if not k[col] and lo[col]:
                db.execute(f'UPDATE entities SET {col}=? WHERE id=?', (lo[col], keep))
        db.execute('UPDATE entities SET parent_entity_id=? WHERE parent_entity_id=?', (keep, lose))
        db.execute("UPDATE entities SET eligibility='excluded', research_status='Excluded', eligibility_reason=?, "
                   "updated_at=? WHERE id=?", (f'merged into {k["target_id"]} ({reason})', core.now(), lose))
        db.execute('UPDATE entities SET parent_entity_id=NULL WHERE id=? AND parent_entity_id=?', (keep, keep))


def set_register(db: sqlite3.Connection, entity_id: int, court: str, number: str) -> None:
    """Called after Impressum extraction: record register court+number, then re-run merge_entities()."""
    with core.write_lock, db:
        db.execute('UPDATE entities SET register_court=?, register_number=?, updated_at=? WHERE id=?',
                   (court, number, core.now(), entity_id))


# ---------------------------------------------------------------- cli
def add_args_dedup(p) -> None:
    p.add_argument('--follow-redirects', action='store_true',
                   help='resolve candidate websites once (HTTP GET, follows redirects) before comparing domains')
    p.add_argument('--registers', action='store_true',
                   help='also pull register court/number from Impressum facts (facts.field register_court/register_number) first')


def sync_registers_from_facts(db: sqlite3.Connection) -> int:
    """Copy register_court/register_number facts (status found) onto entities. Re-run dedup afterwards."""
    n = 0
    for e in core.rows(db, "SELECT id FROM entities WHERE register_number IS NULL"):
        f = {r['field']: r['value'] for r in db.execute(
            "SELECT field, value FROM facts WHERE entity_id=? AND status='found' AND field IN "
            "('register_court','register_number')", (e['id'],))}
        if f.get('register_court') and f.get('register_number'):
            set_register(db, e['id'], f['register_court'], f['register_number'])
            n += 1
    return n


def cli_dedup(db, args) -> int:
    rid = dbm.start_run(db, 'dedup')
    reg = sync_registers_from_facts(db) if getattr(args, 'registers', False) else 0
    st = run_dedup(db, follow_redirects=getattr(args, 'follow_redirects', False))
    st['registers_synced'] = reg
    n_ent = db.execute("SELECT COUNT(*) FROM entities WHERE eligibility_reason IS NULL OR eligibility_reason NOT LIKE 'merged into%'").fetchone()[0]
    st['live_entities'] = n_ent
    dbm.end_run(db, rid, st)
    print(core.jdump(st))
    return 0
