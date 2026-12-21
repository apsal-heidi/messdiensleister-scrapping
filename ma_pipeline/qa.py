"""M3 / PLAN 3.9 + 4.2-4.4: QA report (markdown), answer-key comparison, projection, 30-record hand-check CSV."""
from __future__ import annotations

import csv
import json
import random
import re
import sqlite3
import unicodedata
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path

from . import core, fields as F, validate as V

ANSWER_KEY = core.DATA / 'answer_key' / 'answer_key.json'
TARGET_ENTITIES = 300
CORE_PRECISION_GO = 0.95
GROUP_PRECISION_MIN = 0.90
FILL_STOP_GAP = 0.05
HANDCHECK_N = 30
HANDCHECK_MIN_PER_RECORD = 10

# Resident population by federal state, rounded to thousands. Source: Statistisches Bundesamt (Destatis), GENESIS table
# 12411-0010 "Bevoelkerung: Bundeslaender, Stichtag", 31.12.2023 (approximate; refresh for a newer year):
# https://www-genesis.destatis.de/datenbank/online/table/12411-0010
POPULATION = {
    'Baden-Württemberg': 11_245_000, 'Bavaria': 13_369_000, 'Berlin': 3_782_000, 'Brandenburg': 2_573_000,
    'Bremen': 685_000, 'Hamburg': 1_892_000, 'Hesse': 6_391_000, 'Lower Saxony': 8_141_000,
    'Mecklenburg-Vorpommern': 1_628_000, 'North Rhine-Westphalia': 18_139_000, 'Rhineland-Palatinate': 4_128_000,
    'Saarland': 1_013_000, 'Saxony': 4_086_000, 'Saxony-Anhalt': 2_168_000, 'Schleswig-Holstein': 2_953_000,
    'Thuringia': 2_103_000,
}
STATE_ALIASES = {'bayern': 'Bavaria', 'hessen': 'Hesse', 'niedersachsen': 'Lower Saxony', 'nordrhein-westfalen': 'North Rhine-Westphalia',
                 'rheinland-pfalz': 'Rhineland-Palatinate', 'sachsen': 'Saxony', 'sachsen-anhalt': 'Saxony-Anhalt',
                 'thüringen': 'Thuringia', 'thueringen': 'Thuringia', 'baden-wuerttemberg': 'Baden-Württemberg'}
DISCOVERY_KEYS = ('discover', 'search.discovery')
PER_CANDIDATE_KEYS = ('website', 'eligib', 'classif', 'crawl', 'dedup', 'qualify')
# anything else (extract*, gap*, ...) is per eligible entity


def state_name(s: str | None) -> str | None:
    s = (s or '').strip()
    if not s:
        return None
    for k in POPULATION:
        if k.lower() == s.lower():
            return k
    return STATE_ALIASES.get(s.lower())


# ---------------------------------------------------------------- tolerant comparison
_LEGAL = re.compile(r'\b(gmbh|mbh|ag|kg|ohg|ug|se|gbr|ek|e k|e v|ev|co|und)\b')


def _ascii(s: str) -> str:
    s = unicodedata.normalize('NFKD', s.casefold().replace('ß', 'ss'))
    return ''.join(c for c in s if not unicodedata.combining(c))


def norm_name(s: str | None) -> str:
    """Company name for matching: no case, punctuation, legal form."""
    t = re.sub(r'[^a-z0-9]+', ' ', _ascii(s or '').replace('&', ' und '))
    t = _LEGAL.sub(' ', t)
    return ' '.join(t.split())


def _text_key(s) -> str:
    return re.sub(r'[^a-z0-9]+', ' ', _ascii(str(s)).replace('&', ' und ')).strip()


def _set(v) -> frozenset:
    return frozenset(k for k in (_text_key(x) for x in re.split(r'[;|]', str(v))) if k)


def _url_key(v) -> str:
    return re.sub(r'^https?://(www\.)?', '', str(v).strip().lower()).split('#')[0].rstrip('/')


