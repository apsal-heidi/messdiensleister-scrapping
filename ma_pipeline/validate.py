"""M3 / PLAN 3.7: consolidate facts into one value per public field per entity.

Rules (Engineer Brief): only status 'found' counts (historical / rejected never); agreeing facts -> one value
(best source wins: official company page, then confidence); CONFLICTING facts are never silently picked: the field
stays blank, the entity becomes 'Needs review', both facts go to Evidence (writeback) with review note 'conflict'.
Multi-value text fields are unioned. YesNo: found Yes/No (status 'no' = No); only 'unknown' facts -> 'Unknown';
no facts -> blank (not researched). Every value passes fields.validate.

Result table (created here): consolidated(entity_id, field, value, source_fact_ids, note).
Rows with note 'conflict' have value NULL; rows with note 'evidence-only' are facts for non-public fields
(e.g. succession_signal) that go to Evidence only, never to Targets.
"""
from __future__ import annotations

import re
import sqlite3
import unicodedata
from datetime import datetime, timezone

from . import core, fields as F

DDL = '''CREATE TABLE IF NOT EXISTS consolidated (
  entity_id INTEGER NOT NULL, field TEXT NOT NULL, value TEXT, source_fact_ids TEXT, note TEXT,
  PRIMARY KEY (entity_id, field))'''

# Text fields that hold several values joined with ';' (union instead of conflict)
MULTI_FIELDS = {'device_manufacturers', 'gateway_manufacturers', 'branch_locations', 'customer_segments',
                'reference_customers', 'other_memberships', 'radio_protocols', 'shareholders', 'service_area',
                'service_postcode_regions', 'other_software_partners', 'data_export_formats', 'billing_software'}
CONF_RANK = {'high': 3, 'medium': 2, 'low': 1}
# provenance / identity fields taken from the entity row when no fact exists
ENTITY_FALLBACK = {'company_name': 'name', 'website_url': 'website_url', 'provider_category': 'provider_category',
                   'register_number': 'register_number', 'register_court': 'register_court',
                   'primary_source_url': 'eligibility_url'}


def ensure_table(db: sqlite3.Connection) -> None:
    db.execute(DDL)


# ---------------------------------------------------------------- comparison keys
def _ascii(s: str) -> str:
    s = unicodedata.normalize('NFKD', s.casefold().replace('ß', 'ss'))
    return ''.join(c for c in s if not unicodedata.combining(c))


def cmp_key(field: str, value) -> str:
    """Key that makes trivially different spellings of the same value equal."""
    f = F.field(field)
    t = f['type']
    s = str(value)
    if t == 'URL':
        return re.sub(r'^https?://(www\.)?', '', s.strip().lower()).rstrip('/')
    if t in ('Year', 'Integer', 'Number', 'Percent', 'Currency', 'Rating'):
        try:
            return repr(float(value))
        except (TypeError, ValueError):
            return s
    if field == 'business_phone':
        return core.phone_key(s) or core.digits(s)
    if field == 'hq_postcode':
        return core.digits(s)
    if field == 'register_number':
        return re.sub(r'[^a-z0-9]', '', _ascii(s))
    if t in ('YesNo', 'enum', 'Date', 'ID'):
        return s.strip()
    return re.sub(r'[^a-z0-9]+', ' ', _ascii(s)).strip()


def source_rank(fact: dict, dom: str) -> int:
    """official company page (url on the entity's domain) > any other source."""
    return 1 if dom and core.domain(fact.get('url')) == dom else 0


def _best(facts: list[dict], dom: str) -> dict:
    return max(facts, key=lambda x: (source_rank(x, dom), CONF_RANK.get(x.get('confidence') or '', 0),
                                     x.get('as_of') or '', x.get('created_at') or ''))


