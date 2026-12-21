"""PLZ -> federal state (English names as in fields.STATES), from data/geo/postcode_ags.parquet
(columns postcode, ags [8-digit municipality key], n [address count]). AGS first 2 digits = state code."""
from __future__ import annotations

import functools
import re
from pathlib import Path

from . import core

PARQUET = core.DATA / 'geo' / 'postcode_ags.parquet'
STATE_BY_CODE = {
    '01': 'Schleswig-Holstein', '02': 'Hamburg', '03': 'Lower Saxony', '04': 'Bremen', '05': 'North Rhine-Westphalia',
    '06': 'Hesse', '07': 'Rhineland-Palatinate', '08': 'Baden-Württemberg', '09': 'Bavaria', '10': 'Saarland',
    '11': 'Berlin', '12': 'Brandenburg', '13': 'Mecklenburg-Vorpommern', '14': 'Saxony', '15': 'Saxony-Anhalt',
    '16': 'Thuringia'}
# German / short spellings -> English
STATE_ALIASES = {
    'baden-wurttemberg': 'Baden-Württemberg', 'bw': 'Baden-Württemberg', 'bayern': 'Bavaria', 'by': 'Bavaria',
    'bavaria': 'Bavaria', 'berlin': 'Berlin', 'be': 'Berlin', 'brandenburg': 'Brandenburg', 'bb': 'Brandenburg',
    'bremen': 'Bremen', 'hb': 'Bremen', 'hamburg': 'Hamburg', 'hh': 'Hamburg', 'hessen': 'Hesse', 'he': 'Hesse',
    'hesse': 'Hesse', 'niedersachsen': 'Lower Saxony', 'ni': 'Lower Saxony', 'lower saxony': 'Lower Saxony',
    'mecklenburg-vorpommern': 'Mecklenburg-Vorpommern', 'mv': 'Mecklenburg-Vorpommern',
    'nordrhein-westfalen': 'North Rhine-Westphalia', 'nrw': 'North Rhine-Westphalia', 'nw': 'North Rhine-Westphalia',
    'north rhine-westphalia': 'North Rhine-Westphalia', 'rheinland-pfalz': 'Rhineland-Palatinate',
    'rp': 'Rhineland-Palatinate', 'rhineland-palatinate': 'Rhineland-Palatinate', 'saarland': 'Saarland',
    'sl': 'Saarland', 'sachsen': 'Saxony', 'sn': 'Saxony', 'saxony': 'Saxony', 'sachsen-anhalt': 'Saxony-Anhalt',
    'st': 'Saxony-Anhalt', 'saxony-anhalt': 'Saxony-Anhalt', 'schleswig-holstein': 'Schleswig-Holstein',
    'sh': 'Schleswig-Holstein', 'thuringen': 'Thuringia', 'th': 'Thuringia', 'thuringia': 'Thuringia',
    'thueringen': 'Thuringia'}


def canon_state(s: str | None) -> str | None:
    k = (s or '').strip().lower().removeprefix('de-')
    k = k.replace('ü', 'u').replace('ä', 'a').replace('ö', 'o')
    return STATE_ALIASES.get(k)


@functools.lru_cache(maxsize=1)
def _table(path: str | None = None) -> dict[str, dict[str, int]]:
    """postcode -> {state: address count}."""
    import duckdb
    c = duckdb.connect()
    out: dict[str, dict[str, int]] = {}
    for plz, ags, n in c.execute('SELECT postcode, ags, n FROM read_parquet(?)', [str(path or PARQUET)]).fetchall():
        st = STATE_BY_CODE.get((ags or '')[:2])
        if st and plz:
            out.setdefault(plz, {})
            out[plz][st] = out[plz].get(st, 0) + (n or 0)
    return out


def plz_states(plz: str | None) -> dict[str, int]:
    p = re.sub(r'\D', '', plz or '')
    return dict(_table().get(p.zfill(5), {})) if len(p) == 5 else {}


def plz_state(plz: str | None) -> tuple[str | None, bool]:
    """(state by majority of addresses, ambiguous?). Ambiguous = the second state holds >= 20% of the addresses."""
    d = plz_states(plz)
    if not d:
        return None, False
    ranked = sorted(d.items(), key=lambda kv: -kv[1])
    tot = sum(d.values()) or 1
    return ranked[0][0], len(ranked) > 1 and ranked[1][1] / tot >= 0.2


def state_of(plz: str | None) -> str | None:
    return plz_state(plz)[0]


def plz_prefix_states(prefix: str) -> set[str]:
    """All states that have a postcode starting with this 1-4 digit prefix (e.g. a co2online '01xxx' group)."""
    return {s for p, d in _table().items() if p.startswith(prefix) for s in d}


def states_arg(value: str | None) -> list[str] | None:
    """'Berlin,Bavaria' -> canonical list; raises on an unknown name; None/'' -> None (all)."""
    if not value:
        return None
    out = []
    for part in value.split(','):
        st = canon_state(part)
        if not st:
            raise ValueError(f'unknown federal state {part!r}')
        out.append(st)
    return out
