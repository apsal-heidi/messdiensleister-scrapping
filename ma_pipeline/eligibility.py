"""Eligibility (PLAN 3.3): light crawl + ONE small-model call per entity -> eligible / excluded / review.

Rules from the Engineer Brief: include businesses that actively offer THIRD-PARTY heating / water consumption metering,
meter reading, heating-cost billing or combined services in Germany (regional independents, group-owned providers,
billing-only providers). Exclude pure device suppliers, general plumbers and unrelated utilities unless evidence confirms
a qualifying service. The big five (ista, Techem, Brunata-Metrona, Minol, Kalo) and their subsidiaries are Group-owned and
eligible. No website / unreachable / no usable pages -> 'review' (never guessed).

Writes entities.eligibility, eligibility_reason, eligibility_url (service page that proves it), provider_category;
anchored quote is stored as a fact (field 'primary_source_url', pass 'eligibility') so Evidence can use it.
The light crawl (max_pages=6) is a subset of the full crawl: crawl_entity upserts pages by (entity, url), the later
25-page crawl adds pages and reuses the raw-HTTP cache.
"""
from __future__ import annotations

import json
import re
import sqlite3
import time
from datetime import date

from . import core, crawl, dedup, fields as F, quotes
from . import db as dbm
from . import search

STEP = 'eligibility'
LIGHT_PAGES = 6
PAGE_PRIORITY = {'services': 0, 'home': 1, 'about': 2, 'pdf': 3, 'downloads': 3, 'referenzen': 4, 'portal': 4,
                 'partner': 5, 'impressum': 6, 'kontakt': 7}
MAX_CHARS_TOTAL = 12000
MAX_CHARS_PAGE = 3500
MAX_CHARS_BLOCK = 600

CATEGORIES = list(F.field('provider_category')['allowed'])          # exact allowed values (fields.json)
OUTPUT_CATEGORIES = [c for c in CATEGORIES if c != 'review']

SCHEMA = {
    'type': 'object', 'additionalProperties': False,
    'required': ['company_status', 'eligibility', 'provider_category', 'reason', 'evidence_ref', 'quote',
                 'offers_metering', 'offers_billing', 'part_of_group'],
    'properties': {
        'company_status': {'type': 'string', 'enum': ['active', 'defunct_or_merged', 'not_this_company', 'unknown']},
        'eligibility': {'type': 'string', 'enum': ['eligible', 'excluded', 'review']},
        'provider_category': {'type': 'string', 'enum': OUTPUT_CATEGORIES},
        'reason': {'type': 'string'},
        'evidence_ref': {'type': 'string'},
        'quote': {'type': 'string'},
        'offers_metering': {'type': 'boolean'},
        'offers_billing': {'type': 'boolean'},
        'part_of_group': {'type': 'string'},
    }}

INSTRUCTIONS = (
    'You classify German companies for a market study of metering service providers (Messdienstleister). '
    'Input: the company name and numbered text blocks from its website, each with a ref like p2:b5. '
    'Decide from the blocks only; never use outside knowledge to invent services.\n'
    'ELIGIBLE = the company itself actively offers third-party heating and/or water consumption metering '
    '(Heizkostenverteiler, Wärme-/Wasserzähler, Funkablesung, meter reading) and/or heating-cost / utility billing '
    '(Heiz- und Betriebskostenabrechnung) for landlords, property managers or housing companies in Germany.\n'
    'EXCLUDED = pure device suppliers or manufacturers, shops, general plumbers/HVAC installers without a metering or '
    'billing service for third parties, property managers that only bill their own buildings, software/IT units, '
    'energy suppliers/utilities without such a service, advice-only firms, defunct companies, other businesses.\n'
    'REVIEW = the blocks are too thin or contradictory to decide.\n'
    'provider_category (use for eligible; for excluded give the closest value, Other if none): '
    'Independent metering provider = owner-managed or independent firm offering metering and billing; '
    'Group-owned metering provider = belongs to a large group (ista, Techem, Brunata-Metrona, Minol, Kalo or a '
    'subsidiary/network of a group, a housing company or a utility); Billing-only provider = billing without own '
    'metering/installation; Installation-only provider = installs/reads meters but no billing; Hardware-only vendor; Other.\n'
    'evidence_ref = the ONE block that best proves the service (or the exclusion); quote = a short exact copy (max 30 '
    'contiguous words, no ellipsis) from that block. Empty strings if none. company_status: defunct_or_merged if the site says the company was '
    'taken over / merged / ceased; not_this_company if the pages are about a different company than the name given. '
    'part_of_group = name of the parent group if the pages say so, else empty. reason = one sentence.')