# ---------------------------------------------------------------- one entity
def consolidate_entity(ent: dict, facts: list[dict], pages: list[dict]) -> dict:
    """Pure function: returns {'fields': {name: {value, fact_ids, note}}, 'status', 'notes', 'date', 'conflicts', 'missing'}."""
    dom = ent.get('domain') or core.domain(ent.get('website_url'))
    byf: dict[str, list[dict]] = {}
    for x in facts:
        byf.setdefault(x['field'], []).append(x)
    pub = {f['name']: f for f in F.public_fields()}
    out: dict[str, dict] = {}
    notes: list[str] = []
    conflicts: list[str] = []
    low_core: list[str] = []
    core_names = {f['name'] for f in F.core_fields()}

    for name, fs in byf.items():
        if name not in F.by_name():
            continue
        if name not in pub:                                           # review-stage etc.: evidence only
            found = [x for x in fs if x['status'] == 'found' and x.get('value')]
            if found:
                out[name] = {'value': None, 'fact_ids': [x['id'] for x in found], 'note': 'evidence-only'}
            continue
        ftype = F.field(name)['type']
        allowed = F.field(name)['allowed']
        cands: list[tuple[dict, object]] = []                         # (fact, validated value)
        for x in fs:
            st = x['status']
            if st == 'found' and x.get('value') not in (None, ''):
                raw = x['value']
            elif st == 'no' and ftype == 'YesNo':
                raw = 'No'
            else:
                continue
            try:
                v = F.validate(name, raw)
            except F.Invalid as e:
                notes.append(f'{name}: invalid value dropped ({e})'[:120])
                continue
            if v is not None:
                cands.append((x, v))
        if cands:
            if name in MULTI_FIELDS and F.field(name)['type'] == 'Text':
                ordered = sorted(cands, key=lambda c: -(source_rank(c[0], dom) * 10 + CONF_RANK.get(c[0].get('confidence') or '', 0)))
                items: list[str] = []
                seen: set[str] = set()
                for _, v in ordered:
                    for part in str(v).split(F.MULTI_SEP):
                        part = core.norm(part)
                        if part and cmp_key(name, part) not in seen:
                            seen.add(cmp_key(name, part))
                            items.append(part)
                val = F.MULTI_SEP.join(items)
                if val:
                    out[name] = {'value': val, 'fact_ids': [x['id'] for x, _ in cands], 'note': ''}
                    best = _best([x for x, _ in cands], dom)
                    if name in core_names and best.get('confidence') == 'low':
                        low_core.append(name)
                continue
            groups: dict[str, list[tuple[dict, object]]] = {}
            for x, v in cands:
                groups.setdefault(cmp_key(name, v), []).append((x, v))
            if len(groups) == 1:
                best = _best([x for x, _ in cands], dom)
                val = next(v for x, v in cands if x is best)
                out[name] = {'value': val, 'fact_ids': [x['id'] for x, _ in cands], 'note': ''}
                if name in core_names and best.get('confidence') == 'low':
                    low_core.append(name)
            else:
                shown = ' vs '.join(f"{v}" for _, v in [g[0] for g in groups.values()])
                conflicts.append(name)
                notes.append(f'conflict {name}: {shown}'[:160])
                out[name] = {'value': None, 'fact_ids': [x['id'] for x, _ in cands], 'note': 'conflict'}
            continue
        unk = [x for x in fs if x['status'] == 'unknown']
        if unk and (ftype == 'YesNo' or 'Unknown' in allowed):
            out[name] = {'value': 'Unknown', 'fact_ids': [x['id'] for x in unk], 'note': ''}

    # entity-level values (no fact needed)
    for name, col in ENTITY_FALLBACK.items():
        if name not in out or out[name]['value'] is None and out[name]['note'] != 'conflict':
            raw = ent.get(col)
            if raw:
                try:
                    v = F.validate(name, raw)
                except F.Invalid as e:
                    notes.append(f'{name}: entity value invalid ({e})'[:120])
                    continue
                if v is not None:
                    out[name] = {'value': v, 'fact_ids': [], 'note': 'entity'}
    if 'impressum_url' not in out:
        imp = sorted((p for p in pages if p.get('kind') == 'impressum' and (p.get('status') or 0) < 400 and not p.get('robots_skip')),
                     key=lambda p: (p.get('status') != 200, p.get('url') or ''))
        if imp:
            out['impressum_url'] = {'value': F.validate('impressum_url', imp[0]['url']), 'fact_ids': [], 'note': 'pages'}

    dates = [str(x['created_at'])[:10] for x in facts if x.get('created_at')]
    date = max(dates) if dates else (ent.get('research_date') or datetime.now(timezone.utc).date().isoformat())
    out['research_date'] = {'value': date, 'fact_ids': [], 'note': ''}

    missing = [n for n in core_names if n not in ('research_date',) and (n not in out or out[n]['value'] in (None, 'Unknown'))]
    missing = [f['name'] for f in F.core_fields() if f['name'] in missing]
    if missing:
        notes.append('missing core: ' + ', '.join(missing))
    if ent.get('eligibility') == 'review':
        notes.append(f"eligibility review: {ent.get('eligibility_reason') or ''}".strip())
    if low_core:
        notes.append('low confidence core: ' + ', '.join(low_core))

    if conflicts or ent.get('eligibility') == 'review' or low_core:
        status = 'Needs review'
    elif not facts:
        status = 'Not started'
    else:
        status = 'Researched'
    out['research_status'] = {'value': status, 'fact_ids': [], 'note': ''}
    note_txt = '; '.join(notes)[:500]
    if note_txt:
        out['research_notes'] = {'value': note_txt, 'fact_ids': [], 'note': ''}
    return {'fields': out, 'status': status, 'conflicts': conflicts, 'missing': missing, 'notes': notes}


