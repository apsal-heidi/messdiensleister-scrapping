"""Pilot sample (PLAN 4.1): stratified research pilot of N entities, answer-key companies always included.

    sample pick --sample pilot1 --size 25      strata: 3 big groups, 5 nationwide, 10 regional, 7 local (scaled to --size),
                                                at least 5 from the Partner-Management list, 10 answer-key companies.
Stratum comes from coverage hints: co2online PLZ-group count / nationwide block, partner-sheet region, source mix.
Answer-key companies missing from the candidates are added as manual seeds (source 'answer_key_seed') and put through
dedup. Their eligibility is expected to be tested, not assumed (MESA defunct, ifena an IT unit, Skibatron part of Vivawest,
EXTERN Glöß & Stöhr now EXTERN Messdienst GmbH): they stay in the sample either way.
"""
from __future__ import annotations

import json
import re
from collections import Counter

from . import core
from . import db as dbm
from . import dedup
from . import discover

# label, canonical name used as manual seed, regex over dedup.name_key of entity names, expected stratum
ANSWER_KEY = [
    ('Qivalo GmbH', 'Qivalo GmbH', r'^qivalo\b', 'nationwide'),
    ('BFW Büro für Wärmemesstechnik', 'BFW Büro für Wärmemesstechnik', r'^bfw buero fuer waermemesstechnik$', 'regional'),
    ('Skibatron', 'Skibatron Gesellschaft für Meß- und Abrechnungssysteme mbH', r'^skibatron\b', 'regional'),
    ('EAD Energieabrechnungs-Systeme', 'EAD Energieabrechnungs-Systeme GmbH', r'^ead energieabrechnungs systeme$', 'regional'),
    ('delta-t Messdienst', 'delta-t Messdienst GmbH', r'^delta t messdienst$', 'regional'),
    ('MESA messen & abrechnen (Berlin)', 'MESA messen & abrechnen GmbH', r'^mesa messen abrechnen$', 'local'),
    ('ifena GmbH', 'ifena GmbH', r'^ifena$', 'regional'),
    ('PROMESS GmbH', 'PROMESS GmbH', r'^promess$', 'local'),
    ('Techem', 'Techem GmbH', r'^techem$', 'big_group'),
    ('EXTERN Haustechnik Glöß & Stöhr', 'EXTERN Haustechnik Glöß & Stöhr GmbH', r'^extern haustechnik gloess stoehr$', 'regional'),
]
QUOTA = {'big_group': 3, 'nationwide': 5, 'regional': 10, 'local': 7}      # of 25
MIN_PARTNER = 5


def _raw(row) -> dict:
    return json.loads(row['raw_json'] or '{}')


def entity_hints(db, e: dict) -> dict:
    """Coverage hints of an entity from its merged candidates."""
    srcs, co2_groups, nationwide, partner, regions, states = set(), 0, False, False, [], set()
    for c in core.rows(db, 'SELECT c.* FROM entity_candidates ec JOIN candidates c ON c.id=ec.candidate_id WHERE ec.entity_id=?',
                       (e['id'],)):
        raw = _raw(c)
        for s in db.execute('SELECT source FROM candidate_sources WHERE candidate_id=?', (c['id'],)):
            srcs.add(s['source'])
        co2 = raw.get('co2online') or {}
        co2_groups = max(co2_groups, co2.get('n_plz_groups', 0))
        nationwide |= bool(co2.get('nationwide'))
        if 'partner_sheet' in raw:
            partner = True
            regions.append(raw['partner_sheet'].get('region', ''))
        if c['state']:
            states.add(c['state'])
        states.update(co2.get('states', []) if co2.get('n_plz_groups', 0) < 8 else [])
    return {'sources': srcs, 'co2_groups': co2_groups, 'nationwide': nationwide, 'partner': partner,
            'regions': regions, 'states': states}


def stratum_of(name: str, h: dict) -> str:
    key = dedup.name_key(name)
    if key in dedup.BIG_FIVE:
        return 'big_group'
    reg = ' '.join(h['regions']).lower()
    if h['nationwide'] or 'bundesweit' in reg:
        return 'nationwide'
    parts = len([p for p in re.split(r'[,/]|\bund\b', reg) if p.strip()])
    if h['co2_groups'] >= 8 or parts >= 2 or 'verteilt' in reg:
        return 'regional'
    return 'local'


def _ensure_answer_key(db, log) -> dict[str, int]:
    """entity id per answer-key label; adds manual seeds and runs dedup when an entity is missing."""
    ents = core.rows(db, 'SELECT id, name, target_id FROM entities')
    found: dict[str, int] = {}

    def scan():
        for label, _, rx, _ in ANSWER_KEY:
            if label in found:
                continue
            hits = [e for e in ents if re.search(rx, dedup.name_key(e['name']))]
            if hits:
                found[label] = min(hits, key=lambda e: e['target_id'])['id']
    scan()
    missing = [a for a in ANSWER_KEY if a[0] not in found]
    if missing:
        for label, canon, _, _ in missing:
            discover.upsert_candidate(db, canon, 'answer_key_seed', f'answer_key:{label}', raw={'answer_key': label})
            log(f'  answer key not discovered, manual seed added: {canon}')
        dedup.run_dedup(db, log=lambda *_: None)
        ents = core.rows(db, 'SELECT id, name, target_id FROM entities')
        scan()
    return found