# ---------------------------------------------------------------- page selection
def select_pages(rows: list[dict]) -> tuple[list[dict], dict[str, quotes.Page]]:
    """Order stored pages by priority, assign refs p1.., cap text. Returns (pages for the prompt, ref->quotes.Page)."""
    rows = [r for r in rows if r['blocks']]
    rows.sort(key=lambda r: (PAGE_PRIORITY.get(r['kind'], 9), r['url']))
    used = 0
    out, refs = [], {}
    for r in rows:
        ref = f'p{len(out) + 1}'
        page_chars, blocks = 0, []
        for b in r['blocks']:
            t = b['text'][:MAX_CHARS_BLOCK]
            if page_chars + len(t) > MAX_CHARS_PAGE or used + len(t) > MAX_CHARS_TOTAL:
                break
            blocks.append((b['id'], t))
            page_chars += len(t)
            used += len(t)
        if not blocks:
            continue
        refs[ref] = quotes.Page(ref=ref, id=r['id'], url=r['url'], kind=r['kind'], page_date=r['page_date'],
                                blocks={i: t for i, t in blocks}, order=[i for i, _ in blocks],
                                date_source=r.get('page_date_source'))
        out.append({'ref': ref, 'url': r['url'], 'kind': r['kind'], 'blocks': blocks})
        if used >= MAX_CHARS_TOTAL:
            break
    return out, refs


def build_input(name: str, website: str, pages: list[dict]) -> str:
    parts = [f'Company name: {name}\nWebsite: {website}\n']
    for p in pages:
        parts.append(f'### {p["ref"]} [{p["kind"]}] {p["url"]}')
        parts.extend(f'[{p["ref"]}:{bid}] {t}' for bid, t in p['blocks'])
    return '\n'.join(parts)


# ---------------------------------------------------------------- decision (pure function; tested offline)
def decide(name_key_: str, model_out: dict | None, refs: dict[str, quotes.Page], crawl_rep: dict | None) -> dict:
    """Code rules over the model output. Returns {eligibility, provider_category, reason, url, quote, block_id, as_of}."""
    res = {'eligibility': 'review', 'provider_category': None, 'reason': '', 'url': None, 'quote': None,
           'block_id': None, 'as_of': None}
    big = name_key_ in dedup.BIG_FIVE
    if model_out is None:
        res['reason'] = 'no model output (no usable pages)'
        if big:
            res.update(eligibility='eligible', provider_category='Group-owned metering provider',
                       reason='big five (ista/Techem/Brunata-Metrona/Minol/Kalo), site not readable')
        return res
    m = model_out
    anchor = None
    if m.get('evidence_ref'):
        ctx = quotes.Ctx(lead={}, pages=refs, today=date.today())
        anchor, err = quotes.anchor(ctx, m['evidence_ref'], m.get('quote'))
        if anchor is None and re.search(r'\.\.\.|…', m.get('quote') or ''):           # ellipsis: try the longest segment
            segs = sorted((x.strip() for x in re.split(r'\.\.\.|…', m['quote'])), key=len, reverse=True)
            for seg in segs[:2]:
                if len(seg.split()) >= 4:
                    anchor, err = quotes.anchor(ctx, m['evidence_ref'], seg)
                    if anchor:
                        break
        if anchor:
            res.update(url=anchor.page.url, quote=anchor.quote, block_id=anchor.block_id, as_of=anchor.page.page_date)
    elig, cat, reason = m['eligibility'], m['provider_category'], m.get('reason', '')
    if m.get('company_status') == 'defunct_or_merged':
        elig, reason = ('excluded', 'defunct or merged: ' + reason)
    elif m.get('company_status') == 'not_this_company':
        elig, reason = ('review', 'site is about a different company: ' + reason)
    if elig == 'eligible' and not (m.get('offers_metering') or m.get('offers_billing')):
        elig, reason = 'review', 'model said eligible but neither metering nor billing offered: ' + reason
    if elig == 'eligible' and anchor is None:
        elig, reason = 'review', 'eligible but no anchored quote on a service page: ' + reason
    if big and m.get('company_status') != 'defunct_or_merged':
        elig, cat = 'eligible', 'Group-owned metering provider'
        reason = reason or 'big five'
    if elig == 'eligible' and m.get('part_of_group') and cat == 'Independent metering provider':
        reason += f' (part of group: {m["part_of_group"]})'
    res.update(eligibility=elig, provider_category=cat if elig != 'review' else None, reason=reason.strip())
    if elig != 'eligible':
        res['provider_category'] = cat if elig == 'excluded' and cat in ('Hardware-only vendor', 'Other') else None
    return res


def crawl_problem(rep: dict | None) -> str | None:
    if not rep:
        return None
    if rep.get('no_website'):
        return 'no website'
    if rep.get('dead_site'):
        return 'website dead or parked'
    if rep.get('blocked'):
        return 'website blocks automated access (robots/403)'
    if rep.get('unreachable'):
        return 'website unreachable'
    if rep.get('js_only') and not rep.get('pages_total'):
        return 'JS-only site, no text'
    return None


