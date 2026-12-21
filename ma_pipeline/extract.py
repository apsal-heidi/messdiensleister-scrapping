"""Crawl + extraction commands (PLAN 3.4, 3.5).

    cli_crawl(db, args)     full crawl (max 25 pages) of eligible entities
    cli_extract(db, args)   six Structured-Outputs calls per entity (one per field group) + code-read fields

Flow per entity: stored pages -> Ctx (quotes.Page per page, refs p1..pn) -> per group keyword routing with a token cap
-> one strict-schema call -> every returned value is anchored (quotes.anchor) and checked (checks.check_value) ->
facts. Accepted: found / no / historical. Failed checks: 'rejected' with reason (audit). Yes/No fields of a read site
without evidence: 'unknown'. Fields read by code (register, address, phone, state, impressum_url, legal form) come
from Impressum/Kontakt blocks with a verbatim quote.
"""
from __future__ import annotations

import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from . import checks, core, crawl, db as dbm, fields as F, prompts, quotes
from .quotes import Ctx, Page

PASS = 'extract'
EFFORT = __import__('os').environ.get('MA_EXTRACT_EFFORT', 'low')
GROUP_TOKENS = int(__import__('os').environ.get('MA_GROUP_TOKENS', '12000'))
CHARS_PER_TOKEN = 3.5
MAX_OUTPUT_TOKENS = 6000
# facts that do not age: never 'historical'
STATIC_FIELDS = {'founding_year', 'founding_date', 'company_name', 'managing_director', 'parent_company', 'shareholders'}
DIRECTORY_HOSTS = ('northdata.', 'firmenwissen.', 'creditreform.', 'wlw.de', 'gelbeseiten.', 'dasoertliche.', '11880.',
                   'yelp.', 'cylex.', 'branchenbuch', 'firmenabc', 'kompass.', 'moneyhouse', 'unternehmen24')


# ================================================================== small helpers
def regdom(url: str | None) -> str:
    return crawl.regdom(url) if url else ''


def is_own(url: str, kind, entity: dict) -> bool:
    """Page of the entity's own crawled site (also after a redirect to a group domain), not a search-result page."""
    return kind != 'search' or (bool(regdom(url)) and regdom(url) == regdom(entity.get('website_url')))


def confidence(url: str, entity: dict, kind=None) -> str:
    host = core.domain(url)
    if is_own(url, kind, entity):
        return 'high'
    if any(h in host for h in DIRECTORY_HOSTS):
        return 'low'
    return 'medium'


