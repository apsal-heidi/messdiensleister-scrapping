"""Gap search (PLAN 3.6): bounded web search for MISSING public core fields (+ a few optional ones).

Per entity: directory lookup (directories.py, no model), then at most 2 web-search calls. A search returns URLs only
(no snippet is evidence). The URLs are fetched with crawl.fetch_urls (kind='search') and go through the SAME extraction
and checks as the site pages, restricted to the missing fields; facts get pass='gap'. A page on another domain must
mention the company name (extract.page_mentions) and its facts get confidence medium (directories: low).

Not fetched (terms / login): LinkedIn, StepStone, North Data, handelsregister.de, plus Xing, Kununu, Indeed, Facebook,
Instagram. Registers are not crawled (PLAN 3.6).

Optional fields searched besides the core ones, because third-party pages (VDIV/press/job ads/association pages)
often state them and they feed the M&A scoring: employee_count, customers_count, managed_devices, other_memberships.
"""
from __future__ import annotations

import json
import re
import time
from urllib.parse import urlsplit

from . import core, crawl, db as dbm, directories, extract

PASS = 'gap'
CORE_FIELDS = ['founding_year', 'managing_director', 'business_email', 'service_area', 'managed_residential_units',
               'deumess_member', 'heating_cost_billing', 'consumption_reading', 'uvi', 'device_manufacturers',
               'in_house_installation', 'customer_portal']
OPTIONAL_FIELDS = ['employee_count', 'customers_count', 'managed_devices', 'other_memberships']
MAX_SEARCHES = 2
MAX_URLS = 6
EXCLUDED_HOSTS = ('linkedin.', 'stepstone.', 'northdata.', 'handelsregister.de', 'xing.', 'kununu.', 'indeed.',
                  'facebook.', 'instagram.', 'twitter.', 'x.com', 'youtube.', 'tiktok.')
HINT = {
    'founding_year': 'founding year (gegründet / seit)', 'managing_director': 'Geschäftsführer name',
    'business_email': 'published contact e-mail', 'service_area': 'regions/cities served',
    'managed_residential_units': 'number of residential units served (Wohnungen/Wohneinheiten)',
    'deumess_member': 'DEUMESS membership', 'heating_cost_billing': 'Heizkostenabrechnung offered',
    'consumption_reading': 'meter reading / Funkablesung offered', 'uvi': 'unterjährige Verbrauchsinformation (UVI)',
    'device_manufacturers': 'meter/device brands used (Engelmann, QUNDIS, ...)',
    'in_house_installation': 'own installation team (eigene Monteure)', 'customer_portal': 'Kundenportal',
    'employee_count': 'number of employees (Mitarbeiter)', 'customers_count': 'number of customers',
    'managed_devices': 'number of meters/devices read or installed', 'other_memberships': 'association memberships (VDIV, GdW, ...)',
}
SEARCH_FMT = {'format': {'type': 'json_schema', 'name': 'gap_urls', 'strict': True, 'schema': {
    'type': 'object', 'additionalProperties': False, 'required': ['results'], 'properties': {'results': {
        'type': 'array', 'items': {'type': 'object', 'additionalProperties': False, 'required': ['url', 'why'],
                                   'properties': {'url': {'type': 'string'}, 'why': {'type': 'string'}}}}}}}}


def missing_fields(db, eid) -> list[str]:
    have = {r[0] for r in db.execute("SELECT DISTINCT field FROM facts WHERE entity_id=? AND status IN ('found','no','historical')", (eid,))}
    return [f for f in CORE_FIELDS + OPTIONAL_FIELDS if f not in have]


def core_missing(db, eid) -> list[str]:
    return [f for f in missing_fields(db, eid) if f in CORE_FIELDS]


def allowed_url(url: str) -> bool:
    p = urlsplit(url)
    return p.scheme in ('http', 'https') and not any(h in (p.hostname or '').lower() for h in EXCLUDED_HOSTS)


def search_prompt(entity: dict, missing: list[str], tried: list[str], db) -> str:
    city = db.execute("SELECT value FROM facts WHERE entity_id=? AND field='hq_city' AND status='found' LIMIT 1", (entity['id'],)).fetchone()
    dom = core.domain(entity.get('website_url'))
    wanted = '\n'.join(f'- {f}: {HINT[f]}' for f in missing)
    s = (f'Company: "{entity["name"]}"' + (f', {city[0]}' if city else '') + (f'. Website: {dom}' if dom else '') + '.\n'
         'Find public web pages ABOUT THIS COMPANY (a German metering / billing service provider) that state:\n'
         f'{wanted}\n'
         'Good sources: other pages and PDFs of its own site (try site: queries), association pages (DEUMESS, VDIV, GdW), '
         'trade press, partner/manufacturer pages, job ads on the company site or the Bundesagentur für Arbeit. '
         'Do NOT return LinkedIn, Xing, StepStone, Kununu, Indeed, North Data, handelsregister.de or the plain home page. '
         f'Return at most {MAX_URLS} URLs, most useful first, as JSON. Do not summarise content.')
    if tried:
        s += '\nAlready read, do not return again:\n' + '\n'.join(f'- {u}' for u in tried[:25])
    return s