# ---------------------------------------------------------------- run
def classify_entity(db, e: dict, crawl_rep: dict | None, client=None, model: str | None = None) -> dict:
    nk = dedup.name_key(e['name'])
    rows = crawl.load_blocks(db, e['id'])
    pages, refs = select_pages(rows)
    prob = crawl_problem(crawl_rep) if not pages else None
    out = None
    if pages:
        resp = core.create_response(
            db, client or core.openai_client(), STEP, str(e['id']), model=model or core.EXTRACT_MODEL,
            instructions=INSTRUCTIONS, input=build_input(e['name'], e['website_url'] or '', pages),
            text={'format': {'type': 'json_schema', 'name': 'eligibility', 'strict': True, 'schema': SCHEMA}},
            reasoning={'effort': 'low'}, max_output_tokens=2500, store=False)
        try:
            out = json.loads(getattr(resp, 'output_text', '') or '')
        except json.JSONDecodeError:
            out = None
    res = decide(nk, out, refs, crawl_rep)
    if prob and out is None:
        res['reason'] = prob + (('; ' + res['reason']) if res['reason'] else '')
    res['model_out'] = out
    res['pages_used'] = len(pages)
    return res


def store_decision(db, e: dict, res: dict) -> None:
    status = {'excluded': 'Excluded', 'review': 'Needs review'}.get(res['eligibility'])   # eligible: status untouched
    with core.write_lock, db:
        db.execute('UPDATE entities SET eligibility=?, eligibility_reason=?, eligibility_url=?, provider_category=?, '
                   'research_status=COALESCE(?, CASE WHEN research_status IN (\'Excluded\',\'Needs review\') THEN \'Not started\' '
                   'ELSE research_status END), updated_at=? WHERE id=?',
                   (res['eligibility'], res['reason'][:500], res['url'], res['provider_category'], status,
                    core.now(), e['id']))
        db.execute("DELETE FROM facts WHERE entity_id=? AND pass='eligibility'", (e['id'],))
        if res['url'] and res['quote']:
            db.execute('INSERT INTO facts(id,entity_id,field,value,status,url,block_id,quote,as_of,confidence,reason,pass,'
                       'created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                       (core.ident(e['id'], 'eligibility', res['url']), e['id'], 'primary_source_url', res['url'],
                        'found', res['url'], res['block_id'], res['quote'], res['as_of'], 'medium', res['reason'][:300],
                        'eligibility', core.now()))


def select_entities(db, args) -> list[dict]:
    sql = ("SELECT * FROM entities WHERE COALESCE(eligibility_reason,'') NOT LIKE 'merged into%' ")
    if not getattr(args, 'redo', False):
        sql += 'AND eligibility IS NULL '
    if getattr(args, 'sample', None):
        sql += "AND id IN (SELECT entity_id FROM samples WHERE sample=?) "
        rows = core.rows(db, sql + 'ORDER BY target_id', (args.sample,))
    else:
        rows = core.rows(db, sql + 'ORDER BY target_id')
    return rows[: args.limit] if getattr(args, 'limit', None) else rows


def run_eligibility(db, entities: list[dict], *, workers: int = 4, recrawl: bool = False, model: str | None = None,
                    log=print) -> dict:
    t0 = time.time()
    spend0 = core.total_spend(db)
    with_site = [e for e in entities if e['website_url']]
    todo = [e for e in with_site if recrawl or not db.execute('SELECT 1 FROM pages WHERE entity_id=? AND robots_skip=0 LIMIT 1',
                                                              (e['id'],)).fetchone()]
    reps = {}
    if todo:
        for r in crawl.crawl_many(db, todo, workers=workers, max_pages=LIGHT_PAGES):
            reps[r['entity_id']] = r
    t_crawl = time.time() - t0
    client = core.openai_client() if with_site else None
    counts = {'eligible': 0, 'excluded': 0, 'review': 0}
    reasons = {}
    for e in entities:
        if not e['website_url']:
            nk = dedup.name_key(e['name'])
            res = decide(nk, None, {}, {'no_website': True})
            res['reason'] = 'no website found yet' if res['eligibility'] != 'eligible' else res['reason']
        else:
            res = classify_entity(db, e, reps.get(e['id']), client, model)
        store_decision(db, e, res)
        counts[res['eligibility']] += 1
        log(f"  {e['target_id']} {e['name'][:44]:<44} {res['eligibility']:<8} {res['provider_category'] or '':<32} {res['reason'][:70]}")
    return {'entities': len(entities), 'crawled': len(todo), 'counts': counts,
            'cost_usd': round(core.total_spend(db) - spend0, 4), 'seconds_crawl': round(t_crawl, 1),
            'seconds_total': round(time.time() - t0, 1)}


# ---------------------------------------------------------------- cli
def add_args_eligibility(p) -> None:
    p.add_argument('--limit', type=int, help='max entities')
    p.add_argument('--sample', help='only entities of this sample (e.g. pilot1)')
    p.add_argument('--redo', action='store_true', help='also re-decide entities that already have an eligibility')
    p.add_argument('--recrawl', action='store_true', help='crawl even if pages are stored')
    p.add_argument('--workers', type=int, default=4)
    p.add_argument('--model', help='override model (default core.EXTRACT_MODEL)')


def cli_eligibility(db, args) -> int:
    ents = select_entities(db, args)
    rid = dbm.start_run(db, 'eligibility')
    st = run_eligibility(db, ents, workers=getattr(args, 'workers', 4), recrawl=getattr(args, 'recrawl', False),
                         model=getattr(args, 'model', None))
    dbm.end_run(db, rid, st)
    print(core.jdump(st))
    return 0
