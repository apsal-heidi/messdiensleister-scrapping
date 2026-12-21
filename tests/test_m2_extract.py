import json
from datetime import date

from ma_pipeline import db as dbm, directories, extract, gaps, prompts, quotes


def entity():
    return {'id': 1, 'name': 'Muster Messdienst GmbH', 'website_url': 'https://muster-messdienst.de'}


def pages():
    imp = [{'id': 'b0', 'text': 'Impressum'},
           {'id': 'b1', 'text': 'Muster Messdienst GmbH Hauptstraße 5, 28195 Bremen'},
           {'id': 'b2', 'text': 'Telefon: 0421 123456 · E-Mail: info@muster-messdienst.de'},
           {'id': 'b3', 'text': 'Amtsgericht Bremen, HRB 12345'}]
    svc = [{'id': 'b0', 'text': 'Wir betreuen über 50.000 Wohnungen und bieten Heizkostenabrechnung. Unsere eigenen Monteure installieren Qundis Geräte.'},
           {'id': 'b1', 'text': 'Datenschutz und Cookies akzeptieren'}]
    return [{'id': 'i', 'url': 'https://muster-messdienst.de/impressum', 'kind': 'impressum', 'page_date': None, 'page_date_source': None, 'blocks': imp},
            {'id': 's', 'url': 'https://muster-messdienst.de/leistungen', 'kind': 'services', 'page_date': '2026-05-01', 'page_date_source': 'printed', 'blocks': svc}]


def test_routing_and_noise():
    ctx = extract.build_ctx(entity(), pages())
    assert list(ctx.pages) == ['p1', 'p2'] and ctx.pages['p1'].kind == 'impressum'
    text, n = extract.route('identity', ctx)
    assert '[p1:b1]' in text and 'Cookies' not in text
    text, n = extract.route('services', ctx)
    assert '[p2:b0]' in text and 'Cookies' not in text
    assert extract.route('financial', ctx)[1] == 0               # nothing to read -> no call
    text, _ = extract.route('hardware', ctx, cap_tokens=5)
    assert text == '' or len(text) < 300                         # cap respected


def test_apply_output_checks_and_statuses(tmp_path):
    db = dbm.connect(tmp_path / 'x.sqlite')
    ctx = extract.build_ctx(entity(), pages())
    out = {'managed_residential_units': {'value': 50000, 'ref': 'p2:b0', 'quote': 'Wir betreuen über 50.000 Wohnungen', 'as_of': None, 'scope': 'company'},
           'managed_devices': {'value': 50000, 'ref': 'p2:b0', 'quote': 'Wir betreuen über 50.000 Wohnungen', 'as_of': None, 'scope': 'company'},
           'customers_count': {'value': 7, 'ref': 'p2:b0', 'quote': 'erfunden nicht im Text', 'as_of': None, 'scope': 'company'},
           'in_house_installation': {'value': 'Yes', 'ref': 'p2:b0', 'quote': 'Unsere eigenen Monteure installieren Qundis Geräte', 'as_of': None},
           'device_manufacturers': [{'value': 'Qundis', 'ref': 'p2:b0', 'quote': 'Monteure installieren Qundis Geräte', 'as_of': None},
                                    {'value': 'Kamstrup', 'ref': 'p2:b0', 'quote': 'Monteure installieren Qundis Geräte', 'as_of': None}],
           'uvi': None}
    got = {}
    c = extract.apply_output(db, entity(), ctx, out, list(out), 'extract', got)
    assert c['found'] == 3 and c['rejected'] == 3
    rows = {(r['field'], r['status']): r for r in map(dict, db.execute('select * from facts'))}
    assert ('managed_devices', 'rejected') in rows and 'unit' in rows[('managed_devices', 'rejected')]['reason']
    assert 'anchor' in rows[('customers_count', 'rejected')]['reason']
    assert rows[('device_manufacturers', 'found')]['value'] == 'Qundis'
    assert ('device_manufacturers', 'rejected') in rows
    assert rows[('managed_residential_units', 'found')]['confidence'] == 'high'
    assert rows[('managed_residential_units', 'found')]['quote'].startswith('Wir betreuen')