def search_urls(db, client, entity: dict, missing: list[str], tried: list[str]) -> list[str]:
    body = {'model': core.SEARCH_MODEL, 'input': search_prompt(entity, missing, tried, db),
            'instructions': 'You find web page URLs. One focused search; return only URLs that exist in the search results.',
            'tools': [{'type': 'web_search', 'search_context_size': 'low', 'user_location': {'type': 'approximate', 'country': 'DE'}}],
            'text': SEARCH_FMT, 'reasoning': {'effort': 'low'}, 'max_tool_calls': 1, 'max_output_tokens': 3000, 'store': False}
    resp = core.create_response(db, client, 'gap_search', str(entity['id']), **body)
    urls: list[str] = []
    try:
        urls += [r['url'] for r in json.loads(resp.output_text).get('results', [])]
    except (json.JSONDecodeError, TypeError, AttributeError):
        pass
    for item in getattr(resp, 'output', None) or []:                      # fallback: citations
        for c in getattr(item, 'content', None) or []:
            for an in getattr(c, 'annotations', None) or []:
                if getattr(an, 'type', '') == 'url_citation' and getattr(an, 'url', None):
                    urls.append(an.url)
    clean = []
    for u in urls:
        u = re.sub(r'[?&]utm_[^&]+', '', u.strip()).rstrip('?&')
        if u and allowed_url(u) and u not in clean:
            clean.append(u)
    return clean


def gap_entity(db, entity: dict, client=None, search: bool = True, use_directories: bool = True, min_missing: int = 1,
               dry_run: bool = False) -> dict:
    t0, c0 = time.time(), core.total_spend(db)
    eid = entity['id']
    res = {'entity_id': eid, 'name': entity['name'], 'searches': 0, 'urls': [], 'errors': []}
    if use_directories and not dry_run:
        res['directories'] = directories.directory_facts(db, entity)
    res['missing_before'] = missing_fields(db, eid)
    if dry_run:
        res['prompt'] = search_prompt(entity, res['missing_before'], [], db)
        return res
    extract.clear_facts(db, eid, (PASS,))
    tried = [r['url'] for r in core.rows(db, 'SELECT url FROM pages WHERE entity_id=?', (eid,))]
    client = client or (core.openai_client() if search else None)
    for rnd in range(MAX_SEARCHES):
        miss = missing_fields(db, eid)
        if not search or len(core_missing(db, eid)) < (min_missing if rnd == 0 else max(2, min_missing)) or not miss:
            break
        try:
            urls = [u for u in search_urls(db, client, entity, miss, tried) if u not in tried][:MAX_URLS]
        except core.BudgetExceeded:
            raise
        except Exception as e:  # noqa: BLE001
            res['errors'].append(f'search: {type(e).__name__}: {str(e)[:160]}')
            break
        res['searches'] += 1
        res['urls'] += urls
        tried += urls
        if not urls:
            break
        before = {r['url'] for r in crawl.load_blocks(db, eid)}
        rep = crawl.fetch_urls(db, entity, urls, kind='search')
        res.setdefault('fetch_failures', []).extend(rep['failure_counts'].keys())
        rows = crawl.load_blocks(db, eid)
        new = [r for r in rows if r['url'] not in before and r['kind'] == 'search']
        if not new:
            continue
        ctx = extract.build_ctx(entity, rows)
        refs = {ref for ref, p in ctx.pages.items() if p.id in {r['id'] for r in new}}
        names = [f for f in miss]
        st = extract.run_fields(db, entity, rows, names, PASS, client=client, only_pages=refs, extra_kinds=('search',))
        res['errors'] += st['errors']
        res.setdefault('counts', {})[f'round{rnd + 1}'] = st['counts']
        # a field now found replaces an 'unknown' placeholder from the extract pass
        for f in st.get('got', {}):
            with core.write_lock:
                db.execute("DELETE FROM facts WHERE entity_id=? AND field=? AND status='unknown'", (eid, f))
                db.commit()
        if 'deumess_member' in st.get('got', {}):
            for g in st['got']['deumess_member']:
                if g['value'] == 'Yes':
                    a = g['a']
                    extract.put(db, eid, 'membership_source_url', a.page.url, 'found', a.page.url, a.block_id, a.quote,
                                a.page.page_date, g['conf'], 'page that states DEUMESS membership', PASS)
    res['missing_after'] = missing_fields(db, eid)
    res['seconds'] = round(time.time() - t0, 1)
    res['cost_usd'] = round(core.total_spend(db) - c0, 4)
    return res


def add_args_gaps(p) -> None:
    extract._select_args(p)
    p.add_argument('--no-search', action='store_true', help='directories only, no web search')
    p.add_argument('--no-directories', action='store_true')
    p.add_argument('--min-missing', type=int, default=1, help='search only if at least N core fields are missing')
    p.add_argument('--dry-run', action='store_true', help='print missing fields and the search prompt, no calls')


def cli_gaps(db, args) -> int:
    ents = extract.select_entities(db, args, need_pages=True)
    if not ents:
        print('gaps: no entities with crawled pages (run crawl and extract first)')
        return 0
    client = None if (args.dry_run or args.no_search) else core.openai_client()
    rid = dbm.start_run(db, 'gaps')
    tot = {'entities': 0, 'searches': 0, 'cost': 0.0}
    for e in ents:
        r = gap_entity(db, e, client, search=not args.no_search, use_directories=not args.no_directories,
                       min_missing=args.min_missing, dry_run=args.dry_run)
        if args.dry_run:
            print(f"{e['id']} {e['name']} missing={r['missing_before']}\n{r['prompt']}\n")
            continue
        tot['entities'] += 1
        tot['searches'] += r['searches']
        tot['cost'] += r.get('cost_usd', 0)
        print(f"{e['id']:>4} {e['name']}: searches={r['searches']} urls={len(r['urls'])} dir={r.get('directories')} "
              f"filled={sorted(set(r['missing_before']) - set(r['missing_after']))} still_missing={r['missing_after']} "
              f"cost=${r.get('cost_usd', 0):.4f} {r.get('seconds')}s errors={r['errors']}")
    dbm.end_run(db, rid, tot)
    print(f"gaps done: {tot['entities']} entities, {tot['searches']} searches, ${tot['cost']:.4f}")
    return 0