def pick(db, sample: str, size: int = 25, only_eligible: bool = False, states: list[str] | None = None, log=print) -> dict:
    ak = _ensure_answer_key(db, log)
    quota = {k: max(0, round(v * size / 25)) for k, v in QUOTA.items()}
    quota['local'] += size - sum(quota.values())               # rounding remainder
    ents = core.rows(db, "SELECT * FROM entities WHERE COALESCE(eligibility_reason,'') NOT LIKE 'merged into%' "
                         "AND COALESCE(eligibility,'') != 'excluded' ORDER BY target_id")
    info = {}
    for e in ents:
        h = entity_hints(db, e)
        info[e['id']] = {'e': e, 'h': h, 'stratum': stratum_of(e['name'], h)}
    chosen: dict[int, dict] = {}
    for label, _, _, _ in ANSWER_KEY:
        eid = ak.get(label)
        if eid is None:
            log(f'  WARNING: answer key {label} not found / excluded')
            continue
        if eid not in info:            # tombstone/excluded: keep out, report
            log(f'  WARNING: answer key {label} is excluded/merged already (entity {eid})')
            continue
        chosen[eid] = {'stratum': info[eid]['stratum'], 'answer_key': 1, 'note': label}

    def score(i):
        e, h = info[i]['e'], info[i]['h']
        pref = bool(states and (h['states'] & set(states)))
        return (-(1 if e['website_url'] else 0) * 0, not pref, -len(h['sources']), -h['co2_groups'], e['target_id'])

    def pool(stratum, partner_only=False):
        return sorted((i for i, v in info.items() if i not in chosen and v['stratum'] == stratum and
                       (not partner_only or v['h']['partner']) and
                       (not only_eligible or v['e']['eligibility'] == 'eligible')), key=score)
    for stratum, q in quota.items():
        have = sum(1 for c in chosen.values() if c['stratum'] == stratum)
        want = q - have
        # partner entries first inside the stratum until the partner minimum is reachable
        plist = pool(stratum, partner_only=True)
        n_partner = sum(1 for i in chosen if info[i]['h']['partner']) if chosen else 0
        for i in plist[: max(0, min(want, MIN_PARTNER - n_partner))]:
            chosen[i] = {'stratum': stratum, 'answer_key': 0, 'note': 'partner_sheet'}
            want -= 1
        for i in pool(stratum)[: max(0, want)]:
            chosen[i] = {'stratum': stratum, 'answer_key': 0, 'note': ''}
    # top up to size if a stratum ran dry
    for i in pool('local') + pool('regional') + pool('nationwide'):
        if len(chosen) >= size:
            break
        chosen.setdefault(i, {'stratum': info[i]['stratum'], 'answer_key': 0, 'note': 'top-up'})
    n_partner = sum(1 for i in chosen if info[i]['h']['partner'])
    if n_partner < MIN_PARTNER:
        log(f'  WARNING: only {n_partner} partner-sheet entities in the sample (< {MIN_PARTNER})')
    with core.write_lock, db:
        db.execute('DELETE FROM samples WHERE sample=?', (sample,))
        for eid, c in chosen.items():
            cid = db.execute('SELECT candidate_id FROM entity_candidates WHERE entity_id=? ORDER BY candidate_id LIMIT 1',
                             (eid,)).fetchone()
            db.execute('INSERT INTO samples(sample, entity_id, candidate_id, stratum, answer_key, note, added_at) '
                       'VALUES(?,?,?,?,?,?,?)', (sample, eid, cid[0] if cid else '', c['stratum'], c['answer_key'],
                                                 c['note'], core.now()))
    by = Counter(c['stratum'] for c in chosen.values())
    return {'sample': sample, 'size': len(chosen), 'strata': dict(by), 'answer_key': sum(c['answer_key'] for c in chosen.values()),
            'partner_sheet': n_partner, 'quota': quota}


def show(db, sample: str, log=print) -> None:
    for r in core.rows(db, 'SELECT s.stratum, s.answer_key ak, s.note, e.target_id, e.name, e.eligibility, e.website_url '
                           'FROM samples s JOIN entities e ON e.id=s.entity_id WHERE s.sample=? ORDER BY s.stratum, e.target_id',
                       (sample,)):
        log(f"  {r['target_id']} {r['stratum']:<10} {'AK' if r['ak'] else '  '} {r['name'][:50]:<50} {r['eligibility'] or '-':<9} {r['website_url'] or ''}")


# ---------------------------------------------------------------- cli
def add_args_sample_pick(p) -> None:
    p.add_argument('--sample', default='pilot1')
    p.add_argument('--size', type=int, default=25)
    p.add_argument('--only-eligible', action='store_true', help='draw non-answer-key entities only among eligible ones')
    p.add_argument('--states', help='prefer entities with coverage in these states (English names)')


def cli_sample_pick(db, args) -> int:
    from . import geo
    st = pick(db, args.sample, args.size, getattr(args, 'only_eligible', False), geo.states_arg(getattr(args, 'states', None)))
    print(core.jdump(st))
    show(db, args.sample)
    return 0