def values_equal(name: str, a, b) -> bool:
    """Tolerant comparison of a pipeline value and an answer-key value, by field type."""
    if a in (None, '') or b in (None, ''):
        return False
    f = F.field(name) if name in F.by_name() else {'type': 'Text'}
    t = f['type']
    try:
        if t == 'URL':
            return _url_key(a) == _url_key(b)
        if t in ('Integer', 'Number', 'Currency', 'Rating', 'Year'):
            return abs(F._to_number(a, True) - F._to_number(b, True)) < 1e-9
        if t == 'Percent':
            x, y = float(str(a).rstrip('%')), float(str(b).rstrip('%'))
            if str(a).endswith('%'):
                x /= 100
            if str(b).endswith('%'):
                y /= 100
            return abs(x - y) < 1e-6
    except (ValueError, F.Invalid):
        return False
    if name == 'business_phone':
        return bool(core.phone_key(str(a))) and core.phone_key(str(a)) == core.phone_key(str(b))
    if name == 'hq_postcode':
        return core.digits(str(a)) == core.digits(str(b))
    if name == 'register_number':
        k = lambda x: re.sub(r'[^a-z0-9]', '', _ascii(str(x)))  # noqa: E731
        return k(a) == k(b)
    if t in ('YesNo', 'enum', 'Date', 'ID'):
        return str(a).strip().casefold() == str(b).strip().casefold()
    if name in V.MULTI_FIELDS or ';' in str(a) or ';' in str(b):
        return _set(a) == _set(b)
    return _text_key(a) == _text_key(b) or norm_name(str(a)) == norm_name(str(b)) != ''


# ---------------------------------------------------------------- data access
def sample_entities(db, sample: str | None) -> list[dict]:
    if not sample:
        return core.rows(db, 'SELECT * FROM entities ORDER BY target_id')
    return core.rows(db, 'SELECT e.* FROM entities e WHERE e.id IN (SELECT entity_id FROM samples WHERE sample=? AND entity_id IS NOT NULL) '
                         'ORDER BY e.target_id', (sample,))


def sample_candidates(db, sample: str | None, ents: list[dict]) -> list[str]:
    if not sample:
        return [r['id'] for r in core.rows(db, 'SELECT id FROM candidates')]
    ids = {r['candidate_id'] for r in core.rows(db, 'SELECT candidate_id FROM samples WHERE sample=? AND candidate_id IS NOT NULL', (sample,))}
    for e in ents:
        ids |= {r['candidate_id'] for r in core.rows(db, 'SELECT candidate_id FROM entity_candidates WHERE entity_id=?', (e['id'],))}
    return sorted(ids)


def _q(ids) -> str:
    return ','.join('?' * len(ids)) or "''"


