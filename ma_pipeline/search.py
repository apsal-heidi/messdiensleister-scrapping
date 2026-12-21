"""OpenAI web search helpers (Responses API, web_search tool) and the website finder (PLAN 3.2/3.3).

Search results give names / URLs only; pages are fetched and checked by the crawler (lead-scraper rule 16).
All calls go through core.create_response (budget guard + usage log). Results are cached under
data/cache/search/<hash>.json, so repeating a query costs nothing (refresh=True searches again).

    web_search_json(db, step, prompt, schema, entity_id=None) -> {'data', 'sources', 'citations', 'cached', 'cost_usd'}
    find_website(db, row) -> {'website', 'status', ...}
    cli_find_websites(db, args)   # command: find-websites
"""
from __future__ import annotations

import json
import re
import sqlite3
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from . import core
from . import db as dbm
from . import dedup

SEARCH_CACHE = core.CACHE / 'search'
REASONING_EFFORT = 'low'            # web_search does not run with 'minimal'
MAX_OUTPUT_TOKENS = 6000            # includes reasoning tokens
CONTEXT_SIZE = 'low'
DEFAULT_MAX_TOOL_CALLS = 3          # gpt-5.4-mini may run one search more than the cap
INSTRUCTIONS = (
    'You are a research assistant for a market study of German metering service providers (Messdienstleister: '
    'heat/water meter reading, installation and heating-cost billing for landlords). Use web search. Only return '
    'URLs and names you actually saw in search results or opened; never guess or construct URLs. Return JSON only, '
    'matching the schema. An empty list is a valid answer.')
TRACKING = re.compile(r'^(utm_|fbclid$|gclid$|mc_|ref$|srsltid$)')


# ---------------------------------------------------------------- helpers
def clean_url(url: str | None) -> str:
    """http(s) only, no fragment / tracking parameters (OpenAI adds utm_source)."""
    u = (url or '').strip().strip('<>()[]"\'.,;')
    if not u or re.match(r'^(mailto|tel|javascript|data):', u, re.I):
        return ''
    if '://' not in u:
        u = 'https://' + u
    try:
        p = urlsplit(u)
    except ValueError:
        return ''
    if p.scheme not in ('http', 'https') or not p.hostname or '.' not in p.hostname:
        return ''
    q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not TRACKING.match(k)]
    return urlunsplit((p.scheme, p.netloc.lower(), p.path or '/', urlencode(q), ''))


def list_schema(name: str, item_props: dict, key: str = 'results') -> dict:
    """Strict json_schema `format` body for {key: [ {item_props...} ]}; every property required."""
    return {'type': 'object', 'additionalProperties': False, 'required': [key],
            'properties': {key: {'type': 'array', 'items': {
                'type': 'object', 'additionalProperties': False, 'required': list(item_props),
                'properties': item_props}}}}


def _as_dict(resp) -> dict:
    if isinstance(resp, dict):
        return resp
    return resp.model_dump(mode='json', exclude_none=False)


def parse_response(resp) -> dict:
    d = _as_dict(resp)
    texts, citations, sources, queries, calls = [], [], [], [], 0
    for item in d.get('output') or []:
        t = item.get('type')
        if t == 'web_search_call':
            calls += 1
            a = item.get('action') or {}
            if a.get('type') == 'search':
                queries += [q for q in (a.get('queries') or []) if q] + ([a['query']] if a.get('query') else [])
                sources += [s.get('url') for s in (a.get('sources') or []) if s.get('url')]
        elif t == 'message':
            for c in item.get('content') or []:
                if c.get('type') == 'output_text':
                    texts.append(c.get('text') or '')
                    for an in c.get('annotations') or []:
                        if an.get('type') == 'url_citation' and an.get('url'):
                            citations.append(an['url'])
    text = ''.join(texts)
    data = None
    if text.strip():
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            m = re.search(r'\{.*\}', text, re.S)
            if m:
                try:
                    data = json.loads(m.group(0))
                except json.JSONDecodeError:
                    data = None
    dd = lambda xs: list(dict.fromkeys(clean_url(x) for x in xs if clean_url(x)))  # noqa: E731
    return {'data': data, 'citations': dd(citations), 'sources': dd(sources), 'queries': list(dict.fromkeys(queries)),
            'web_search_calls': calls}


