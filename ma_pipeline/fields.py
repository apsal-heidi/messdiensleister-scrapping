"""Field list from the workbook's Data Dictionary tab (the spec), plus validators.

`python -m ma_pipeline fields` (or build_fields_json()) regenerates ma_pipeline/fields.json from
data/template/Heidi_Systems_MA_Metering_Providers.xlsx. No hand-typed field list anywhere else.

Normalisation follows the Engineer Brief:
  ZIP and phone numbers are text (leading zero survives) | dates YYYY-MM-DD or year only |
  numbers without separators or currency text | percentages as decimals 0-1 |
  several values joined with ';' | enum values exact.
"""
from __future__ import annotations

import functools
import json
import re
from datetime import date
from pathlib import Path

from . import core

FIELDS_JSON = Path(__file__).with_name('fields.json')
STAGES = ('System', 'Public core', 'Public optional', 'Calculated', 'Review', 'Due diligence', 'Internal')
PUBLIC_STAGES = ('Public core', 'Public optional')
TARGETS_HEADER_ROW = 4
DICT_FIRST_ROW = 5
MULTI_SEP = ';'

PLAIN_TYPES = {'ID', 'Text', 'URL', 'Formula', 'Year', 'Date', 'Integer', 'Number', 'Percent', 'Currency', 'Rating'}
STATES = ('Baden-Württemberg', 'Bavaria', 'Berlin', 'Brandenburg', 'Bremen', 'Hamburg', 'Hesse', 'Lower Saxony',
          'Mecklenburg-Vorpommern', 'North Rhine-Westphalia', 'Rhineland-Palatinate', 'Saarland', 'Saxony',
          'Saxony-Anhalt', 'Schleswig-Holstein', 'Thuringia')
# fields stored as text although they look numeric
TEXT_ONLY = {'hq_postcode', 'business_phone', 'register_number'}


# ------------------------------------------------------------------ parsing the Data Dictionary
def parse_type(raw: str) -> tuple[str, list[str]]:
    """'Yes/No: Yes / No / Unknown' -> ('YesNo', [...]); 'Category: A / B' -> ('enum', ['A','B']); 'Year' -> ('Year', [])."""
    raw = (raw or '').strip()
    if raw in PLAIN_TYPES:
        return raw, []
    if ':' in raw:
        head, vals = raw.split(':', 1)
        allowed = [v.strip() for v in vals.split(' / ') if v.strip()]
        if head.strip() == 'Yes/No':
            return 'YesNo', allowed
        return 'enum', allowed
    raise ValueError(f'unknown data type {raw!r}')


def build_fields_json(xlsx: Path | str | None = None, out: Path | str | None = None) -> list[dict]:
    """Parse the Data Dictionary tab into fields.json; verify field order equals Targets row 4."""
    from openpyxl import load_workbook
    wb = load_workbook(xlsx or core.TEMPLATE, read_only=False)
    dd = wb['Data Dictionary']
    fields = []
    for r in dd.iter_rows(min_row=DICT_FIRST_ROW, values_only=True):
        col, name, group, raw, stage, definition = (list(r) + [None] * 6)[:6]
        if not name:
            continue
        ptype, allowed = parse_type(raw)
        if stage not in STAGES:
            raise ValueError(f'{name}: unknown stage {stage!r}')
        fields.append({'name': name, 'column': col, 'group': group, 'raw_type': raw, 'type': ptype,
                       'allowed': allowed, 'stage': stage, 'definition': definition or ''})
    header = [c.value for c in wb['Targets'][TARGETS_HEADER_ROW] if c.value]
    names = [f['name'] for f in fields]
    if header != names:
        diff = [(i, a, b) for i, (a, b) in enumerate(zip(header, names)) if a != b][:5]
        raise ValueError(f'Data Dictionary order differs from Targets row 4: {diff} (len {len(header)} vs {len(names)})')
    for i, f in enumerate(fields):                      # check column letters, too
        if f['column'] != col_letter(i + 1):
            raise ValueError(f"{f['name']}: column {f['column']} != {col_letter(i + 1)}")
    Path(out or FIELDS_JSON).write_text(json.dumps(fields, ensure_ascii=False, indent=1), encoding='utf-8')
    load.cache_clear()
    return fields


def col_letter(n: int) -> str:
    s = ''
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


@functools.lru_cache(maxsize=1)
def load() -> list[dict]:
    return json.loads(FIELDS_JSON.read_text(encoding='utf-8'))


def by_name() -> dict[str, dict]:
    return {f['name']: f for f in load()}


def field(name: str) -> dict:
    return by_name()[name]


def names(stage: str | tuple | None = None) -> list[str]:
    st = (stage,) if isinstance(stage, str) else stage
    return [f['name'] for f in load() if st is None or f['stage'] in st]


def public_fields() -> list[dict]:
    """Public core + Public optional fields, in workbook order."""
    return [f for f in load() if f['stage'] in PUBLIC_STAGES]


def writable_fields() -> list[dict]:
    """The writeback allow-list: public fields + target_id + research_status."""
    return [f for f in load() if f['stage'] in PUBLIC_STAGES or f['name'] in ('target_id', 'research_status')]


def writable_names() -> set[str]:
    return {f['name'] for f in writable_fields()}


def core_fields() -> list[dict]:
    return [f for f in load() if f['stage'] == 'Public core']


# ------------------------------------------------------------------ validators
class Invalid(ValueError):
    pass