def put(db, entity_id, field: str, value, status: str, url=None, block_id=None, quote=None, as_of=None,
        confidence_=None, reason=None, pass_: str = PASS) -> str:
    """Insert one fact (idempotent by content)."""
    v = None if value is None else str(value)
    fid = core.ident(entity_id, field, pass_, status, v or '', url or '', block_id or '', (quote or '')[:80])
    with core.write_lock:
        db.execute('INSERT OR REPLACE INTO facts(id,entity_id,field,value,status,url,block_id,quote,as_of,confidence,reason,pass,created_at) '
                   'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                   (fid, entity_id, field, v, status, url, block_id, quote, as_of, confidence_, reason, pass_, core.now()))
        db.commit()
    return fid


def clear_facts(db, entity_id, passes: tuple[str, ...], fields: list[str] | None = None) -> None:
    q = f'DELETE FROM facts WHERE entity_id=? AND pass IN ({",".join("?" * len(passes))})'
    args: list = [entity_id, *passes]
    if fields:
        q += f' AND field IN ({",".join("?" * len(fields))})'
        args += fields
    with core.write_lock:
        db.execute(q, args)
        db.commit()


def as_of_clean(as_of, page_date) -> str | None:
    for cand in (as_of, page_date):
        c = str(cand or '').strip()
        for part in (c[:10], c[:4]):
            try:
                if part:
                    return F.v_date(part)
            except F.Invalid:
                continue
    return None


def _old_as_of(as_of: str | None, today: date) -> bool:
    d = quotes.parse_page_date(as_of)
    return bool(d) and (today - d).days > quotes.HISTORICAL_DAYS


# ================================================================== context from stored pages
def kind_prio(kind) -> int:
    return prompts.KIND_PRIO.get(kind or '', 20)


def build_ctx(entity: dict, page_rows: list[dict], today: date | None = None) -> Ctx:
    """quotes.Ctx with refs p1..pn, pages ordered by kind priority (impressum first)."""
    rows = [r for r in page_rows if r.get('blocks')]
    rows.sort(key=lambda r: (kind_prio(r.get('kind')), len(r['url']), r['url']))
    pages = {}
    for i, r in enumerate(rows, 1):
        bl = [b for b in r['blocks'] if b.get('id') and (b.get('text') or '').strip()]
        ref = f'p{i}'
        pages[ref] = Page(ref, r['id'], r['url'], r.get('kind'), r.get('page_date'),
                          {b['id']: b['text'] for b in bl}, [b['id'] for b in bl], date_source=r.get('page_date_source'))
    return Ctx(lead=entity, pages=pages, today=today or date.today())


# ================================================================== routing
def route(group: str, ctx: Ctx, cap_tokens: int = GROUP_TOKENS, extra_kinds: tuple = ()) -> tuple[str, int]:
    """Keyword routing: returns (input text, number of blocks). Pages of the group's full kinds go in whole; other
    pages only through keyword hits (+1 block before, +2 after). Highest-priority blocks first until the cap."""
    kw = re.compile(prompts.ROUTE_KW[group])
    full = set(prompts.FULL_KINDS[group]) | set(extra_kinds)
    if group in ('identity', 'scale', 'services'):
        full.add('home')
    items = []                       # (prio, page_ref, block_pos, text)
    seen_text: set[str] = set()
    for ref, p in ctx.pages.items():
        if p.kind == 'privacy':
            continue
        texts = [(bid, p.blocks[bid]) for bid in p.order]
        hit = [bool(kw.search(prompts.fold(t))) and not prompts.is_noise(t) for _, t in texts]
        keep: dict[int, int] = {}
        for i, (bid, t) in enumerate(texts):
            if prompts.is_noise(t):
                continue
            if p.kind in full:
                keep[i] = 0 if hit[i] else 1
            if hit[i]:
                keep[i] = 0
                for j in (i - 1, i + 1, i + 2):
                    if 0 <= j < len(texts) and j not in keep and not prompts.is_noise(texts[j][1]):
                        keep[j] = 2
        for i, lvl in keep.items():
            t = texts[i][1]
            key = quotes.nz(t)
            if key in seen_text:
                continue
            seen_text.add(key)
            items.append(((kind_prio(p.kind) if p.kind in full else 5 + kind_prio(p.kind)) * 10 + lvl, ref, i, texts[i][0], t))
    items.sort(key=lambda x: (x[0], x[1], x[2]))
    budget = int(cap_tokens * CHARS_PER_TOKEN)
    chosen, used = [], 0
    for it in items:
        ln = len(it[4]) + len(it[3]) + 10
        if used + ln > budget:
            continue
        chosen.append(it)
        used += ln
    if not chosen:
        return '', 0
    by_page: dict[str, list] = {}
    for it in chosen:
        by_page.setdefault(it[1], []).append(it)
    out = [f"Firma: {ctx.lead.get('name') or '-'} | Website: {ctx.lead.get('website_url') or '-'}"]
    for ref, p in ctx.pages.items():
        if ref not in by_page:
            continue
        out.append(f"\n=== {ref} | {p.kind or 'other'} | {p.url}{' | Stand ' + p.page_date if p.page_date else ''} ===")
        last = -2
        for it in sorted(by_page[ref], key=lambda x: x[2]):
            if it[2] != last + 1 and last >= 0:
                out.append('[…]')
            out.append(f'[{ref}:{it[3]}] {core.norm(it[4])}')
            last = it[2]
    return '\n'.join(out), len(chosen)


# ================================================================== model call
class ExtractError(RuntimeError):
    pass


def db_path(db) -> str:
    return db.execute('PRAGMA database_list').fetchone()[2]


def call_group(path, client, entity_id, group: str, names: list[str], text: str) -> dict:
    """One strict-schema call for one field group. Runs in a worker thread with its own connection."""
    conn = dbm.connect(path)
    try:
        body = {'model': core.EXTRACT_MODEL, 'instructions': prompts.instructions(group, names), 'input': text,
                'text': prompts.text_format(names, group), 'max_output_tokens': MAX_OUTPUT_TOKENS, 'store': False}
        if EFFORT:
            body['reasoning'] = {'effort': EFFORT}
        resp = core.create_response(conn, client, f'extract_{group}', str(entity_id), **body)
    finally:
        conn.close()
    status = getattr(resp, 'status', None)
    if status and status != 'completed':
        raise ExtractError(f'{group}: response {status}: {getattr(resp, "incomplete_details", None)}')
    try:
        return json.loads(resp.output_text)
    except (json.JSONDecodeError, TypeError) as e:
        raise ExtractError(f'{group}: invalid JSON ({e})') from e


# ================================================================== applying model output
_GENERIC_NAME = re.compile(r'\b(gmbh|mbh|kg|ag|ug|ohg|gbr|co|e\.?v|eg|se|und|messdienst\w*|mess|service\w*|abrechnung\w*|'
                           r'heizkosten\w*|gruppe|group|deutschland|holding|verwaltung\w*)\b')


def name_tokens(name: str) -> list[str]:
    folded = prompts.fold(name)
    toks = [t for t in re.findall(r'[a-z0-9]{3,}', _GENERIC_NAME.sub(' ', folded))]
    return toks[:3] or re.findall(r'[a-z0-9]{3,}', folded)[:3]


def page_mentions(page: Page, entity_name: str) -> bool:
    toks = name_tokens(entity_name)
    if not toks:
        return True
    text = prompts.fold(' '.join(page.blocks.values()))
    return all(t in text for t in toks)


def apply_output(db, entity: dict, ctx: Ctx, out: dict, names: list[str], pass_: str, got: dict) -> dict:
    """Anchor + check every returned item, write facts. got[field] = list of accepted fact dicts. Returns counts."""
    eid = entity['id']
    counts = {'found': 0, 'no': 0, 'historical': 0, 'rejected': 0}
    for name in names:
        raw = out.get(name)
        items = raw if isinstance(raw, list) else ([raw] if raw else [])
        accepted, hist, rejected = [], [], []
        for it in items:
            val = it.get('value')
            sval = None if val is None else str(val)
            ref0 = re.search(r'p\d+:b\w+', str(it.get('ref') or ''))      # tolerate ranges 'p3:b2-p3:b5'
            a, err = quotes.anchor(ctx, ref0.group(0) if ref0 else it.get('ref'), it.get('quote'))
            if a is None:
                rejected.append((sval, None, it, f'anchor: {err}'))
                continue
            page = a.page
            own = is_own(page.url, page.kind, entity)
            if not own and not page_mentions(page, entity.get('name') or ''):
                rejected.append((sval, a, it, 'page does not mention the company name'))
                continue
            try:
                nval, note = checks.check_value(name, val, a.quote, scope=it.get('scope'), as_of=it.get('as_of'),
                                                page_date=page.page_date)
            except checks.Reject as e:
                rejected.append((sval, a, it, str(e)))
                continue
            as_of = as_of_clean(it.get('as_of'), page.page_date)
            old = name not in STATIC_FIELDS and (_old_as_of(it.get('as_of'), ctx.today) or quotes.is_historical(ctx, page))
            note = quotes._with_stale(ctx, page, note) if name not in STATIC_FIELDS else note
            rec = {'value': nval, 'a': a, 'as_of': as_of, 'note': note, 'conf': confidence(page.url, entity, page.kind)}
            (hist if old else accepted).append(rec)
        for sval, a, it, why in rejected:
            put(db, eid, name, sval, 'rejected', a.page.url if a else None, a.block_id if a else None,
                a.quote if a else (it.get('quote') or '')[:300], it.get('as_of'), None, why, pass_)
            counts['rejected'] += 1
        for recs, status in ((accepted, 'found'), (hist, 'historical')):
            if not recs:
                continue
            multi = name in prompts.MULTI
            groups = [recs] if multi else [recs[:1]]
            for rr in groups:
                first = rr[0]
                value = F.join_multi([r['value'] for r in rr]) if multi else first['value']
                qs = list(dict.fromkeys(r['a'].quote for r in rr))
                quote = ' | '.join(qs)[:700]
                urls = list(dict.fromkeys(r['a'].page.url for r in rr))
                notes = [r['note'] for r in rr if r['note']]
                reason = '; '.join(dict.fromkeys(notes)) or None
                if len(urls) > 1:
                    reason = (reason + '; ' if reason else '') + 'also: ' + ' '.join(urls[1:4])
                val_s = str(value)
                fstatus = status
                if F.field(name)['type'] == 'YesNo' and value == 'No' and status == 'found':
                    fstatus = 'no'
                put(db, eid, name, val_s, fstatus, first['a'].page.url, first['a'].block_id, quote, first['as_of'],
                    first['conf'], reason, pass_)
                counts['no' if fstatus == 'no' else status] += 1
                if fstatus != 'historical':
                    got.setdefault(name, []).append({'value': value, 'a': first['a'], 'conf': first['conf'],
                                                     'as_of': first['as_of']})
    return counts


# ================================================================== code-read fields
def _page_blocks(ctx: Ctx, kinds: tuple[str, ...]):
    for ref, p in ctx.pages.items():
        if p.kind in kinds:
            yield ref, p


def _span_fact(db, entity, p: Page, bid: str, field: str, value, span: str, pass_: str, reason=None, conf=None,
               ctx: Ctx | None = None):
    status = 'historical' if (ctx is not None and field in ('business_phone', 'business_email')
                              and quotes.is_historical(ctx, p)) else 'found'
    put(db, entity['id'], field, value, status, p.url, bid, core.norm(span)[:300], p.page_date,
        conf or confidence(p.url, entity, p.kind), reason, pass_)


def code_facts(db, entity: dict, ctx: Ctx, got: dict, pass_: str = 'code') -> dict:
    """register_number/court, legal_form, address, state, phone, impressum_url, e-mail fallback, units status."""
    eid = entity['id']
    wrote: dict[str, str] = {}
    imp = list(_page_blocks(ctx, ('impressum',)))
    # impressum_url: kind + content check
    for ref, p in imp:
        hit = checks.impressum_hit([{'id': b, 'text': p.blocks[b]} for b in p.order])
        if hit:
            put(db, eid, 'impressum_url', p.url, 'found', p.url, hit['id'], core.norm(hit['text'])[:200], p.page_date, 'high',
                'page kind impressum + legal-notice content', pass_)
            wrote['impressum_url'] = p.url
            break
    src_pages = imp or list(_page_blocks(ctx, ('kontakt', 'about', 'home')))
    if imp:
        src_pages = imp + list(_page_blocks(ctx, ('kontakt',)))

    ntoks = name_tokens(entity.get('name') or '')

    def blocks_of(pages):
        """(page, block id, text, index) in reading order; on a page that names the company, start at the first block
        that holds ALL its name tokens (a group Impressum lists several firms: take the data that follows our name)."""
        for ref, p in pages:
            order = list(range(len(p.order)))
            k = next((i for i in order if ntoks and all(t in prompts.fold(p.blocks[p.order[i]]) for t in ntoks)), None)
            if k:
                order = order[k:] + order[:k]
            for i in order:
                yield p, p.order[i], p.blocks[p.order[i]], i

    # register number + court
    for p, bid, text, _ in blocks_of(src_pages):
        num, span = checks.parse_register(text)
        if num:
            _span_fact(db, entity, p, bid, 'register_number', num, span, pass_)
            wrote['register_number'] = num
            for p2, bid2, text2, _ in blocks_of([(None, p)]):
                court, span2 = checks.parse_court(text2)
                if court:
                    _span_fact(db, entity, p2, bid2, 'register_court', court, span2, pass_)
                    wrote['register_court'] = court
                    break
            break
    # address (street + postcode + city) from Impressum, then Kontakt
    for p, bid, text, i in blocks_of(src_pages):
        nxt = p.blocks[p.order[i + 1]] if i + 1 < len(p.order) else ''
        ad = None
        for chunk in (text, f'{text} · {nxt}' if nxt else ''):
            ad = checks.parse_address(chunk) if chunk else None
            if ad:
                break
        if ad:
            span = ad['span']
            pos = text.find(span)
            if pos >= 0:
                span = quotes.slice_unit(text, pos, pos + len(span))
            if ad['street']:
                _span_fact(db, entity, p, bid, 'hq_street', ad['street'], span, pass_)
            _span_fact(db, entity, p, bid, 'hq_postcode', ad['postcode'], span, pass_)
            _span_fact(db, entity, p, bid, 'hq_city', ad['city'], span, pass_)
            wrote['hq_postcode'] = ad['postcode']
            st = checks.plz_state(ad['postcode'])
            if st:
                _span_fact(db, entity, p, bid, 'federal_state', st, span, pass_, reason='derived from postcode')
                wrote['federal_state'] = st
            break
    # phone
    for p, bid, text, _ in blocks_of(src_pages + list(_page_blocks(ctx, ('home',)))):
        ph, span = checks.parse_phone(text)
        if ph and quotes.phone_in_quote(ph, span):
            _span_fact(db, entity, p, bid, 'business_phone', ph, span, pass_, ctx=ctx)
            wrote['business_phone'] = ph
            break
    # e-mail fallback (published only, own domain)
    if 'business_email' not in got and not any(r[0] for r in db.execute("SELECT 1 FROM facts WHERE entity_id=? AND field='business_email' AND status='historical' AND pass=?", (eid, PASS))):
        dom = regdom(entity.get('website_url'))
        for p, bid, text, _ in blocks_of(src_pages):
            em = checks.pick_email(text, dom)
            if em:
                s = text.lower().find(em)
                q = quotes.slice_unit(text, max(s, 0), max(s, 0) + len(em)) if s >= 0 else text[:200]
                if quotes.email_in_quote(em, q):
                    _span_fact(db, entity, p, bid, 'business_email', em, q, pass_, reason='regex on Impressum/Kontakt', ctx=ctx)
                    wrote['business_email'] = em
                    break
    # legal form + registered name from the company_name fact
    cn = (got.get('company_name') or [None])[0]
    if cn:
        lf = checks.legal_form(str(cn['value']))
        a = cn['a']
        if lf:
            put(db, eid, 'legal_form', lf, 'found', a.page.url, a.block_id, a.quote, a.page.page_date, cn['conf'],
                'from legal-name suffix', pass_)
        if 'register_number' in wrote and a.page.kind == 'impressum':
            put(db, eid, 'registered_company_name', cn['value'], 'found', a.page.url, a.block_id, a.quote,
                a.page.page_date, cn['conf'], 'legal name from Impressum that lists the register entry', pass_)
    # membership_source_url
    dm = [g for g in got.get('deumess_member', []) if g['value'] == 'Yes']
    if dm:
        a = dm[0]['a']
        put(db, eid, 'membership_source_url', a.page.url, 'found', a.page.url, a.block_id, a.quote, a.page.page_date,
            dm[0]['conf'], 'page that states DEUMESS membership', pass_)
    # units_evidence_status
    u = (got.get('managed_residential_units') or [None])[0]
    if u:
        a = u['a']
        put(db, eid, 'units_evidence_status', 'Verified', 'found', a.page.url, a.block_id, a.quote, u['as_of'],
            u['conf'], 'unit count stated by the company', pass_)
    return wrote


def write_unknowns(db, entity: dict, names_by_group: dict[str, list[str]], got: dict, ran: set[str], pass_: str,
                   have_pages: bool) -> int:
    """YesNo fields of a group whose site was read and gave nothing -> status 'unknown' (writeback puts Unknown)."""
    if not have_pages:
        return 0
    n = 0
    eid = entity['id']
    existing = {r[0] for r in db.execute("SELECT field FROM facts WHERE entity_id=? AND status IN ('found','no','historical')", (eid,))}
    for g, names in names_by_group.items():
        for name in names:
            if F.field(name)['type'] == 'YesNo' and name not in got and name not in existing:
                put(db, eid, name, 'Unknown', 'unknown', None, None, None, None, None,
                    'site read, no evidence' if g in ran else 'no relevant text on the crawled pages', pass_)
                n += 1
    if 'managed_residential_units' not in got and 'managed_residential_units' not in existing:
        put(db, eid, 'units_evidence_status', 'Unknown', 'unknown', None, None, None, None, None,
            'no unit count published', pass_)
        n += 1
    return n


# ================================================================== orchestration
def run_fields(db, entity: dict, page_rows: list[dict], names: list[str], pass_: str, client=None, only_pages=None,
               workers: int = 6, dry_run: bool = False, extra_kinds: tuple = ()) -> dict:
    """Route + call + apply for the given fields (all six groups for the normal pass, a subset for gap)."""
    ctx = build_ctx(entity, page_rows)
    by_group = {g: [n for n in prompts.GROUPS[g] if n in names] for g in prompts.GROUP_ORDER}
    by_group = {g: v for g, v in by_group.items() if v}
    routed = {}
    for g in by_group:
        text, nb = route(g, ctx if only_pages is None else _subset(ctx, only_pages), extra_kinds=extra_kinds)
        routed[g] = (text, nb)
    stats = {'routed_blocks': {g: nb for g, (_, nb) in routed.items()}, 'routed_chars': {g: len(t) for g, (t, _) in routed.items()},
             'counts': {}, 'errors': [], 'ran': [], 'ctx': ctx}
    if dry_run:
        return stats
    client = client or core.openai_client()
    jobs = {g: by_group[g] for g, (t, nb) in routed.items() if nb}
    outs: dict[str, dict] = {}
    path = db_path(db)
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futs = {g: pool.submit(call_group, path, client, entity['id'], g, jobs[g], routed[g][0]) for g in jobs}
        for g, fu in futs.items():
            try:
                outs[g] = fu.result()
            except core.BudgetExceeded:
                raise
            except Exception as e:  # noqa: BLE001 - one group failing must not stop the entity
                stats['errors'].append(f'{g}: {type(e).__name__}: {str(e)[:200]}')
    got: dict = {}
    for g, out in outs.items():
        stats['counts'][g] = apply_output(db, entity, ctx, out, jobs[g], pass_, got)
        stats['ran'].append(g)
    stats['no_text'] = [g for g in by_group if g not in jobs]
    stats['got'] = got
    stats['by_group'] = by_group
    return stats


def _subset(ctx: Ctx, refs: set[str]) -> Ctx:
    return Ctx(lead=ctx.lead, pages={r: p for r, p in ctx.pages.items() if r in refs}, today=ctx.today)


def extract_entity(db, entity: dict, client=None, dry_run: bool = False, workers: int = 6) -> dict:
    t0 = time.time()
    cost0 = core.total_spend(db)
    rows = crawl.load_blocks(db, entity['id'])
    have_pages = any(r['blocks'] for r in rows)
    if not have_pages:
        return {'entity_id': entity['id'], 'name': entity['name'], 'error': 'no crawled pages (run crawl first)'}
    if not dry_run:
        clear_facts(db, entity['id'], (PASS, 'code'))
    allnames = [n for g in prompts.GROUP_ORDER for n in prompts.GROUPS[g]]
    st = run_fields(db, entity, rows, allnames, PASS, client=client, workers=workers, dry_run=dry_run)
    res = {'entity_id': entity['id'], 'name': entity['name'], 'routed_blocks': st['routed_blocks'],
           'routed_chars': st['routed_chars'], 'errors': st['errors'], 'counts': st['counts']}
    if not dry_run:
        wrote = code_facts(db, entity, st['ctx'], st['got'])
        ok_groups = {g: v for g, v in st['by_group'].items() if g in st['ran'] or g in st['no_text']}
        unk = write_unknowns(db, entity, ok_groups, st['got'], set(st['ran']), PASS, have_pages)
        res.update(code_fields=sorted(wrote), unknowns=unk)
    res['seconds'] = round(time.time() - t0, 1)
    res['cost_usd'] = round(core.total_spend(db) - cost0, 4)
    return res


def fact_summary(db, entity_id) -> dict:
    out = {}
    for r in db.execute('SELECT status, COUNT(*) FROM facts WHERE entity_id=? GROUP BY status', (entity_id,)):
        out[r[0]] = r[1]
    return out


# ================================================================== CLI
def select_entities(db, args, need_pages: bool = False) -> list[dict]:
    sql, params = 'SELECT e.* FROM entities e', []
    where = ["COALESCE(e.website_url,'')<>''"]
    if getattr(args, 'sample', None):
        sql += ' JOIN samples s ON s.entity_id=e.id'
        where.append('s.sample=?')
        params.append(args.sample)
    ent = getattr(args, 'entity', None)
    if ent:
        where.append('(e.target_id=? OR CAST(e.id AS TEXT)=? OR e.name LIKE ?)')
        params += [ent, ent, f'%{ent}%']
    else:
        where.append("e.eligibility='eligible'")
    if need_pages:
        where.append('EXISTS (SELECT 1 FROM pages p WHERE p.entity_id=e.id AND p.robots_skip=0)')
    rows = core.rows(db, f'{sql} WHERE {" AND ".join(where)} GROUP BY e.id ORDER BY e.id', params)
    lim = getattr(args, 'limit', None)
    return rows[:lim] if lim else rows


def _select_args(p) -> None:
    p.add_argument('--sample', help='sample name (samples table)')
    p.add_argument('--limit', type=int, help='at most N entities')
    p.add_argument('--entity', help='target_id, id or name fragment')


def add_args_crawl(p) -> None:
    _select_args(p)
    p.add_argument('--workers', type=int, default=8)
    p.add_argument('--max-pages', type=int, default=crawl.MAX_PAGES)
    p.add_argument('--refresh', action='store_true', help='ignore the HTTP cache')


def add_args_extract(p) -> None:
    _select_args(p)
    p.add_argument('--dry-run', action='store_true', help='show routing sizes, no model call')
    p.add_argument('--workers', type=int, default=6, help='parallel group calls per entity')


def cli_crawl(db, args) -> int:
    ents = select_entities(db, args)
    if not ents:
        print('crawl: no eligible entities with a website')
        return 0
    t0 = time.time()
    reps = crawl.crawl_many(db, ents, workers=args.workers, max_pages=args.max_pages, refresh=args.refresh)
    for r in reps:
        print(f"{r['entity_id']:>4} pages={r['pages_total']:<3} blocks={r['blocks_total']:<5} impressum={bool(r.get('found', {}).get('impressum'))} "
              f"kinds={r['pages']} fail={r['failure_counts']} {r.get('elapsed_s', '')}s {r.get('website')}")
    print(f'crawled {len(reps)} entities in {time.time() - t0:.0f}s')
    return 0


def cli_extract(db, args) -> int:
    ents = select_entities(db, args, need_pages=True)
    if not ents:
        print('extract: no entities with crawled pages (run crawl first)')
        return 0
    client = None if args.dry_run else core.openai_client()
    rid = dbm.start_run(db, 'extract')
    tot = {'entities': 0, 'cost': 0.0, 'seconds': 0.0}
    for e in ents:
        r = extract_entity(db, e, client, dry_run=args.dry_run, workers=args.workers)
        if 'error' in r:
            print(f"{e['id']:>4} {e['name']}: {r['error']}")
            continue
        tot['entities'] += 1
        tot['cost'] += r.get('cost_usd', 0)
        tot['seconds'] += r['seconds']
        print(f"{e['id']:>4} {e['name']}: {fact_summary(db, e['id'])} cost=${r.get('cost_usd', 0):.4f} {r['seconds']}s "
              f"blocks={r['routed_blocks']} errors={r['errors']}")
    dbm.end_run(db, rid, tot)
    print(f"extract done: {tot['entities']} entities, ${tot['cost']:.4f}, {tot['seconds']:.0f}s")
    return 0