def test_historical_and_third_party_name_check(tmp_path):
    db = dbm.connect(tmp_path / 'x.sqlite')
    pg = pages()
    pg[1]['page_date'] = '2015-01-01'
    pg.append({'id': 't', 'url': 'https://press.example/artikel', 'kind': 'search', 'page_date': None, 'page_date_source': None,
               'blocks': [{'id': 'b0', 'text': 'Der Anbieter bietet Rauchwarnmelder Wartung an.'}]})
    ctx = extract.build_ctx(entity(), pg, today=date(2026, 12, 21))
    ref = [r for r, p in ctx.pages.items() if p.kind == 'services'][0]
    tref = [r for r, p in ctx.pages.items() if p.kind == 'search'][0]
    out = {'heating_cost_billing': {'value': 'Yes', 'ref': f'{ref}:b0', 'quote': 'bieten Heizkostenabrechnung', 'as_of': None},
           'smoke_detector_service': {'value': 'Yes', 'ref': f'{tref}:b0', 'quote': 'Rauchwarnmelder Wartung', 'as_of': None}}
    c = extract.apply_output(db, entity(), ctx, out, list(out), 'gap', {})
    assert c['historical'] == 1 and c['rejected'] == 1
    assert db.execute("select reason from facts where field='smoke_detector_service'").fetchone()[0] == 'page does not mention the company name'


def test_code_facts_and_unknowns(tmp_path):
    db = dbm.connect(tmp_path / 'x.sqlite')
    ctx = extract.build_ctx(entity(), pages())
    wrote = extract.code_facts(db, entity(), ctx, {})
    for f in ('impressum_url', 'register_number', 'register_court', 'hq_postcode', 'business_phone', 'business_email'):
        assert f in wrote
    v = {r['field']: r['value'] for r in map(dict, db.execute('select * from facts'))}
    assert v['register_number'] == 'HRB 12345' and v['register_court'] == 'Amtsgericht Bremen'
    assert v['business_phone'] == '+49421123456' and v['hq_postcode'] == '28195'
    assert v['business_email'] == 'info@muster-messdienst.de'
    n = extract.write_unknowns(db, entity(), {'services': ['uvi', 'heating_cost_billing']}, {'heating_cost_billing': []}, {'services'}, 'extract', True)
    assert n >= 1
    assert db.execute("select status from facts where field='uvi'").fetchone()[0] == 'unknown'
    assert extract.write_unknowns(db, entity(), {'services': ['uvi']}, {}, set(), 'extract', False) == 0   # no pages -> no unknowns


def test_directories_parsers_and_match():
    html = '<a href="/partneruebersicht/ista">ista SE</a><a href="/partneruebersicht/ista"></a><a href="/x">x</a>'
    assert directories.parse_vdiv(html)[0]['name'] == 'ista SE'
    grid = '<div id="deumessResultsGrid"><div><h3><a href="?anbieter=M1">Muster Messdienst GmbH</a></h3><p class="text-muted small"><strong>28195 Bremen</strong></p><a href="https://www.muster-messdienst.de/">w</a></div></div>'
    m = directories.parse_deumess(grid)
    assert m[0]['plz'] == '28195' and m[0]['website'].startswith('https://www.muster')
    assert directories.match(entity(), m)['how'] == 'domain'
    assert directories.match({'name': 'Muster Messdienst', 'website_url': None}, [{'name': 'Muster Messdienst GmbH', 'website': ''}])['how'] == 'name'
    assert directories.match({'name': 'Andere GmbH', 'website_url': 'https://a.de'}, m) is None


def test_gap_helpers():
    assert not gaps.allowed_url('https://www.linkedin.com/company/x')
    assert not gaps.allowed_url('https://www.northdata.de/x')
    assert not gaps.allowed_url('https://www.handelsregister.de/rp_web')
    assert gaps.allowed_url('https://vdiv.de/x')
    assert set(gaps.CORE_FIELDS) <= {f['name'] for f in __import__('ma_pipeline.fields', fromlist=['x']).core_fields()}