def counts_section(db, ents, cand_ids) -> tuple[list[str], dict]:
    L = ['## 1. Counts', '']
    by_src = core.rows(db, f'SELECT source, COUNT(DISTINCT candidate_id) n FROM candidate_sources WHERE candidate_id IN ({_q(cand_ids)}) '
                           'GROUP BY source ORDER BY n DESC', cand_ids)
    L += ['| candidate source | candidates |', '|---|---|'] + [f"| {r['source']} | {r['n']} |" for r in by_src]
    multi = core.rows(db, f'SELECT candidate_id, GROUP_CONCAT(DISTINCT source) s FROM candidate_sources WHERE candidate_id IN ({_q(cand_ids)}) '
                          'GROUP BY candidate_id', cand_ids)
    pair = Counter()
    n_multi = 0
    for r in multi:
        ss = sorted(set(r['s'].split(',')))
        if len(ss) > 1:
            n_multi += 1
            for i in range(len(ss)):
                for j in range(i + 1, len(ss)):
                    pair[(ss[i], ss[j])] += 1
    L += ['', f'Candidates total: **{len(cand_ids)}**; found by more than one source: **{n_multi}**.']
    if pair:
        L += ['', '| source overlap | candidates |', '|---|---|'] + [f'| {a} + {b} | {n} |' for (a, b), n in pair.most_common()]
    elig = Counter(e['eligibility'] or 'undecided' for e in ents)
    reasons = Counter(e['eligibility_reason'] or '(none)' for e in ents if e['eligibility'] == 'excluded')
    status = Counter(e['research_status'] or 'Not started' for e in ents)
    merged = 0
    if ents:
        merged = sum(max(0, r['n'] - 1) for r in core.rows(
            db, f'SELECT entity_id, COUNT(*) n FROM entity_candidates WHERE entity_id IN ({_q([e["id"] for e in ents])}) GROUP BY entity_id',
            [e['id'] for e in ents]))
    L += ['', f"Entities: **{len(ents)}**; eligible **{elig['eligible']}**, review **{elig['review']}**, excluded **{elig['excluded']}**, "
              f"undecided {elig['undecided']}; duplicates merged (extra candidates folded into an entity): **{merged}**.",
          f"Research status: researched **{status['Researched']}**, needs review **{status['Needs review']}**, "
          f"excluded {status['Excluded']}, not started {status['Not started']}."]
    if reasons:
        L += ['', '| exclusion reason | entities |', '|---|---|'] + [f'| {k} | {v} |' for k, v in reasons.most_common()]
    return L, {'candidates': len(cand_ids), 'eligible': elig['eligible'], 'review': elig['review'], 'excluded': elig['excluded'],
               'entities': len(ents), 'multi_source': n_multi}


def fill_section(ents, cons) -> tuple[list[str], dict]:
    active = [e for e in ents if e['eligibility'] != 'excluded' and e['research_status'] != 'Not started' and e['id'] in cons]
    n = len(active)
    L = ['## 2. Fill rate per field', '',
         f'Entities counted: {n} (non-excluded, researched). found = value present; Unknown = researched, no reliable answer; blank = no data.', '']
    stats = {}
    for f in F.public_fields():
        found = unk = 0
        for e in active:
            c = cons[e['id']].get(f['name'])
            v = c['value'] if c and c['note'] != 'evidence-only' else None
            if v is None:
                continue
            if v == 'Unknown':
                unk += 1
            else:
                found += 1
        stats[f['name']] = {'found': found, 'unknown': unk, 'blank': n - found - unk, 'n': n, 'group': f['group'], 'stage': f['stage']}
    for stage in F.PUBLIC_STAGES:
        L += [f'### {stage}', '', '| field | group | found | Unknown | blank | found % |', '|---|---|---|---|---|---|']
        for f in F.public_fields():
            if f['stage'] != stage:
                continue
            s = stats[f['name']]
            L.append(f"| {f['name']} | {f['group']} | {s['found']} | {s['unknown']} | {s['blank']} | {100 * s['found'] / n if n else 0:.0f}% |")
        L.append('')
    L += ['### Per field group', '', '| group | fields | found % | Unknown % | blank % |', '|---|---|---|---|---|']
    groups = defaultdict(list)
    for k, s in stats.items():
        groups[s['group']].append(s)
    for g, ss in groups.items():
        tot = sum(s['n'] for s in ss) or 1
        L.append(f"| {g} | {len(ss)} | {100 * sum(s['found'] for s in ss) / tot:.0f}% | {100 * sum(s['unknown'] for s in ss) / tot:.0f}% | "
                 f"{100 * sum(s['blank'] for s in ss) / tot:.0f}% |")
    per_ent = [sum(1 for f in F.public_fields() if (cons[e['id']].get(f['name']) or {}).get('value') not in (None, 'Unknown')
                   and (cons[e['id']].get(f['name']) or {}).get('note') != 'evidence-only') for e in active]
    per_core = [sum(1 for f in F.core_fields() if (cons[e['id']].get(f['name']) or {}).get('value') not in (None, 'Unknown')) for e in active]
    avg = sum(per_ent) / n if n else 0
    avg_core = sum(per_core) / n if n else 0
    L += ['', f'**Average filled public fields per entity: {avg:.1f} of {len(F.public_fields())}; core: {avg_core:.1f} of {len(F.core_fields())}.**']
    stats['_avg'] = {'filled': avg, 'core_filled': avg_core, 'n': n}
    return L, stats


