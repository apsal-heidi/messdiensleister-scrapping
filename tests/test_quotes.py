from datetime import date

from ma_pipeline import quotes as q


def mkctx(blocks, page_date=None, date_source=None):
    page = q.Page(ref='p1', id='x', url='https://x.de/', kind='about', page_date=page_date,
                  blocks=blocks, order=list(blocks), date_source=date_source)
    return q.Ctx(lead={}, pages={'p1': page}, today=date(2026, 12, 21))


BLOCKS = {'b1': 'Seit 1998 betreuen wir über 12.000 Wohneinheiten in Berlin. Rufen Sie uns an: 030 123456.',
          'b2': 'Wir sind Mitglied im DEUMESS e. V.'}


def test_locate_exact_and_normalised():
    s, e, m = q.locate(BLOCKS['b1'], 'über 12.000 Wohneinheiten')
    assert m == 'exact' and BLOCKS['b1'][s:e] == 'über 12.000 Wohneinheiten'
    assert q.locate(BLOCKS['b2'], '„Mitglied   im DEUMESS e. V.“')[2] == 'exact'


def test_locate_rejects_invented_and_ellipsis():
    assert q.locate(BLOCKS['b1'], 'über 15.000 Wohneinheiten') is None
    assert q.locate(BLOCKS['b1'], 'Seit 1998 ... Berlin') is None


def test_fuzzy_never_for_numbers():
    block = 'Wir betreuen derzeit mehr als 12.000 Wohneinheiten bundesweit für unsere Kunden'
    assert q.locate(block, 'Wir betreuen derzeit mehr als 13.000 Wohneinheiten bundesweit für unsere Kunden') is None


def test_anchor_slices_sentence():
    ctx = mkctx(BLOCKS)
    a, err = q.anchor(ctx, 'p1:b1', 'über 12.000 Wohneinheiten')
    assert err is None and a.quote == 'Seit 1998 betreuen wir über 12.000 Wohneinheiten in Berlin.'
    assert 12000 in [n for n, _, _ in q.numbers_in(a.quote)]
    assert 'Rufen Sie' not in a.quote


def test_anchor_errors():
    ctx = mkctx(BLOCKS)
    assert q.anchor(ctx, 'p9:b1', 'x')[1].startswith('unknown page')
    assert q.anchor(ctx, 'p1:b9', 'x')[1].startswith('unknown block')
    assert q.anchor(ctx, 'garbage', 'x')[1].startswith('bad ref')
    assert q.anchor(ctx, 'p1:b1', 'Quote that is not there at all')[1] == 'quote not found in block'


def test_numbers_phone_email_dates():
    assert 41000 in [n for n, *_ in q.numbers_in('rund 41 Tsd Zähler')]
    assert q.phone_in_quote('+49 30 123456', 'Tel. 030 / 123456')
    assert not q.phone_in_quote('+49 30 999999', 'Tel. 030 123456')
    assert q.email_in_quote('info@x.de', 'info [at] x [dot] de')
    assert '1998' in q.dates_in('Gegründet am 3. Mai 1998')


def test_historical():
    old = mkctx(BLOCKS, page_date='2018-01-01', date_source='printed')
    assert q.is_historical(old, old.pages['p1'])
    static = mkctx(BLOCKS, page_date='2018-01-01', date_source='cms_static')
    assert not q.is_historical(static, static.pages['p1']) and q.is_stale_static(static, static.pages['p1'])
    new = mkctx(BLOCKS, page_date='2025-06-01', date_source='printed')
    assert not q.is_historical(new, new.pages['p1'])