# ---------------------------------------------------------------- whole DB
def consolidate(db: sqlite3.Connection, entity_ids: list[int] | None = None) -> dict:
    """Recompute consolidated for the given (default all) entities; update entities.research_status / research_date."""
    ensure_table(db)
    ents = core.rows(db, 'SELECT * FROM entities ORDER BY id')
    if entity_ids is not None:
        keep = set(entity_ids)
        ents = [e for e in ents if e['id'] in keep]
    stats = {'entities': len(ents), 'excluded': 0, 'consolidated': 0, 'needs_review': 0, 'researched': 0,
             'not_started': 0, 'conflicts': 0, 'fields_written': 0}
    with core.write_lock:
        for ent in ents:
            db.execute('DELETE FROM consolidated WHERE entity_id=?', (ent['id'],))
            if ent['eligibility'] == 'excluded':
                stats['excluded'] += 1
                db.execute("UPDATE entities SET research_status='Excluded', updated_at=? WHERE id=?", (core.now(), ent['id']))
                continue
            facts = core.rows(db, 'SELECT * FROM facts WHERE entity_id=? ORDER BY created_at, id', (ent['id'],))
            pages = core.rows(db, 'SELECT url, kind, status, robots_skip FROM pages WHERE entity_id=?', (ent['id'],))
            res = consolidate_entity(ent, facts, pages)
            for name, r in res['fields'].items():
                v = r['value']
                db.execute('INSERT INTO consolidated(entity_id, field, value, source_fact_ids, note) VALUES(?,?,?,?,?)',
                           (ent['id'], name, None if v is None else str(v), ','.join(r['fact_ids']), r['note']))
                stats['fields_written'] += v is not None and r['note'] != 'evidence-only'
            stats['consolidated'] += 1
            stats['conflicts'] += len(res['conflicts'])
            key = {'Needs review': 'needs_review', 'Researched': 'researched', 'Not started': 'not_started'}[res['status']]
            stats[key] += 1
            db.execute('UPDATE entities SET research_status=?, research_date=?, updated_at=? WHERE id=?',
                       (res['status'], res['fields']['research_date']['value'], core.now(), ent['id']))
        db.commit()
    return stats


def load_consolidated(db: sqlite3.Connection) -> dict[int, dict[str, dict]]:
    ensure_table(db)
    out: dict[int, dict[str, dict]] = {}
    for r in core.rows(db, 'SELECT * FROM consolidated'):
        out.setdefault(r['entity_id'], {})[r['field']] = r
    return out


# ---------------------------------------------------------------- CLI
def add_args_validate(p) -> None:
    p.add_argument('--entity', type=int, action='append', help='entities.id (repeatable); default all')


def cli_validate(db, args) -> int:
    stats = consolidate(db, getattr(args, 'entity', None) or None)
    print('validate:', core.jdump(stats))
    return 0