def _secs(a, b) -> float:
    try:
        return (datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds()
    except (TypeError, ValueError):
        return 0.0


def step_kind(step: str) -> str:
    s = (step or '').lower()
    if any(k in s for k in DISCOVERY_KEYS):
        return 'discovery'
    if any(k in s for k in PER_CANDIDATE_KEYS):
        return 'candidate'
    return 'entity'


def cost_section(db, ents, cand_ids, sample) -> tuple[list[str], dict]:
    eids = [str(e['id']) for e in ents]
    if sample:
        u = core.rows(db, f'SELECT * FROM usage WHERE entity_id IS NULL OR entity_id IN ({_q(eids)})', eids)
    else:
        u = core.rows(db, 'SELECT * FROM usage')
    per = defaultdict(lambda: {'calls': 0, 'cost': 0.0, 'tokens_in': 0, 'tokens_out': 0, 'searches': 0})
    for r in u:
        p = per[r['step']]
        p['calls'] += 1
        p['cost'] += r['cost_usd'] or 0
        p['tokens_in'] += r['input_tokens'] or 0
        p['tokens_out'] += r['output_tokens'] or 0
        p['searches'] += r['tool_calls'] or 0
    runs = defaultdict(lambda: {'runs': 0, 'seconds': 0.0, 'concurrency': None})
    for r in core.rows(db, 'SELECT * FROM runs'):
        x = runs[r['step']]
        x['runs'] += 1
        x['seconds'] += _secs(r['started_at'], r['ended_at']) if r['ended_at'] else 0
        try:
            c = (json.loads(r['counts_json'] or '{}') or {}).get('concurrency')
            x['concurrency'] = c or x['concurrency']
        except ValueError:
            pass
    n_c = len(cand_ids) or 1
    n_e = sum(1 for e in ents if e['eligibility'] == 'eligible') or 1
    total = sum(p['cost'] for p in per.values())
    L = ['## 3. Cost and time', '', '| step | kind | calls | in tok | out tok | searches | cost USD | runs | wall s |', '|---|---|---|---|---|---|---|---|---|']
    for step in sorted(set(per) | set(runs)):
        p, x = per.get(step, {'calls': 0, 'cost': 0, 'tokens_in': 0, 'tokens_out': 0, 'searches': 0}), runs.get(step, {'runs': 0, 'seconds': 0})
        L.append(f"| {step} | {step_kind(step)} | {p['calls']} | {p['tokens_in']} | {p['tokens_out']} | {p['searches']} | "
                 f"{p['cost']:.4f} | {x['runs']} | {x['seconds']:.0f} |")
    L += ['', f'Total OpenAI cost: **${total:.4f}**; per candidate ${total / n_c:.4f}; per eligible entity ${total / n_e:.4f}.']
    pg = core.rows(db, 'SELECT status, robots_skip, kind FROM pages' + (f' WHERE entity_id IN ({_q(eids)})' if sample else ''), eids if sample else ())
    fails = Counter()
    for p in pg:
        if p['robots_skip']:
            fails['robots.txt skip'] += 1
        elif p['status'] is None or p['status'] == 0:
            fails['fetch error (no status)'] += 1
        elif p['status'] >= 400:
            fails[f"HTTP {p['status']}"] += 1
    L += ['', f'Pages: {len(pg)} stored. Failures:', ''] + ([f'- {k}: {v}' for k, v in fails.most_common()] or ['- none'])
    return L, {'per_step': dict(per), 'runs': dict(runs), 'total': total, 'n_cand': n_c, 'n_elig': n_e, 'failures': dict(fails)}


# ---------------------------------------------------------------- answer key
def load_key(path: Path | str | None = None) -> list[dict]:
    p = Path(path or ANSWER_KEY)
    if not p.exists():
        return []
    d = json.loads(p.read_text(encoding='utf-8'))
    return d if isinstance(d, list) else d.get('entries', [])


def match_entity(key: dict, ents: list[dict], key_ids: set[int]) -> dict | None:
    kn = norm_name(key.get('key_company'))
    doms = {core.domain((v or {}).get('source_url')) for v in (key.get('fields') or {}).values()} - {''}
    wd = core.domain(((key.get('fields') or {}).get('website_url') or {}).get('value'))
    best = None
    for e in ents:
        score = 0
        if kn and norm_name(e['name']) == kn:
            score += 3
        if wd and e['domain'] and core.domain(e['domain']) == wd:
            score += 3
        if e['domain'] and e['domain'] in doms:
            score += 1
        if e['id'] in key_ids:
            score += 1
        if score >= 3 and (best is None or score > best[0]):
            best = (score, e)
    return best[1] if best else None


def compare_key(keys: list[dict], ents: list[dict], cons, answer_key_ids: set[int]) -> tuple[dict, list[dict], list[str]]:
    pub = {f['name']: f for f in F.public_fields()}
    res: dict[str, dict] = {n: {'correct': 0, 'wrong': 0, 'missed': 0, 'extra': 0, 'key_known': 0} for n in pub}
    mism: list[dict] = []
    unmatched: list[str] = []
    for k in keys:
        e = match_entity(k, ents, answer_key_ids)
        if e is None:
            unmatched.append(k.get('key_company', '?'))
            continue
        c = cons.get(e['id'], {})
        for name, kv in (k.get('fields') or {}).items():
            if name not in pub:
                continue
            ks = kv.get('status')
            kval = kv.get('value')
            if ks == 'no' and F.field(name)['type'] == 'YesNo' and kval in (None, ''):
                kval = 'No'
            key_known = ks in ('found', 'no') and kval not in (None, '')
            row = c.get(name)
            pval = row['value'] if row and row['note'] != 'evidence-only' else None
            p_known = pval not in (None, 'Unknown')
            r = res[name]
            ctx = {'target_id': e['target_id'], 'company': e['name'], 'field': name, 'key': kval, 'pipeline': pval,
                   'key_url': kv.get('source_url'), 'key_quote': kv.get('quote')}
            if key_known:
                r['key_known'] += 1
                if p_known:
                    if values_equal(name, pval, kval):
                        r['correct'] += 1
                    else:
                        r['wrong'] += 1
                        mism.append({**ctx, 'kind': 'wrong value'})
                else:
                    r['missed'] += 1
                    mism.append({**ctx, 'kind': 'missed (key has value, pipeline blank/Unknown)'})
            elif p_known:
                r['extra'] += 1
                mism.append({**ctx, 'kind': 'extra (key unknown, pipeline has value: check by hand)'})
    return res, mism, unmatched


def pr(r: dict) -> tuple[float | None, float | None]:
    answered = r['correct'] + r['wrong']
    prec = r['correct'] / answered if answered else None
    rec = answered / r['key_known'] if r['key_known'] else None
    return prec, rec


def pct(x) -> str:
    return 'n/a' if x is None else f'{100 * x:.0f}%'


def key_section(res, mism, unmatched, n_keys) -> tuple[list[str], dict]:
    L = ['## 4. Answer-key comparison', '']
    if not n_keys:
        return L + ['No answer key found (data/answer_key/answer_key.json).'], {}
    L += [f'Key entries: {n_keys}; matched to entities: {n_keys - len(unmatched)}; unmatched: {unmatched or "none"}.',
          'precision = correct / (pipeline value present where the key has a value); recall = pipeline value present / key has a value.', '']
    grp: dict[str, dict] = defaultdict(lambda: {'correct': 0, 'wrong': 0, 'missed': 0, 'extra': 0, 'key_known': 0})
    core_names = {f['name'] for f in F.core_fields()}
    summary = {'core': {'correct': 0, 'wrong': 0, 'missed': 0, 'extra': 0, 'key_known': 0}, 'groups': {}}
    L += ['| field | stage | key values | correct | wrong | missed | extra | precision | recall |', '|---|---|---|---|---|---|---|---|---|']
    for f in F.public_fields():
        r = res[f['name']]
        if not (r['key_known'] or r['extra']):
            continue
        p, rc = pr(r)
        L.append(f"| {f['name']} | {f['stage'].split()[-1]} | {r['key_known']} | {r['correct']} | {r['wrong']} | {r['missed']} | {r['extra']} | {pct(p)} | {pct(rc)} |")
        for k in r:
            grp[f['group']][k] += r[k]
            if f['name'] in core_names:
                summary['core'][k] += r[k]
    L += ['', '| group | key values | correct | wrong | missed | precision | recall |', '|---|---|---|---|---|---|---|']
    for g, r in grp.items():
        p, rc = pr(r)
        summary['groups'][g] = {**r, 'precision': p, 'recall': rc}
        L.append(f"| {g} | {r['key_known']} | {r['correct']} | {r['wrong']} | {r['missed']} | {pct(p)} | {pct(rc)} |")
    cp, cr = pr(summary['core'])
    summary['core'].update(precision=cp, recall=cr)
    L += ['', f'**Core fields: precision {pct(cp)}, recall {pct(cr)}.**', '', f'### Mismatches for hand review ({len(mism)})', '',
          '| target | field | kind | key | pipeline | key source |', '|---|---|---|---|---|---|']
    L += [f"| {m['target_id']} | {m['field']} | {m['kind']} | {str(m['key'])[:60]} | {str(m['pipeline'])[:60]} | {m['key_url'] or ''} |" for m in mism]
    return L, summary


# ---------------------------------------------------------------- projection
def projection_section(db, ents, cand_ids, cost_info, fill, key_summary, args_conc: int, full_conc: int) -> tuple[list[str], dict]:
    n_c = len(cand_ids)
    n_elig = sum(1 for e in ents if e['eligibility'] == 'eligible')
    L = ['## 5. Projection to the full run (PLAN 4.3)', '']
    if not n_c or not n_elig:
        return L + ['Not enough data (needs candidates and eligible entities).'], {}
    rate = n_elig / n_c
    needed = TARGET_ENTITIES / rate
    per = cost_info['per_step']
    disc = sum(p['cost'] for s, p in per.items() if step_kind(s) == 'discovery')
    cand_cost = sum(p['cost'] for s, p in per.items() if step_kind(s) == 'candidate')
    ent_cost = sum(p['cost'] for s, p in per.items() if step_kind(s) == 'entity')
    marks = Counter()
    ph = {'discovery': 0.0, 'candidate': 0.0, 'entity': 0.0}
    for s, x in cost_info['runs'].items():
        ph[step_kind(s)] += x['seconds']
        if x.get('concurrency'):
            marks[x['concurrency']] += 1
    pilot_conc = max(marks, key=marks.get) if marks else args_conc
    scale = pilot_conc / full_conc if full_conc else 1
    # discovery: pilot states -> 16 states by population
    states = {state_name(r['state']) for r in core.rows(db, f'SELECT state FROM candidates WHERE id IN ({_q(cand_ids)})', cand_ids)} - {None}
    pop_pilot = sum(POPULATION[s] for s in states)
    pop_all = sum(POPULATION.values())
    w = pop_all / pop_pilot if pop_pilot else None
    full_disc = disc * w if w else disc * 16 / max(1, len(states))
    disc_cands = n_c * w if w else None
    full_cost = full_disc + needed * cand_cost / n_c + TARGET_ENTITIES * ent_cost / n_elig
    t_disc = ph['discovery'] * (w or 16 / max(1, len(states)))
    t_cand = needed * ph['candidate'] / n_c * scale
    t_ent = TARGET_ENTITIES * ph['entity'] / n_elig * scale
    hand_h = HANDCHECK_N * HANDCHECK_MIN_PER_RECORD / 60
    hours = (t_disc + t_cand + t_ent) / 3600 + hand_h
    budget = core.BUDGET_USD
    L += ['| quantity | value |', '|---|---|',
          f'| pilot candidates / eligible entities | {n_c} / {n_elig} |', f'| eligibility rate | {100 * rate:.0f}% |',
          f'| candidates needed for {TARGET_ENTITIES} eligible | {needed:.0f} |',
          f"| pilot states ({len(states)}) | {', '.join(sorted(states)) or 'unknown'} |",
          f'| population weight 16 states / pilot states | {w:.2f} |' if w else '| population weight | n/a (candidates have no state) |',
          f'| discovery would yield (pilot candidates x weight) | {disc_cands:.0f} |' if disc_cands else '| discovery yield | n/a |',
          f'| discovery cost (pilot / projected) | ${disc:.2f} / ${full_disc:.2f} |',
          f'| per-candidate steps (cost per candidate x candidates needed) | ${cand_cost / n_c:.4f} x {needed:.0f} = ${needed * cand_cost / n_c:.2f} |',
          f'| per-entity steps (cost per eligible x {TARGET_ENTITIES}) | ${ent_cost / n_elig:.4f} x {TARGET_ENTITIES} = ${TARGET_ENTITIES * ent_cost / n_elig:.2f} |',
          f'| **projected full cost** | **${full_cost:.2f}** (budget cap ${budget:.2f}, x1.5 safety ${full_cost * 1.5:.2f}) |',
          f'| projected machine time (crawl concurrency {pilot_conc} -> {full_conc or pilot_conc}) | {(t_disc + t_cand + t_ent) / 3600:.1f} h |',
          f'| hand QA ({HANDCHECK_N} records x {HANDCHECK_MIN_PER_RECORD} min) | {hand_h:.1f} h |', f'| **projected total time** | **{hours:.1f} h** |', '',
          'Step kinds: discovery (names with discover/search.discovery), per candidate (website, eligibility, classify, crawl, dedup), '
          'everything else per eligible entity. Population: Destatis 12411-0010, 31.12.2023 (rounded).', '']
    L += ['## 6. Decision hints (PLAN 4.4)', '']
    hints = []
    cs = (key_summary or {}).get('core')
    if cs and cs.get('precision') is not None:
        hints.append(f"Core precision {pct(cs['precision'])} " + ('>= 95%: **go** on quality.' if cs['precision'] >= CORE_PRECISION_GO else '< 95%: **change** before the full run.'))
    else:
        hints.append('No answer-key precision available: cannot decide go/change on quality.')
    for g, r in ((key_summary or {}).get('groups') or {}).items():
        if r['precision'] is not None and r['precision'] < GROUP_PRECISION_MIN:
            hints.append(f"Group **{g}** precision {pct(r['precision'])} < 90%: fix its prompt/checks, rerun the pilot cohort only.")
    hints.append(('Projected cost within budget: go.' if full_cost * 1.5 <= budget else f'Projected cost x1.5 (${full_cost * 1.5:.2f}) exceeds budget ${budget:.2f}: raise MA_BUDGET_USD or reduce scope.'))
    low = [n for n, s in fill.items() if not n.startswith('_') and s['n'] and s['found'] / s['n'] < FILL_STOP_GAP]
    hints.append(f'Fields with < 5% fill (keep, stop gap-searching): {", ".join(low) if low else "none"}.')
    L += [f'- {h}' for h in hints]
    return L, {'rate': rate, 'needed': needed, 'full_cost': full_cost, 'hours': hours}


# ---------------------------------------------------------------- hand check
def handcheck(db, ents, cons, seed: int, path: Path) -> int:
    pool = [e for e in ents if e['eligibility'] != 'excluded' and e['id'] in cons and e['research_status'] != 'Not started']
    rnd = random.Random(seed)
    pick = rnd.sample(pool, min(HANDCHECK_N, len(pool)))
    rows = []
    for e in sorted(pick, key=lambda x: x['target_id']):
        for f in F.public_fields():
            c = cons[e['id']].get(f['name'])
            if not c or c['value'] is None or c['note'] == 'evidence-only':
                continue
            fid = (c['source_fact_ids'] or '').split(',')[0]
            fact = db.execute('SELECT url, quote FROM facts WHERE id=?', (fid,)).fetchone() if fid else None
            rows.append([e['target_id'], e['name'], f['name'], f['stage'], c['value'], fact['url'] if fact else '', fact['quote'] if fact else '', '', ''])
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, 'w', newline='', encoding='utf-8') as fh:
        w = csv.writer(fh)
        w.writerow(['target_id', 'company', 'field', 'stage', 'pipeline_value', 'source_url', 'quote', 'correct (y/n)', 'correct_value / note'])
        w.writerows(rows)
    return len(pick)