def web_search_json(db: sqlite3.Connection, step: str, prompt: str, schema: dict, entity_id=None, *,
                    state_hint: str | None = None, city: str | None = None, client=None, refresh: bool = False,
                    max_tool_calls: int = DEFAULT_MAX_TOOL_CALLS, model: str | None = None,
                    schema_name: str = 'result') -> dict:
    """One web-search call with a strict JSON schema (or its cached result).
    Returns {'data': parsed JSON or None, 'sources': [...], 'citations': [...], 'queries': [...],
    'web_search_calls': n, 'cached': bool, 'cost_usd': float}. `step` is the usage-log label (e.g. 'discover_websearch')."""
    model = model or core.SEARCH_MODEL
    loc = {'type': 'approximate', 'country': 'DE'}
    if city:
        loc['city'] = city
    if state_hint:
        loc['region'] = state_hint
    tool = {'type': 'web_search', 'search_context_size': CONTEXT_SIZE, 'user_location': loc}
    fmt = {'type': 'json_schema', 'name': schema_name, 'strict': True, 'schema': schema}
    key = core.digest(core.jdump({'model': model, 'prompt': prompt, 'format': fmt, 'tool': tool,
                                  'instructions': INSTRUCTIONS}))[:32]
    path = SEARCH_CACHE / f'{key}.json'
    if path.exists() and not refresh:
        rec = json.loads(path.read_text())
        rec['cached'] = True
        rec['cost_usd'] = 0.0
        return rec
    client = client or core.openai_client()
    before = core.total_spend(db)
    resp = core.create_response(
        db, client, step, entity_id, model=model, instructions=INSTRUCTIONS, input=prompt, tools=[tool],
        include=['web_search_call.action.sources'], text={'format': fmt}, reasoning={'effort': REASONING_EFFORT},
        max_output_tokens=MAX_OUTPUT_TOKENS, max_tool_calls=max_tool_calls, store=False)
    rec = parse_response(resp)
    rec.update({'prompt': prompt, 'step': step, 'model': model, 'at': core.now(),
                'cost_usd': round(core.total_spend(db) - before, 6)})
    if rec['data'] is not None:                       # failed parses are not cached
        core.atomic_write(path, json.dumps(rec, ensure_ascii=False, indent=1))
    rec['cached'] = False
    return rec


# ---------------------------------------------------------------- website finder
def check_site(url: str, name: str | None = None, timeout: float = 10.0) -> dict:
    """Is the site reachable and not a directory/portal? Follows redirects. Returns
    {'ok', 'final_url', 'domain', 'status', 'name_match', 'reason'}. Respects nothing beyond one GET of the home page
    (the crawler does the robots-aware crawling later)."""
    import requests
    u = clean_url(url)
    if not u:
        return {'ok': False, 'reason': 'bad_url'}
    if dedup.is_portal(u):
        return {'ok': False, 'reason': 'portal', 'domain': core.domain(u)}
    try:
        r = requests.get(u, timeout=timeout, allow_redirects=True, headers={'User-Agent': core.UA}, stream=True)
        body = r.raw.read(200_000, decode_content=True) if r.status_code < 400 else b''
        final, status = r.url, r.status_code
        r.close()
    except Exception as e:  # noqa: BLE001
        return {'ok': False, 'reason': f'unreachable:{type(e).__name__}', 'domain': core.domain(u)}
    dom = core.domain(final)
    if status >= 400 and status not in (401, 403, 429):
        return {'ok': False, 'reason': f'http_{status}', 'domain': dom, 'status': status}
    if dedup.is_portal(final):
        return {'ok': False, 'reason': 'redirects_to_portal', 'domain': dom, 'status': status}
    text = dedup.fold(body.decode('utf-8', 'ignore'))
    match = None
    if name and text:
        toks = [t for t in dedup.name_key(name).split() if len(t) > 3][:3]
        match = bool(toks) and any(t in text or t in dom.replace('-', '') for t in toks)
    return {'ok': True, 'final_url': final, 'domain': dom, 'status': status, 'name_match': match, 'reason': 'ok'}


def website_prompt(row: dict) -> str:
    where = ', '.join(x for x in (row.get('city'), row.get('state')) if x)
    return (f'Company: "{row["name"]}"' + (f' (location: {where})' if where else '') + '.\n'
            'Find this company\'s OWN website (its own domain; the Impressum names this company). Do not return '
            'directories (Gelbe Seiten, 11880, Das Örtliche, northdata, co2online), social media or job boards. '
            'If the company has no own site or you are not sure it is the same company, return an empty list. '
            'kind: own_site = company\'s own domain; other = anything else. confidence high only if the name matches '
            'what you saw on the page.')


WEBSITE_SCHEMA = list_schema('website', {
    'url': {'type': 'string'}, 'kind': {'type': 'string', 'enum': ['own_site', 'other']},
    'confidence': {'type': 'string', 'enum': ['high', 'medium', 'low']}, 'why': {'type': 'string'}})


