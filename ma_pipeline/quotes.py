"""Span-anchored quote checking (copied and trimmed from lead-scraper extract/checks).

The model returns a ref ("p3:b12") and a short quote copied from that block. Code:
  1. locates the quote in the block (normalised exact match, then strict fuzzy >= FUZZY_MIN;
     numbers always exact),
  2. slices the stored quote itself: the sentence / list item / table row holding the match,
     at most ~50 words,
  3. offers helpers to check that numbers, phones, e-mails and dates sit inside the quote,
     and page-age rules (facts older than 5 years are 'historical').

Public: locate, anchor(ctx, ref, quote) -> (Anchor|None, error), slice_unit, numbers_in, phone_in_quote,
email_in_quote, dates_in, parse_page_date, is_historical, is_stale_static, Page, Ctx, Anchor.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime

from .core import phone_key

MAX_WORDS = 50
FUZZY_MIN = 0.85            # quote words found in a window of the block (numbers always exact); stored quote is cut from the page
HISTORICAL_DAYS = 1826          # 5 years (decided 7 Dec 2026; was 2): contracts and setups last longer

# ------------------------------------------------------------------ normalisation + location
_CHARMAP = {'„': '"', '“': '"', '”': '"', '‟': '"', '«': '"', '»': '"', '‚': "'", '‘': "'",
            '’': "'", '‛': "'", '´': "'", '`': "'", '‹': "'", '›': "'",
            '–': '-', '—': '-', '‑': '-', '‐': '-', '−': '-', '­': '', '​': ''}


# Line-break hyphenation from PDFs / narrow columns: "Mit\u00ad gliedern", "Wohnungsunter- nehmen",
# "Abrech- | nung". The hyphen and the break are dropped (on page text and quote alike), so a quote
# with the word re-joined still matches. A hyphen before a capital ("Techem- Zähler") stays.
_SOFT_BREAK_RE = re.compile(r'\u00ad[\s|]*')
_HARD_BREAK_RE = re.compile(r'(?<=[^\W\d_])[-\u2010\u2011](?:\s*\|)?\s+(?=[a-zäöüß])')


def _break_positions(s: str) -> set[int]:
    out: set[int] = set()
    for rx in (_SOFT_BREAK_RE, _HARD_BREAK_RE):
        for m in rx.finditer(s):
            out.update(range(m.start(), m.end()))
    return out


def norm_map(s: str) -> tuple[str, list[int]]:
    """Lower-cased text with unified quotes/dashes and collapsed whitespace, plus a map from each
    normalised char to its index in `s`."""
    out: list[str] = []
    idx: list[int] = []
    space = True
    skip = _break_positions(s or '')
    for i, ch in enumerate(s or ''):
        if i in skip:
            continue
        for c in unicodedata.normalize('NFKC', ch):
            c = _CHARMAP.get(c, c)
            if not c:
                continue
            if c.isspace():
                if space:
                    continue
                c, space = ' ', True
            else:
                space = False
            for cc in c.lower():
                out.append(cc)
                idx.append(i)
    while out and out[-1] == ' ':
        out.pop()
        idx.pop()
    return ''.join(out), idx


def nz(s: str | None) -> str:
    return norm_map(s or '')[0]


def _clean_quote(q: str) -> str:
    return (q or '').strip().strip('"\'„“”‚‘’»«').strip()


_TOK = re.compile(r'\w+')


def locate(block: str, quote: str) -> tuple[int, int, str] | None:
    """(start, end, method) of `quote` in `block` (original offsets), or None."""
    q = nz(_clean_quote(quote)).rstrip('.,;:')
    if not q or '...' in q or '…' in q:
        return None
    nb, idx = norm_map(block)
    pos = nb.find(q)
    if pos >= 0:
        return idx[pos], idx[pos + len(q) - 1] + 1, 'exact'
    qt = _TOK.findall(q)
    if len(qt) < 5:
        return None
    bt = [(m.group(), m.start(), m.end()) for m in _TOK.finditer(nb)]
    need = Counter(qt)
    best = (0.0, None)
    for size in {len(qt) - 1, len(qt), len(qt) + 1}:
        if size <= 0 or size > len(bt):
            continue
        for i in range(len(bt) - size + 1):
            win = Counter(t for t, _, _ in bt[i:i + size])
            if any(t not in win for t in need if any(ch.isdigit() for ch in t)):
                continue                   # a number the block doesn't have: never fuzzy
            score = sum((need & win).values()) / len(qt)
            if score > best[0]:
                best = (score, (bt[i][1], bt[i + size - 1][2]))
    if best[0] >= FUZZY_MIN and best[1]:
        s, e = best[1]
        return idx[s], idx[e - 1] + 1, 'fuzzy'
    return None


# ------------------------------------------------------------------ slicing (sentence / item / row)
_ABBR = {'ca', 'nr', 'str', 'tel', 'bzw', 'dipl', 'ing', 'hr', 'fr', 'dr', 'prof', 'inkl', 'ggf',
         'usw', 'etc', 'evtl', 'mio', 'mrd', 'tsd', 'abs', 'gem', 'vgl', 'sog', 'geb', 'mtl', 'jährl',
         'zzgl', 'max', 'min', 'ca', 'bspw', 'u', 'a', 'z', 'b', 'd', 'h', 's', 'v', 'mwst', 'kfm',
         'immo', 'verw', 'gmbh', 'co', 'kg', 'e', 'st'}
_SENT_END = re.compile(r'[.!?](?=\s+["„(]?[A-ZÄÖÜ0-9])')
_HARD = re.compile(r'\n|\t|\s\|\s|\|| • |•|▪|●|◦|;')


def _boundaries(text: str) -> list[int]:
    cuts = {0, len(text)}
    for m in _HARD.finditer(text):
        cuts.add(m.start())
        cuts.add(m.end())
    for m in _SENT_END.finditer(text):
        before = re.search(r'(\S+)$', text[:m.start()])
        tok = before.group(1).lower().strip('("\'') if before else ''
        if tok in _ABBR or len(tok) == 1 or (tok.isdigit() and len(tok) <= 2) or '.' in tok:
            continue
        cuts.add(m.end())
    return sorted(cuts)


def slice_unit(text: str, start: int, end: int) -> str:
    """The sentence / list item / table row of `text` holding [start, end), at most ~50 words."""
    cuts = _boundaries(text)
    s = max(c for c in cuts if c <= start)
    e = min(c for c in cuts if c >= end)
    # a cut inside the match (match spans two units): keep the union
    unit_s, unit_e = s, e
    words = [(m.start(), m.end()) for m in re.finditer(r'\S+', text[unit_s:unit_e])]
    if len(words) > MAX_WORDS:
        words = [(a + unit_s, b + unit_s) for a, b in words]
        inside = [i for i, (a, b) in enumerate(words) if b > start and a < end]
        lo, hi = (inside[0], inside[-1]) if inside else (0, 0)
        while hi - lo + 1 < MAX_WORDS and (lo > 0 or hi < len(words) - 1):
            if lo > 0:
                lo -= 1
            if hi - lo + 1 < MAX_WORDS and hi < len(words) - 1:
                hi += 1
        unit_s, unit_e = words[lo][0], words[hi][1]
    out = text[unit_s:unit_e].strip()
    return out.strip(' |•▪●◦;-\t').strip()


def widen(text: str, start: int, end: int) -> str:
    """The unit holding the match plus the sentence before and after it, within the same line or
    list item (hard cuts are never crossed), at most ~50 words."""
    cuts = _boundaries(text)
    hard = {0, len(text)} | {x for m in _HARD.finditer(text) for x in (m.start(), m.end())}
    s = max(c for c in cuts if c <= start)
    e = min(c for c in cuts if c >= end)
    if s not in hard:
        s = max(c for c in cuts if c < s)
    if e not in hard:
        e = min(c for c in cuts if c > e)
    if len(text[s:e].split()) > MAX_WORDS:
        return slice_unit(text, start, end)
    return text[s:e].strip().strip(' |•▪●◦;-\t').strip()


def contains(hay: str, needle: str | None) -> bool:
    n = nz(needle)
    return bool(n) and n in nz(hay)


def has(pattern: str, text: str) -> bool:
    return re.search(pattern, nz(text)) is not None


# ------------------------------------------------------------------ numbers, phones, dates, mails
_NUM = re.compile(r"(?<![\d.,])\d{1,3}(?:[.'  ]\d{3})+(?![\d])|\d+")
_PHONE = re.compile(r'\+?\(?\d[\d\s/().\-]{4,}\d')
_MONTHS = {'januar': 1, 'jan': 1, 'februar': 2, 'feb': 2, 'märz': 3, 'maerz': 3, 'mär': 3,
           'april': 4, 'apr': 4, 'mai': 5, 'juni': 6, 'jun': 6, 'juli': 7, 'jul': 7, 'august': 8,
           'aug': 8, 'september': 9, 'sep': 9, 'sept': 9, 'oktober': 10, 'okt': 10,
           'november': 11, 'nov': 11, 'dezember': 12, 'dez': 12}


_SCALED = re.compile(r'(?<![\d.,])(\d{1,3}(?:[.,]\d{1,2})?)\s*(tsd|tausend|mio|millionen?)(?![A-Za-zäöüß])\.?', re.I)
_COMMA_THOUSANDS = re.compile(r'(?<![\d.,])\d{1,3}(?:,\d{3})+(?![\d])')


def scaled_numbers(text: str) -> list[tuple[int, int, int, int]]:
    """(value, start, end, mantissa) for "41 Tsd" / "2,5 Mio." / "3 Tausend" / English "5,000" (= 5000)."""
    out = []
    for m in _SCALED.finditer(text):
        mant = float(m.group(1).replace(',', '.'))
        mult = 1000 if m.group(2).lower() in ('tsd', 'tausend') else 1_000_000
        out.append((round(mant * mult), m.start(), m.end(), int(mant)))
    for m in _COMMA_THOUSANDS.finditer(text):
        out.append((int(m.group().replace(',', '')), m.start(), m.end(), int(m.group().split(',')[0])))
    return out


def numbers_in(text: str) -> list[tuple[int, int, int]]:
    """(value, start, end) for numbers written in German style ("1.200" = 1200), plus scaled forms
    ("41 Tsd" = 41000, "2,5 Mio" = 2500000) and English thousands ("5,000")."""
    out = []
    for m in _NUM.finditer(text):
        out.append((int(re.sub(r'\D', '', m.group())), m.start(), m.end()))
    out += [(v, s_, e_) for v, s_, e_, _ in scaled_numbers(text)]
    return out


def phones_in(text: str) -> set[str]:
    return {k for m in _PHONE.finditer(text) if (k := phone_key(m.group()))}


def phone_in_quote(phone: str | None, quote: str) -> bool:
    k = phone_key(phone)
    return bool(k) and k in phones_in(quote)


def email_in_quote(email: str | None, quote: str) -> bool:
    if not email:
        return False
    q = nz(quote)
    q = re.sub(r'\s*[\[(]\s*(at|ät|@)\s*[\])]\s*', '@', q)
    q = re.sub(r'\s*[\[(]\s*(dot|punkt)\s*[\])]\s*', '.', q)
    return nz(email) in q


def dates_in(text: str) -> set[str]:
    """Date strings found in text, at every precision: 'YYYY', 'YYYY-MM', 'YYYY-MM-DD'."""
    t = nz(text)
    out: set[str] = set()
    for d, m, y in re.findall(r'\b(\d{1,2})\.\s?(\d{1,2})\.\s?(\d{4})\b', t):
        out |= {y, f'{y}-{int(m):02d}', f'{y}-{int(m):02d}-{int(d):02d}'}
    for y, m, d in re.findall(r'\b(\d{4})-(\d{2})-(\d{2})\b', t):
        out |= {y, f'{y}-{m}', f'{y}-{m}-{d}'}
    for m, y in re.findall(r'\b(\d{1,2})\s?/\s?(\d{4})\b', t):
        out |= {y, f'{y}-{int(m):02d}'}
    for name, y in re.findall(r'([a-zä]+)\.?\s+(\d{4})\b', t):
        if name in _MONTHS:
            out |= {y, f'{y}-{_MONTHS[name]:02d}'}
    out |= set(re.findall(r'\b(20\d{2}|19\d{2})\b', t))
    return out


def parse_page_date(s: str | None) -> date | None:
    if not s:
        return None
    s = s.strip()
    for fmt, size in (('%Y-%m-%d', 10), ('%d.%m.%Y', 10), ('%Y-%m', 7), ('%m/%Y', 7)):
        try:
            return datetime.strptime(s[:size], fmt).date()
        except ValueError:
            pass
    m = re.match(r'^(\d{4})$', s)
    if m:
        return date(int(m.group(1)), 12, 31)   # year only: most generous reading
    return None


# ------------------------------------------------------------------ context
@dataclass
class Page:
    ref: str                     # "p3"
    id: str
    url: str
    kind: str | None
    page_date: str | None
    blocks: dict[str, str]
    order: list[str]
    date_source: str | None = None   # 'cms_static': static page, old CMS date -> verify, not historical

    def next_blocks(self, block_id: str, n: int = 3) -> list[str]:
        if block_id not in self.order:
            return []
        i = self.order.index(block_id)
        return [self.blocks[b] for b in self.order[i + 1:i + 1 + n]]

    def prev_blocks(self, block_id: str, n: int = 3) -> list[str]:
        if block_id not in self.order:
            return []
        i = self.order.index(block_id)
        return [self.blocks[b] for b in self.order[max(0, i - n):i]]


@dataclass
class Ctx:
    lead: dict
    pages: dict[str, Page]       # ref -> Page
    today: date = field(default_factory=date.today)
    names: list = field(default_factory=list)   # all contact names the model returned (card-window stop)


@dataclass
class Anchor:
    page: Page
    block_id: str
    block: str
    quote: str                   # sliced by code
    method: str
    start: int = 0               # match offsets in block
    end: int = 0


def _locate_parts(text: str, quote: str) -> tuple[int, int, str] | None:
    """Quote written as 'part · part · part': every part found exactly, in order -> span of all."""
    parts = [p for p in (x.strip() for x in quote.split('·')) if p]
    if len(parts) < 2:
        return None
    start, pos = None, 0
    for p in parts:
        loc = locate(text[pos:], p)
        if loc is None or loc[2] != 'exact':
            return None
        s, e = loc[0] + pos, loc[1] + pos
        start = s if start is None else start
        pos = e
    return start, pos, 'parts'


def anchor(ctx: Ctx, ref: str | None, model_quote: str | None) -> tuple[Anchor | None, str | None]:
    m = re.match(r'^\s*\[?(p\d+)\s*:\s*(b\w+)\]?\s*$', ref or '')
    if not m:
        return None, f'bad ref {ref!r}'
    page = ctx.pages.get(m.group(1))
    if page is None:
        return None, f'unknown page {m.group(1)}'
    block = page.blocks.get(m.group(2))
    if block is None:
        return None, f'unknown block {ref}'
    # kind='search' pages are full pages fetched from search-result URLs, not snippets (PLAN 6 row 16)
    loc = locate(block, model_quote or '')
    if loc is None:
        # Team grids: name, role, phone and e-mail are separate elements (blocks) of one card and
        # the model quotes them joined. Try the ref block joined with up to 4 following blocks.
        nxt = page.next_blocks(m.group(2), 4)
        for k in range(1, len(nxt) + 1):
            joined = ' · '.join([block, *nxt[:k]])
            loc = locate(joined, model_quote or '') or _locate_parts(joined, model_quote or '')
            if loc is not None:
                block = joined
                break
    if loc is None:
        return None, 'quote not found in block'
    s, e, method = loc
    if len(re.findall(r'\S+', block[s:e])) > 80:
        return None, 'quote too long'
    return Anchor(page, m.group(2), block, slice_unit(block, s, e), method, s, e), None


def _old(ctx: Ctx, page: Page) -> bool:
    d = parse_page_date(page.page_date)
    return bool(d) and (ctx.today - d).days > HISTORICAL_DAYS


def is_historical(ctx: Ctx, page: Page) -> bool:
    return page.date_source != 'cms_static' and _old(ctx, page)


STALE_NOTE = 'static page last changed {d} (older than 5 years): verify'


def is_stale_static(ctx: Ctx, page: Page) -> bool:
    """Static page (Leistungen, Über uns, ...) whose CMS date is older than 5 years: the fact keeps
    scoring (the page is still online) but is flagged for verification in the call notes (7 Dec 2026)."""
    return page.date_source == 'cms_static' and _old(ctx, page)


def _with_stale(ctx: Ctx, page: Page, reason: str | None) -> str | None:
    if not is_stale_static(ctx, page):
        return reason
    note = STALE_NOTE.format(d=page.page_date)
    return f'{reason}; {note}' if reason else note


# ------------------------------------------------------------------ fact rules
_RES = re.compile(r'^(wohn|miet\w*wohn|eigentumswohn|we$|wohneinh|whg)')
_UNIT = re.compile(r'^(einheit|verwaltungseinheit|mieteinheit|wohn-?\s*und)')
_COM = re.compile(r'^(gewerbe|büro|laden|praxis|gewerbl|einzelhandel)')
_PARK = re.compile(r'^(stellpl|garage|tiefgarage|parkpl|carport|duplex)')
_BLD = re.compile(r'^(objekt|häuser|haus$|gebäude|liegenschaft|immobilie|mehrfamilienh|zinsh)')