_NUM_DE = re.compile(r"^\d{1,3}(?:[.' ]\d{3})+(?:,\d+)?$|^\d+(?:,\d+)?$")
_NUM_PLAIN = re.compile(r'^-?\d+(?:\.\d+)?$')
_YEAR_MIN, _YEAR_MAX = 1800, date.today().year + 1


_THOUSANDS_DOT = re.compile(r"^[1-9]\d{0,2}(?:[.' ]\d{3})+$")


def _to_number(v, german_thousands: bool = False) -> float:
    """Number from int/float or a plain string. With german_thousands (counts, money), '12.000' means 12000."""
    if isinstance(v, bool):
        raise Invalid('boolean is not a number')
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip()
    if german_thousands and _THOUSANDS_DOT.match(s):
        return float(re.sub(r"[.' ]", '', s))
    if _NUM_PLAIN.match(s):
        return float(s)
    if _NUM_DE.match(s):                                   # "1.200" / "1.234,5" German style
        return float(s.replace('.', '').replace("'", '').replace(' ', '').replace(',', '.'))
    raise Invalid(f'not a plain number: {v!r}')


def v_id(v):
    s = str(v).strip()
    if not re.fullmatch(r'MD-\d{3,}', s):
        raise Invalid(f'ID must look like MD-001: {v!r}')
    return s


def v_text(v, name: str = ''):
    s = core.norm(v if isinstance(v, str) else str(v))
    if not s:
        raise Invalid('empty text')
    if name == 'hq_postcode' and not re.fullmatch(r'\d{5}', s):
        raise Invalid(f'postcode must be 5 digits as text: {v!r}')
    if name == 'business_phone' and not re.fullmatch(r'\+?[\d\s/().\-]{6,}', s):
        raise Invalid(f'phone looks wrong: {v!r}')
    return s


def v_url(v):
    s = str(v).strip()
    if not re.fullmatch(r'https?://[^\s/$.?#][^\s]*\.[^\s]{2,}', s):
        raise Invalid(f'URL must start with http(s):// and have a host: {v!r}')
    return s


def v_year(v):
    try:
        y = int(str(v).strip())
    except ValueError:
        raise Invalid(f'year expected: {v!r}') from None
    if not _YEAR_MIN <= y <= _YEAR_MAX:
        raise Invalid(f'year out of range: {y}')
    return y


def v_date(v):
    s = str(v).strip()
    if re.fullmatch(r'\d{4}', s):
        v_year(s)
        return s
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}', s):
        try:
            date.fromisoformat(s)
        except ValueError:
            raise Invalid(f'invalid date: {v!r}') from None
        return s
    raise Invalid(f'date must be YYYY-MM-DD or YYYY: {v!r}')


def v_integer(v):
    n = _to_number(v, german_thousands=True)
    if n != int(n) or n < 0:
        raise Invalid(f'non-negative integer expected: {v!r}')
    return int(n)


def v_number(v):
    n = _to_number(v)
    if n < 0:
        raise Invalid(f'negative number: {v!r}')
    return n


def v_percent(v):
    if isinstance(v, str) and v.strip().endswith('%'):
        raise Invalid(f'percent must be a decimal 0-1, not {v!r}')
    n = _to_number(v)
    if not 0 <= n <= 1:
        raise Invalid(f'percent must be a decimal between 0 and 1: {v!r}')
    return n


def v_currency(v):
    if isinstance(v, str) and re.search(r'[€$]|eur', v, re.I):
        raise Invalid(f'currency without symbol or text expected: {v!r}')
    n = _to_number(v, german_thousands=True)
    if n < 0:
        raise Invalid(f'negative amount: {v!r}')
    return n


def v_rating(v):
    n = v_integer(v)
    if not 0 <= n <= 5:
        raise Invalid(f'rating 0-5: {v!r}')
    return n


def v_enum(v, allowed: list[str]):
    s = str(v).strip()
    if s not in allowed:                                   # exact, case-sensitive
        raise Invalid(f'{s!r} not in {allowed}')
    return s


def join_multi(values) -> str:
    """Several values -> 'a;b;c' (order kept, duplicates and blanks dropped)."""
    out: list[str] = []
    for x in values if not isinstance(values, str) else values.split(MULTI_SEP):
        x = core.norm(str(x))
        if x and x not in out:
            out.append(x)
    return MULTI_SEP.join(out)


def validate(name: str, value):
    """Normalise one value for a field. Returns the value to store; raises Invalid.
    None / '' mean blank and are returned as None (blank = not researched). Calculated fields are never writable."""
    f = field(name)
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    t = f['type']
    if t == 'Formula':
        raise Invalid(f'{name} is a workbook formula; never written')
    if isinstance(value, (list, tuple, set)):
        if t != 'Text':
            raise Invalid(f'{name}: lists only allowed for Text fields')
        value = join_multi(value)
    if t == 'ID':
        return v_id(value)
    if t == 'Text':
        return v_text(value, name)
    if t == 'URL':
        return v_url(value)
    if t == 'Year':
        return v_year(value)
    if t == 'Date':
        return v_date(value)
    if t == 'Integer':
        return v_integer(value)
    if t == 'Number':
        return v_number(value)
    if t == 'Percent':
        return v_percent(value)
    if t == 'Currency':
        return v_currency(value)
    if t == 'Rating':
        return v_rating(value)
    if t in ('YesNo', 'enum'):
        return v_enum(value, f['allowed'])
    raise Invalid(f'no validator for type {t}')


def is_valid(name: str, value) -> bool:
    try:
        validate(name, value)
        return True
    except Invalid:
        return False