# ---------------------------------------------------------------- driver
def build_report(db: sqlite3.Connection, sample: str | None = None, key_path=None, seed: int = 42, today: str | None = None,
                 out_dir: Path | None = None, concurrency: int = 8, full_concurrency: int | None = None) -> dict:
    today = today or date.today().isoformat()
    out_dir = Path(out_dir or core.REPORTS)
    name = sample or 'full'
    ents = sample_entities(db, sample)
    ids = [e['id'] for e in ents]
    V.ensure_table(db)
    cons = V.load_consolidated(db)
    if ents and not any(i in cons for i in ids):
        V.consolidate(db, ids)
        cons = V.load_consolidated(db)
        ents = sample_entities(db, sample)
    cand_ids = sample_candidates(db, sample, ents)
    L = [f'# QA report: {name} ({today})', '']
    s1, c_counts = counts_section(db, ents, cand_ids)
    s2, fill = fill_section(ents, cons)
    s3, cost = cost_section(db, ents, cand_ids, sample)
    keys = load_key(key_path)
    ak_ids = {r['entity_id'] for r in core.rows(db, 'SELECT entity_id FROM samples WHERE answer_key=1 AND entity_id IS NOT NULL')}
    kres, mism, unmatched = compare_key(keys, ents, cons, ak_ids) if keys else ({}, [], [])
    s4, ksum = key_section(kres, mism, unmatched, len(keys))
    s5, proj = projection_section(db, ents, cand_ids, cost, fill, ksum, concurrency, full_concurrency or concurrency)
    hc = out_dir / f'handcheck_{name}_{today}.csv'
    n_hc = handcheck(db, ents, cons, seed, hc)
    s7 = ['', '## 7. Hand check', '', f'{n_hc} random records (seed {seed}) listed field by field in `{hc.name}`; fill in the last two columns.']
    path = out_dir / f'qa_{name}_{today}.md'
    core.atomic_write(path, '\n'.join(L + s1 + [''] + s2 + [''] + s3 + [''] + s4 + [''] + s5 + s7) + '\n')
    return {'report': str(path), 'handcheck': str(hc), 'counts': c_counts, 'fill': fill, 'key': ksum, 'projection': proj,
            'mismatches': mism, 'unmatched': unmatched}


def add_args_qa(p) -> None:
    p.add_argument('--sample', help='restrict to a samples.sample cohort (default: all entities)')
    p.add_argument('--key', help='answer key JSON (default data/answer_key/answer_key.json)')
    p.add_argument('--seed', type=int, default=42, help='seed for the 30-record hand-check draw')
    p.add_argument('--concurrency', type=int, default=8, help='pilot crawl concurrency (if runs do not record it)')
    p.add_argument('--full-concurrency', type=int, help='crawl concurrency of the full run (default = pilot)')
    p.add_argument('--out-dir', help='report directory (default reports/)')


def cli_qa(db, args) -> int:
    r = build_report(db, sample=getattr(args, 'sample', None), key_path=getattr(args, 'key', None), seed=getattr(args, 'seed', 42),
                     out_dir=getattr(args, 'out_dir', None), concurrency=getattr(args, 'concurrency', 8),
                     full_concurrency=getattr(args, 'full_concurrency', None))
    print('qa report:', r['report'])
    print('hand-check csv:', r['handcheck'])
    return 0
