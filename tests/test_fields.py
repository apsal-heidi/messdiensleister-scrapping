import pytest

from ma_pipeline import fields as F


def test_counts():
    fs = F.load()
    assert len(fs) == 128
    assert sum(f['stage'] == 'Public core' for f in fs) == 23
    assert sum(f['stage'] == 'Public optional' for f in fs) == 61
    assert len(F.public_fields()) == 84
    assert len(F.writable_fields()) == 86
    assert {'target_id', 'research_status'} <= F.writable_names()


def test_order_matches_workbook_targets_header():
    from openpyxl import load_workbook
    from ma_pipeline import core
    ws = load_workbook(core.TEMPLATE)['Targets']
    header = [c.value for c in ws[4] if c.value]
    assert header == [f['name'] for f in F.load()]


def test_rebuild_roundtrip(tmp_path):
    out = tmp_path / 'f.json'
    fs = F.build_fields_json(out=out)
    assert fs == F.load()


def test_parse_type():
    assert F.parse_type('Year') == ('Year', [])
    t, a = F.parse_type('Yes/No: Yes / No / Unknown')
    assert t == 'YesNo' and a == ['Yes', 'No', 'Unknown']
    t, a = F.parse_type('Category: A / B / Other / review')
    assert t == 'enum' and a == ['A', 'B', 'Other / review'.split(' / ')[0], 'review']


def test_enum_fields_parsed():
    f = F.field('provider_category')
    assert f['type'] == 'enum' and 'Independent metering provider' in f['allowed'] and len(f['allowed']) == 7
    assert F.field('federal_state')['allowed'][1] == 'Bavaria' and len(F.field('federal_state')['allowed']) == 16
    assert F.field('deumess_member')['type'] == 'YesNo'


@pytest.mark.parametrize('name,value,expected', [
    ('hq_postcode', '01067', '01067'),
    ('business_phone', '+49 30 123456', '+49 30 123456'),
    ('founding_year', '1998', 1998),
    ('founding_date', '2001-05-17', '2001-05-17'),
    ('founding_date', '2001', '2001'),
    ('managed_residential_units', '12.000', 12000),
    ('managed_residential_units', 12000, 12000),
    ('annual_revenue_eur', '2500000', 2500000.0),
    ('remote_readable_share', 0.25, 0.25),
    ('deumess_member', 'Yes', 'Yes'),
    ('federal_state', 'Bavaria', 'Bavaria'),
    ('website_url', 'https://www.example.de/', 'https://www.example.de/'),
    ('target_id', 'MD-001', 'MD-001'),
    ('device_manufacturers', ['Qundis', 'Techem', 'Qundis'], 'Qundis;Techem'),
    ('company_name', '  Muster   GmbH ', 'Muster GmbH'),
    ('shareholders', '', None),
    ('shareholders', None, None),
])
def test_valid(name, value, expected):
    assert F.validate(name, value) == expected


@pytest.mark.parametrize('name,value', [
    ('hq_postcode', '1067'),
    ('hq_postcode', 1067),
    ('founding_year', 'abc'),
    ('founding_year', 1650),
    ('founding_date', '17.05.2001'),
    ('founding_date', '2001-13-40'),
    ('managed_residential_units', '12 Mio'),
    ('managed_residential_units', 12.5),
    ('managed_residential_units', -3),
    ('annual_revenue_eur', '2,5 Mio €'),
    ('remote_readable_share', '25%'),
    ('remote_readable_share', 25),
    ('deumess_member', 'yes'),
    ('deumess_member', 'Ja'),
    ('federal_state', 'Bayern'),
    ('provider_category', 'independent metering provider'),
    ('website_url', 'www.example.de'),
    ('target_id', 'MD1'),
    ('acquisition_score', 80),         # formula column never written
    ('company_name', ['a']) if False else ('deumess_member', ['Yes']),
])
def test_invalid(name, value):
    with pytest.raises(F.Invalid):
        F.validate(name, value)


def test_join_multi():
    assert F.join_multi('a; b;;a') == 'a;b'
    assert F.join_multi(['x', ' y ']) == 'x;y'