def find_website(db: sqlite3.Connection, row: dict, *, client=None, refresh: bool = False, verify: bool = True) -> dict:
    """ONE merged web-search call for a company without a domain, then a reachability / portal check.
    Returns {'website', 'status': found|not_found|rejected, 'confidence', 'reason', 'cost_usd', 'cached', ...}.
    Nothing is written here."""
    rec = web_search_json(db, 'find_website', website_prompt(row), WEBSITE_SCHEMA, row.get('id'),
                          client=client, refresh=refresh, schema_name='website_search', max_tool_calls=2)
    seen = set(rec['sources']) | set(rec['citations'])
    seen_dom = {core.domain(s) for s in seen}
    out = {'cost_usd': rec.get('cost_usd', 0), 'cached': rec.get('cached'), 'status': 'not_found', 'website': None}
    best = None
    rank = {'high': 0, 'medium': 1, 'low': 2}
    for it in (rec['data'] or {}).get('results', []):
        u = clean_url(it.get('url'))
        if not u or it.get('kind') != 'own_site':
            continue
        if dedup.is_portal(u):
            out['rejected'] = out.get('rejected', []) + [u]
            continue
        c = it.get('confidence') if it.get('confidence') in rank else 'low'
        if c == 'high' and core.domain(u) not in seen_dom:
            c = 'medium'                                  # 'high' needs the domain in the search trace
        if best is None or rank[c] < rank[best[1]]:
            best = (u, c, it.get('why', ''))
    if not best:                                         # fallback: a domain in the search trace named like the company
        toks = [t for t in dedup.name_key(row['name']).split() if len(t) >= 4]
        cands = []
        for s_ in seen:
            d = dedup.reg_domain(s_)
            label = d.split('.')[0].replace('-', '')
            if d and not dedup.is_portal(d) and toks and label.startswith(toks[0]) and d not in cands:
                cands.append(d)
        if len(cands) == 1:
            best = (f'https://{cands[0]}/', 'medium', 'domain in search trace matches the company name (model returned none)')
    if not best:
        return out
    u, c, why = best
    p = urlsplit(u)
    home = f'{p.scheme}://{p.netloc}/'
    if verify:
        chk = check_site(home, row.get('name'))
        out['check'] = chk
        if not chk['ok']:
            out.update(status='rejected', reason=chk['reason'], website=None)
            return out
        if chk.get('name_match') is False and c != 'high':
            c = 'low'
        home = f'{urlsplit(chk["final_url"]).scheme}://{urlsplit(chk["final_url"]).netloc}/'
    out.update(status='found', website=home, confidence=c, reason=why)
    return out


# ---------------------------------------------------------------- cli
def add_args_find_websites(p) -> None:
    p.add_argument('--limit', type=int, default=10, help='max companies searched (default 10)')
    p.add_argument('--on', choices=['entities', 'candidates'], default='entities')
    p.add_argument('--sample', help='only entities of this sample (e.g. pilot1)')
    p.add_argument('--refresh', action='store_true', help='ignore the search cache')
    p.add_argument('--include-eligible-only', action='store_true', help='skip excluded entities')


def cli_find_websites(db, args) -> int:
    table = getattr(args, 'on', 'entities')
    if table == 'candidates':
        sql = "SELECT id, name, city, state, NULL AS target_id FROM candidates WHERE COALESCE(website_url,'')='' ORDER BY created_at"
    else:
        sql = ("SELECT e.id, e.name, e.target_id, NULL AS city, NULL AS state FROM entities e "
               "WHERE COALESCE(e.website_url,'')='' AND COALESCE(e.eligibility,'') != 'excluded' ")
        if getattr(args, 'sample', None):
            sql += f"AND e.id IN (SELECT entity_id FROM samples WHERE sample='{args.sample.replace(chr(39), '')}') "
        sql += 'ORDER BY e.target_id'
    todo = core.rows(db, sql)[: args.limit]
    rid = dbm.start_run(db, 'find_websites')
    found = rej = nf = 0
    spent = 0.0
    t0 = time.time()
    for r in todo:
        if table == 'entities':     # location hint from the merged candidates
            c = db.execute('SELECT c.city, c.state FROM entity_candidates ec JOIN candidates c ON c.id=ec.candidate_id '
                           'WHERE ec.entity_id=? AND (c.city IS NOT NULL OR c.state IS NOT NULL) LIMIT 1', (r['id'],)).fetchone()
            if c:
                r['city'], r['state'] = c['city'], c['state']
        res = find_website(db, r, refresh=getattr(args, 'refresh', False))
        spent += res['cost_usd'] or 0
        if res['status'] == 'found':
            found += 1
            with core.write_lock, db:
                if table == 'candidates':
                    db.execute('UPDATE candidates SET website_url=?, domain=? WHERE id=?',
                               (res['website'], core.domain(res['website']), r['id']))
                else:
                    db.execute('UPDATE entities SET website_url=?, domain=?, updated_at=? WHERE id=?',
                               (res['website'], core.domain(res['website']), core.now(), r['id']))
        elif res['status'] == 'rejected':
            rej += 1
        else:
            nf += 1
        print(f"  {r['name'][:50]:<50} {res['status']:<9} {res.get('website') or ''} {res.get('confidence') or ''} "
              f"{res.get('reason') if res['status'] == 'rejected' else ''}")
    stats = {'searched': len(todo), 'found': found, 'rejected': rej, 'not_found': nf, 'cost_usd': round(spent, 4),
             'seconds': round(time.time() - t0, 1)}
    dbm.end_run(db, rid, stats)
    print(core.jdump(stats))
    return 0
